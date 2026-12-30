# Chapter 3: Kernel State

## Core Idea
Every per-wave hardware state a gfx942 shader can read or write (PC, VGPR/AccVGPR/SGPR files, EXEC/VCC/SCC, M0, STATUS/MODE/TRAPSTS, HW_ID, the wait counters) has a fixed size, bit layout, alignment and allocation granularity, plus defined out-of-range behavior. Use this chapter to decode `S_GETREG_B32`/`S_SETREG_B32` fields, check register alignment, unpack launch-time VGPR0/SGPRs, and reason about masks, OOB GPR/LDS accesses and trap state.

## Frameworks Introduced
- **Out-of-Range behavior (3.6.1)**: a GPR index is out of range when `< 0 || >= size`. Indexing from one register type into another (SGPR<->VGPR, SGPR into trap regs or inline constants) is illegal, and so is indexing within inline constants.
  - SGPR source OOR: returns the **value of SGPR0** (not 0). SGPR dest OOR: no SGPR is written.
  - VGPR source OOR: VGPR0 is used. VGPR dest OOR: instruction ignored (NOP).
  - LDS address OOR (`addr < 0 || addr >= MIN(lds_size, M0)`): writes are discarded (undefined if SIZE is not a multiple of write-data-size) and reads return 0. A source VGPR OOR uses VGPR0. A dest VGPR OOR issues the instruction with exec=0.
  - Memory/LDS/GDS reads and returning atomics: a source VGPR/SGPR OOR gives undefined data. If any dest VGPR is OOR, the op is nullified (issued with EXEC=0). The check covers every returned VGPR, e.g. VDST..VDST+3 for `BUFFER_LOAD_DWORDx4`.
  - Multi-destination instructions (e.g. `V_ADDC`): if any dest is OOR, no results are written.
- **SCC result rules (3.8)**: compare: 1 = true. Arithmetic: 1 = carry out. Bit/logical: 1 = result non-zero. Moves do not alter SCC. SCC serves as the carry-in for extended-precision integer math and as the selector for conditional moves and branches.

## Key Concepts
- **PC**: 48-bit byte address. `S_GET_PC`, `S_SET_PC` and `S_SWAP_PC` transfer it to or from an **even-aligned SGPR pair**. Branches, GET_PC and SWAP_PC are relative to the *next* instruction (target = PC_of_instruction_after_branch + offset). `S_TRAP` saves the PC of the S_TRAP itself.
- **EXEC**: 64-bit, 1 = execute. It masks VALU, VMEM and LDS instructions but not scalar execution or branches. Written by scalar instructions or by a vector compare. `EXECZ` = EXEC is all zeros (branch condition).
- **VCC / VCCZ**: a 64-bit mask, `1`=pass. It is always fully written (no partial-mask update). VCC physically occupies the **highest two user SGPRs** and counts against the per-instruction SGPR-source limit. The 32-bit (VOPC) compare encoding writes VCC; the 64-bit (VOP3) encoding can write any SGPR pair. VCCZ updates on every VCC write (vector compare or scalar write to VCC). VCC also receives the integer carry-out of selected VALU ops.
- **M0**: one 32-bit register per wave. For buffer/vfetch->LDS it holds the LDS address `{16'h0, lds_offset[15:0]}` in bytes. For GWS it holds `{base[5:0], 16'h0}`. It is the unsigned index for indirect GPR addressing (vector and scalar), and the per-instruction LDS clamp size.
- **AccVGPR (AV0-AV255)**: second VGPR pool for matrix (MFMA) instructions. It can be loaded directly from memory. A wave can have up to 512 VGPRs total (256 per pool). Below 512 the split is flexible and need not be equal.
- **Wait counters**: `VMCNT` 6 bits (VMEM issued, not completed). `EXPCNT` 3 bits (GDS). `LGKMCNT` 4 bits (LDS, GDS, scalar-memory reads, messages).
- **XNACK_MASK**: 64-bit mask of threads whose address translation failed.
- **FLAT_SCRATCH**: 64-bit scratch base, held in SGPRs NumSGPRs-5/-6, read-only.
- **TTMP0-TTMP15, TBA, TMA**: trap-handler state. TTMPs are writable only when `STATUS.PRIV=1`. Outside the handler, writes are ignored and reads return 0. TBA and TMA are read-only and read via `S_GETREG_B32`.

## Mental Models
- **EXEC=0 still costs issue slots.** The hardware issues every instruction anyway, so jump over likely-empty regions with `S_CBRANCH_EXECZ`, or set `MODE.VSKIP`. VSKIP skips VALU/VMEM/LDS/GDS instructions at 10 waves/clock per instruction.
- **VCC is just two SGPRs.** Writing them by SGPR number bypasses the VCC hazard detection, and sourcing VCC counts against the per-instruction SGPR-source limit.
- **Treat HW_ID/XCC_ID as a snapshot, not an identity.** The values may change over the wave's lifetime. They are fine for debugging and telemetry but not for indexing that correctness depends on.
- **Memory violations are imprecise.** The saved PC is the next instruction to execute and has no relationship to the faulting access.

## Anti-patterns
- **SALU write to the SGPR that holds VCC, followed immediately by a VCCZ branch**: the hardware does not detect this case (it does detect it when the write goes through the `VCC` alias). Insert the 1 required wait state yourself, e.g. `s_nop 0`.
- **Odd-aligned 64-bit operands**:
  - 64-bit SGPR data, including PC moves and SMEM base-address pairs, needs even alignment.
  - An SMEM read that returns 4 or more dwords needs a quad-aligned destination.
  - 64-bit VALU and memory operands need even VGPRs, and GWS operands must be even too.
  - 64-bit values are stored with the LSBs in `SGPR[n]` and the MSBs in `SGPR[n+1]`.
- **Expecting a fault from out-of-bounds buffer->LDS**: a buffer-to-LDS load does not raise mem_viol for an out-of-range LDS address. It silently masks off the EXEC bits of those threads.
- **Assuming an out-of-range source SGPR reads 0**: it reads SGPR0.
- **Assuming 16 allocated SGPRs means 16 usable**: 2 are typically VCC, leaving 14. The hardware does not prevent use of all 16.

## Code Examples
```
V_CMP_* ⇒ VCC[n] = EXEC[n] & (test passed for thread[n])

// trap entry (hardware-generated S_TRAP)
{TTMP1, TTMP0} = {3'h0, pc_rewind[3:0], HT[0], trapID[7:0], PC[47:0]}
faulting PC = PC - PC_rewind*4     // HT=1 host trap, 0 user/exception; trapID=0 for exceptions

// compute launch: VGPR0 = local thread id
VGPR0 = { 2'b00, Z[9:0], Y[9:0], X[9:0] }
// decode (derived): X = v0 & 0x3ff; Y = (v0 >> 10) & 0x3ff; Z = (v0 >> 20) & 0x3ff
```
- **What it demonstrates**: how compare masks combine with EXEC, how to recover the trap PC, and how to unpack the packed workitem id.

## Reference Tables
**Allocation and alignment**

| Resource | Granularity / limit |
|---|---|
| SGPR | 16-102 per wave, in units of 16. Logically SGPRs 0-101, with VCC in SGPR 106/107 (as the source states; the numbering is inconsistent). A trap handler adds 16 privileged SGPRs after VCC |
| VGPR | allocated in groups of 8. Up to 256 arch + 256 acc = 512 per wave |
| LDS | 64 kB. Allocated per work-group (or per wave without work-groups) in contiguous 512-byte blocks with 512-byte alignment, no wrap. Clamp = min(SPI-allocated size, M0) |

**MODE (read/write via scalar instructions)**

| Field | Bits | Meaning |
|---|---|---|
| FP_ROUND | 3:0 | [1:0] FP32, [3:2] FP64/FP16. 0 = nearest even, 1 = +inf, 2 = -inf, 3 = toward zero |
| FP_DENORM | 7:4 | [1:0] FP32, [3:2] FP64/FP16. 0 = flush in+out, 1 = allow in/flush out, 2 = flush in/allow out, 3 = allow in+out |
| DX10_CLAMP | 8 | 1 = clamp NaN to 0, else pass NaN through |
| IEEE | 9 | IEEE 754-2008 sNaN quieting/propagation (min/max_dx10 become compliant) |
| DEBUG | 11 | trap after every instruction (requires TRAP_EN) |
| EXCP_EN | 18:12 | 12 invalid, 13 inputDenormal, 14 float_div0, 15 overflow, 16 underflow, 17 inexact, 18 int_div0. The source also lists 19 address watch and "20" for both memory violation and trap on wave end |
| FP16_OVFL | 23 | clamp overflowed FP16 to +/-MAX_FP16 (true INF preserved) |
| DISABLE_PERF | 26 | 1 = no perf counting for this wave |
| GPR_IDX_EN | 27 | GPR index enable |
| VSKIP | 28 | 1 = skip all vector instructions (valu/vmem/lds/gds) |
| CSP | 31:29 | conditional branch stack pointer |

**STATUS (read-only, except when PRIV=1)**: SCC listed as bit 1 (this overlaps SPI_PRIO 2:1; bit 0 is likely), SPI_PRIO 2:1, WAVE_PRIO 4:3 (`S_SETPRIO`, 0 = lowest, 3 = highest), PRIV 5, TRAP_EN 6, EXECZ 9, VCCZ 10, IN_TG 11, IN_BARRIER 12, HALT 13, TRAP 14, VALID 16, ECC_ERR 17, PERF_EN 19, COND_DBG_USER 20, COND_DBG_SYS 21, ALLOW_REPLAY 22, FATAL_HALT 23, SCRATCH_EN 28, IDLE 31 (no outstanding instructions).

**TRAPSTS** (readable/writable by the kernel): EXCP 8:0 holds sticky flags that accumulate regardless of EXCP_EN and need no privilege (0 invalid, 1 input denorm, 2 div0, 3 overflow, 4 underflow, 5 inexact, 6 int div0, 7 address watch, 8 memory violation). SAVECTX 10 is a host context-save request; clear it with S_SETREG, and if the shader sets it, up to 2 more instructions may run before the trap. ILLEGAL_INST 11. ADDR_WATCH1-3 14:12. EXCP_CYCLE 21:16 gives the cycle of the first enabled exception ([1:0] phase: threads 0-15 = 0 ... 48-63 = 3). DP_RATE 31:29.

**HW_ID**: WAVE_ID 3:0, SIMD_ID 5:4, PIPE_ID 7:6, CU_ID 11:8, SH_ID 12 (always 0), SE_ID 15:13, TG_ID 19:16, VM_ID 23:20, QUEUE_ID 26:24, STATE_ID 29:27 (unused), ME_ID 31:30. **XCC_ID**: XCC_ID 3:0.

**Compute-shader SGPR load order (each enabled by a COMPUTE_PGM_RSRC2 bit)**

| Order | Content | Enable |
|---|---|---|
| first 0..16 | user data registers | `user_sgpr` |
| then | work_group_id0[31:0] | `tgid_x_en` |
| then | work_group_id1[31:0] | `tgid_y_en` |
| then | work_group_id2[31:0] | `tgid_z_en` |
| then | `{first_wave, 6'h00, wave_id_in_group[4:0], 2'h0, 14'h0, work-group_size_in_waves[5:0]}` | `tg_size_en` |
| TTMP4,5 | 0 | - |
| TTMP6/7 | dispatch packet addr lo/hi | - |
| TTMP8/9/10 | dispatch grid X/Y/Z [31:0] | - |
| TTMP11 | `{26'b0, wave_id_in_workgroup[5:0]}` | - |

**Memory violation sources**: LDS alignment error; memory read/write/atomic alignment error; a flat address that falls in no aperture; a write to read-only memory; an aborted GWS op. Instruction and scalar-data accesses never report a violation. The violation sets sticky `TRAPSTS.mem_viol`, and the wave traps only if `EXCP_EN.mem_viol` is set.

## Key Takeaways
1. The launch-time local thread id arrives packed in v0 (10 bits each for X/Y/Z). Workgroup ids follow the user SGPRs, in the order of the enabled RSRC2 bits.
2. Keep 64-bit SGPR and VGPR operands even-aligned, and SMEM destinations of x4 or wider quad-aligned.
3. An out-of-range GPR read returns register 0's value, not zero. An out-of-range destination nullifies the instruction, and for memory ops this covers the whole returned register range.
4. LDS accesses clamp to `MIN(allocated size, M0)`: out-of-range reads return 0 and out-of-range writes are dropped. LDS is allocated in 512-byte blocks out of 64 kB.
5. MODE.FP_ROUND/FP_DENORM keep separate FP32 and FP64/FP16 controls. Check them when results differ in denorm handling or rounding.

## Connects To
- **ch02**: wave/workgroup organization that these registers and the launch-time GPR initialization describe.
- **ch04**: S_GETREG/S_SETREG, S_SETPRIO, branches on EXECZ/VCCZ/SCC, s_waitcnt counters, and the full wait-state/hazard table (including S_SETREG and VSKIP).
- **ch05 / ch06**: SALU ops that set SCC; VALU compares and carry-out ops that write VCC and EXEC; MODE round/denorm effects on VALU.
- **ch07**: AccVGPR usage by MFMA.
- **ch08 / ch09 / ch10 / ch11**: SMEM alignment, buffer->LDS via M0, flat apertures and mem_viol, LDS clamping and M0.
- **ch13**: VOPC vs VOP3 encodings (VCC vs arbitrary SGPR destination).
