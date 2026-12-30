# Chapter 4: Program Flow Control

## Core Idea
All control flow (branches, loops, calls, traps, barriers) is SALU work driven by SCC / VCCZ / EXECZ and SGPR-held PCs. The hardware does **not** interlock long-latency memory results or a fixed list of short ALU hazards. Wait for memory results with `S_WAITCNT` on VM_CNT / LGKM_CNT / EXP_CNT, and cover the Table 11 hazards with `S_NOP` or independent instructions.

## Key Concepts
- **S_ENDPGM**: ends the wave. It may appear anywhere and more than once. `S_ENDPGM_SAVED` ends the wave for a context save.
- **S_NOP**: one instruction covers 1-16 wait states (hardware repeat; `s_nop N` = N+1, N=0..15).
- **S_SETPRIO**: wave priority, 0 = lowest to 3 = highest. **S_SLEEP**: sleeps 64-8128 clocks. **S_WAKEUP**: one wave wakes every sleeping wave in its work-group early; it does nothing to waves that are not sleeping.
- **S_TRAP / S_RFE**: enter / return from the trap handler. **S_SENDMSG**: sends a message (typically an interrupt) to the host.
- **Branch conditions**: a scalar compare sets SCC, which feeds `S_CBRANCH_SCC0/1`. A vector compare sets the VCC mask, which feeds `S_CBRANCH_VCCZ/VCCNZ`. `S_CBRANCH_EXECZ/EXECNZ` test the active-lane mask.
- **S_SETVSKIP**: sets a mode bit that makes the wave ignore all vector instructions. Use it as an alternative to branching.
- **Work-group / S_BARRIER**: up to 16 waves (1024 work-items) per work-group. The barrier releases when every *live* wave arrives. Waves that already ran `S_ENDPGM` do not block it.
- **Fork/Join (`S_CBRANCH_{I,G}_FORK` / `S_CBRANCH_JOIN`)**: for irreducible control flow only, and slower than `S_CBRANCH`. The path with fewer active threads runs first, so at most 50% of lanes are active and the stack depth is limited to log2(64) = 6. State per wave is CSP[2:0] plus six 128-bit stack entries `{exec[63:0], PC[47:2]}` in SGPRs. Each fork/join block needs 3 SGPRs. Blocks nest to any depth.

## Reference Tables

**Branch / PC instructions**

| Instruction | Semantics |
|---|---|
| `S_BRANCH` | unconditional |
| `S_CBRANCH_<test>` | `<test>` = VCCZ, VCCNZ, EXECZ, EXECNZ, SCCZ (`scc0`), SCCNZ (`scc1`) |
| `S_CBRANCH_CDBGSYS` / `_CDBGUSER` / `_CDBGSYS_AND_USER` | taken if COND_DBG_SYS / COND_DBG_USER / both are set |
| `S_SETPC` | PC = SGPR pair |
| `S_SWAPPC` | swaps PC with an SGPR pair (indirect call/return) |
| `S_GETPC` | reads PC into an SGPR pair (no branch) |
| `S_CALL_B64` | SGPR_pair = PC+4; PC = PC+4+SIMM16*4 |

**S_WAITCNT counters.** `S_WAITCNT` stalls until each named counter is **at or below** the given value. Operations of the same type return in order. Different types can complete out of order (for example, GWS and LDS both use LGKM_CNT but may return out of order).

| Counter | Incremented by | Decremented when | Ordering |
|---|---|---|---|
| **VM_CNT** | each MUBUF / MTBUF / FLAT read or write issued | read: data written to VGPRs; write: data reached L2 | in issue order, reads and writes mixed |
| **LGKM_CNT** (LDS, GWS, Konstant, Message) | +1 per LDS/GWS instruction; +1 per FLAT instruction; +1 per S_SENDMSG; SMEM read: +1 for a 1-dword load, +2 for loads of 2+ dwords (`S_MEMTIME` counts like `s_load_dwordx2`) | LDS/GWS read or atomic-with-return: data in VGPRs; LDS/GWS write: written; SMEM: -1 per dword returned; message: sent | same type in order, **except SMEM reads, which may return out of order. With SMEM outstanding, `lgkmcnt(0)` is the only legal wait** |
| **EXP_CNT** | GWS instruction issued from the wave buffer | last cycle of the GWS instruction granted (VGPRs read out) | - |

FLAT instructions count on **both** VM_CNT and LGKM_CNT.

**Table 11: required software wait states** (the hardware does not check these. Fill them with `S_NOP` or independent instructions)

| First instruction | Second instruction | Wait |
|---|---|---|
| `S_SETREG <reg>` | `S_GETREG` / `S_SETREG` of the same reg | 2 |
| `S_SETVSKIP` | `S_GETREG MODE` (reads VSKIP) | 2 |
| `S_SETREG MODE.vskip` | any vector op (2 NOPs or non-vector instrs) | 2 |
| VALU sets VCC or EXEC | VALU using EXECZ / VCCZ as a data source | 5 |
| VALU writes SGPR/VCC (readlane, cmp, add/sub, div_scale) | `V_{READ,WRITE}LANE` using that SGPR/VCC as lane select | 4 |
| VALU writes VCC (incl. `v_div_scale`) | `V_DIV_FMAS` | 4 |
| `FLAT_STORE_X3/X4`, `FLAT_ATOMIC_{F}CMPSWAP_X2` (+ global & scratch stores/atomics), `BUFFER_STORE_DWORD_X3/X4`, `BUFFER_STORE_FORMAT_XYZ/XYZW`, `BUFFER_ATOMIC_{F}CMPSWAP_X2` | any write to the VGPRs holding their write data | 1 |
| same list | **VALU** write to those write-data VGPRs | 2 |
| (note for both rows above) | `BUFFER_STORE_*` that uses an SGPR for "offset" needs **no** wait | - |
| VALU writes SGPR | VMEM reads that SGPR (HW assumes no dependency) | 5 |
| SALU writes M0 | GDS, `S_SENDMSG`, `S_MOVREL`, LDS "add-TID", `buffer_store_LDS_dword`, scratch/global with LDS=1 | 1 |
| VALU writes VGPR | VALU DPP reads that VGPR | 2 |
| VALU writes EXEC | VALU DPP op (EXEC not forwarded to DPP) | 5 |
| VCC written by name vs. by SGPR# (or the reverse): `v_readlane`, `v_readfirstlane`, `v_cmp`, `v_add*_i/u`, `v_sub*_i/u` | VALU reads VCC as constant (carry-in: 0). The dependency checker does not know the alias and the SGPR pair are the same register | 1 |
| `v_div_scale*` (writes VCC), `S_SETREG TRAPSTS` | `RFE`, `RFE_restore` | 1 |
| VALU writes SGPR/VCC (`v_readlane`, `v_readfirstlane`, `v_cmp`, `v_add*_i/u`, `v_sub*_i/u`, `v_div_scale*`) | VALU reads that SGPR as constant / as carry-in / `v_readlane`,`v_writelane` lane-select | 2 / 0 / 4 |
| `v_cmpx` (writes EXEC) | VALU reads EXEC as constant / `v_readlane`,`v_readfirstlane`,`v_writelane` / other VALU | 2 / 4 / 0 |
| VALU writes VGPRn | `v_readlane` vsrc0 reads VGPRn | 1 |
| VALU op using OPSEL or SDWA that changes the result's bit position | VALU consuming that result | 1 |
| VALU trans op | non-trans VALU consuming its result | 1 |

**Trans ops (Table 12):** `V_EXP_F32 V_LOG_F32 V_RCP_F32 V_RCP_IFLAG_F32 V_RSQ_F32 V_RCP_F64 V_RSQ_F64 V_SQRT_F32 V_SQRT_F64 V_SIN_F32 V_COS_F32 V_RCP_F16 V_SQRT_F16 V_RSQ_F16 V_LOG_F16 V_EXP_F16 V_SIN_F16 V_COS_F16 V_EXP_LEGACY_F32 V_LOG_LEGACY_F32`

## Code Examples
```asm
; Hazard padding derived from Table 11 (s_nop N = N+1 wait states)
v_readfirstlane_b32 s8, v0      ; VALU writes SGPR
s_nop 1                         ; 2 -> OK to read s8 as a VALU constant
v_add_u32 v1, s8, v1
;   s8 used by VMEM (soffset / rsrc)  -> need 5 (s_nop 4)
;   s8 used as v_readlane lane-select -> need 4 (s_nop 3)
v_exp_f32 v2, v3                ; trans op
s_nop 0                         ; 1 before a non-trans consumer
v_mul_f32 v4, v2, v5
s_mov_b32 m0, s9                ; SALU writes M0
s_nop 0                         ; 1 before LDS add-TID / buffer_store_lds_dword / s_movrel / GDS
```
- **What it demonstrates**: turning Table 11 entries into `s_nop` counts. Independent instructions can replace the NOPs.

```text
// Fork/join semantics (reformatted). PC = address of the fork instruction
mask_pass = SGPR[arg0] & exec;  mask_fail = ~SGPR[arg0] & exec
if (mask_pass == exec)  -> take target (I_FORK: PC += 4 + off16*4; G_FORK: PC = SGPR[arg1])
elif (mask_fail == exec) -> PC += 4
elif (popc(mask_fail) < popc(mask_pass)):            // run FAIL side first
    exec = mask_fail; SGPR[CSP*4] = {target, mask_pass}; CSP++; PC += 4
else:                                                // run PASS side first
    exec = mask_pass; SGPR[CSP*4] = {PC+4, mask_fail}; CSP++; PC = target
S_CBRANCH_JOIN arg0:   // SGPR[arg0] holds CSP at fork time
if (CSP == SGPR[arg0]) PC += 4               // 2nd arrival: continue
else { CSP--; {PC, EXEC} = SGPR[CSP*4] }     // 1st arrival: run other side (128b from 4 SGPRs)
```
- **What it demonstrates**: the fewer-lanes-first rule that bounds the stack to 6 entries.

## Mental Models
- Think of `s_waitcnt vmcnt(N)` as "all but the newest N VMEM ops are done". In-order return within a type makes software pipelining safe: issue the next tile's loads, then wait with N = number of loads just issued.
- Think of LGKM_CNT as a shared bucket. Because SMEM returns out of order, keep SMEM loads apart from LDS traffic you want to wait on with fine-grained `lgkmcnt(N)`.
- The hazards in Table 11 fall into a few groups. **VALU-written SGPR/VCC/EXEC** read by lane-select, VMEM, DPP, or EXECZ/VCCZ. **SALU-written M0**. **Store write-data VGPRs** of wide (X3/X4/CMPSWAP_X2) stores. **Result forwarding** from trans ops and from OPSEL/SDWA results. MFMA/XDL dependency rules are separate (ch07).

## Anti-patterns
- **`lgkmcnt(N>0)` with SMEM in flight**: SMEM returns out of order, so the wait can release too early.
- **Overwriting store data VGPRs right after a wide store**: X3/X4 stores and CMPSWAP_X2 still read those VGPRs for 1-2 wait states.
- **Mixing `vcc` and `s[106:107]` names**: the dependency logic does not see that they are the same register.
- **Using fork/join for simple if/else**: slower than `S_CBRANCH`. Compare, then use `S_CBRANCH_*` together with an EXEC mask.

## Key Takeaways
1. Before consuming any VMEM, LDS, SMEM, or FLAT result, wait on the right counter. FLAT needs both `vmcnt` and `lgkmcnt`.
2. VALU→SGPR→VMEM needs 5 wait states, and VALU→SGPR→lane-select needs 4. These two hazards are the most common source of silent corruption in hand-written asm.
3. After a trans op (exp, log, rcp, rsq, sqrt, sin, cos), insert 1 wait state before a non-trans consumer.
4. `S_BARRIER` tolerates waves that exited early through `S_ENDPGM`.
5. `S_SETPRIO` (0-3) and `S_SLEEP`/`S_WAKEUP` are the scheduling levers available to a wave.

## Connects To
- **ch03**: SCC, VCC, EXEC, M0, MODE (VSKIP), TRAPSTS state that these instructions read and write.
- **ch05**: SALU compares and SCC producers. `S_SETREG`/`S_GETREG` and the IB_STS counter fields.
- **ch06**: DPP, SDWA, OPSEL, `v_readlane`/`v_cmpx` semantics behind the hazards.
- **ch07**: MFMA dependency and pass rules (not in Table 11).
- **ch08 / ch09 / ch10 / ch11**: SMEM, MUBUF/MTBUF, FLAT, and LDS/GWS instructions that drive the counters.
- **ch12 / ch13**: exact `S_WAITCNT`, `S_NOP`, and SOPP encodings.
