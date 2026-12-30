# Chapter 5: Shader Performance
*Guide sections 5.1-5.7.9.1, printed pp 210-239.*

## Core Idea
Each SIMD arbitrates every cycle and can issue one instruction of each class: VALU, SALU/SMEM, VMEM (TEX or LDS) and
branch/message. Each wave issues at most one instruction per cycle; "internal" ops are the exception. Hazards that software
cannot see are covered by conservative per-wave dependency counters (SA_*, VA_*, VM_VSRC). Performance comes from three
things: hiding fixed pipeline latencies (SALU 1 wait state, VALU 4, trans 6, FP64 8) with other waves or independent work;
avoiding GPR bank and source-port conflicts; and exploiting co-execution of WMMA or trans with core/side VALU ops. All numbers
here are estimates for ideal conditions (cache hits, no bank conflicts, EXEC all ones). The chapter is AMD-internal and never
public. MI400 has no wave64, so ignore wave64 remarks (p210, p229).

## Frameworks Introduced
**Per-SIMD issue arbitration (§5.1.1 p210, §5.7.2 p230)**: each cycle the arbiter picks one wave per class: 1 VALU, 1 SALU or
SMEM, 1 VMEM (TEX or LDS; the bus is shared by 2 SIMDs, so 1 per cycle per SIMD pair), and 1 branch or message. Every wave may
also issue an internal instruction each cycle, limited by fetch bandwidth.
- Internal instructions: S_WAIT*CNT, S_NOP, S_SLEEP, S_CLAUSE, S_SETHALT, S_VERSION, S_BARRIER_WAIT, S_SET_VGPR_MSB,
  S_MONITOR_SLEEP, S_DELAY_ALU, S_SETPRIO, S_SINGLEUSE_VDST and skipped instructions. They count against clause length; using
  them inside a clause is legal but discouraged. S_ICACHE_INV is internal-like but limited to 1 per cycle per SIMD.
- Branch/message class: S_BRANCH, S_CBRANCH, S_SENDMSG*, S_ENDPGM*, S_BARRIER_SIGNAL, S_GET_BARRIER_STATE, S_WAKEUP,
  S_INCPERFLVL, S_DECPERFLVL, S_TTRACEDATA* (p210-211).

**Wave priority (§5.2, p211-213)**: the selection order, highest first:
(1) an execution unit that is full accepts nothing; (2) a wave in the middle of a clause owns its execution unit; (3) a wave in
its trap handler; (4) forward progress; (5) wave priority from age, system/user priority and so on.
`PRIO[7:0] = { high_prio[0], sys_user_prio[1:0], ~waveAge }` with `sys_user_prio = MIN(3, sys_prio + user_prio)`. User
priority is set with S_SETPRIO. High priority also goes to waves whose next instruction is S_ENDPGM and to hardware-generated
instructions.
- Forward-progress mode is set only at wave create. If any wave on the SIMD has it, a wave that has not issued for N clocks
  (typically 4096) becomes highest priority until it issues one instruction.
- VMEM has a separate arbiter across the 2 SIMDs that share a texture unit. It aims for equal clock share and can pick LDS or
  TEX exclusively when the other unit is busy.

**Work-group priority rotation, new for MI400 (§5.2.1, p212)**: `S_SETPRIO_INC_WG simm16` adds 1-3 to USER_PRIO of every
living wave of this workgroup on the same SIMD. Seed USER_PRIO per wave from waveIdInWorkgroup (for example 0 and 2 for 2
waves, or 0-3 for 4), then rotate with +1 or +2. It issues as an SALU op (1 wave per cycle), does not touch SA_SDST, and takes
effect after about 4 cycles. Waves on other SIMDs are not affected.

**Work-group equal priority (§5.2.2, p212-213)**: enabled per dispatch by a COMPUTE_PGM_RSRC/SPI_PGM_RSRC bit and globally in
SQ_ARB_CONFIG; it applies only to CS, HS and GS waves. The WG takes its oldest wave's age, and priority rotates periodically
(e.g. every 32 clocks): `wavePrio = ~ageOfOldestWaveInWG + (waveIDinWG + rotateFactor) % numWavesInWG`, and
`PRIO = {high_prio, sys_user_prio, wavePrio}`. If one wave is in this mode, the whole SIMD is. It mixes poorly with per-wave
S_SETPRIO: the higher-priority waves win, but unevenly.

**Random priority (§5.2.3, p213)**: SQ_RANDOM_WAVE_PRIO has RNG (14-bit seed, must be non-zero; [13:7] = RndEn, [6:0] =
RndPrio), RUI (update interval 4, 8, 16 ... 256 clocks, 3 bits) and RET (7-bit threshold; RET = 127 disables). Every RUI clocks,
if RndEn > RET, the low priority field becomes `WaveSlot# XOR RndPrio`; otherwise it is `~age`.
LFSR: `RNG[13:0] = {RNG[12:0], RNG[13]^RNG[4]^RNG[2]^RNG[0]}`.

**Wave scoreboard and S_DELAY_ALU (§5.3.1.2, p214-215)**: the scoreboard tracks only SALU writing SGPRs read by SALU/VALU and
VALU writing VGPRs read by VALU. S_DELAY_ALU consults it and holds the dependent instruction while other waves fill the slots.
XDL ops (WMMA, SWMMAC) are recorded as TRANS in the scoreboard. XDL and TRANS can complete out of order, and the scoreboard does
not model this; it loses little fidelity (changed text, red). Memory-source overwrite hazards are covered by hardware interlocks.

**Dependency counters (§5.3.1.3, p215-217)**: they increment at issue and decrement on completion, or on source read for
VM_VSRC and VA_SSRC. The check is conservative: register numbers are not compared. VM_VSRC is shared by LDS and TEX, which
execute out of order with each other. Trans32 completes in order with other trans32 but out of order with core/side/DP ops.

**GPR banking (§5.3.2, p217-218)**:
- VGPRs: 4 banks, each 2 x 32-bit sub-banks (lo/hi). v0 is bank0lo, v1 bank0hi, v2 bank1lo, v3 bank1hi ... v8 bank0lo, so the
  bank is `(vN>>1)&3` and the half is `vN&1` (derived). Each bank reads one value per cycle, so an instruction needing several
  values from one bank takes several cycles.
- Source cache: 4 entries, LRU, with 3 read ports per bank dedicated to srcA, srcB and srcC. Per bank it supplies 3 x 64-bit
  operands or 2 sets of (A, B, C) operands of 32 bits or less. Two reads on the same port in one cycle cost a 1-cycle delay.
  All operands come from the source cache or forwarding, never directly from the RAM. The cache is invalidated on reallocation,
  SPI or memory write hit, pipe flush, and (per wave) whenever SALU changes EXEC.
- Read priority for VGPRs: VMEM (LDS + TX), then VALU. Write priority: SPI init, TX return, LDS return, VALU.
  SGPR read: VMEM, VALU, SALU/SMEM. SGPR write: SPI, SMEM return, VALU, SALU.
- SGPRs: 8 banks of 2 DWORDs (s0-s1 in bank0, s2-s3 in bank1, ...), physically 64-bit SRAMs. All 8 banks can be read each cycle.
  A bank conflict between source operands adds 1 cycle. One SGPR used as several operands costs several cycles; a VGPR does not.

**Control-instruction co-issue (§5.3.3, p218-219)**: S_DELAY_ALU, S_WAIT_ALU, S_SINGLEUSE_VDST and S_SET_VGPR_MSB can pair
with the previous instruction (table below). The co-issued control op applies to the next instruction, preserving program
order (p230). S_WAIT_ALU also "pre-executes": the next instruction issues in the same cycle the count drops (described as a
Navi4 improvement).

**SALU pipeline (§5.3.4, p219)**: 2 stages with forwarding, so a dependent SALU pair needs 1 wait state; the hardware inserts
it. The hardware does not detect M0, SCC, VCCZ, EXEC or EXECZ dependencies, but SALU execution stalls as needed. SALU forwards
into VALU with the same 1-cycle delay. It does not forward into memory, branch or message instructions, which wait for the
SGPR write. SALU followed by SMEM costs about 8 cycles.

**VALU pipelines (§5.3.5, p219-220)**: the main (core + side MACC) pipe has 5 stages, so a dependent op needs 4 wait states.
The trans pipe has 7 stages (6 wait states), and so do ops that use both pipes. The destination buffer is split by VGPR-RAM
pairs 0/4, 1/5, 2/6, 3/7, each 4 deep. Fast-forward with 0 wait states: {V_CMP, add/sub with carry-out} -> {V_CNDMASK, add/sub
with carry-in}, and V_CMPX -> any VALU using EXEC as the mask (not as data). VCC into V_DIV_FMAS cannot fast-forward and costs
a 4-cycle stall. DPP adds 1 cycle, so a DPP producer needs 1 extra cycle before its consumer (p234).

**Co-execution, new for MI400 (§5.3.5.2.2, p220-223)**: after issuing a multi-cycle op, the wave or other waves may issue
different-type ops into the free cycles.
- Allowed: WMMA then core/side MACC (including VOPD/VOPD3 that are not FP64); WMMA then trans; trans then core/side. VOPD is
  itself core + side. SGEMM/DGEMM ops do not co-execute.
- At most 2 instructions co-execute (never WMMA + trans + multicycle vector).
- **Software hazard rule (highlighted)**: the VALU cannot detect hazards between a co-executing XDL op and core/side/trans
  ops. If a data hazard exists, issue V_NOPs or independent VALU ops equal to the number of co-execution cycles of the earlier
  instruction. Single-cycle then multi-cycle is safe. Multi-cycle then single-cycle, and multi-cycle then multi-cycle, need
  software resolution. Trans then core/side is detected by the hardware.
- Cycle types: [E] the earlier op keeps executing if the new op reads no VGPRs that cycle; [I] a new op may issue (in practice
  only TRANS and Tensor-LUT `v_perm_pk16`); [-] no co-exec.
- WMMA_LD_SCALE normally uses the final cycle of the previous WMMA to load scales, even if that cycle is marked E. The final
  cycle is unavailable for co-execution if the next instruction is a WMMA with load-scale.

**VGPR power reduction (§5.3.5.3, p223)**: back-to-back WMMAs where the second reads and writes the first's D VGPRs skip the
first's VGPR write and forward D. Schedule accumulation chains back to back to save power.

**Reduced-rate VALU (fuses), AMD-internal, MI430 (XCD-HPC) only (§5.6, p225-228)**: these fuses do not exist on MI450 (XCD-ML).
`vector_derate = MAX(cc_gc_shader_rate_config.vector_rate, gc_user_shader_rate_config.vector_rate)`. After issuing a fused op,
the SQ blocks that op type for (factor x cycles) - 1 more cycles (derived); the guide's example is a 2-cycle op at 1/4 rate, which blocks 7 more cycles.
TEX and LDS are never derated. The fuse is chosen by source type (for WMMA the A/B type). The Rate Limiter keeps separate
timers for CoreSideDP, NonMath, Trans and XDL, so other types keep issuing. Not derated: compare, bit ops, shifts,
min/max/med, round, convert, transcendental, move. FP64 on 1/32-rate chips (XCD-ML/Arcadia) ignores the Rate64 fuse.

## Key Concepts
- **Repeat rate**: cycles between back-to-back issues of the same instruction. "Dependent" rates are measured with
  back-to-back dependent ALU ops, or a memory op followed by s_wait_idle (p229).
- **Wait state**: one idle cycle between two measured instructions (p229).
- **Internal instruction**: a control op that every wave can issue each cycle without an execution unit (p210).
- **Source cache**: a 4-entry per-wave VGPR operand cache; all VALU operands are read through it (p217-218).
- **SA_SDST / VA_SDST / VA_VDST / VM_VSRC**: conservative per-wave hazard counters; see the table (p215).
- **joinPending**: barrier-join state that S_BARRIER_WAIT/LEAVE, S_WAIT_ALU on SA_SDST, S_WAIT_IDLE and S_GETREG wait on (p216-217).
- **Co-issue**: two VALU ops from two different waves in one cycle, or a control op paired with the previous instruction (p220, p218).
- **Co-execute**: issuing a new op while a multi-cycle WMMA or trans op still executes (p220).
- **XDL pipe**: the WMMA/DOT pipe for 16-bit and smaller data; SWMMAC is XDL too (p232, p228).
- **Instruction Store (IS)**: a 4 KB per-SIMD instruction cache fed by the per-WGP SQC I$. The prefetcher runs 3 x 64-byte lines
  ahead of each wave's PC (§5.4, p225).
- **INST_PREF_SIZE**: shader preload size in 128-byte units (0-255), in SPI_PGM_RSRC{PS,GS,HS}4 and COMPUTE_PGM_RSRC3. 0
  disables. The first wave of a shader on each WGP gets SCALAR_PREFETCH_EN=1 (§5.5, p225).

## Mental Models
- Think of each SIMD as four issue ports. Mix VALU, SALU, VMEM/LDS and branch work across waves to fill them; one wave cannot
  issue two of them in one cycle (except an internal control op).
- Use 5 waves of dependent V_FMA_F32 (with S_DELAY_ALU) to keep the VALU 100% busy: 1 issue + 4 wait states (p234).
- Use co-execution as free throughput. An 8-cycle dense F16 WMMA leaves 4 issue slots for core/side ops, a 16-cycle one leaves
  8, so put address math, conversions and softmax-style VALU work next to WMMA (p234). Trans plus 1 core op runs at 1 IPC:
  {trans32, mul_f32, mul_f32, mul_f32} at 1 per cycle (p231).
- Think of VALU-writes-SGPR (v_readfirstlane, v_cmp to SGPR) as costing 16 wait states before SALU/SMEM/VMEM can consume the
  result (p238). Keep scalar results on the SALU side when possible.
- Group VMEM ops of the same kind. Switching between LDS and TEX costs vm_vsrc (7+) because the two share VM_VSRC and complete
  out of order (p238, p216).
- Treat FP64 and 64-bit integer multiply on MI450 (XCD-ML) as 1/32 rate (repeat 32, dependent 37-38). MI430 runs them at full
  rate (p232).

## Anti-patterns
- **Dependent SALU -> SMEM**: no forwarding, about 8 cycles (p219, p238). Compute descriptors early.
- **Several operands from one VGPR bank (same `(vN>>1)&3`) or one SGPR bank** without reuse: each extra read is a cycle (p217-218).
- **SALU writes EXEC right before VALU**: costs 1 extra cycle no matter the distance, and it invalidates the wave's source
  cache. V_READLANE/V_READFIRSTLANE behave the same way (p239).
- **Long strings of 96-bit (VOP3 + literal) or 128-bit instructions from one wave**: fetch sustains about 2.08 DWORDs per
  instruction. 3-DWORD ops reach 0.69 IPC and 4-DWORD ops 0.57 IPC (p229).
- **Hazard between co-executing XDL and VALU ops left to hardware**: it is not detected, so pad with independent ops or V_NOPs (p221).
- **WMMA + trans + multi-cycle vector at once**: only 2 co-execute (p223).
- **S_GETREG_B32 of STATUS, STATE_PRIV, EXCP_FLAG_PRIV or EXCP_FLAG_USER without `s_wait_alu 0`**: GETREG does not wait for idle (p217).
- **DS_ADD_F32 in hot loops**: 1 F32-add atomic unit per CU with a 3-cycle pipeline gives repeat 96 for wave32 (p235).
- **Relying on S_SINGLEUSE_VDST**: it cannot co-issue as the second instruction, and §4.3.9 (p95) calls it unverified and unusable
  on MI450/MI430.

## Reference Tables

### Dependency counters (§5.3.1.3, p215)
| Counter | Name | Max | Notes |
|---|---|---|---|
| SALU SGPR writes pending | SA_SDST | 15 | SALU writes outstanding except M0; implies SCC. S_ROUND_MODE/S_DENORM_MODE increment nothing |
| SALU EXEC writes pending | SA_EXEC | 3 | also increments SA_SDST |
| SALU M0 writes pending | SA_M0 | 1 | also increments SA_SDST |
| VMEM not-read vector sources | VM_VSRC | 15 | VMEM issued but VGPRs not yet read |
| VALU SGPR writes pending | VA_SDST | 15 | VALU writes to SGPRs other than VCC |
| VALU scalar reads pending | VA_SSRC | 7 | SGPR/M0/EXEC reads pending |
| VALU SGPR writes only VCC | VA_VCC | 7 | flag: all VALU SDST writes are VCC |
| VALU EXEC writes pending | VA_EXEC | 3 | v_cmpx issued, not complete |
| VALU VGPR writes pending | VA_VDST | 31 | VALU issued, not complete (whether or not it writes a VGPR) |

### Counter checks before issue (§5.3.1.3, p216-217)
| Instruction | Waits (conservative) |
|---|---|
| SALU | VA_SDST==0 if SALU reads/writes a non-VCC SGPR or s_movrel; VA_VCC==0 if reads/writes VCC or s_movrel; VA_EXEC==0 if reads/writes EXEC; SA_M0==0 if s_movrel, SALU-float, or to/from/swap_global; VA_SSRC==0 |
| SMEM | SA_SDST==0 or SDST_is_SMEM==1; SA_M0==0; VA_SDST==0; VA_VCC==0; VA_SSRC==0 |
| VALU | SA_SDST==0 if it writes an SGPR/VCC or reads SCC (+EXEC); SA_EXEC==0; SA_M0==0 if v_movrel/swap-rel or to/from_global/simd; VM_VSRC==0; VA_EXEC==0 if readfirstlane; VA_VCC==0 if v_div_fmas*; SM_SSRC==0 (EX stalls, no counter) if it writes an SGPR |
| VMEM-tex and FLAT | SA_SDST, SA_EXEC, SA_M0, VA_EXEC, VA_VDST, VA_SDST, VA_VCC ==0; VM_VSRC==0 if previous was LDS |
| LDS (indexed) | SA_EXEC==0; SA_M0==0 only for "add_tid"; VA_EXEC==0; VA_VDST==0; VM_VSRC==0 if previous was VMEM-TA |
| Branch / Message | SA_SDST==0 if uses SCC or VCCZ; SA_EXEC==0; SA_M0==0 (message); VA_EXEC==0; VA_VCC==0 (branch on VCCZ) |
| SendmsgRTN | SA_SDST, SA_EXEC, SA_M0, VA_VDST, VM_VSRC, VA_VCC, VA_EXEC, VA_SSRC all ==0 |
| Internal (immediate) | HOLD_CNT==0 (if ttrace_en) |
| S_GET_BARRIER_STATE, S_GET_LOCK_STATE | SA_M0, SA_SDST, VA_SDST, VA_SSRC ==0 |
| s_barrier_signal_isfirst, s_try_lock, s_alloc_vgpr | SA_M0==0; SA_SDST==0 (so SCC is stable) |
| s_barrier_signal, s_barrier_init, s_wakeup_barrier, s_unlock | SA_M0==0 |
| s_barrier_join | SA_M0==0, joinPending==0 |
| s_barrier_wait | joinPending==0 |
| s_barrier_leave | SA_SDST==0, joinPending==0 |
| SMEM then VMEM, VMEM then SMEM (changed) | XCNT==0 |
| TENSOR_* (changed) | as VMEM, but no VGPRs and EXEC ignored: SA_SDST==0, SA_EXEC==0, SA_M0==0 |

GETREG/SETREG waits (p217): S_GETREG_B32 and S_SETREG_B32 wait for XCNT==0, increment SA_M0 and wait for it to reach zero.
S_SETREG_B32 to MODE or SCHED_MODE: no wait before, SA_SDST==0 after. To STATE_PRIV: all counters (ALU, memory, joinPending)
except StoreCnt before, ALU zero after. Other state: ALU counters zero before and after. Do a wait-idle before SETREG of EXCP_FLAG_*.

### Control-op co-issue (§5.3.3, p218-219)
| Co-issue? | First instruction | Second instruction |
|---|---|---|
| Yes | SALU, VALU, Mem, ... | S_WAIT_ALU |
| Yes | SALU, VALU, ... | S_DELAY_ALU |
| No | SALU, VALU, Mem, ... | S_SINGLEUSE_VDST |
| Yes | SALU, VALU | S_SET_VGPR_MSB |
| No | S_SET_VGPR_MSB | any |
| No | S_DELAY_ALU | any |
| Yes | S_SINGLEUSE_VDST | any |
| No | S_WAIT_ALU | any |

Never co-issued: S_WAIT*, S_NOP, S_*SLEEP*, S_BARRIER_WAIT, S_CLAUSE, S_SETHALT, S_SET_VGPR_MSB, S_DELAY_ALU, S_SETPRIO,
S_ICACHE_INV, S_VERSION, S_SINGLEUSE_VDST. Of the non-internal instructions, S_SETREG and any branch or PC read/write are never
co-issued, and nothing is co-issued during xnack-replay. On XNACK-replay chips, VMEM followed by S_SET_VGPR_MSB is not co-issued.

### SALU dependency example (§5.3.4, p219)
| Independent | Dependent | Separated dependent |
|---|---|---|
| `s_add_u32 s0, s1, s2` / `s_add_u32 s3, s4, s5`: no stall | `s_add_u32 s0, s1, s2` / `s_add_u32 s3, s4, s0`: 1 stall cycle | `s_add_u32 s0,s1,s2` / `s_add_u32 s6,s7,s8` / `s_add_u32 s3,s4,s0`: no stall |

### Co-execution cycles, MI450-B0 (§5.3.5.2.2, p221)
| Op | Data | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8-15 |
|---|---|---|---|---|---|---|---|---|---|---|
| WMMA | F16/BF16 | E | E | I | I | E | E | I | I | |
| WMMA | INT8 | E | E | I | I | E | E | I | I | --II--II |
| SWMMA | F16/BF16/F8 | E | E | E | I | E | E | E | I | |
| SWMMA | INT8 | E | E | E | I | E | E | E | I | ---I---I |
| WMMA 16x16x64 | FP8/BF8 | E | E | E | I | | | | | |
| WMMA 16x16x128 | FP8/BF8 | E | E | E | I | E | E | I | I | - |
| WMMA 16x16x128 | F8F6F4: both F4 | E | E | E | I | | | | | |
| WMMA 16x16x128 | F8F6F4: !both F4 | E | E | E | I | E | E | I | I | - |
| WMMA 32x16x128 | F4 | E | E | E | I | E | E | I | I | - |
| V_TRANS | - | E | I | | | | | | | |
| V_PERM_PK16* | - | E | I | I | I | | | | | |

The "Arcadia for MI450 instructions" table (p222) is identical to this one.

### Co-execution cycles, MI430 (p221-222)
| Op | Data | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8-15 |
|---|---|---|---|---|---|---|---|---|---|---|
| WMMA | F16/BF16 | E | E | E | I | I | - | I | I | EEII--II |
| WMMA | INT8 | E | E | I | I | E | E | I | I | II--II-- |
| SWMMA | F16/BF16 | E | E | E | I | I | - | I | I | EEII--II |
| SWMMA | INT8 | E | E | E | I | I | - | I | I | EEII--II * |
| WMMA 16x16x64 | FP8/BF8 | E | E | E | I | I | - | I | I | EEII--II |
| WMMA 16x16x128 | FP8/BF8 | E | E | E | I | E | E | I | I | - |
| WMMA 16x16x128 | F8F6F4: both F4 | E | E | E | I | I | - | I | I | EEII--II |
| WMMA 16x16x128 | F8F6F4: !both F4 | E | E | E | I | I | - | I | I | EEII--II * |
| WMMA 32x16x128 | F4 | E | E | E | I | I | - | I | I | EEII--II * |
| V_TRANS | - | E | I | | | | | | | |
| V_PERM_PK16* | - | E | I | I | I | | | | | |

\*MI430: 1x1x6x128_F8F6F4, F4 and Int8 take 32 cycles; the same pattern repeats except that cycle 18 is "I".

Arcadia-only MREG WMMA co-execution (not on gfx1250; MREG = A and B both from MREGs, VGPR = either from VGPRs) (p222):
```
Instruction                                  SrcA SrcB   Cycle0..7 8..15     16..23    24..31
WMMA...F32_32x64x128_* and F32_32x64x256_F4  MREG MREG   EIIIIIII  EEEEEEEE
WMMA...F32_32x64x128_* and F32_32x64x256_F4  VGPR VGPR   EEEEEEEE  EEEEEEEE  EEEEIIII  IIIIIIII
WMMA...F32_32x64x128_* and F32_32x64x256_F4  VGPR MREG   EIIIEEEE  EIIIIEEE  EEEEEIII  IIIIIIII
WMMA...F32_32x64x128_* and F32_32x64x256_F4  MREG VGPR   EEEEEIII  IEEEEEEE  EEEEEIII  IIIIIIII
WMMA...F16_32x64x128_* and F16_32x64x256_F4  MREG MREG   EIIIIIII  IEEIIEEI
WMMA...F16_32x64x128_* and F16_32x64x256_F4  VGPR VGPR   EEEEEEEE  EEEEEEEI  IEEIIIII  IIIIIIII
WMMA...F16_32x64x128_* and F16_32x64x256_F4  VGPR MREG   EEEEEIII  EIIIIEEI  IEEIIIII  IIIIIIII
WMMA...F16_32x64x128_* and F16_32x64x256_F4  MREG VGPR   EEEEEIII  IEEEEEEI  IEEIIIII  IIIIIIII
WMMA...F32_32x64x32_*                        MREG MREG   EIIIIIII  IEEEEEEE
WMMA...F32_32x64x32_*                        VGPR VGPR   EEEEEEEI  IEEEEEEE
WMMA...F32_32x64x32_*                        VGPR MREG   EIIIEEEI  IEEEEEEE
WMMA...F32_32x64x32_*                        MREG VGPR   EEEEEIII  IEEEEEEE
```

### Co-execution slots (§5.7.5, p234)
| Instruction | Wave32 co-exec slots |
|---|---|
| Transcendental (2-cycle) | 1 |
| WMMA dense 4-16 bit (8-cycle) | 4 |
| WMMA dense 4-16 bit (16-cycle) | 8 |
| Scaled-WMMA (8-cycle) | 3 |
| Scaled-WMMA (16-cycle) | 6 |
| WMMA sparse 4-16 bit (8-cycle) | 2 |

### Instruction fetch (§5.7.1, p229-230)
The per-WGP L1 I$ delivers 8 DWORDs per cycle to each of the 4 SIMDs. The IS delivers 4 DWORDs per cycle to each of 2 waves.
| Instruction size | 1 wave32 | 2 wave32s |
|---|---|---|
| 1 DWORD | 1 per cycle | 1 inst per cycle |
| 2 DWORD | 1 per cycle | 1 inst per cycle |
| 3 DWORD | 16 per 23 cycles (0.69 IPC) | 1 inst per cycle |
| 4 DWORD | 4 per 7 cycles (0.57 IPC) | 1 inst per cycle |

### Wave creation (§5.7.3, p230)
The SPI creates at most 1 wave per cycle per SE and 1 workgroup per 2 cycles. Per SE it writes 2 VGPR sets (32 bits x 32
lanes) and 2 SGPR sets (32 bits x 8) per cycle to each of one left and one right SIMD. The parameter cache writes 768 bits per
cycle to one LDS. At most 1 wave ends per cycle per SE; the message buses allow about 70% of that rate (1-SA) or about 92% (2-SA).

### SALU / SMEM / branch repeat rates (§5.7.4, p231)
| Instruction | Independent | Dependent |
|---|---|---|
| S_ADD_U64, S_SUB_U64 | 1 | 2 |
| S_MUL_I32 | 2 | 3 |
| S_MUL_U64 | 5 | 6 |
| S_ADD_F32 | 1 | 4 |
| SALU not otherwise listed | 1 | 2 |
| S_LOAD_B32 | 1 | ~29 |
| Branch not taken | 3 | - |
| Branch taken (hit IS-cache) | 10+ | - |
| Branch taken (miss IS$, hit SQC-I$) | 24 | - |
| SALU jump, call, set_pc, swap_pc, rfe (hit IS$) | 17 | - |

SALU and SMEM share one issue path; one or the other issues per cycle. Reusing an SGPR value still held at the bank output, or
using only constant sources, cuts latency by 2. Each wave can have 1 M0 write and 3 EXEC writes in flight. SQC D$: 64-byte
lines, 2 banks each reading up to 32 B per cycle, a 16-byte return bus per SIMD; misaligned accesses may be slower (p231).

### VALU repeat rates, wave32 (§5.7.5, p232; values changed in red in the MI450 independent column are marked +)
| Instruction | MI430 indep | MI430 dep | MI450 indep | MI450 dep |
|---|---|---|---|---|
| VALU VOPD | 1 | 5 | 1 | 5 |
| VALU "normal rate" (not otherwise listed) | 1 | 5 | 1 | 5 |
| VALU "packed math" | 1 | 5 | 1 | 5 |
| Trans ops: F16, F32 | 2 | 8 | 2 | 8 |
| Trans ops: F64 | 1 | 7 | 32+ | 38 |
| VALU "pseudo-scalar trans" | ~2 | 8 | ~2 | 8 |
| VALU Int32 (Mul, Mad) | 1 | 8 | 4+ | 8 |
| VALU Int32 cmp | 1 | 6 | 1+ | 6 |
| VALU Int64/bit64 (shift, cmp) | 1 | 6 | 2+ | 6 |
| VALU Mul_i/u64 | 4 | 10 | 32+ | 38 |
| DPP8/DPP16 with v_mov_b32 | 2 | 6 | 2 | 6 |
| QSAD | 4 | 6 | 4 | 6 |
| ADD U64 | 1 | 5 | 2+ | 6 |
| Min/Max 64 | 1 | 5 | 32+ | 37 |
| FP64 (v_add_f64 etc.) incl. v_pk...f64 | 1 | 6 | 32+ | 37 |
| DOT4_I32_IU8 or U8 | 2 | 6 | 4 | 8 |
| DOT8_I32_IU4 or U4 | 2 | 6 | 4 | 8 |
| V_CVT_SCALE*PK32* | 16 | 16 | 16 | 16 |
| V_CVT_SCALE*PK16* | 8 | 8 | 8 | 8 |
| V_CVT_SCALE*PK8* | 4 | 8 | 4 | 8 |
| V_PERM_PK16_*_U4 | 4 | 8 | 4 | 8 |
| V_WMMA_F64_16x16x4_F64 | 16 | 16 | n/a | n/a |
| V_WMMA_F32_16X16X4_F32 | 16 | 16 | 16 | 16 |
| V_WMMA_F16_16X16X32_F16 | 16 | 16 | 8 | 8 |
| V_WMMA_F16_16X16X64_FP8/BF8 | 16 | 16 | 4 | 4 |
| V_WMMA_F16_16X16X128_FP8/BF8 | 16 | 16 | 8 | 8 |
| V_WMMA_F32_16x16x128_F8F6F4: only FP4 | 16 | 16 | 4 | 4 |
| V_WMMA_F32_16x16x128_F8F6F4: any FP6 or FP8 | 32 | 32 | 8 | 8 |
| V_WMMA_F32_32x16x128_F4 | 32 | 32 | 8 | 8 |
| V_WMMA_F32_16x16x64_IU8 | 32 | 32 | 16 | 16 |

The SCALE16 variants of the F8F6F4 and 32x16x128_F4 WMMAs perform the same. SWMMAC runs at double the rate of the comparable
WMMA (same cycles, twice the matrix). WMMAs are built from DOT16 (F16, BF16), DOT32 (I8, F8) and DOT64 (I4, F6, F4). VALU ops
may take up to 2 SGPR sources at full rate. VALU ops that write SGPRs reach about 50% of peak (SP->SQ FIFO) (p233).

### Table 85: performance classes of VALU instructions (§5.7.5, p233-234)
| Class (pipes) | Instructions |
|---|---|
| F32 trans (TRANS32) | EXP_F32, LOG_F32, RCP_F32, RCP_IFLAG_F32, RSQ_F32, SQRT_F32, SIN_F32, COS_F32, RCP_*F16, SQRT_*F16, RSQ_*F16, LOG_*F16, EXP_*F16, SIN_*F16, COS_*F16, TANH_* |
| F64 trans (TRANS64) | RCP_F64, RSQ_F64, SQRT_F64, TRIG_PREOP_F64 |
| DPP16, 8; Swap (both pipes) | DPP8, DPP16, SWAP_B32 / B16 |
| QSAD 64/128 (both pipes) | QSAD_PK_U16_U8, MQSAD_PK_U16_U8, MQSAD_U32_U8 |
| Control (both pipes) | PIPEFLUSH |
| 32-bit integer mul/mad | V_MUL_LO_U32, V_MUL_HI_U32, V_MUL_HI_I32, V_MAD_U32 (changed), V_MAD_NC_U64_U32 (ncx), V_MAD_NC_I64_I32 (ncx), V_MAD_CO_U64_U32 (ncx), V_MAD_CO_I64_I32 (ncx) |
| 64-bit integer | V_LSHLREV_B64, V_LSHRREV_B64, V_ASHRREV_I64, V_MOV_B64, V_LSHL_ADD_U64, V_MAX_U64, V_MAX_I64, V_MIN_U64, V_MIN_I64, V_ADD_NC_U64, V_SUB_NC_U64 (V_MOV_B64 through V_SUB_NC_U64 changed), V_CMP*_{I,U}64, V_MUL_U64 (ncx), V_TRIG_PREOP_F64 (ncx) |
| 64-bit float | V_CMP*_F64, V_CVT_I32_F64, V_CVT_F64_I32, V_CVT_F32_F64, V_CVT_F64_F32, V_CVT_U32_F64, V_CVT_F64_U32, V_TRUNC_F64, V_CEIL_F64, V_RNDNE_F64, V_FLOOR_F64, V_FREXP_EXP_I32_F64, V_FREXP_MANT_F64, V_FRACT_F64, V_FMA_F64, V_DIV_FIXUP_F64, V_DIV_FMAS_F64, V_DIV_SCALE_F64, V_ADD_F64, V_MUL_F64, V_MIN_NUM_F64, V_MAX_NUM_F64, V_LDEXP_F64, V_MINIMUM_F64, V_MAXIMUM_F64 |

"ncx" = no co-execution. "Both pipes" = uses CoreMACC and SideMACC, or blocks the other MACC.

### Table 86: LDS indexed and atomic throughput, wave32 (§5.7.6, p235)
| Instruction | Independent | Dependent |
|---|---|---|
| DS_LOAD_B32 / DS_LOAD_ADDTID_B32 | 1 | ~52 |
| DS_LOAD_B64 | 1 | ~52 |
| DS_LOAD_B96 | 2 | ~58 |
| DS_LOAD_B128 | 2 | ~58 |
| DS_STORE_ADDTID_B32 | 1 | 52 |
| DS_STORE_B32 | 1 | 52 |
| DS_STORE_B64 | 2 | 53 |
| DS_STORE_B96 | 3 | 56 |
| DS_STORE_B128 | 3 | 56 |
| DS_STORE_2ADDR_B32 | 3 | 37 |
| DS_STORE_2ADDR_B64 | 5 | 41 |
| DS_ADD_U32, DS_CMP/MIN/MAX_F32 | 2 | ~35 |
| DS_ADD_U64 | 6 | ~41 |
| DS_ADD_F32 | 96 | ~130 |
| DS_MASKOR, DS_CMPSTORE | 3 | ~37 |
| DS_*PERMUTE_B32 | 3 | ~37 |

LDS atomic units per CU: Int32 32, Int64 16, F32 Cmp/Min/Max 32, F32 Add 1, PK_ADD_F16/BF16 1, F64 Cmp/Min/Max 16, F64 Add 1.
Each unit has a 3-cycle pipeline and accepts one input per 3 cycles. Dependent rates were measured as `DS_<op>; S_WAIT_IDLE`,
and atomics with each lane on a different DWORD. DS_STORE_2ADDR is limited by LDS input FIFOs of 2 and 6 entries. Continuous
rates may need 2 waves. LDS is shared per SIMD pair: in CU mode each pair sustains the rate, but in WGP mode it may be limited
to one pair at a time. MI400 LDS latency is significantly longer than GFX12. ds_store b32/b64/b128 take 1/2/3 cycles without
VGPR bank conflicts. LDS_DIRECT has no target (p234-235).

### VMEM buses and buffer issue (§5.3.6 p223-224, §5.7.7 p235-236)
- One bus per SIMD pair, shared by TA and LDS: 1 instruction per cycle. Address/data: 32 lanes x 64-bit address, or 2 DWORDs
  of data, per cycle; for LDS, a 32-bit address and 32-bit data in one cycle. The return bus carries 64 DWORDs (32 lanes x 64
  bits) per cycle. Each SIMD may see half the bandwidth.
- ASYNC load/store peak: 16 threads per cycle per SIMD pair.
- Buffer issue time is the slowest of: SOFFSET (V# 4 SGPRs + SOFFSET read; a bank conflict makes it 2 cycles), ADDRESS (1 cycle
  per VGPR address component, so index + offset = 2), DATA (1 cycle per DWORD per work-item, added to address; a 2-DWORD store
  with index = 3 cycles). VGPR read-port conflicts can add more.
- Coalescing: 32 addresses map to 4 probes, one per address partition. More than 1 address per partition multi-cycles the op.
  Same-address stores: the highest lane wins. Same-DWORD atomics serialize from low lane to high lane at GL2.
- Group similar VMEM ops: after the last op of a group there is extra time spent checking that all ops passed translation.

### Other rates (§5.7.8, p236-237)
GCR is processed within 32 cycles in the SQC (a goal). Message bus per 64 cycles: 54 wave-done, 2 interrupt, 8 other.
No targets exist for xnack-replay delay, exception handling, GRBM, or S_DELAY_ALU exactness (still to be verified).

### Instruction latency in wait states (§5.7.9, p238)
| Case | Counter | Wave32 | Wave64 | Notes |
|---|---|---|---|---|
| SALU => SGPR => SALU | - | 1 | 1 | |
| SALU => SGPR !=> SALU | - | 0 | 0 | |
| SALU => SGPR => VALU | - | 1 | 1 | |
| SALU => SGPR !=> VALU | - | 0 | 0 | |
| SALU => SGPR <=* VALU | sa_sdst | 8 | 8 | |
| SALU => M0 -> MOVREL/SMEM/LDS-direct/param | sa_sdst | 8 | 8 | |
| SALU => SGPR/EXEC -> SMEM/VMEM | sa_sdst | 8 | 8 | |
| SALU => SCC/VCCZ/EXECZ => CBRANCH | sa_sdst | 8 | 8 | |
| VALU => SGPR *=> SALU/SMEM | va_sdst | 16 | 17 | |
| VALU <= SGPR/M0/Exec <=*=> SALU/SMEM | va_ssrc | 6 | 6 | |
| VALU => EXEC => SALU | va_exec | 16 | 17 | |
| VALU => EXEC => v_readfirstlane | va_exec | 16 | 17 | any VALU using EXEC as data |
| VALU => SGPR *=> Tex/LDS/Export | va_sdst | 16 | 17 | |
| VALU => VCC !=> SALU | va_ssrc | 4 | 5 | SALU reads another SGPR |
| VALU => VCCZ/EXECZ => CBRANCH | va_sdst | 16 | 17 | |
| VALU => VGPR *=> VMEM, Export | va_vdst | 16 | 17 | |
| VALU (fma_f32) => VGPR => VALU (fma_f32) | pipeline | 4 | 4 | |
| VALU (trans_f32) => VGPR => VALU (fma_f32) | pipeline | 6 | 6 | |
| VALU (fma_f64) => VGPR => VALU (fma_f64) | pipeline | 8 | 8 | |
| Fast forward {V_CMP, add/sub carry-out} -> {v_cndmask, add/sub carry-in} | - | 0 | 0 | |
| Fast forward V_CMPX -> any VALU op | - | 0 | 0 | |
| Tex/Lds <= SGPR/VGPR -> VALU/SALU | vm_vsrc | 7+ | 8+ | |
| Tex/Lds -> Lds/Tex | vm_vsrc | 7+ | 8+ | wait when switching types |
| S_BARRIER_SIGNAL (workgroup) -> S_BARRIER_WAIT | | ~11 | ~11 | |
| S_BARRIER_SIGNAL -> other instr | - | 0 | 0 | |
| S_BARRIER_WAIT (barrier met) -> other instr | - | 0 | 0 | |
| S_BARRIER_SIGNAL (cluster) -> S_BARRIER_WAIT WGP0 | | ~30 | | |
| S_BARRIER_SIGNAL (cluster) -> S_BARRIER_WAIT WGP8 | | 81 | | for WGP0 add 7 cycles/WGP (4/WGP MSG, 3/WGP CMD) |
| Global -> s_wait_xcnt | xcnt | Load: 46, Store: 55 | - | hit UTC-L0 |
| Global load -> s_wait_loadcnt | loadcnt | 68 | - | hit VMEM cache |
| Global store -> s_wait_loadcnt (sic) | loadcnt | 300 | - | VMEM cache is write-through |

Key: `=>` write or read edge, `!` a different register, `*` any register (the stall happens regardless).

### Latency variability (§5.7.9.1, p239)
All operands from the source cache or constants: up to 2 cycles less (SALU counts SCC as a constant). An SALU EXEC write costs
VALU +1 cycle at any distance and invalidates the source cache. V_READLANE and V_READFIRSTLANE behave as EXEC writers. In
flight per wave: 3 SA EXEC writes, 1 M0 write, 3 VA EXEC writes, 7 VA SGPR writes. LDS write-then-read of the same location
adds 1 cycle. The VALU stalls on write-back conflicts or when its SGPR write-back FIFO fills.

### Fuse table, MI430 only (§5.6, p226-228)
| Op | OPS/clk/WGP | #bits | op*bits/clk/WGP | Fuse | 0 | 1 | 2 | 3 |
|---|---|---|---|---|---|---|---|---|
| Vector F64 | 512 | 64 | 32768 | Rate64 | 1 | 2 | 4 | 8 |
| Vector Int64 | 512 | 64 | 32768 | Rate64 | 1 | 2 | 4 | 8 |
| WMMA F64 | 512 | 64 | 32768 | Rate64 | 1 | 2 | 4 | 8 |
| WMMA F16 | 4096 | 16 | 65536 | Rate | 1 | 2 | 4 | 8 |
| WMMA I8 | 4096 | 8 | 32768 | Rate | 1 | 2 | 4 | 8 |
| WMMA F8, non-block-scale | 8192 | 8 | 65536 | Rate | 1 | 2 | 4 | 8 |
| WMMA F8, block-scale only | 8192 | 8 | 262144 | Rate | 1 | 2 | 4 | 8 |
| WMMA F6 | 8192 | 6 | 196608 | Rate | 1 | 2 | 4 | 8 |
| WMMA F4 | 16384 | 4 | 262144 | Rate | 1 | 2 | 4 | 8 |

The entries are slow-down factors (4 = quarter rate). CC_GC_SHADER_RATE_CONFIG has bit 0 WRITE_DIS and bits 10:1 SHADER_RATE[9:0];
GC_USER_SHADER_RATE_CONFIG has bits 10:1 SHADER_RATE[9:0]. Within SHADER_RATE: 1:0 RATE (all arithmetic except FP64), 3:2 RATE64
(FP64 vector and DGEMM), 5:4 reserved, 6 DISABLE_COEXEC (forces DISABLE_VALU_COEXECUTE=1 and DISABLE_DIFF_WAVE_VALU_COISSUE=1;
VOPD unaffected), 7 DISABLE_XDL, 8-9 spare. Related config bits: SQ_CONFIG[28] DISABLE_DIFF_WAVE_VALU_COISSUE, SQ_CONFIG[6]
DISABLE_WMMA_COEXEC, SP_CONFIG[3] DISABLE_TRANS_COEXEC. F8F6F4 WMMA uses the F8 rate if any input is FP8, else the F6 rate if
any input is FP6, else the F4 rate. LDEXP counts as a multiply. FMA_MIX uses its largest input size.

## Code Examples
Guide priority formulas (p211, p212-213):
```
PRIO[7:0] = { high_prio[0], sys_user_prio[1:0], ~waveAge}
     sys_user_prio = MIN (3, (sys_prio + user_prio))
wavePrio = ~ageOfOldestWaveInWG + (waveIDinWG + rotateFactor ) % numWavesInWG
```
Fast-forward cases (p220):
```
{ V_CMP, add/sub with carry-out } -> { v_cndmask, add/sub with carry-in }
V_CMPX -> any VALU instruction using EXEC as the execution mask (not as data)
Note: cannot fast-forward VCC into V_DIV_FMAS - this incurs a 4-cycle stall.
```
Trans co-execution at 1 IPC for one wave32 (p231): `{ trans32, mul_f32, mul_f32, mul_f32 }`.

## Key Takeaways
1. Fixed VALU dependency distances: 4 wait states (FMA), 6 (trans or both pipes), 8 (FP64), +1 after DPP. SALU needs 1. Hide
   them with S_DELAY_ALU plus other waves or independent work; 5 waves saturate the VALU.
2. Cross-unit hazards are expensive. Waits per the latency table: VALU->SGPR->SALU/SMEM/VMEM 16, SALU->SMEM/VMEM/branch 8, VALU
   VGPR->VMEM 16, LDS<->TEX switch 7+.
3. On MI450 (XCD-ML), WMMA F16 is 8 cycles, FP8 16x16x64 is 4, F8F6F4 is 4 (FP4 only) or 8, IU8 is 16. FP64 and 64-bit
   multiply run at 32-cycle repeat.
4. During WMMA, use the I slots for trans or v_perm_pk16 and the E/I slots for core/side ops (4 per 8-cycle dense WMMA; the
   guide is inconsistent here: p234 counts these slots for core/side-macc ops, p221 says I slots are "in practice" only trans and
   v_perm_pk16; measure before relying on core/side co-execution). Resolve
   XDL to VALU data hazards in software.
5. VGPR bank = (vN>>1)&3 (derived). The source cache has 4 entries; avoid same-bank operands and SALU EXEC writes before VALU.
6. LDS: loads repeat at 1-2 cycles but dependent latency is about 52-58 cycles. LDS float add is 96 cycles per wave32 (one adder
   per CU).
7. S_WAIT_ALU and S_DELAY_ALU co-issue for free after SALU/VALU/memory ops, and S_SET_VGPR_MSB after SALU/VALU only. Nothing
   co-issues after S_DELAY_ALU, S_WAIT_ALU or S_SET_VGPR_MSB.

## Connects To
- ch04b-dependencies-and-scheduling.md: s_wait_* counters, S_DELAY_ALU encoding, software scheduling and S_SINGLEUSE_VDST status.
- ch04e-wmma.md: WMMA shapes, operand layouts, and the WMMA hazard rules behind the co-exec tables.
- ch04d-valu.md: VOPD rules, DPP, pseudo-scalar trans, S_SET_VGPR_MSB.
- ch04f-lds-and-buffer.md: LDS bank conflicts and buffer addressing (SOFFSET, index, offset).
- ch04a-formats-flow-control-barriers.md: clauses, branches, S_SETPRIO, barrier instructions (latency rows).
- ch04h-tdm-and-float-atomics.md: TENSOR_* issue checks and TDM limits.
- ch01-introduction.md: GPR banking overview, MI450 vs MI430 differences, WGP structure.
- ch03-wave-state.md: MODE, SCHED_MODE, STATE_PRIV for SETREG waits; EXEC-skip.

## Source notes
- Rebuilt from page images: the counter and counter-check tables (pp215-217), the co-issue table (p218), the co-exec tables
  (pp221-222), the fuse table and register bits (pp226-228), the SALU and VALU repeat tables (pp231-232), Table 85 (pp233-234),
  Table 86 and the atomic-unit counts (p235), and the latency table (p238).
- Red (changed) text: "XDL instructions are recorded as TRANS in the scoreboard" (p215); the SMEM/VMEM XCNT and TENSOR_* rows
  (p217); the S_WAIT_ALU-before-S_GETREG rule (p217); the "New for MI400" co-exec heading (p221); the MI450 independent values
  marked + (p232); and the 64-bit integer op names in Table 85 (p234).
- FIXME (p237): "MI400's WGP layout has different latencies for near and far SIMDs (likely 2 clk diff). Test & document this."
  §5.7.8 says S_DELAY_ALU's correctness still "needs to be fully verified". §5.6.1 says the "non-math" arbiter channel may be
  merged back if it breaks timing (orange note). Yellow highlight (p217): extra XCNT==0 waits are documented only in an
  external Xnack-replay spec.
- Contradictions: the latency terminology defines "WAR = Write After Write" (meaning Write After Read). The last latency row
  says "Global store -> s_wait_loadcnt" (storecnt is likely meant). Wave64 columns appear although wave64 is unsupported.
  "Co-execution cycles come in two types" lists three. Random priority says wave_slot_number is 0..9, but the pseudo-code loops
  over waves 0..15 and the prose XORs with RNG[3:0] rather than RndPrio. §5.7.9.1 allows 7 in-flight VA SGPR writes, but VA_SDST
  max is 15 (p215). §5.6 DISABLE_COEXEC says "Currently no chips support co-issue", while §5.3.3 and §5.7.5 describe
  different-wave VALU co-issue. The LDS note cites "limited size of KMcnt", but LDS is tracked by DScnt.
- §5.6 fuses: the section says the fuses exist only on MI430 (XCD-HPC), yet the table title reads "MI430 XCD-ML Calculation"
  and the next line says "This table is only for MI450/XCD-ML". The VALU table header prints "MI430/XCD-HPCGP" for the
  dependent column.
- The S_WAIT_ALU co-issue improvement is attributed to "Navi4". The trans co-exec text still describes wave64 (4-cycle trans).
- The Arcadia tables (p222) describe a future chip. Its MI450-instruction table matches the MI450-B0 table exactly, and the MREG
  WMMA rows do not apply to gfx1250.
