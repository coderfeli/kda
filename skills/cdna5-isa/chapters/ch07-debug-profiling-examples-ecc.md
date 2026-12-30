# Chapters 7-10: Debugging, Profiling, Programming Examples, ECC
*Guide sections 7-10.1.6, printed pp 273-290.*

## Core Idea
Chapters 7-8 are mostly host and debugger mechanics (GRBM register access, SQ_CMD, interrupts, SPI debug config, perf counters, thread
trace). What a kernel writer needs: the debug modes that make faults precise, the list of what is an **illegal instruction** versus what
is **silently turned into S_NOP**, the TTMP registers that hold workgroup/cluster IDs, latency monitoring with `S_INCPERFLEVEL` /
`S_DECPERFLEVEL`, two worked examples (cache-invalidation race, waterfall loop), and **ECC rules**: on MI450 ECC is always on, so sub-dword
loads zero-fill the rest of the VGPR and VALU ops that write 16 bits or less run at half rate.

## Frameworks Introduced
**Precise-exception debug modes (§7.2.6, pp278-279)**: SH_DEBUG bits SINGLE_ALU_OP (after each VALU/SALU wait, effectively
`VAvdst==0 && SAdst==0`), SINGLE_MEM_OP (after each SMEM, LDS, texture/buffer/flat op wait `s_wait_{LOAD,STORE,ASYNC,TENSOR,DS,KM}cnt==0`,
plus XCNT==0 before each instruction), RETRY_DEBUG (force single-group XNACK replay), XCNT_DEBUG (wait XCNT==0 before every instruction).
The saved trap PC is then the instruction after the faulting one; address watch is precise only under SINGLE_MEM_OP. Use when a MEMVIOL
or ALU exception must be pinned to one instruction; expect a large slowdown ("reduced performance mode").

**Signal priority (§7.1.3, pp276-277)**: KILL first; PRIV=1 defers TrapAfterInst, halt and traps; a wave at S_ENDPGM ignores all but
HALT; traps beat HALT. Traps break out of waits and sleeps and the wait re-executes after S_RFE (detail in ch06).

**Illegal-instruction detection (§7.7, pp282-285)**: sets the wave's illegal-instruction bit, then traps (handler present) or interrupts
and halts; the wave cannot resume. Reported a few cycles after issue, so the PC may be a few instructions past it. Always illegal: undefined
opcode/encoding, the all-zero word, 0xFFFFFFFF, 0xDEADBEEF, S_CODE_END. An instruction skipped because EXEC==0 might not be flagged, but
encoding checks ignore EXEC. **Operand combinations are generally not checked** (bad operands misbehave silently), except: WMMA with a
non-VGPR src0/src1 or non-VGPR-non-inline src2; block 16 & 32 converts with disallowed inline constants; `v_nop_power` with an illegal source.

**Latency monitoring (§8.1, p286)**: one perf counter counts waves entering a code region; a level counter is incremented on entry
(`S_INCPERFLEVEL`) and decremented on exit (`S_DECPERFLEVEL`) and the counter reports its sum over time. Average latency = level-sum /
entry-count (derived, Little's law). The level is selected by SIMM16[3:0] (§4.3.2, p68). MODE.DISABLE_PERF=1 (MODE bit 27, p40) excludes
a stretch of the wave from wave-specific counting; initial value from SPI_SHADER_PGM_RSRC1.disable_perf (p286).

**ECC data handling (§10-10.1.6, pp289-290)**: MI450 ECC-protects SGPRs, VGPRs, LDS and cache data, always on (also §1, p1), so VGPRs
are written only as full DWORDs: every memory load writes the full VGPR with zeros in bits that got no data (table below), and VALU
instructions writing 16 bits or less become read-modify-write (hardware inserts internal V_MOV_PRSV_B32) and run at **half rate**.
Consuming poison data sets STATUS.FATAL_HALT and STATE_PRIV.POISON_ERR and halts the wave without a trap; the wave can be killed
(VMID reset) but not context-switched; MI450 reports to RLC instead of a wave interrupt as on MI300 (p289).

## Key Concepts
- **Host debug interface** (§7.1-7.5, pp273-281): SQ_CMD (Table 87: Halt, Resume, FatalHalt, Kill, TrapAfterInst, Host Trap, SetSYSprio, SingleStep), SQ_IND_* register access to halted waves, SPI_GDBG_* launch modes; debugger-only.
- **Wave interrupts** (p280): S_SENDMSG interrupt carries M0[23:0]; illegal instruction reports Error_type=1, MEMVIOL (and xnack-error) Error_type=2.
- **Perf snapshot**: stochastic sampling picks one wave per SIMD at an interval and sends it to the trap handler with PC and stall reason (p286).
- **Thread trace**: instruction tracing on one WGP per SE at a time; wave start/end on all WGPs (p286). Trap on wave start/end is set via COMPUTE_PGM_RSRC (p278).

## Mental Models
- Think of every sub-dword VGPR write on MI450 as a full-DWORD write: loads zero the other half, VALU pays a read-modify-write. Pack two 16-bit values with one 32-bit op (e.g. a packed or permute instruction) rather than two half-writes (derived).
- Think of "converted to S_NOP" as a silent bug: the instruction issues, does nothing, and nothing is reported.
- Use the waterfall loop whenever a value that must be uniform (SGPR index, descriptor, scalar operand) differs per lane.

## Anti-patterns
- **Two D16 / D16_HI loads into one VGPR to pack halves**: with ECC each load zeros the other half (pp289-290).
- **Hot loops of 16-bit VALU ops writing half VGPRs**: half rate under ECC (p290).
- **Invalidating the scalar cache before an outstanding vector store completes**: another wave can refetch stale data (§9.1, p287).
- **Raw words 0x00000000, 0xFFFFFFFF, 0xDEADBEEF or S_CODE_END in the executed instruction stream**: illegal instruction (p283).
- **Barrier and prefetch instructions where they do not apply**: silently S_NOP (table below), e.g. `S_BARRIER_INIT/JOIN/LEAVE` or S_WAKEUP outside a multi-wave workgroup, cluster barriers outside a cluster, `s_prefetch*` with scalar_prefetch_en==0. Lock instructions outside WGP takeover mode are illegal instead.
- **`s_barrier_signal_isfirst` on a cluster user barrier in user code**: illegal when PRIV=0 (arch-bug workaround) (p284).

## Reference Tables
**Illegal vs converted to S_NOP** (§7.7, pp283-285; rows checked against page image p284). InWG = in a workgroup of more than one wave;
WGPTO = WGP takeover mode (implies InWG); DVGPR = dynamic VGPR mode. Excludes cases with GPRs or addresses out of range; graphics-only SendMsg rows and internal-only `*_regrd/_regwr` ops (illegal) omitted.

| Instruction | Illegal? (when) | Converted to S_NOP? (when) | Other handling / notes |
|---|---|---|---|
| S_TRAP 1-15 | n/a | n/a | unsupported in trap handler, may restart it |
| S_TRAP 0 | Yes | No | |
| S_TRY_LOCK, S_UNLOCK, S_GET_LOCK_STATE | NotWGPTO | No | |
| S_WAKEUP_BARRIER; S_BARRIER_INIT, S_BARRIER_JOIN, S_BARRIER_LEAVE; S_WAKEUP | No | NotInWG | |
| Barrier Init, Signal*: illegal barrier#, or trap-barrier when PRIV=0 | No | Yes | |
| S_ALLOC_VGPR bad values | No | No | bad values silently corrected |
| Undefined opcode or encoding | Yes | No | |
| SendMsg DeallocVgprs | No | No | DVGPR or WGPTO: no action, tolerated |
| SendMsg illegal code | No | No | does nothing (MSG_ILLEGAL) |
| SendMsg_rtn illegal code | No | No | returns data=0 (MSG_RTN_ILLEGAL) |
| Clause violations | Yes | No | s_clause inside clause; illegal inst type in clause; first inst of clause or subgroup is INTERNAL type; clause of one instruction; mixed types; starts with s_nop, etc. |
| Global ALU / Permute | No | NotWGPTO | |
| S_PREFETCH* | No | scalar_prefetch_en==0 | |
| S_SETREG to priv reg | No | PRIV=0 | |
| S_GETREG / S_SETREG to illegal register number | No | Yes | |
| s_barrier_signal_isfirst + cluster user barrier | Priv=0 | n/a | arch-bug workaround (SCC return not tracked); fix planned for Arcadia or MI430 |
| s_setreg DVGPR_ALLOC | No | !(WGPTO && DVGPR) | |
| s_setreg GPR_ALLOC / LDS_ALLOC | No | NotWGPTO | GPR_ALLOC harmless if (wgpto & dvgpr) |
| Cluster barriers (S_BARRIER_SIGNAL, _SIGNAL_ISFIRST, _WAIT); S_SENDMSG_RTN CLUSTER_BARRIER_STATE | No | !InCluster | |
| WMMA | Wave64 | No | |
| S_SET_VGPR_MSB | DVgpr | No | |
| DPP | inst not allowed to use this DPP | No | any instruction forbidden from DPP, or from DPP_ROW_SHARE, that uses it |

**TTMPs initialized for compute waves** (Table 89, §7.6, p282; checked against page image). Readable by user code, writable only by the
trap handler; loaded for all CS waves, not only in debug mode.

| TTMP | Compute waves |
|---|---|
| 0,1 | PC of instruction at trap |
| 6 | { flat_NWG[3:0], nwg_z[3:0], nwg_y[3:0], nwg_x[3:0], wg_z[3:0], wg_y[3:0], wg_x[3:0] } |
| 7 | Grid_{Z[15:0], Y[15:0]} (if GridYZvalid) |
| 8 | { DebugMark[0], GridYZvalid[0], waveIDinGroup[4:0], dispatchIndex[24:0] } |
| 9 | GridX[31:0] |
| 2-5, 10-15 | not initialized |

With clusters, wg/nwg are the workgroup-in-cluster ID and workgroups per cluster, and Grid_XYZ is the cluster ID (p282).
dispatchIndex is the AQL packet index (0..2^25-1) (p282).

**Load results with and without ECC** (§10.1.2-10.1.5, p290). MI450: ECC present.

| Load | ECC not present | ECC present |
|---|---|---|
| One 16-bit element (buffer) | writes that half, other bits unchanged | full 32 bits, other bits zero |
| Three 16-bit elements (buffer) | first VGPR full, low half of second; upper bits unchanged | full VGPRs, undefined bits zero |
| 8/16-bit loads from global memory | | full 32 bits, zeros in the other bits |
| Flat/global/scratch D16, D16_HI | lower / upper 16 bits only (§4.9) | full 32 bits, unused portion zero |
| 8/16-bit global-to-LDS load | | zero stored to the other bits of the LDS DWORD |
| LDS 16-bit indexed store / atomic | | other 16 bits preserved, no slowdown |

## Code Examples
Doorbell ID (§7.8, p285). Returns DoorBellOffset[13:2] (32-bit) or {0, DoorBellOffset[13:3]} (64-bit).
```
S_SENDMSG_RTN_B32 S4,*GET_DOORBELL*   // HW fills in: { me_id[1:0], pipe_id[1:0], queue_id[2:0] }
S_WAIT_KMcnt <= 0                     // {52'b0, DoorBellOffset[13:2]} is now in S4
```
Cache invalidation race (§9.1, p287). Looks valid for one thread, fails with many: the scalar-cache invalidate can run before the
vector write lands, and another wave can refill the cache with old data in between.
```
Scalar_read AddrN
Vmem_write AddrN
Dcache_invalidate
Waitcnt == 0
Scalar_read AddrN
```
Fix per the guide: a "waitcnt 0" after the vmem write and before the invalidate. On gfx1250 (derived): wait for the store
(`s_wait_storecnt 0`) before `S_DCACHE_INV` (§4.5.1.4, p109).

ALU waterfall (§9.2, pp287-288). Lanes with equal index run together; one pass per unique value. Example from p287: 14 shown lane values
`0 3 3 4 0 0 4 5 12 5 7 7 8 3` take 7 passes (0; 3; 4; 5; 12; 7; 8). Guide code, verbatim:
```
// V0 holds the index value per lane
S_MOV_B64 S2, EXEC // save exec for restore at the end
S_MOV_B64 S4, EXEC // exec mask of remaining (unprocessed) threads

Loop:
    V_READFIRSTLANE S0, V0    // get the index value from the first active lane
    V_CMPX_EQ S0, V0          // find all other lanes with the same index value.
    <OP>                  // do the operation using the current EXEC mask. S0 holds the index.
    S_AND_NOT2_WREXEC_B64 S4, S4, EXEC // mask out thread that were just executed
                                       // S4 = S4 & !EXEC
                                       // EXEC = S4 (exec = mask of remaining threads)
    S_CBRANCH_EXECNZ Loop // repeat until EXEC==0
S_MOV_B64 EXEC, S2 // restore the original exec mask
```
For 64-bit indices add another `v_readfirstlane S5` / `v_cmpx_eq_u32 S5` pair (p288). gfx1250 wave32 form (derived; mnemonics from
§4.4.7 p103 and the opcode list; `S_AND_NOT1_WREXEC_B32` computes `EXEC = D = S0 & ~EXEC`):
```
s_mov_b32 s2, exec_lo
s_mov_b32 s4, exec_lo
Loop:
    v_readfirstlane_b32 s0, v0
    v_cmpx_eq_u32 s0, v0
    <op>
    s_and_not1_wrexec_b32 s4, s4
    s_cbranch_execnz Loop
s_mov_b32 exec_lo, s2
```

## Key Takeaways
- MI450 ECC is always on: sub-dword loads (incl. D16/D16_HI) zero the rest of the VGPR, and VALU writes of 16 bits or less run at half rate (pp289-290).
- Many misuse cases are silent S_NOPs (barriers outside a workgroup, S_SETREG to privileged registers, bad S_GETREG/S_SETREG numbers, s_prefetch disabled); true illegal instructions trap or halt and the wave cannot resume (pp282-285).
- Use SINGLE_MEM_OP / SINGLE_ALU_OP to make faults precise; TTMP6-9 give workgroup, cluster and dispatch IDs readable from the shader (pp278, 282).
- Order a vector store before a scalar-cache invalidate (wait for the store) and use a waterfall loop for per-lane values that must be uniform (p287).

## Connects To
- ch06-traps-and-exceptions.md: exception flags, MEMVIOL, XNACK, trap entry.
- ch04a-formats-flow-control-barriers.md: clauses, s_sendmsg/s_sendmsg_rtn, barriers, S_INCPERFLEVEL.
- ch04c-salu-and-smem.md: S_DCACHE_INV, WREXEC/SAVEEXEC ops used in the waterfall.
- ch04d-valu.md: 16-bit VALU ops and DPP restrictions affected by ECC and illegal-DPP checks.
- ch04e-wmma.md: WMMA operand rules (illegal-instruction checks).
- ch04f-lds-and-buffer.md, ch04g-global-flat-async.md: D16 loads whose ECC behavior is here.
- ch03-wave-state.md: MODE.DISABLE_PERF, STATUS, STATE_PRIV fields; CS SGPR/TTMP init.
- ch05-shader-performance.md: other rate and stall rules.

## Source notes
- Rebuilt from page images: waterfall pass table (p287), illegal-instruction table (p284), Table 89 (p282).
- p286 says "When disable_perf==0, no wave-specific events are counted"; MODE.DISABLE_PERF (p40) is "1 = temporarily disable", so p286 is inverted.
- Waterfall code uses `S_MOV_B64 ... EXEC` and `S_AND_NOT2_WREXEC_B64` (3 operands); MI400 is wave32-only and the opcode list has only `S_AND_NOT{0,1}_WREXEC_B{32,64}` (SOP1). The wave32 form above is derived.
- p287 waterfall table header says 32 lanes but shows 14 values.
- §7.9 GET_DRAW_ID is not in the S_SENDMSG_RTN message table (Table 28, p72); RTN_GET_DOORBELL returns 0x0bad for ME0 or invalid pipe/queue (p72).
- p277 lists "s_wait_swcnt", which is not a gfx1250 instruction name.
- §7.2.6 puts SINGLE_ALU_OP/SINGLE_MEM_OP/RETRY_DEBUG/XCNT_DEBUG in SH_DEBUG ("two register mode bits", lists four); §6.9.1 (p253) puts SINGLE_MEMOP in SQ_DEBUG and RETRY_DEBUG/XCNT_DEBUG in SH_MEM_CONFIG.
- Table 89 TTMP6 row and the cluster note are highlighted in red on p282; p267 gives a different TTMP8 layout (InCluster).
- Omitted as debugger/host-only: SQ_IND_INDEX register map (pp274-275), host register-read rules (pp275-276), IH packet format (pp279-281), SPI_GDBG_* (p281).
