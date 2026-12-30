# Chapter 4, part A: Formats, Common Fields, Cache Controls, Flow Control, Clauses, Messages, Branching, Barriers
*Guide sections 4.1-4.3.6, printed pp 55-84 (PDF pp 64-93).*

## Core Idea
gfx1250 instructions come in SALU, VALU, LDS, SMEM and VMEM microcode formats. Some may be followed by a 32- or
64-bit literal. Memory instructions carry three cache-control fields:
- **SCOPE** (2 bits): the cache level at which the operation completes, i.e. its coherence domain.
- **TH** (temporal hint, 3 bits on VMEM): its meaning differs for loads, stores and RMW atomics. On atomics, TH[0]
  selects returning or non-returning.
- **NV**: marks data non-volatile, so fine-grain acquire/release write-back/invalidate (WB/INV) skips it.

Program control is all SALU:
- S_CLAUSE gives one wave exclusive use of an execution type.
- Messages go through S_SENDMSG / S_SENDMSG_RTN and complete via KMcnt.
- Branches target the next instruction's PC + SIMM16*4.
- Barriers are split into S_BARRIER_SIGNAL and S_BARRIER_WAIT. IDs: -1 work-group, -2 work-group trap, -3 cluster,
  -4 cluster trap, 1-16 named, 0 null.

## Frameworks Introduced

**Literals and inline constants (§4.1-4.2, pp57-58)**
- A 32-bit literal may follow SOP2, SOP1, SOPC, VOP1, VOP2, VOPC, VOP3, VOP3SD, VOP3P or VOPD.
- A 64-bit literal (source code 254) may follow only SOP2, SOP1, SOPC, VOP1, VOP2 or VOPC. It is not allowed in
  VOP3, VOP3P or VOPD. For VALU it may only be SRC0; for SALU it may be either source.
- V_FMAAK_F64 and V_FMAMK_F64 imply a 64-bit literal. One SALU instruction must not mix a 32-bit and a 64-bit
  literal.
- How a 32-bit literal is extended:
  - 64-bit signed op: sign-extended.
  - 64-bit unsigned or binary op: zero-extended.
  - F64 op: the literal is the high 32 bits and the low bits are zero.
  - 32-bit or smaller, or packed: the low bits are used.
- Float inline constants on 16-bit ops are zero-extended 32-bit data with the fp16 value in the low bits.
- BF16 must use OPSEL to select the upper 16 bits, because the constant supplied is the 32-bit float.
- There are no float inline constants for floats of 8 bits or fewer.
- Integer inline constants are 32-bit signed, and sign-extended for 64-bit sources.

**SCOPE rule (§4.2.1, p60)**
- At each cache level, if ISA.SCOPE <= CACHE_SCOPE the operation completes there: reads hit, writes are
  acknowledged, and RMW atomics execute locally.
- Otherwise it is forwarded: a load cannot hit, and a store propagates on (still updating this level).
- In the GL2, CACHE_SCOPE comes from PTE.MTYPE:
  - UC: every operation is forwarded.
  - NC: GL2_SCOPE < SYS.
  - RW: GL2_SCOPE = SYS (RW exists only on MI400).
- Page synonyms must have the same MTYPE.

**Release = WB, acquire = INV, each with a scope (pp60-61)**
- A WB with ISA.SCOPE > CACHE_SCOPE flushes dirty blocks and completes when the next level acknowledges them.
- An INV with ISA.SCOPE > CACHE_SCOPE invalidates the cache.
- Either op with ISA.SCOPE <= CACHE_SCOPE is a NOP and is not forwarded.

**Store completion per scope (p61)**
- A store decrements STOREcnt when the level named by SCOPE acknowledges it.
- With SCOPE=CU (0), done may return as soon as the CU$/WGP$ is written. This is cheap for spill/fill.
- With DEV (when the SE is not configured as a device) or SYS, the write goes to the DF (MALL), and the ack comes
  from there.
- Scope does not affect the MALL. SCOPE=3 with TH=3 is the only combination that forces an op through the MALL
  regardless of hit or miss; it was intended for PIM, a rejected feature.

**Store atomicity under XNACK replay (p61)**: a non-atomic store can be written twice on replay. Atomic under replay:
- ATOMIC_SWAP_B32/B64 with no return.
- GLOBAL_STORE_B8/B16/B32/B64 that is not in a multi-memory-instruction clause, is payload-aligned, is not wave64,
  and is not 128-bit.
- Scratch stores wider than 32 bits are not atomic.

**Cascade atomics (p63)**: a non-returning atomic (TH[0]=0) with TH[2]=1 may be accumulated in a cache below its
SCOPE. The full scope is only reached when a later WB of greater scope evicts the line. Use it for histogram-style
non-returning atomics.

**Non-volatile data (§4.2.2, pp64-65)**
- WB/INV with NV=0 touches only TAG.NV=0 lines; with NV=1 it touches every line.
- A line referenced both as NV=1 and NV=0 becomes NV=0. Volatile is the safe mode.
- For FLAT, MODE.FLAT_SCRATCH_IS_NV=1 forces threads whose address falls in scratch to NV=1.
- The I$, K$ and WGP$ hold clean data only; the I$ treats everything as NV.
- COMPUTE_DISPATCH_INITIATOR.VECTOR_L1_INV_VOL and .SCALAR_L1_INV_VOL invalidate volatile lines before a dispatch.

**SMEM cache fields (p64)**
- SMEM has the same 2-bit SCOPE. CU scope covers only scalar threads on the CU, so synchronizing scalar and vector
  threads needs scope > 0.
- SMEM loads with scope CU are not coherent with VMEM stores or atomics.
- SMEM TH is 2 bits (the VMEM TH[1:0] encodings 0-3) and applies uniformly to all levels.

**Instruction clause (§4.3.3, pp69-71)**
- The type is set by the instruction right after S_CLAUSE; the length is SIMM16[5:0]+1.
- Types:
  - Non-flat load/store/atomic (buffer, global, scratch, async, including DS_ATOMIC_ASYNC_BARRIER_ARRIVE).
    GLOBAL_INV counts as a load; GLOBAL_WB and GLOBAL_WBINV as stores.
  - Flat.
  - LDS indexed.
  - SMEM.
  - VALU, which includes the V_S_* pseudo-scalar transcendental ops.
- Hardware only truly requires loads, stores and atomics in separate clauses.
- If the first clause instruction is skipped (EXEC==0, or a VMEM load with EXEC==0 and LOADcnt==0), no clause
  starts and the rest run individually.
- A VALU clause that EXEC zeroes midway runs to its end.
- What breaks a clause (§4.3.3.1, p71): a VALU exception, host halt/resume/step, context save, any trap entry, or
  the wave halting or being killed.
- An off-type instruction, or S_CLAUSE before the previous clause ends, raises an illegal-instruction exception.

**Messages (§4.3.4, pp71-73)**
- S_SENDMSG: the type is in SIMM16 and the payload in M0. No S_WAIT is enforced before it. KMcnt goes +1, then -1
  when the message leaves the WGP.
- S_SENDMSG_RTN_B32/_B64: the type is a code in the SSRC0 field (not an SGPR), the destination is SDST, and any
  payload is in M0.
  - KMcnt goes +2, then -1 when the message is sent and -1 when the data returns. Wait `S_WAIT_KMCNT 0` before
    reading the result.
  - If it writes VCC, VCCZ is undefined.
- Illegal codes: S_SENDMSG messages are dropped; S_SENDMSG_RTN returns 0.

**Branch PC (§4.3.5, p73)**: S_BRANCH, S_CBRANCH, S_SWAPPC, S_CALL, S_ADD_PC and S_GETPC use the PC of the next
instruction, so `S_BRANCH 0` is a NOP. SIMM16 is a signed dword offset.

**Split barrier (§4.3.6, pp73-75)**
- SIGNAL means arrive. WAIT blocks until every member has signaled or terminated.
- The work-group barrier is *valid* once every wave of the work-group exists, and can only complete when valid.
  Named barriers complete as soon as signalCnt == memberCnt.
- On completion the barrier broadcasts and resets signalCnt to 0.
- Each wave keeps a sticky barrierComplete bit that WAIT consumes, so a late WAIT takes 1 cycle.
- A wave may terminate instead of signaling, but must not signal and then exit.
- Single-wave work-groups and waves not in a work-group treat barrier instructions as S_NOP.

**Named barriers (§4.3.6.2, §4.3.6.5.2-.6, pp75, 81-83)**
- 0-16 per work-group, allocated at dispatch in groups of 4 from 64 per WGP.
- At launch only the work-group and trap barriers have memberCnt set. Set a named barrier's memberCnt with either:
  - S_BARRIER_INIT, then a work-group barrier.
  - S_BARRIER_SIGNAL M0, with M0[4:0] = ID and M0[22:16] = memberCnt. This initializes and signals at once.
- A wave listens to at most one named barrier, chosen by S_BARRIER_JOIN, and may WAIT only on it (plus the
  work-group and trap barriers). It may SIGNAL any barrier.
- All members must JOIN (or LEAVE) before the barrier can complete.
- Barrier 0 (Null) is "no barrier":
  - JOIN 0 leaves without decrementing memberCnt.
  - WAIT, INIT and SIGNAL on 0 are NOPs; ISFIRST on 0 returns SCC=0.
  - LEAVE sets the wave's barrier to 0 and returns SCC=1.
- IDs beyond the allocation are ignored, though KMcnt still decrements.

**Cluster barriers (§4.3.6.6, pp83-84)**
- IDs -3 (user) and -4 (trap). Members are work-groups: memberCnt is the number of work-groups in the cluster and
  decrements as work-groups terminate.
- Pattern: synchronize the work-group barrier, then one wave per work-group signals -3, then every wave waits on -3.
- S_BARRIER_SIGNAL* cannot set a cluster barrier's memberCnt. Outside a cluster these IDs are NOPs.
- Cluster ISFIRST writes SCC=1 only for the first work-group and leaves the others untouched. Clear SCC first; read
  it after WAIT.

## Key Concepts
- **SCOPE**: 0 = WGP (the text also calls it CU), 1 = SE, 2 = DEV, 3 = SYS.
- **CACHE_SCOPE**: the scope a cache can complete an op at. It can vary by memory pool (MTYPE in the GL2).
- **TH**: retention hint for the near (CU$/WGP$) and far (L2) caches. On RMW atomics it is three independent bits.
- **LU (load TH=3)**: last use, meaning non-temporal and dirty data is discarded on a hit.
- **WB (store TH=3)**: HT plus an override of far-cache write-rinse, so the line stays dirty.
- **NV / TAG.NV**: request and tag non-volatile flags. Fine-grain WB/INV with NV=0 skips TAG.NV=1 lines.
- **Clause-internal instruction**: legal in any clause but never as the first instruction. Counts toward the
  length.
- **KMcnt**: tracks SMEM, messages, and the SCC/SGPR returns of barrier instructions.
- **memberCnt / signalCnt**: barrier counts (7-bit readout fields). They count waves, or work-groups for cluster
  barriers, with +1 per signal.
- **barrierComplete / namedBarrierID**: per-wave sticky completion bits (work-group, trap, joined named) and the
  joined ID. Readable in STATE_PRIV; writable only in the trap handler.

## Mental Models
- Think of SCOPE as "how far the op travels before it counts". Higher scope means later STOREcnt and LOADcnt
  decrements.
- Use scope > 0 whenever another work-group, SE or the host must see the data. Use SCOPE=0 for wave-private
  spill/fill.
- Think of release as WB@scope and acquire as INV@scope. The CU$ is write-through, so WB is a NOP there. Scopes 1-2
  still go to the GL2 as an ordering fence.
- Use TH=NT (or NT_RT / RT_NT) for streamed data, HT for data you want to keep, LU on the last read, store TH=WB
  for data re-read from L2 soon, and NV=1 for read-only weights and constants.
- Think of a clause as "this wave owns the VMEM/LDS/SMEM/VALU issue port for N instructions".
- Signal early, wait late. Use a named barrier (SIGNAL M0 with ID and count) to synchronize a subset of waves, e.g.
  producer/consumer groups or CUDA bar.sync/bar.arrive.
- Use work-group S_BARRIER_SIGNAL_ISFIRST to elect one wave without LDS or memory atomics.

## Anti-patterns
- **SCOPE=0 for data another WGP reads.** It is only coherent within the WGP.
- **SMEM with scope CU reading VMEM-written data.** It is not coherent.
- **Treating TH[0] on an atomic as a cache hint.** It selects returning vs non-returning.
- **Assuming a plain store is idempotent under XNACK replay.** Clauses, misalignment, 128-bit stores and scratch
  stores over 32 bits break it (p61).
- **S_DELAY_ALU right after S_CLAUSE.** That slot declares the clause type, so place S_DELAY_ALU before S_CLAUSE.
- **SALU, branches, S_SENDMSG*, S_SLEEP*, S_SETHALT, barrier ops or TENSOR_* inside a clause.** Each raises an
  illegal-instruction exception. Hardware misses S_ENDPGM and S_SLEEP_VAR.
- **S_SLEEP or S_MONITOR_SLEEP "forever" (SIMM16[15]=1) without a prior `s_wait_xcnt 0`.** S_MONITOR_SLEEP may
  never wake (MI450 A0 and B0 bug, p67).
- **Signaling a barrier and then exiting.** The barrier can become unusable.
- **S_BARRIER_WAIT with M0.** It takes inline constants only. M0[4:0] can only address named barriers.
- **memberCnt <= the current signalCnt.** The barrier may never complete. Hardware does not reject memberCnt > 64.
- **Reading ISFIRST or LEAVE SCC before the barrier wait or KMcnt.** Future products drop the SCC return for named
  barriers.
- **S_SENDMSG_RTN (e.g. GET_REALTIME) from every wave in a loop.** It is limited to once per 20,000 cycles per wave
  if every wave on an SE does it (p72).
- **DEALLOC_VGPRS before scratch writes have completed.** All later vector ops are ignored, and it may be dropped
  as a NOP if STOREcnt is already 0.

## Reference Tables

### Microcode formats, rebuilt from the diagrams (§4.1, pp56-57)
Exact bit positions are in ch11.

| Group | Format (bits) | Encoding MSBs | Notes |
|---|---|---|---|
| SALU | SOP2 (32) | 10 | SDST7, SSRC1_8, SSRC0_8 |
| SALU | SOPK (32) | 1011 | SDST7, SIMM16 |
| SALU | SOP1 (32) | 101111101 | SDST7, SSRC0_8 |
| SALU | SOPC (32) | 101111110 | SSRC1_8, SSRC0_8 |
| SALU | SOPP (32) | 101111111 | SIMM16 |
| VALU | VOP2 (32) / VOP1 (32) / VOPC (32) | 0 / 0111111 / 0111110 | SRC0 is 9 bits, VSRC1/VDST 8 bits |
| VALU | VOP3 / VOP3SD (64) | 110101 | OP10, CM, OPSEL4 and ABS3 (VOP3) or SDST7 (VOP3SD), NEG, OMOD, SRC0-2 |
| VALU | VOP3P (64) | 11001100 | OP8, OPSEL, OPSLH, NEG_HI, NEG |
| VALU | VOP3PX2 (128) | 110011000011 | SCLOP scale prefix plus a VOP3P instruction (ch04e) |
| VALU | VOPD (64) / VOPD3 (96) | 110010 / 11001111 | dual-issue X/Y ops |
| VALU | DPP16 / DPP8 (+32) | - | ROW/BANK MASK, BC, FI, DPP CTRL / SEL0-7 |
| LDS | VDS (64) | 110110 | OFFSET0/1, DATA0/1, ADDR; no cache fields |
| SMEM | SMEM (64) | 111101 | TH, SCOPE, NV, SO, SDATA7, SBASE6, SOFFSET7, IOFFSET24 |
| VMEM | VFLAT / VSCRATCH / VGLOBAL (96) | 11101100 / 11101101 / 11101110 | NV, SADDR, TH, SCOPE, SVE, SO, IOFFSET24 |
| VMEM | VBUFFER (96) | 110001 | NV, TFE, IDX, OFF, FORMAT, TH, SCOPE, RSRC9, IOFFSET24 |
| VMEM | VIMAGE (96) | 110100 | NV, A16, D16, R128, DIM, DMASK, TFE, TH, SCOPE, RSRC9 |

Operand codes (§4.2, p59) are in ch11. The values to know:
- 124 NULL (as an SALU destination it nullifies the instruction).
- 233 DPP8, 234 DPP8FI and 250 DPP16 (SRC0 only).
- 240-248 float constants 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0, 1/(2*PI). The hex values for 1/(2*PI) are
  half 0x3118, single 0x3e22f983, double 0x3fc45f306dc9c882.
- 253 SCC, 254 Literal64, 255 Literal32, 256-511 VGPR0-255.

### SCOPE (§4.2.1, p60)
| # | Name | Meaning |
|---|---|---|
| 0 | WGP | Work-group scope: coherent among all VMEM threads in a WGP |
| 1 | SE | Shader Engine: coherent among all clients sharing an SE cache |
| 2 | DEV | Device: coherent among all threads on the same device |
| 3 | SYS | System |

### Table 19: TH for load ops (§4.2.1, p62)
| TH[2:0] | Code | Meaning |
|---|---|---|
| 0 | RT | regular temporal (default) for both near and far caches |
| 1 | NT | non-temporal (re-use not expected) for both near and far caches |
| 2 | HT | high-priority temporal (precedence over RT) for both near and far caches |
| 3 | LU | last use (non-temporal AND discard dirty if it hits) |
| 4 | NT_RT | non-temporal for near cache(s), regular for far caches |
| 5 | RT_NT | regular for near cache(s), non-temporal for far caches |
| 6 | NT_HT | non-temporal for near cache(s), high-priority temporal for far caches |
| 7 | reserved | |

### L2 prefetch TH: GLOBAL_PREFETCH_B8 with SCOPE > CU (§4.2.1, p62)
| TH[2:0] | Meaning with prefetch | TH code sent to GL2 |
|---|---|---|
| 0 | RT: speculative | 0 (RT) |
| 1 | RT: non-speculative | 1 (RT) |
| 2 | HT: speculative | 2 (HT) |
| 3 | HT: non-speculative | 3 (HT) |
| 4 | NT_RT: speculative | 4 |
| 5 | RT_NT: speculative | 5 |
| 6 | NT_HT: speculative | 6 |
| 7 | Reserved | 7 |

- **Speculative**: if the UTC-L0 translation fails, the prefetch is silently dropped (no error, no UTC-L1 request).
- **Non-speculative**: may walk the page table; an error goes to the host, not the wave.
- CU-scope prefetches, loads, stores and atomics are always non-speculative.

### Table 20: TH for store ops (§4.2.1, p62)
| TH[2:0] | Code | Meaning |
|---|---|---|
| 0 | RT | regular temporal (default) for near and far caches (default wr-rinse) |
| 1 | NT | non-temporal for near and far caches |
| 2 | HT | high-priority temporal for near and far caches (default wr-rinse) |
| 3 | WB | same as HT, but overrides wr-rinse in the far cache, forcing the line to stay dirty |
| 4 | NT_RT | non-temporal for near cache(s), regular for far caches |
| 5 | RT_NT | regular for near cache(s), non-temporal for far caches |
| 6 | NT_HT | non-temporal for near cache(s), HT for far caches |
| 7 | NT_WB | non-temporal for near cache(s), WB for far cache |

### Table 21: TH for RMW atomics (§4.2.1, p63)
| Bit | 0 | 1 |
|---|---|---|
| TH[0] | non-returning (no data returned to VGPR) | returning (pre-op value returned to VGPR) |
| TH[1] | RT: regular temporal re-use expected | NT: non-temporal, "stream" |
| TH[2] | regular: scope not deferred (TH[0]=1 atomics are never deferred) | cascading: scope deferred if TH[0]=0 |

### Table 22: WB/INV (GLOBAL_WB / _INV / _WBINV) by scope (§4.2.1, p63)
| Scope | WGP$ | L2$ |
|---|---|---|
| 0-WGP | NOP | NOP |
| 1-SE | wb/wbinv/inv | NOP |
| 2-DEV | wb/wbinv/inv | NOP |
| 3-SYS | wb/wbinv/inv | wb/wbinv/inv |

- The CU$ is not write-back, so WB is a NOP there.
- Scope 0 still returns "done".
- On MI400, scope 2 flushes the GL2 when ONE_GL2_PER_DEV==0, but not when it is 1.

### NV on an address hit (§4.2.2, p64)
| Request NV | Tag NV | Result |
|---|---|---|
| 0 | 0 | Hit |
| 0 | 1 | Miss; the re-fetched line sets Tag.NV=0 |
| 1 | 0 | Hit (tag stays NV=0) |
| 1 | 1 | Hit |

### Program control (Tables 23-26, §4.3.2, pp66-69; selected)
| Instruction | Semantics |
|---|---|
| S_ENDPGM | Ends the wave after all outstanding instructions complete. |
| S_TRAP | TrapID = SIMM16[3:0] (0 reserved). {TTMP1,TTMP0} = {TrapID, 0s, PC[56:0]}; PC = TBA. |
| S_SETHALT | SIMM16[0]: 1 = halt, 0 = resume. SIMM16[2]: 1 = FATAL_HALT, 0 = HALT. Users may set HALT only. BUG: setting FATAL_HALT may issue one more instruction. |
| S_NOP | Repeat SIMM16[6:0] times [1..128]. |
| S_SLEEP / S_SLEEP_VAR | About 64*SIMM16[6:0] or 64*SGPR[6:0] clocks. SIMM16[15]=1 sleeps forever and needs `s_wait_xcnt 0` first. |
| S_MONITOR_SLEEP (new) | Same, or until a LOAD_MONITOR wakeup. BUG (MI450 A0 and B0): forever without s_wait_xcnt may never wake. |
| S_WAKEUP | Wakes the work-group's sleeping waves. A wave that is not asleep gets a one-sleep skip credit. KMcnt==0 does not prove delivery. |
| S_SETPRIO | USER_PRIO (2 bits). Priority = {MIN(3, SysPrio+UserPrio), WaveAge[3:0]}. |
| S_SETPRIO_INC_WG (new) | Add SIMM16[1:0] to UserPrio of every wave of this work-group on this SIMD. |
| S_CLAUSE | Length SIMM16[5:0]+1. SIMM16[11:8] = break every N (deprecated). |
| S_ICACHE_INV | Invalidate the WGP I$ and flush the wave's instruction buffer. |
| S_SET_INST_PREFETCH_DISTANCE | Deprecated, no effect; hardwired to 3. |
| S_ROUND_MODE / S_DENORM_MODE | Set from SIMM16[3:0]. |

### Clause legality (§4.3.3, p70)
| ILLEGAL within a clause | LEGAL within a clause of any type, but not as the first instruction |
|---|---|
| Instructions of a different type than the clause type | S_DELAY_ALU (legal but pointless) |
| S_CLAUSE | S_NOP |
| S_ENDPGM | S_SETPRIO* |
| SALU | S_VERSION |
| Branch/Jump | S_SINGLEUSE_VDST |
| S_SENDMSG* | S_WAIT_*CNT, S_WAIT_IDLE |
| S_SLEEP, S_SLEEP_VAR | S_WAIT_ALU |
| S_SETHALT | S_ICACHE_INV |
| S_BARRIER_* (all barrier ops) | S_SET_VGPR_MSB |
| S_GET_BARRIER_STATE | |
| TENSOR_* (changed text) | |

S_TRAP is legal anywhere in a clause, even first, and ends the clause.

### Messages (Tables 27-28, §4.3.4, pp71-72)
| Message | Code | Notes |
|---|---|---|
| INTERRUPT | 0x01 | M0[23:0] = user data, plus wave/WGP IDs |
| DEALLOC_VGPRS | 0x03 | Free VGPRs and scratch before S_ENDPGM. Waits for all counters except STOREcnt. |
| RTN_GET_DOORBELL | 0x80 | Doorbell ID (0x0bad when invalid) |
| RTN_GET_TMA / RTN_GET_TBA | 0x82 / 0x85 | Trap memory / base address, [31:0] or [63:0] |
| RTN_GET_REALTIME | 0x83 | REFCLK counter, [31:0] or [63:0] |
| RTN_SAVE_WAVE | 0x84 | Trap handler only; returns to EXEC |
| RTN_GET_TBA_TO_PC | 0x86 | Hardware only |
| RTN_GET_SE_HW_ID (new) | 0x87 | data[3:0] = SE_ID, data[19:16] = Virtual_XCC_ID |
| RTN_GET_CLUSTER_BARRIER_STATE (new) | 0x88 | { 0, signalCnt[6:0], 5'b0, memberCnt[6:0], 3'b0, valid } |
| RTN_SAVE_WAVE_HAS_TDM (new) | 0x98 | CWSR with outstanding TDM ops |
| RTN_ILLEGAL_MSG | 0xFF | returns 0 |

Codes 0x102-0x10A are hardware-only (Table 29) and must not be sent by shaders.

### Table 30: Branches (§4.3.5, p73)
| Instruction | Effect |
|---|---|
| S_BRANCH | PC = PC_next + SIMM16*4 |
| S_CBRANCH_{SCC1, SCC0, VCCZ, VCCNZ, EXECZ, EXECNZ} | conditional form of the same |
| S_SETPC_B64 / S_SWAPPC_B64 / S_GETPC_B64 | PC = SGPR pair / swap PC_next with an SGPR pair / SGPR pair = PC_next |
| S_ADD_PC_I64 | PC = PC_next + Literal64 (or a sign-extended literal32); 2 LSBs ignored. Use for long branches. |

### Table 31: Barrier IDs (§4.3.6.3, p76)
| Bar# | Barrier | Use |
|---|---|---|
| -4 | Cluster Trap Barrier (new) | trap handler, whole cluster |
| -3 | Cluster User Barrier (new) | all work-groups of a cluster |
| -2 | Work-group Trap Barrier | trap handler, all waves of the work-group |
| -1 | Work-group barrier | all waves of a work-group |
| 0 | Named Barrier Null | "not a barrier" |
| 1-16 | Work-group named barrier | allocated at dispatch; numNamedBars = 0..16 |

User signals or waits on -2 or -4 are ignored.

### Table 32: Barrier instructions (§4.3.6.3, pp77-79, condensed)
| Instruction | Bar# from | Effect | Return |
|---|---|---|---|
| S_BARRIER_SIGNAL | inline const or M0[4:0] | signalCnt++. With M0 as the source, Bar# > 0 and M0[22:16] != 0, first sets memberCnt. | - |
| S_BARRIER_SIGNAL_ISFIRST | same | as SIGNAL, plus SCC = (signalCnt was 0) | SCC via KMcnt (work-groups) |
| S_BARRIER_WAIT | inline const only | waits for and clears barrierComplete. Any Bar# >= 0 waits on the joined named barrier (NOP if none). 1 cycle if already complete. Interruptible. | - |
| S_GET_BARRIER_STATE | inline const or M0[4:0] | SDST = { 5'b0, NBC[2:0], 1'b0, signalCnt[6:0], 5'b0, memberCnt[6:0], 3'b0, valid }, NBC = numNamedBars/4. Returns 0 when out of bounds. | KMcnt |
| S_BARRIER_INIT | inline const or M0[4:0]; MC = M0[22:16] | named only: signalCnt = 0; memberCnt = MC if MC != 0 | - |
| S_BARRIER_JOIN | inline const or M0[4:0] | clears namedBarComplete; namedBarID = Bar# (outside 1-16 becomes 0) | - |
| S_BARRIER_LEAVE | - | memberCnt-- on the joined barrier (may complete it); namedBarID = 0 | SCC = last to leave, via KMcnt |
| S_WAKEUP_BARRIER | M0[4:0] or inline const | S_WAKEUP for waves waiting on that named barrier; does not release S_BARRIER_WAIT | - |

### Cluster barrier state (Tables 33-34, §4.3.6.6, p83)
| State | Size | Description |
|---|---|---|
| Barrier Valid | 1 | all waves launched; the barrier can complete |
| Member Count | 5 | work-groups in the cluster; decrements when a work-group terminates |
| Signal Count / Trap Signal Count | 5 / 5 | work-groups that have signaled; reset on completion and at launch |
| Cluster (Trap) Barrier Done, per wave | 1 + 1 | the wave may pass S_BARRIER_WAIT -3 / -4 (in STATE_PRIV) |

### CUDA translation (§4.3.6.5.3, pp81-82)
| CUDA | AMD |
|---|---|
| BAR.SYNC A, B | S_BARRIER_JOIN A; S_BARRIER_SIGNAL M0 (M0 holds count B and ID A); S_BARRIER_WAIT |
| BAR.ARRIVE A, B | S_BARRIER_SIGNAL A |

CUDA counts threads; AMD counts waves.

## Code Examples
S_DELAY_ALU before a clause (§4.3.3, p70):
```
S_DELAY_ALU // must not come immediately after S_CLAUSE - that inst declares clause type
S_CLAUSE
<first instruction in clause>
```

In-band data embedding (§4.3.2.1, p69):
```
S_MOVK_I32 NULL, SIMM16      // 16 bits of arbitrary data
S_MOV_B32  NULL, LITERAL     // 32 bits of arbitrary data
S_MOV_B32  NULL, LITERAL64   // 64 bits of arbitrary data
```

Barrier pseudo-code, verbatim (Table 32, pp77-79):
```
// S_BARRIER_SIGNAL
if (!INWG || ((Bar# in [-2, -4]) && !PRIV) || Bar#==0 || Bar# >= numNamedBars) {
    return;
} else if (!InCluster && (barrierNumber in [-3,-4] ) ) {
    return;  // do nothing
} else {
    if ("source is M0" && M0[22:16] !=0 && Bar# > 0) {
        bar[Bar#].memberCnt = M0[22:16] {
    }
    bar[Bar#].signalCnt++
    < check for barrier complete >
}

// S_BARRIER_WAIT
if (NamedBarID == 0 && Bar# >= 0) return;  // do nothing; do not wait
else while (!barrierComplete[Bar#]>=0 ? "named" : bar#==-1 ? workgroup : trap]) {
}
barrierComplete[Bar#]>=0 ? "named" : bar#==0 ? workgroup : trap] = 0

// S_BARRIER_JOIN
wave.namedBarComplete = 0   // clear any old/stale barrierComplete notifications
wave.namedBarID = Bar#[4:0] // set wave's named barrier ID

// S_BARRIER_LEAVE
if ((!INWG && Bar# in [-2..16]) || (!InCluster && Bar# >= 32)) { return SCC=0; }
else if (NamedBarID in [0,32] )  return SCC=1;  // write SCC, no other action
else if (NamedBarID > numNamedBars) {
    wave.namedBarID = 0;
    return SCC=0;
} else if (NamedBarID > 0) {
    bar.[NamedBarID].memberCnt --
    < check for barrier complete >
}
SCC = (memberCnt==0)    // Uses KMcnt to track completion (inc/dec by 1)
wave.namedBarID = 0     // not joined to any named barrier
```

Trap-handler barrier context save and restore (§4.3.6.5, p80):
```
SaveContext:
    s_barrier_signal  trapBarrier   // Signal and wait on the trap barrier
    s_barrier_wait    trapBarrier   // wait for all waves in workgroup to arrive in trap handler
    save SCC bit                    // save user's SCC bit in case it issued s_barrier_signal_isfirst
    s_barrier_signal_isfirst        // barrier again if the trap handler wants to use 'isFirst'
    s_barrier_wait                  // SCC now has the trap's "is-first"
    save wave's user barrier state  // barrierComplete
    s_get_barrier_state             // Read barrier count value. repeat for each barrier unit
    s_wait_kmcnt 0
    save barrier unit state

Restore Context:
    < restore wave's private state from memory >
    s_barrier_signal  TrapBarrier
    s_barrier_wait     TrapBarrier      // all waves must wait here before restoring barrier
    if (wave state == barrierComplete)
        restore barrierComplete bits via S_SETREG
    if (this wave is the one responsible for restoring barrier-unit state)
        s_barrier_signal  bar1, count   // repeat for each barrier except trap-barrier
    s_barrier_signal  TrapBarrier
    s_barrier_wait     TrapBarrier      // all waves must wait here before returning to user-shader
                                        // without this, a user wave may falsely get "isFirst" from signal
    S_RFE   // return to user shader, all shared barrier state has been restored
```
- Named barriers: restore memberCnt (S_BARRIER_INIT) before replaying the signals.
- Clusters (§4.3.6.6.1, p84):
  1. Work-group trap-barrier ISFIRST elects one wave per work-group.
  2. Those waves signal the cluster trap barrier with ISFIRST, and its winner saves the cluster state.
  3. On restore, synchronize on the cluster trap barrier before and after one wave replays the user cluster
     barrier's signals.
  4. Waves may come back on a different CU.

## Key Takeaways
1. SCOPE decides where an operation completes, and so when STOREcnt and LOADcnt decrement. Use the smallest scope
   that covers every consumer.
2. TH differs by op: loads (LU=3), stores (WB=3, NT_WB=7) and RMW atomics (bit0 = return, bit1 = NT,
   bit2 = cascade). SMEM has a 2-bit TH.
3. NV=1 shields constant data from fine-grain WB/INV. Mixed NV references demote a line to NV=0.
4. A clause has a single type, set by its first instruction. SALU, branches, messages, sleep, barriers and TENSOR_*
   are illegal inside one; S_DELAY_ALU goes before S_CLAUSE.
5. Barriers are SIGNAL then WAIT (inline-constant ID). Named barriers need memberCnt set (INIT, or SIGNAL with
   M0[22:16]) and a JOIN before WAIT. Cluster barriers are -3 and -4.
6. ISFIRST and LEAVE SCC, S_GET_BARRIER_STATE and S_SENDMSG_RTN complete via KMcnt. Wait before reading the
   result.

## Connects To
- ch04b-dependencies-and-scheduling.md: wait counters, XCNT, S_DELAY_ALU, S_SINGLEUSE_VDST in clauses.
- ch02-shader-concepts.md: work-groups, clusters, memory ordering.
- ch03-wave-state.md: STATE_PRIV barrier bits, MODE.FLAT_SCRATCH_IS_NV.
- ch04c-salu-and-smem.md: SMEM SCOPE/TH/NV.
- ch04g-global-flat-async.md: GLOBAL_PREFETCH, GLOBAL_INV/WB, async ops, DS_ATOMIC_ASYNC_BARRIER_ARRIVE.
- ch04h-tdm-and-float-atomics.md: TENSOR_* ops.
- ch06-traps-and-exceptions.md: CWSR, the trap barrier, XNACK replay.
- ch11-microcode-formats.md: field bit positions and operand codes.

## Source notes
- Rebuilt from page images: the format diagrams (PDF 65-66, image only), and checked against images TH Tables
  19-22, the clause legality table, the operand table, Tables 31-32 and Tables 33-34.
- Clause length is inconsistent (p68): "SIMM16[5:0] must be 1-32" gives 2-33 instructions, but the same cell says
  2-63.
- Clause types (p69): "Non-Flat (load, store, atomic)" is listed as one type, yet the hardware note requires loads,
  stores and atomics in separate clauses. A texture-team note warns that a read after a pending store in one clause
  can deadlock.
- Scope 0 is named "WGP" in the table but "CU" in the text.
- Barrier pseudo-code:
  - SIGNAL checks `Bar# >= numNamedBars` while ISFIRST and INIT check `>`.
  - WAIT uses `bar#==-1` in one line and `bar#==0` in the other.
  - LEAVE refers to IDs `32` and `>= 32`, which are not in Table 31.
  - The ISFIRST text says work-groups get SCC 0 or 1 per wave, while the code comment says "Work-groups: return 0
    for all is_first".
- Cluster barrier counts are 5-bit in Table 33 but read out as 7-bit fields.
- Message code fields: S_SENDMSG says "SIMM[9:0]" while Table 27 says SIMM16[7:0]. Table 28 is headed SIMM16 even
  though RTN codes are in SSRC0. Table 29's "Reserved 0x8F-0xFF" overlaps the RTN codes.
- Changed or new text (red): TENSOR_* illegal in clauses; Literal constant64; S_MONITOR_SLEEP; S_SETPRIO_INC_WG;
  RTN 0x87, 0x88 and 0x98; cluster barrier IDs; the S_GET_BARRIER_STATE layout; ISFIRST (named) and LEAVE SCC
  returns are "removed in future products".
- Bugs: S_MONITOR_SLEEP forever without s_wait_xcnt (A0 and B0); S_SETHALT FATAL_HALT issues one extra
  instruction; S_SETHALT simm16[2]==1 is "IGNORED" on GFX13.
- Tool observation (ROCm LLVM 24.0.0git, gfx1250), not from the guide: `s_barrier_signal_isfirst -3` is rejected,
  while `s_barrier_signal -3` and `s_barrier_wait -3` assemble.
