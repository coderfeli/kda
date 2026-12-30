# Chapter 4: Program Flow Control

## Core Idea
Every branch, loop, call, trap and barrier is a SALU instruction steered by SCC, VCCZ, EXECZ or an SGPR-held PC. The hardware interlocks neither long-latency memory results nor the short hazards of Table 11: wait for memory with `S_WAITCNT` on VM_CNT / LGKM_CNT (EXP_CNT is unused on CDNA4), and cover every Table 11 pair with `S_NOP` or independent instructions.

## Frameworks Introduced
- **Counter-based dependency resolution (sec 4.4)**: issue counters track outstanding ops; `S_WAITCNT` stalls until each named counter is **at or below** its value.
  - When to use: before any instruction consumes a register or LDS location written by an outstanding VMEM, FLAT, LDS, SMEM or message op.
  - How: pick the producer's counter; set N = number of younger same-type ops allowed to stay in flight (valid only because same-type ops return in order); with SMEM in flight only `lgkmcnt(0)` is legal.
- **Software-inserted wait states (sec 4.5, Table 11)**: a fixed list of producer -> consumer pairs the hardware does not check.
  - When to use: whenever a listed consumer follows its producer closer than the Wait column.
  - How: insert W wait states as `s_nop W-1` or as W independent instructions (`s_nop N` = N+1 wait states, from the sec 12.5 examples `s_nop 0` = 1 cycle, `s_nop 0xf` = 16).
- **Fork/Join branch stack (sec 4.6)**: `S_CBRANCH_{I,G}_FORK` + `S_CBRANCH_JOIN` for irreducible control flow.
  - When to use: only for irreducible CFGs; it is slower than `S_CBRANCH` on simple flow.
  - How: per wave, CSP[2:0] plus six 128-bit SGPR stack entries `{exec[63:0], PC[47:2]}`; 3 SGPRs per fork/join block. The side with fewer active lanes runs first, so at most 50% of lanes are active and depth <= log2(64) = 6. FORK pushes `{other-side PC, other-side mask}` to SGPR[CSP*4] and CSP++ unless all lanes agree; JOIN arg0 continues if CSP == SGPR[arg0] (CSP at fork time), else CSP-- and pops `{PC, EXEC}` from 4 SGPRs. I_FORK's 16-bit signed immediate is target_addr_offset[17:2].

## Key Concepts
- **S_ENDPGM / S_ENDPGM_SAVED**: end the wave (SAVED = after a context save); legal anywhere, any number of times.
- **S_NOP**: hardware repeats it up to 16 times; SIMM16[3:0] = N gives N+1 wait states.
- **S_SETPRIO**: user priority 0 (lowest) to 3 (highest), SIMM16[1:0]. **S_SLEEP**: 64-8128 clocks. **S_WAKEUP**: one wave wakes every sleeping wave of its work-group early; non-sleeping waves are unaffected.
- **S_TRAP / S_RFE**: enter / return from the trap handler. **S_SENDMSG**: message (typically an interrupt) to the host; type in SIMM16[9:0].
- **Branches (Table 10)**: `S_BRANCH`; `S_CBRANCH_{VCCZ,VCCNZ,EXECZ,EXECNZ,SCCZ,SCCNZ}` (SCC mnemonics are `S_CBRANCH_SCC0/SCC1`, sec 12.5); `S_CBRANCH_CDBGSYS/_CDBGUSER/_CDBGSYS_AND_USER` (debug status bits); `S_SETPC` / `S_SWAPPC` / `S_GETPC` (SGPR-pair PC; GETPC does not branch); `S_CALL_B64`: SGPR_pair = PC+4; PC = PC+4+SIMM16*4. A scalar compare feeds SCC; a vector compare feeds VCC, tested via VCCZ/VCCNZ.
- **S_SETVSKIP**: sets a bit that makes the wave ignore all vector instructions (alternative to branching). Skipped memory ops do not touch the wait counters (sec 12.4): issue `S_WAITCNT 0` before enabling it, or leave skipped ops out of waitcnt math.
- **Work-group / S_BARRIER**: up to 16 waves (1024 work-items). The barrier is satisfied when the remaining *live* waves arrive; waves that ran `S_ENDPGM` do not block it. `S_BARRIER` itself waits on no counter (sec 12.5).

## Reference Tables

**S_WAITCNT counters (sec 4.4).** Same-type ops return in order; different types may complete out of order.

| Counter | Incremented | Decremented | Ordering |
|---|---|---|---|
| **VM_CNT** (6 bits) | each MUBUF / MTBUF / FLAT read or write issued | read: data written to VGPRs; write: data written to L2 | in issue order, reads and writes mixed |
| **LGKM_CNT** (LDS, Konstant, Message; 4 bits) | +1 per LDS instr; +1 per FLAT instr; +1 per `S_SENDMSG`; SMEM read +1 (1 dword) or +2 (2+ dwords); `S_MEMTIME` counts like `s_load_dwordx2` | LDS read / atomic-with-return: data in VGPRs; LDS write: written to LDS; message: sent; SMEM: per dword returned (see Source notes) | same type in order **except SMEM, which may return out of order -> only 0 is legal** |
| **EXP_CNT** (3 bits) | unused on CDNA4 | - | - |

Counter widths are from Table 2 (sec 3.1). FLAT counts on **both** VM_CNT and LGKM_CNT and sec 10.2.2 calls 0 the only sensible wait after FLAT; global/scratch use only VM_CNT (sec 10.4/10.5).

`S_WAITCNT` SIMM16 (sec 12.5): `[3:0]` vmcnt low, `[6:4]` expcnt, `[11:8]` lgkmcnt, `[15:14]` vmcnt high bits [5:4]. Derived limits: vmcnt 0-63, expcnt 0-7, lgkmcnt 0-15.

**Table 11: required software-inserted wait states** (reconstructed from a garbled extraction; verified against the page image, printed pp. 20-21)

| First instruction | Second instruction | Wait | Note |
|---|---|---|---|
| `S_SETREG <*>` | `S_GETREG <same reg>` | 2 | |
| `S_SETREG <*>` | `S_SETREG <same reg>` | 2 | |
| SET_VSKIP (`S_SETVSKIP`) | `S_GETREG MODE` | 2 | reads VSKIP from MODE |
| `S_SETREG MODE.vskip` | any vector op | 2 | two NOPs or non-vector instrs |
| VALU that sets VCC or EXEC | VALU using EXECZ or VCCZ as a data source | 5 | |
| VALU writes SGPR/VCC (readlane, cmp, add/sub, div_scale) | `V_{READ,WRITE}LANE` using that SGPR/VCC as lane select | 4 | |
| VALU writes VCC (incl. `v_div_scale`) | `V_DIV_FMAS` | 4 | |
| `FLAT_STORE_X3`, `FLAT_STORE_X4`, `FLAT_ATOMIC_{F}CMPSWAP_X2` (and global & scratch stores/atomics), `BUFFER_STORE_DWORD_X3/X4`, `BUFFER_STORE_FORMAT_XYZ/XYZW`, `BUFFER_ATOMIC_{F}CMPSWAP_X2` | write of the VGPRs holding their write data | 1 | `BUFFER_STORE_*` using an SGPR "offset" needs no wait |
| same list | **VALU** write of those write-data VGPRs | 2 | same exemption |
| VALU writes SGPR | VMEM reads that SGPR | 5 | HW assumes no dependency |
| SALU writes M0 | `S_SENDMSG` | 1 | |
| VALU writes VGPR | VALU DPP reads that VGPR | 2 | |
| VALU writes EXEC | VALU DPP op | 5 | EXEC is not forwarded to DPP |
| Mixed use of VCC, alias vs SGPR#: `v_readlane`, `v_readfirstlane`, `v_cmp`, `v_add*_i/u`, `v_sub*_i/u`, `v_div_scale*` (writes vcc) | VALU reading VCC as a constant (as carry-in: 0) | 1 | checker does not see `vcc` and its SGPR# as the same register |
| `S_SETREG TRAPSTS` | `RFE`, `RFE_restore` | 1 | |
| SALU writes M0 | LDS "add-TID" instr, `buffer_store_LDS_dword`, scratch or global with LDS = 1 | 1 | |
| SALU writes M0 | `S_MOVEREL` (S_MOVRELS/D) | 1 | |
| VALU writes SGPR/VCC: `v_readlane`, `v_readfirstlane`, `v_cmp`, `v_add*_i/u`, `v_sub*_i/u`, `v_div_scale*` | VALU reads SGPR as constant | 2 | |
| (same) | VALU reads SGPR as carry-in | 0 | |
| (same) | `v_readlane`, `v_writelane` read SGPR as lane-select | 4 | |
| `v_cmpx` | VALU reads EXEC as constant | 2 | |
| `v_cmpx` | `v_readlane`, `v_readfirstlane`, `v_writelane` | 4 | |
| `v_cmpx` | other VALU | 0 | |
| VALU writes VGPRn | `v_readlane` vsrc0 reads VGPRn | 1 | |
| VALU op using OPSEL or SDWA that changes the result's bit position | VALU op consuming that result | 1 | |
| VALU trans op (Table 12) | non-trans VALU op consuming its result | 1 | |
| `V_CMPX` (writes exec) | `V_PERMLANE*` | 4 | |
| VALU* writes vdst | `V_PERMLANE*` reads vdst | 2 | |

`V_PERMLANE*` on CDNA4 = `V_PERMLANE16_SWAP_B32`, `V_PERMLANE32_SWAP_B32` (ch12). MFMA dependency rules are not in this table (ch07).

**Table 12: trans ops** - `V_EXP_F32 V_LOG_F32 V_RCP_F32 V_RCP_IFLAG_F32 V_RSQ_F32 V_RCP_F64 V_RSQ_F64 V_SQRT_F32 V_SQRT_F64 V_SIN_F32 V_COS_F32 V_RCP_F16 V_SQRT_F16 V_RSQ_F16 V_LOG_F16 V_EXP_F16 V_SIN_F16 V_COS_F16 V_EXP_LEGACY_F32 V_LOG_LEGACY_F32`

**Source notes**
- Table 11 continuation (printed p. 21) was garbled by Docling: `v_div_scale*` glued to the S_SETREG TRAPSTS row, carry-in/lane-select sub-rows moved under `v_cmpx` ("0 4"), `v_cmpx` sub-rows merged ("2 4"), "Other VALU 0" merged into the VGPRn row, PERMLANE-vdst row split. Rows above follow the page image.
- Sec 4.4: SMEM decrements LGKM_CNT "1 per dword returned", contradicting the +2 increment for 2+-dword loads; sec 8.3 says it drops by the same amount on completion.
- Sec 4.4 calls EXP_CNT unused, but sec 12.5 still labels SIMM16[6:4] "export/mem-write-data count" and lgkmcnt "scalar-mem/GDS/LDS".
- Table 9 S_SLEEP 64-8128 clocks vs sec 12.5 64*(SIMM16[6:0]-1)..64*SIMM16[6:0] (`s_sleep 1` = 1-64).
- Table 10 omits `S_CBRANCH_CDBGSYS_OR_USER` (sec 12.5). Table 11 names `SET_VSKIP`, `S_MOVEREL`, `RFE_restore` are not ch12 opcodes (`S_SETVSKIP`, `S_MOVRELS/D`, `S_RFE_B64`).
- Table 18 (sec 5.8) asks for "an S_NOP" between same-register `S_SETREG`s; Table 11 says 2 wait states (`s_nop 1`).

## Code Examples
```asm
; illustrative, not from the guide (LLVM syntax; s_nop N = N+1 wait states)
buffer_load_dwordx4 v[0:3], v8, s[4:7], 0 offen   ; VM_CNT +1
buffer_load_dwordx4 v[4:7], v9, s[4:7], 0 offen   ; VM_CNT +1 (2 in flight)
s_waitcnt vmcnt(1)              ; in-order return: v[0:3] has landed
ds_write_b128 v10, v[0:3]       ; LGKM_CNT +1
s_waitcnt lgkmcnt(0)            ; S_BARRIER does not wait on counters
s_barrier
v_readfirstlane_b32 s8, v20     ; VALU writes SGPR
s_nop 4                         ; 5 before a VMEM reads s8
buffer_load_dword v21, v22, s[4:7], s8 offen
v_exp_f32 v2, v3                ; trans op
s_nop 0                         ; 1 before a non-trans consumer
v_mul_f32 v4, v2, v5
v_cmpx_gt_u32 vcc, v0, v1       ; writes EXEC
s_nop 3                         ; 4 before V_PERMLANE*
v_permlane32_swap_b32 v6, v7
```
- **What it demonstrates**: counter waits for pipelined loads and translating Table 11 waits into `s_nop` counts.

## Mental Models
- Think of `vmcnt(N)` as "all but the newest N VMEM ops are done": issue the next tile's loads, then wait with N = loads just issued.
- Think of LGKM_CNT as one shared bucket for LDS, SMEM, FLAT and messages. SMEM returns out of order, so a fine-grained `lgkmcnt(N>0)` is only safe when no SMEM is in flight.
- Table 11 groups: VALU-written SGPR/VCC/EXEC read by lane-select, VMEM, DPP, PERMLANE or EXECZ/VCCZ; SALU-written M0; write-data VGPRs of wide stores; result forwarding after trans and OPSEL/SDWA ops.

## Anti-patterns
- **`lgkmcnt(N>0)` with SMEM outstanding**: out-of-order SMEM return can release the wait early.
- **`S_BARRIER` alone to publish LDS/global writes**: the barrier does not drain counters; `s_waitcnt` first.
- **Reusing write-data VGPRs right after an X3/X4 or CMPSWAP_X2 store**: needs 1-2 wait states.
- **Mixing `vcc` and its SGPR# name**: the dependency checker treats them as different registers.
- **Fork/join for simple if/else**: slower than compare + `S_CBRANCH_*` with an EXEC mask.

## Key Takeaways
1. Wait on the producer's counter before every consume; FLAT needs both `vmcnt` and `lgkmcnt`, SMEM needs `lgkmcnt(0)`.
2. VALU->SGPR: 2 wait states before use as a VALU constant, 4 as lane-select, 5 before a VMEM reads it.
3. 1 wait state after a trans op before a non-trans consumer; 4 after `v_cmpx` before `V_PERMLANE*`.
4. `S_BARRIER` tolerates waves that already ended but never drains counters.

## Connects To
- **ch03**: SCC, VCC, EXEC, M0, MODE (VSKIP), TRAPSTS and the counter-width table.
- **ch05**: SALU compares that set SCC; `S_SETREG/S_GETREG`; IB_STS exposes VM_CNT/LGKM_CNT.
- **ch06**: DPP, SDWA, OPSEL, `v_readlane`, `v_cmpx`, `V_PERMLANE*_SWAP` semantics behind the hazards.
- **ch07**: MFMA required independent instructions (sec 7.6), separate from Table 11.
- **ch08 / ch09 / ch10 / ch11**: SMEM, MUBUF/MTBUF, FLAT/global/scratch and LDS ops that drive the counters.
- **ch12 / ch13**: `S_WAITCNT`, `S_NOP`, `S_SLEEP` and SOPP encodings.
