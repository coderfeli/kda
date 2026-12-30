# Chapter 3: Kernel State

## Core Idea
Each piece of per-wave state a CDNA4 shader can read or write has a fixed size, bit layout, alignment rule, allocation granularity and defined out-of-range behavior. That covers PC, the VGPR/AccVGPR/SGPR files, EXEC/VCC/SCC, M0, STATUS/MODE/TRAPSTS, HW_ID/XCC_ID and the wait counters. Use this chapter to decode `S_GETREG_B32`/`S_SETREG_B32` fields, check register alignment, size LDS and GPR budgets, unpack launch-time v0/SGPRs, and predict what an out-of-range GPR or LDS access does.

## Frameworks Introduced
- **Out-of-Range behavior (3.6.1)**: a GPR index is out of range (OOR) when `< 0 || >= size`. Indexing from one register type into another (SGPR<->VGPR, SGPRs into trap registers or inline constants) is illegal, and so is indexing within the inline constants.
  - SGPR: an OOR source returns the **value of SGPR0** (not 0). An OOR destination writes no SGPR.
  - VGPR: an OOR source uses VGPR0. An OOR destination turns the instruction into a NOP.
  - LDS address OOR (`addr < 0 || addr >= MIN(lds_size, M0)`): writes are discarded (undefined if SIZE is not a multiple of the write-data size), and reads return 0. An OOR source VGPR uses VGPR0's value. An OOR dest VGPR issues the instruction with exec=0.
  - Memory and LDS reads, and atomics with return: an OOR source VGPR/SGPR gives undefined data. Any OOR destination VGPR nullifies the op (issued as if EXEC=0). The check covers every returned VGPR, e.g. VDST..VDST+3 for `BUFFER_LOAD_DWORDx4`.
  - Multi-destination instructions (e.g. `V_ADDC`): if any destination is OOR, no result is written.
- **LDS clamping (3.6.5)**: the clamp limit is the smaller of the size SPI allocated to the wave/work-group and the size held in M0.
- **SCC result rules (3.8)**: compare: 1 = true. Arithmetic: 1 = carry out. Bit/logical: 1 = result non-zero. Moves leave SCC unchanged. SCC is the carry-in for extended-precision integer math and the selector for conditional moves and branches.

## Key Concepts
- **PC**: 48-bit byte address of the next instruction. `S_GET_PC`, `S_SET_PC` and `S_SWAP_PC` move it to or from an **even-aligned SGPR pair**. Branches, GET_PC and SWAP_PC are relative to the *next* instruction (target = PC_of_instruction_after_branch + offset). `S_TRAP` saves the PC of the S_TRAP itself.
- **EXEC**: 64-bit, 1 = execute. It masks VALU, vector-memory and LDS instructions, not scalar execution or branches. Written by scalar instructions or by a vector compare. EXECZ (EXEC all zero) is a branch condition.
- **VCC / VCCZ**: 64-bit pass mask (1 = pass). Always fully written, never partially. A compare writes VCC in the 32-bit encoding or any SGPR in the 64-bit encoding, and can optionally also copy the result to EXEC. VCCZ = 1 when VCC is zero. It updates on every VCC write (vector compare or scalar write to VCC). VCC also receives the carry-out of selected integer VALU ops.
- **M0** (one 32-bit register per wave): (a) LDS address for memory/vfetch->LDS: `{14'h0, lds_offset[17:0]}` in bytes. (b) An unlabeled second LDS form `{base[5:0], 16'h0}` (3.7 gives no use for it). (c) The unsigned index for indirect GPR addressing, vector and scalar. (d) The per-instruction LDS clamp size (3.6.5). Section 11.3.1 adds that M0 must be initialized before LDS ops, and 0xFFFFFFFF disables the M0 clamp.
- **AccVGPR (AV0-AV255)**: second VGPR pool used by matrix (MFMA) instructions. It can also be loaded directly from memory.
- **Wait counters**: `VMCNT` 6 bits (VMEM issued, not yet completed). `LGKMCNT` 4 bits (LDS, scalar-memory reads, messages). `EXPCNT` 3 bits, listed as **unused** on CDNA4.
- **XNACK_MASK**: 64-bit mask of threads whose address translation failed.
- **FLAT_SCRATCH**: 64-bit scratch base address, held in SGPRs NumSGPRs-5 and -6. Read-only.
- **TTMP0-TTMP15, TBA, TMA**: trap-handler state. TTMPs are writable only when `STATUS.PRIV=1`. When not privileged, writes are ignored and **reads return 0**. TBA (trap handler pointer) and TMA (e.g. pointer to trap-handler memory) are read-only and read via `S_GETREG_B32`.

## Mental Models
- **EXEC=0 still costs issue slots.** The hardware issues every instruction regardless. Jump over likely-empty regions with `S_CBRANCH_EXECZ`, or set `MODE.VSKIP`, which skips VALU/VMEM/LDS instructions at high speed (10 wavefronts per clock can each skip one instruction).
- **VCC is just two SGPRs.** It lives in the highest two user SGPRs. Sourcing it counts against the per-instruction SGPR-source limit, and writing those SGPRs by number bypasses the VCC hazard check.
- **LDS budget = 1280-byte blocks out of 160 kB.** That is 128 blocks per CU (derived). Round each work-group's LDS up to a multiple of 1280 B before computing LDS-bound occupancy. Example (derived): 32 KiB needs 26 blocks (33,280 B), so 4 work-groups fit, not 5.
- **Treat HW_ID/XCC_ID as a snapshot, not an identity.** The guide warns the values may change during the wave's lifetime. Use them for debugging and telemetry, never for correctness-relevant indexing.
- **Memory violations are imprecise.** The saved PC is the next instruction to execute and has no relationship to the faulting access.

## Anti-patterns
- **SALU write to the SGPR that holds VCC, immediately followed by a VCCZ branch**: the hardware does not detect this case (it does when the write names `VCC`), so add the 1 wait state yourself: `s_nop 0` = 1 wait state (ch12 S_NOP). Section 3.9's wording ("cannot detect this, and inserts the one required wait state") is garbled; read it as "software must insert".
- **Odd-aligned 64-bit operands**: 64-bit SGPR data (including PC moves) and SMEM base-address SGPR pairs need even alignment. An SMEM read returning 4 or more dwords needs a quad-aligned destination. 64-bit VALU and memory operands need even VGPRs. 64-bit values sit LSBs in `SGPR[n]`, MSBs in `SGPR[n+1]`.
- **Expecting a fault from an out-of-range buffer->LDS write**: it raises no mem_viol. It silently masks off the EXEC bits of the out-of-range threads.
- **Assuming an OOR source SGPR or VGPR reads 0**: it reads register 0's value.
- **Assuming 16 allocated SGPRs gives 16 usable**: 2 are typically VCC, leaving 14. The hardware does not stop you from using all 16.
- **Reading launch-time TTMP values from normal shader code**: non-privileged TTMP reads return 0 (3.10), so the dispatch values in Table 8 are only visible inside the trap handler (derived).

## Code Examples
```
V_CMP_* => VCC[n] = EXEC[n] & (test passed for thread[n])

// trap entry (hardware generates S_TRAP for user, exception and host traps)
{TTMP1, TTMP0} = {3'h0, pc_rewind[3:0], HT[0], trapID[7:0], PC[47:0]}
faulting PC = PC - PC_rewind*4    // HT=1 host trap; HT=0 s_trap or exception; trapID=0 for exceptions
// TTMP1 layout (derived): [15:0]=PC[47:32] [23:16]=trapID [24]=HT [28:25]=pc_rewind [31:29]=0

// compute launch: VGPR0 = local thread id within the work-group
VGPR0 = { 2'b00, Z[9:0], Y[9:0], X[9:0] }
// decode (derived): X = v0 & 0x3ff; Y = (v0 >> 10) & 0x3ff; Z = (v0 >> 20) & 0x3ff
```
- **What it demonstrates**: how compare masks combine with EXEC, how a trap handler recovers the faulting PC, and how to unpack the packed work-item id.

## Reference Tables
**State sizes (Table 2)**: PC 48. V0-V255, AV0-AV255, S0-S103 32 each. LDS 160 kB. EXEC, VCC, FLAT_SCRATCH, XNACK_MASK, TBA, TMA 64. EXECZ, VCCZ, SCC 1. STATUS, MODE, M0, HW_ID, XCC_ID, TRAPSTS, TTMP0-15 32. VMCNT 6, EXPCNT 3 (unused), LGKMCNT 4.

**Allocation and alignment (3.6.2-3.6.5)**

| Resource | Granularity / limit |
|---|---|
| SGPR | 16 to 102 per wave, in units of 16; logically SGPRs 0-101; VCC = SGPR 106/107 (numbering as printed, see source notes). A trap handler adds 16 privileged SGPRs after VCC |
| VGPR | allocated in groups of 8. Up to 256 arch + 256 acc = 512 per wave; any split below 512 |
| LDS | 160 kB. Allocated per work-group (or per wave without work-groups) in contiguous 1280-byte blocks with 1280-byte alignment, no wrap. Clamp = MIN(SPI-allocated size, M0) |

**MODE (read/write via scalar instructions; Table 4)**

| Field | Bits | Meaning |
|---|---|---|
| FP_ROUND | 3:0 | [1:0] FP32, [3:2] FP64/FP16. 0 = nearest even, 1 = +inf, 2 = -inf, 3 = toward zero |
| FP_DENORM | 7:4 | [1:0] FP32, [3:2] FP64/FP16. 0 = flush in+out, 1 = allow in/flush out, 2 = flush in/allow out, 3 = allow in+out |
| DX10_CLAMP | 8 | 1 = VALU clamps NaN to 0; 0 = pass NaN through |
| IEEE | 9 | quiet/propagate sNaN per IEEE 754-2008; min_dx10/max_dx10 become compliant |
| DEBUG | 11 | trap after every instruction except ENDPGM; needs TRAP_EN=1 |
| EXCP_EN | 18:12 | trap enables (taken if TRAP_EN=1): 12 invalid, 13 inputDenormal, 14 float_div0, 15 overflow, 16 underflow, 17 inexact, 18 int_div0; also listed: 19 address watch, 20 memory violation, 20 trap on wave end |
| FP16_OVFL | 23 | clamp overflowed FP16 to +/-MAX_FP16 regardless of round mode; true INF kept |
| DISABLE_PERF | 26 | 1 = no perf counting for this wave |
| GPR_IDX_EN | 27 | GPR index enable |
| VSKIP | 28 | 1 = skip all vector instructions (valu, vmem, lds) |
| CSP | 31:29 | conditional branch stack pointer |

**STATUS (Table 3; read-only, writable only when PRIV=1)**: SCC 1, SPI_PRIO 2:1 (set at wave creation; 0 = lowest, 3 = highest), WAVE_PRIO 4:3 (`S_SETPRIO`), PRIV 5, TRAP_EN 6, EXECZ 9, VCCZ 10, IN_TG 11 (work-group of more than one wave), IN_BARRIER 12, HALT 13 (ignored while PRIV=1 or on a host trap), TRAP 14, VALID 16, ECC_ERR 17, PERF_EN 19, COND_DBG_USER 20, COND_DBG_SYS 21, ALLOW_REPLAY 22 (ATC replay), FATAL_HALT 23, SCRATCH_EN 28, IDLE 31 (no outstanding instructions).

**TRAPSTS (Table 5; kernel-readable/writable; reconstructed from a garbled extraction, checked against the page image)**

| Field | Bits | Meaning |
|---|---|---|
| EXCP | 8:0 | sticky flags, accumulate regardless of EXCP_EN, no privilege needed: 0 invalid, 1 input denormal, 2 div by zero, 3 overflow, 4 underflow, 5 inexact, 6 int div0, 7 address watch, 8 memory violation |
| SAVECTX | 10 | host context-save request; trap handler clears it with S_SETREG. A shader may set it; up to 2 more instructions can run before the trap |
| ILLEGAL_INST | 11 | illegal instruction detected |
| ADDR_WATCH1-3 | 14:12 | bit 12 = watch 1, 13 = watch 2, 14 = watch 3 |
| EXCP_CYCLE | 21:16 | cycle of the first enabled exception: 0-3 normal float, 0-7 FP64 add, 0-15 FP64 muladd/transcendental. [1:0] phase (threads 0-15 = 0 ... 48-63 = 3), [3:2] multi-slot pass, [5:4] hybrid pass |
| DP_RATE | 31:29 | how to interpret the cycle field |

**HW_ID (Table 6)**: WAVE_ID 3:0, SIMD_ID 5:4, PIPE_ID 7:6, CU_ID 11:8, SH_ID 12 (always 0), SE_ID 15:13, TG_ID 19:16, VM_ID 23:20, QUEUE_ID 26:24, STATE_ID 29:27 (unused), ME_ID 31:30. **XCC_ID (Table 7)**: XCC_ID 3:0.

**Compute-shader SGPR load (Table 8; each enabled by a COMPUTE_PGM_RSRC2 bit)**

| Order | Content | Enable |
|---|---|---|
| first 0..16 | user data registers | `user_sgpr` |
| then | work_group_id0[31:0] | `tgid_x_en` |
| then | work_group_id1[31:0] | `tgid_y_en` |
| then | work_group_id2[31:0] | `tgid_z_en` |
| then | `{first_wave, 6'h00, wave_id_in_group[4:0], 2'h0, 14'h0, work-group_size_in_waves[5:0]}` | `tg_size_en` |
| TTMP4,5 | 0 | - |
| TTMP6 / TTMP7 | dispatch packet addr lo / hi | - |
| TTMP8 / 9 / 10 | dispatch grid X / Y / Z [31:0] | - |
| TTMP11 | `{26'b0, wave_id_in_workgroup[5:0]}` | - |

Other TTMPs are not initialized.

**Memory violation sources (3.11)**: LDS alignment error; memory read/write/atomic alignment error; flat address outside every aperture; write to a read-only address. Instruction fetches and scalar-data accesses never report one. LDS or TC returns MEM_VIOL, which sets sticky `TRAPSTS.mem_viol`. The wave traps only if `EXCP_EN.mem_viol` is set.

**Source notes (printed sections)**
- 3.1/3.6.2: Table 2 lists S0-S103 and labels SGPRs "Vector general-purpose register". 3.6.2 says SGPRs 0-101 with VCC at 106/107, and 102 is not a multiple of the stated 16-SGPR unit.
- 3.4: STATUS lists SCC at bit 1, overlapping SPI_PRIO 2:1. PRIV is said to grant write access to TMA/TBA, while 3.10 calls them read-only.
- 3.5/3.10: EXCP_EN is 7 bits (18:12) but lists bits 19-20, with bit 20 given twice. 3.10 calls it "MODE.EXCP_EN[8:0]" (9 bits), lists only bits 0-7, and in one place says the field is in TRAPSTS.
- 3.7 vs 11.3.1: the M0 LDS offset is 18 bits ([17:0]), but Table 57 says M0[16:0] holds the LDS segment size; 17 bits cannot express 160 kB (derived).
- 3.13: the tg_size word's field widths add up to 34 bits, not 32 (derived), and wave_id is 5 bits there but 6 bits in TTMP11.

## Key Takeaways
1. The local thread id arrives packed in v0 (10 bits each for X/Y/Z). Work-group ids follow the user SGPRs, in the order of the enabled RSRC2 bits.
2. Keep 64-bit SGPR and VGPR operands even-aligned, and SMEM destinations of 4 or more dwords quad-aligned.
3. An OOR GPR read returns register 0's value, not zero. An OOR destination nullifies the instruction, and for memory ops the check covers the whole returned register range.
4. LDS accesses clamp to `MIN(allocated size, M0)`: OOR reads return 0 and OOR writes are dropped. Size LDS in 1280-byte blocks out of 160 kB.
5. MODE.FP_ROUND and FP_DENORM have separate FP32 and FP64/FP16 controls. Check them first when denorm or rounding results differ.

## Connects To
- **ch02**: the LDS geometry (64 banks x 640 dwords) and wave/work-group organization that this state describes.
- **ch04**: S_GETREG/S_SETREG, S_SETPRIO, EXECZ/VCCZ/SCC branches, s_waitcnt, and the section 4.5 wait-state table (S_SETREG, MODE.vskip and M0 hazards).
- **ch05 / ch06**: SALU ops that set SCC; VALU compares and carry-out ops that write VCC/EXEC; VGPR indexing via M0[7:0] index and M0[15:12] enables (section 6.6).
- **ch07**: AccVGPR use by MFMA and scaled MFMA.
- **ch08 / ch09 / ch10 / ch11**: SMEM alignment, buffer->LDS via M0 (section 9.1.9), flat apertures and mem_viol, LDS M0 clamping (section 11.3.1).
- **ch13**: VOPC vs VOP3 encodings (VCC vs arbitrary SGPR destination).
