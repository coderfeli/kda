# Chapter 4, part B: Data Dependency Resolution, ALU Software Scheduling, Single-Use VGPR Write Kill
*Guide sections 4.3.7-4.3.9, printed pp 84-98 (PDF pp 93-107).*

## Core Idea
S_WAITCNT is deprecated on gfx1250 (it acts like S_WAIT_IDLE). It is replaced by split counters, each with its own
wait instruction: LOADcnt, STOREcnt, DScnt, KMcnt, ASYNCcnt, TENSORcnt and XCNT. Two combined waits also exist,
LOADCNT_DSCNT and STORECNT_DSCNT.

How the counters behave:
- They count *instructions*, not threads. They increment at issue and decrement at completion.
- `S_WAIT_xCNT N` sleeps the wave until the counter is <= N.
- One type of instruction completes in order (except SMEM); different types complete out of order.

Who resolves which dependency:
- Memory dependencies are the program's job.
- ALU dependencies are interlocked by hardware, with two exceptions: expert SCHED_MODE (use S_WAIT_ALU), and
  co-executing multicycle VALU ops from one wave, which MI400 does not interlock.

The two scheduling hints:
- S_DELAY_ALU is an optional, zero-cost performance hint naming the earlier VALU, TRANS or SALU op that the next
  instruction(s) depend on.
- S_SINGLEUSE_VDST is an experimental power hint that is unusable on MI450 and MI430.

## Frameworks Introduced

**Wait-counter model (§4.3.7, p85; §4.3.7.2, p86)**
- Waiting for <= N lets the N newest instructions stay in flight. This is only meaningful for counters that
  decrement in order.
- Every `S_WAIT_*CNT <N>` also performs `S_WAIT_XCNT <N>`, because VMEM "done" can come before or after XACK
  (§6, p253).
- Hardware stalls issue instead of letting a counter overflow.
- Load data may land in VGPRs out of order, but LOADcnt still decrements in order.
- Use: wait as late as possible, with the largest N that still covers the instruction you consume.

**Ordering per counter (§4.3.7.2, pp86-89)**
- LOADcnt is in order.
- STOREcnt: stores are ordered against stores, and a load and store to the same address from one wave stay in
  order. But see Source notes: p86 says stores to different addresses are not kept in order.
- DScnt: LDS instructions stay in order, and FLAT's LDS half is in order with LDS.
- KMcnt: SMEM returns out of order, even to the same address, so only `S_WAIT_KMCNT 0` is meaningful after SMEM.
- VM_VSRC is in order only within one ordering group, {LDS, Flat} or {Flat, Scratch, Global, Buffer, Image}.
- VA_VDST is out of order across the VALU classes below.

**Flat double counting (§4.3.7.2.3, p89)**
- A FLAT instruction increments DScnt and either LOADcnt or STOREcnt. It behaves like a VMEM op and an LDS op
  issued together with complementary EXEC masks, and each half completes independently.
- Consume a FLAT result only after waiting on both counters.
- Two FLAT loads to the same VGPR are a WAW hazard.

**VALU completion classes (§4.3.7.1, p86)**
- Each class completes in order internally but out of order relative to the others:
  - Core/Side MACC.
  - Trans MACC: SIN, COS, SQRT, RCP, RSQ, TANH, EXP, LOG.
  - DP-MACC.
  - XDL-MACC: dot and wmma/swmma on 16-bit-or-smaller data.
- WMMA completes in order with WMMA but out of order with other VALU (changed text, p91).
- This matters only when waiting on a non-zero VA_VDST.

**Multicycle co-execution hazard, new for MI400 (§4.3.7.3, p90)**
- Hardware does not detect dependencies between co-executing multicycle instructions from the same wave. Insert
  V_NOPs or independent VALU ops.
- TRANS takes 2 cycles, so put 1 independent op or V_NOP after it before its sources are overwritten or its result
  is used.
- WMMA rules are in ch04e.

**Specific cases (§4.3.7.3, p90)**
- Put S_NOP or any instruction between S_SETHALT and S_GETREG (STATE_PRIV or STATUS), and between S_SETPRIO and
  S_GETREG STATE_PRIV.
- Put S_WAIT_IDLE before accessing xnack_state_priv or xnack_mask.
- Wait for idle before S_GETREG_B32 of STATUS, STATE_PRIV, SCRATCH_BASE, EXCP_FLAG_PRIV or EXCP_FLAG_USER (changed
  text).

**Expert scheduling, SCHED_MODE (§4.3.7.4, pp90-93)**
- Waves start in mode 0; enter another mode with `S_SETREG SCHED_MODE`. Modes:
  - 0: normal.
  - 1: hardware checks off for VA_VDST, VA_SDST, VA_SSRC, VA_VCC, VM_VSRC and SA_SDST.
  - 2: only VA_VDST and VM_VSRC checks off.
  - 3: reserved.
- SA_M0, SA_EXEC and VA_EXEC are always checked.
- Software then uses S_WAIT_ALU. Waiting a number of cycles is not sufficient.
- Every "there is no hazard" statement in the guide stops applying in expert mode.
- Mode 2 lets independent VMEM and VALU issue back to back. `S_WAIT_DSCNT 0` also implies VM_VSRC==0 when only DS
  ops have pending source reads.
- SCHED_MODE bit[4], DISABLE_VALU_STALL (changed text, p93), lets one wave issue WMMAs back to back instead of
  stalling for each WMMA's duration (16 cycles for a 16-cycle WMMA).
  - Expect up to 5 WMMAs before hardware stalls.
  - It hurts co-execution, so use it mainly with one wave per SIMD.

**S_DELAY_ALU (§4.3.8, pp93-95)**
- Encoding: SIMM16 = {InstID1[10:7], InstSkip[6:4], InstID0[3:0]}. Place it before the dependent instruction.
  InstID0 covers the next instruction; InstID1 covers the instruction selected by InstSkip.
- It may execute in zero cycles, co-issued with the previous instruction.
- It is never required for correctness (p93), and should not be used inside VALU clauses.
- INSTID counting: counts back over *issued* VALU instructions. Branched-over ones are not counted; EXEC==0-skipped
  ones are.
- SKIP counting: counts every instruction, including S_SINGLEUSE_VDST (p97) and S_SET_VGPR_MSB (§3, p35).
- A newer S_DELAY_ALU replaces unconsumed info, so encode both dependencies in one instruction.
- WMMA:
  - XDL WMMA (16-bit data and smaller) is tracked as TRANS (changed text), so its dependents use codes 5-7.
  - LD_SCALE+WMMA counts as one instruction; the LD_SCALE is not put in the scoreboard.
- The trans scoreboard has 3 entries. With 4 trans ops in flight the oldest is dropped, and "trans-3-back" waits
  on the 4th op back.

**S_WAIT_ALU / S_WAIT_IDLE (§4.3.7.4, pp91-92)**
- Both are "internal-only" SOPP opcodes.
- S_WAIT_ALU waits for the selected ALU counters to be <= the field values (Table 37). A field at its maximum value
  means "don't wait". It co-issues with the previous instruction, but not with S_DELAY_ALU.
- S_WAIT_IDLE waits until all dependency counters and memory counters are 0: LOADcnt, STOREcnt, ASYNCcnt,
  TENSORcnt, XCNT, KMcnt, DScnt.

**S_SINGLEUSE_VDST (§4.3.9, pp95-98)**
- Marks regions of VALU ops whose VGPR results are read once, so a forwarded result skips its write-back. It is a
  power hint only.
- Encoding: SIMM16 = {SUPR2[15:13], SKIP1[12:10], SUPR1[9:7], SKIP0[6:4], SUPR0[3:0]}.
- Do not use it on MI450, MI430 or Arcadia: it is unverified, experimental, and has a VOPD false-kill bug.

## Key Concepts
- **LOADcnt** (6 bits): VMEM loads, atomics with return, GLOBAL_INV, CLUSTER_LOAD_B* to VGPRs.
- **STOREcnt** (6 bits): VMEM stores, atomics without return, GLOBAL_WB/WBINV. It decrements when the data reaches
  the SCOPE level.
- **DScnt** (6 bits): LDS ops, the LDS half of FLAT, and DS_ATOMIC_BARRIER_ARRIVE_RTN_B64.
- **KMcnt** (5 bits): SMEM, S_SENDMSG(_RTN), and barrier SCC/SGPR returns. It is out of order for SMEM.
- **ASYNCcnt** (6 bits): global/cluster-to-LDS async loads and stores, and DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64.
- **TENSORcnt** (6 bits): TDM TENSOR_LOAD_TO_LDS and TENSOR_STORE_FROM_LDS.
- **XCNT** (6 bits, §3.1, p28): memory instructions issued but whose address translation (XACK/XNACK) has not
  arrived. In order for VMEM, out of order for SMEM. TDM ops do not use it (p198).
- **VA_VDST** (5 bits): VALU instructions issued but not complete. S_WAIT_ALU can only express 0-15.
- **VM_VSRC** (4 bits): VMEM/LDS instructions whose VGPR sources are not yet read. The S_WAIT_ALU field is 3 bits.
  It counts regardless of EXEC.
- **InstID / InstSkip**: the S_DELAY_ALU dependency code and the distance between the two dependent instructions.
- **SUPR / SKIP**: S_SINGLEUSE_VDST region lengths in VALU instructions. VOPC counts; a VOPD pair counts as one.

## Mental Models
- Think of each counter as a FIFO depth: "<= N" means all but the newest N have finished. That only works if the
  FIFO drains in order, which is why SMEM needs `s_wait_kmcnt 0`.
- Use `s_wait_loadcnt_dscnt` (SIMM16[15:8] = load, [7:0] = DS) when a block consumes both global and LDS data.
- Think of FLAT as two instructions. Prefer GLOBAL_* or DS_* so only one counter applies.
- Use `s_wait_storecnt` only for ordering against later writes or for visibility to another agent. Overwriting a
  store's source VGPRs is safe in normal mode.
- Use ASYNCcnt for async-to-LDS copies and TENSORcnt for TDM copies. LOADcnt does not cover them.
- Think of S_DELAY_ALU as a prefetched stall: it costs nothing if the producer has already finished.
- Think of WMMA (16-bit and smaller) as TRANS for S_DELAY_ALU, so you can wait on a WMMA result while core VALU
  work keeps flowing.
- Use expert mode 2 only in hand-scheduled kernels. Every VMEM-VALU hazard pair then needs S_WAIT_ALU, or a memory
  wait that implies it.

## Anti-patterns
- **`s_wait_kmcnt N` with N > 0 after SMEM.** The data you need may still be in flight.
- **Waiting only LOADcnt after a FLAT load.** The LDS half (DScnt) may still be pending. Two FLAT loads to one VGPR
  without a wait cause a WAW hazard.
- **Waiting LOADcnt for GLOBAL_LOAD_ASYNC_TO_LDS or TENSOR_LOAD_TO_LDS data.** These use ASYNCcnt and TENSORcnt.
- **An LDS read followed by a buffer/global/flat op that writes that LDS, without `S_WAIT_DSCNT 0`.** WAR hazard
  (Table 36).
- **Wait values above the counter's range.** Max 63, or 31 for KMcnt (derived from the widths).
- **A non-zero VA_VDST wait spanning trans, DP or WMMA ops in expert mode.** These complete out of order with core
  VALU ops.
- **Counting VALU ops issued after an SALU EXEC write in a VA_VDST wait value.** They may be EXEC-skipped and never
  counted.
- **Using a TRANS result, or overwriting its sources, in the very next VALU op.** It is not interlocked on MI400;
  add 1 op or V_NOP.
- **A 5-cycle SALU op feeding a VALU.** S_DELAY_ALU cannot cover it; use 5 NOPs (p95).
- **Two S_DELAY_ALU back to back for two dependencies.** The second replaces the first.
- **S_DELAY_ALU directly after S_CLAUSE.** It would declare the clause type (ch04a).
- **S_SINGLEUSE_VDST in MI450/MI430 code.** It is unverified there and has a VOPD false-kill bug.

## Reference Tables

### Table 35: Data dependency instructions (§4.3.7, p85; plus p91)
| Instruction | SIMM16 | Waits until |
|---|---|---|
| S_WAITCNT | - | DEPRECATED; acts like S_WAIT_IDLE (will be removed) |
| S_WAIT_LOADCNT / _STORECNT / _DSCNT / _KMCNT | count | that counter <= SIMM16 |
| S_WAIT_ASYNCCNT / _TENSORCNT (new) | count | that counter <= SIMM16 |
| S_WAIT_LOADCNT_DSCNT | [15:8] load, [7:0] DS | both conditions |
| S_WAIT_STORECNT_DSCNT | [15:8] store, [7:0] DS | both conditions |
| S_WAIT_XCNT | count | issued-but-not-address-translated <= SIMM16 |
| S_DELAY_ALU | [3:0] InstID0, [6:4] InstSkip, [10:7] InstID1 | hint (Table 38) |
| S_WAIT_ALU (internal-only) | Table 37 | the selected ALU counters <= the field values |
| S_WAIT_IDLE (internal-only) | - | all dependency and memory counters are 0 |

### Memory dependency counters (§4.3.7.2, pp86-87; XCNT §3.1, p28)
| Counter | Size | Incremented | Decremented | Ordering |
|---|---|---|---|---|
| LOADcnt | 6 | +1 per VMEM load or atomic-with-return (VIMAGE, VBUFFER, FLAT/Scratch/Global); GLOBAL_INV | when this instruction and all earlier ones are complete | in order |
| STOREcnt | 6 | +1 per VMEM store or atomic-without-return; GLOBAL_WB/WBINV | when the data reaches the level named by SCOPE | stores vs stores |
| DScnt | 6 | +1 per LDS instruction; +1 per FLAT instruction | LDS load/atomic-rtn: data in VGPRs. LDS store: data in LDS. FLAT: its LDS portion is done. | same type in order |
| KMcnt | 5 | SMEM: +1 for loads of 32 bits or less, +2 for larger; cache invalidate: 1 per scalar data-cache bank. S_SENDMSG: +1. S_SENDMSG_RTN: +2. | -1 per DWORD returned (SMEM); -1 when a message is sent; -1 when RTN data returns | SMEM out of order: only 0 is legitimate |
| ASYNCcnt | 6 | +1 per async memory load or store | -1 per op completed | not stated |
| TENSORcnt | 6 | +1 per TDM transfer | -1 per op completed | not stated |
| XCNT | 6 | memory instructions issued (not TDM) | on XACK or XNACK | VMEM in issue order, SMEM out of order |
| VA_VDST | 5 | +1 per VALU issued (not if EXEC-skipped) | when results are written to GPRs | out of order across VALU classes |
| VM_VSRC | 4 | +1 per VMEM or LDS issued, regardless of EXEC | when all VGPR sources have been read | in order within an ordering group |

### Counter used per instruction (§4.3.7.2, pp87-88)
| Instruction | GPR read done | VGPR write done | SGPR write done |
|---|---|---|---|
| Loads: image, buffer, scratch, global (+inv) | VMvsrc | LOADcnt | - |
| Flat load | VMvsrc | LOADcnt & DScnt | - |
| Stores: image, buffer, scratch, global (+wb/wbinv) | VMvsrc | STOREcnt | - |
| Flat store | VMvsrc | STOREcnt & DScnt | - |
| Scalar cache load & messages | - | - | KMcnt |
| LDS | VMvsrc | DScnt | - |
| S_BARRIER_SIGNAL_ISFIRST, S_BARRIER_LEAVE, S_GET_BARRIER_STATE | - | - | KMcnt |

### New for MI400 (§4.3.7.2, p88)
| Opcode | Encoding | Tracking |
|---|---|---|
| S_WAIT_ASYNCCNT / S_WAIT_TENSORCNT | SOPP | ASYNCcnt / TENSORcnt |
| GLOBAL_LOAD_ASYNC_TO_LDS_B{*} | VGLOBAL | ASYNCcnt |
| GLOBAL_STORE_ASYNC_FROM_LDS_B{*} | VGLOBAL | ASYNCcnt |
| CLUSTER_LOAD_B{*} | VGLOBAL | LOADcnt (to vgprs) |
| CLUSTER_LOAD_ASYNC_TO_LDS_B{*} | VGLOBAL | ASYNCcnt |
| TENSOR_LOAD_TO_LDS / TENSOR_STORE_FROM_LDS | VIMAGE | TENSORcnt |
| DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64 | VDS | ASYNCcnt |
| DS_ATOMIC_BARRIER_ARRIVE_RTN_B64 | VDS | DScnt |

### Table 36: Shader program dependency checking requirements (§4.3.7.2, p88)
| First instruction | Second instruction | Delay |
|---|---|---|
| SMEM reads memory, writes SGPRs | Uses those SGPRs | S_WAIT_KMCNT==0 |
| LDS op reads LDS | Buffer or Flat/Scratch/Global writes LDS | S_WAIT_DSCNT==0 to prevent WAR hazard |
| VMEM reads memory, writes VGPRs or LDS | Reads those VGPRs or LDS | S_WAIT_LOADCNT |
| VMEM writes VGPRs to memory | VALU, VMEM overwrites those source VGPRs | Hw prevents this |
| Flat reads data from memory to VGPRs, LDS | Uses that data | S_WAIT_LOADcnt/STOREcnt and DScnt |
| Flat reads data into a VGPR | Flat reads data into same VGPR | S_WAIT_LOADcnt/STOREcnt and DScnt to prevent a write-after-write hazard |
| S_SENDMSG that returns data | Uses that data | S_WAIT_KMcnt==0 |

### Table 37: S_WAIT_ALU SIMM16 (§4.3.7.4, p91), rebuilt from the page image
| Bits | Field | Width | HW counter max (§5.3.1.3, p215) | Field value |
|---|---|---|---|---|
| 15:12 | va_vdst | 4 | 31 | wait VA_VDST <= value; only 0-15 are reachable |
| 11:9 | va_sdst | 3 | 15 | wait <= value; 7 = no wait (derived) |
| 8 | va_ssrc | 1 | 7 | 0 = wait for 0; 1 = no wait (derived) |
| 7 | hc | 1 | - | guide: 1 = wait holdcount==0, 0 = no wait (see Source notes) |
| 6:5 | rsvd | 2 | - | - |
| 4:2 | vm_vsrc | 3 | 15 | wait <= value; 7 = no wait, 6 = wait <= 6 |
| 1 | va_vcc | 1 | 7 | 0 = wait va_vcc==0; 1 = no wait |
| 0 | sa_sdst | 1 | 15 | 0 = wait for 0; 1 = no wait (derived) |

### Hazards exposed in SCHED_MODE 2 (§4.3.7.4.1, p92)
| Hazard | Type | Software avoidance |
|---|---|---|
| VMEM <- VGPR <- VALU | WAR | S_WAIT_ALU VM_VSRC |
| VALU <- VGPR <- VMEM | WAR | S_WAIT_ALU VA_VDST |
| VALU -> VGPR -> VMEM | RAW | S_WAIT_ALU VA_VDST |
| VALU -> VGPR <- VMEM | WAW | S_WAIT_ALU VA_VDST |
| TEX <- VGPR <- LDS, LDS <- VGPR <- TEX | WAR | S_WAIT_ALU VM_VSRC |
| VALU -> VGPR -> EXP | RAW | S_WAIT_ALU VA_VDST |

"A <- V <- B" means A reads V, then B writes V. For VM_VSRC, compute the wait within the ordering group that holds
the dependency, and use the lowest value across groups.

### Table 38: S_DELAY_ALU instruction codes (§4.3.8, p94)
| DEP code | Dep code meaning | SKIP code | SKIP code meaning |
|---|---|---|---|
| 0 | no dependency | 0 | Same op. Both DEP codes apply to the next instruction |
| 1-4 | dependent on previous VALU 1-4 back | 1 | No skip. Dep0 applies to the following instruction, and DEP1 applies to the instruction after that one |
| 5-7 | dependent on previous transcendental VALU 1-4 back | 2 | Skip 1. Dep0 applies to the following instruction. Dep1 applies to 2 instructions ahead (skip 1 instruction) |
| 8 | Reserved | 3-5 | Skip 2-4 instructions between Dep0 and Dep1 |
| 9-11 | Wait 1-3 cycles for previous SALU ops | 6 | Reserved |

Transcendental means SIN, COS, SQRT, RCP, RSQ, TANH, EXP, LOG, plus XDL WMMA (16-bit and smaller). An SALU op is
about 1 cycle.

### S_DELAY_ALU with SALU producers (§4.3.8, p95)
| First instruction writes | Second instruction reads | S_DELAY_ALU |
|---|---|---|
| 1-cycle SALU op | SALU/SALU-FP/VALU | 1 cycle |
| 2-cycle SALU op | SALU/SALU-FP | 1 cycle |
| 2-cycle SALU op | VALU | 2 cycle |
| 3-cycle SALU FP | SALU/SALU-FP/VALU | 3 cycle |
| 5-cycle SALU op | SALU/SALU-FP | 1 cycle |
| 5-cycle SALU op | VALU | N/A (use 5 NOPs) |

### Table 39: S_SINGLEUSE_VDST SIMM16 (§4.3.9, p96)
| Bits | Field | Values |
|---|---|---|
| 3:0 | SUPR0 | 0 = illegal; 1-15 = single-use producer region of 1-15 VALU instructions |
| 6:4 | SKIP0 | 0 = no skip (fuse the adjacent SUPR); 1-7 = non-single-use region of 1-7 VALU instructions |
| 9:7 | SUPR1 | 0 = empty region (fuse the adjacent skips); 1-7 VALU instructions |
| 12:10 | SKIP1 | as SKIP0 |
| 15:13 | SUPR2 | as SUPR1 |

S_SINGLEUSE_VDST rules (pp96-98):
- It takes 1 cycle and is *not* co-issued with the previous instruction. It may co-issue with a following
  S_DELAY_ALU.
- Allowed in a clause, but not first; it counts toward the clause length.
- Its hint survives a not-taken branch, but not a taken branch or call. A new one replaces the old.
- Do not mark single-use across an EXEC change.
- Incompatible as producer or consumer:
  - v_movrel*, v_swaprel_b32, v_permlane16/x16_b32, DPP, and v_readfirstlane/readlane/writelane.
  - v_mad_i64_i32 and v_mad_u64_u32.
  - 64-bit shifts.
  - qsad/mqsad.
  - 64-bit v_cmp/v_cmpx.
  - v_mul_lo/hi_u32/i32, v_swap_b32/b16, v_dot4_i32_i8 and v_dot4_u32_u8.
- SQ_DEBUG.DISABLE_SU_VDST_WKILL disables it.

## Code Examples
Simple wait (§4.3.7, p85):
```
GLOBAL_LOAD_B32 V0, V[4:5], 0x0   // load memory[ {V5, V4} ] into V0, LOADcnt++
GLOBAL_LOAD_B32 V1, V[4:5], 0x8   // load memory[ {V5, V4} +8 ] into V1, LOADcnt++
S_WAIT_LOADcnt <= 1               // wait for first global_load to have completed
V_MOV_B32  V9, V0                 // move V0 into V9
```

Flat WAW hazard (§4.3.7.2.3, p89). If A goes to memory and B to LDS, B lands first and A overwrites it:
```
A: flat_load_B32 v10, v[0:1]
B: flat_load_B32 v10, v[2:3]
```

S_DELAY_ALU example (§4.3.8, p94), rebuilt from the figure:
```
A. v_mov_b32  v3, v0
B. v_lshl_b32 v30, v31, #1
C. v_lshl_b32 v24, v25, #1
D. S_DELAY_ALU instID0=3, Skip=2, instID1=1
E. v_add_f32  v0, v1, v3        // instID0=3: depends on A (3 VALU back)
F. v_sub_f32  v11, v9, v9       // skipped (Skip=2)
G. v_mul_f32  v10, v13, v11     // instID1=1: depends on F (1 VALU back)

Issue timeline (cycle):
#0 v_mov_b32 v3, v1   #1 v_lshl_b32 v30, v31, #1   #2 v_lshl_b32 v24, v25, #1
#3 delay  #4 delay    #5 v_add_f32 v0, v1, v3      #6 v_sub_f32 v11, v9, v9
#7 delay  #8 delay  #9 delay  #10 delay            #11 v_mul_f32 v10, v13, v11
```
The same hint in LLVM syntax (tool observation, ROCm LLVM 24.0.0git, `-mcpu=gfx1250`; not from the guide):
```
s_delay_alu instid0(VALU_DEP_3) | instskip(SKIP_1) | instid1(VALU_DEP_1)   ; SIMM16 0x00a3
s_delay_alu instid0(TRANS32_DEP_1)                                         ; code 5
s_delay_alu instid0(SALU_CYCLE_3)                                          ; code 11
```

S_SINGLEUSE_VDST regions (§4.3.9, pp96-97):
```
s_singleuse_vdst   SUPR0(2) | SKIP0(1) | SUPR1(2) | SKIP1(3) | SUPR2(0)
// Start of SUPR0  - every VALU dest is consumed by a single future read
v_mul_f32    v14, s4, v3
s_mul_f16    s3, s0, s2     // Scalar instruction not part of SUPR count
v_mul_f32    v15, s5, v3
// Start of Skip0  - back to "normal" mode of operation
v_fma_f32    v17, s16, v5, v14
s_add_f16    s1, s0, 1.0    // Scalar instruction not part of Skip count
// Start of SUPR1  - every VALU dest is consumed by a single future read
v_fma_f32    v15, s17, v5, v15
v_fma_f32    v14, s18, v15, v17
// Start of Skip1
v_fma_f32    v15, s19, v14, v17
v_log_f32    v16, v15
v_exp_f32    v18, v15
// Empty SUPR2 - end of region covered by the s_single_vdst
```

## Key Takeaways
1. One counter per path: LOADcnt and STOREcnt (VMEM), DScnt (LDS and FLAT's LDS half), KMcnt (SMEM, messages,
   barrier returns), ASYNCcnt (async to LDS), TENSORcnt (TDM). All are 6 bits except KMcnt (5).
2. Non-zero waits are valid only on in-order counters. After SMEM use `s_wait_kmcnt 0`; FLAT needs both its
   counters.
3. Every S_WAIT_*CNT N also waits XCNT <= N. Sleep-forever needs `s_wait_xcnt 0`.
4. S_DELAY_ALU is a free, optional hint: put both dependencies in one instruction, and use TRANS codes 5-7 for
   transcendental and WMMA (16-bit and smaller) producers.
5. These need explicit software waits on MI400: co-executing multicycle ops (TRANS needs a 1-op gap; WMMA in
   ch04e), a 5-cycle SALU op feeding a VALU (5 NOPs), S_GETREG of status registers, and expert SCHED_MODE.
6. Ignore S_SINGLEUSE_VDST on MI450/MI430.

## Connects To
- ch04a-formats-flow-control-barriers.md: SCOPE (sets when STOREcnt drops), clause placement of S_DELAY_ALU,
  barrier KMcnt returns.
- ch03-wave-state.md: counter widths (§3.1), SCHED_MODE, STATE_PRIV.
- ch04e-wmma.md: WMMA hazards and LD_SCALE+WMMA.
- ch04g-global-flat-async.md: async and cluster loads (ASYNCcnt).
- ch04h-tdm-and-float-atomics.md: TENSORcnt; TDM ops do not use XCNT.
- ch05-shader-performance.md: ALU dependency counters (§5.3.1.3), co-issue rules (§5.3.3), scoreboard.
- ch06-traps-and-exceptions.md: XNACK replay modes and XCNT.

## Source notes
- Rebuilt from page images: Table 35 and the counter tables (PDF 94-97), the Table 37 bit layout (PDF 100), the
  mode-2 hazard table (PDF 101), Table 38 and the S_DELAY_ALU figure (PDF 103, image only), the SALU delay table
  (PDF 104), and Table 39 (PDF 105).
- The figure lists A as `v_mov_b32 v3, v0`, but its timeline shows `v_mov_b32 v3, v1`.
- Table 38 gives DEP 5-7 as "transcendental 1-4 back", but three codes can only cover 1-3, matching the 3-entry
  trans scoreboard (derived). LLVM names them TRANS32_DEP_1..3. InstSkip 7 is unlisted.
- KMcnt for SMEM: +1 for 32 bits or less and +2 for larger, yet the table says -1 "for each DWORD returned".
- STOREcnt ordering: p86 says a wave's stores to different addresses are not kept in order; p89 says stores are
  ordered against stores.
- In the mode-2 legend, "B writes B" should read "B writes V", and the "A -> V <- B" case is labeled WAR though the
  table says WAW. §4.3.7.4.1 writes "S_WAIT_DS 0", meaning S_WAIT_DSCNT.
- Wait-idle list: p90 lists 5 registers, including SCRATCH_BASE; §5 (p217) says "S_WAIT_ALU 0" and omits
  SCRATCH_BASE.
- S_WAIT_ALU and S_WAIT_IDLE are labeled internal-only, yet LLVM emits s_wait_alu routinely for gfx12/gfx1250.
- HC polarity: the guide says HC=1 waits. ROCm LLVM 24.0.0git (tool observation) treats bit 7 as `depctr_hold_cnt`
  with a default of 1 (no wait):
  - `s_wait_alu depctr_sa_sdst(0)` = 0xFF9E and `depctr_hold_cnt(0)` = 0xFF1F.
  - Compiler output often shows 0xFFFE or 0xFFFD.
  - Treat the polarity as unverified.
- Changed or new text (red): ASYNCCNT and TENSORCNT waits; ASYNCcnt, TENSORcnt and XCNT in S_WAIT_IDLE; WMMA out of
  order vs other VALU; the S_GETREG wait-idle list; DISABLE_VALU_STALL; XDL WMMA tracked as TRANS; LD_SCALE+WMMA as
  one instruction; the VOPD single-use bug (JIRA DEGFXMI400-4675).
- AMD-internal notes: the S_DELAY_ALU exception list is "TBD by HW team" and the S_SINGLEUSE_VDST rules are
  incomplete.
- Tool observation (ROCm LLVM 24.0.0git): `s_singleuse_vdst` is rejected for gfx1250.
