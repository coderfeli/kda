# Chapter 6: Traps and Exceptions
*Guide sections 6-6.11, printed pp 240-272.*

## Core Idea
Kernel writers meet this chapter in three places. (1) **What faults and what only sets a flag**: MEMVIOL, XNACK-error and illegal
instructions stop the wave; ALU exceptions, buffer OOB and LOD clamp only set sticky flags unless a trap is enabled. (2) **XNACK replay**:
with retry enabled, memory instructions issue in *groups* that hardware may re-execute, so some register reuse inside a group is
illegal, and hardware adds implicit `S_WAIT_XCNT` stalls. (3) **Trap entry waits for idle**, except TENSORcnt. Trap-handler, host-trap
and context-switch internals (§6.3, 6.6, 6.10-6.11) are summarized only where they constrain user code.

## Frameworks Introduced
**Record vs trap (§6.1-6.2, pp241-243)**: EXCP_FLAG bits are set on every exception regardless of TRAP_CTRL. A trap is taken only if the
TRAP_CTRL bit is set (or the exception is non-maskable) and STATUS.TRAP_EN=1 (from TBA[63]). Enabling TRAP_CTRL with a flag already set
does not trap (p248). With no trap handler: ALU exceptions and host traps are ignored, S_TRAP acts as `s_nop`; MEMVIOL, XNACK-error and
illegal instruction send an interrupt and FATAL_HALT the wave, recoverable only by host kill / VMID reset (p243).

**Imprecise reporting (§6.2.3-6.2.4, p246)**: memory and ALU exceptions (incl. address watch, MEMVIOL) are reported late; TTMP0/1 holds the
PC current when the error arrived, possibly many instructions past the culprit. Precise only under SINGLE_ALU_OP / SINGLE_MEM_OP (ch07).
S_TRAP saves its own PC (handler adds 4); wave-end trap saves the S_ENDPGM PC; a branch that MEMVIOLs reports the branch target (p242).

**Trap entry (§6.2.1, p243)**: wait idle (`s_wait_<all>_cnt 0` but **not** TENSORcnt, and not an in-flight `s_wait_tensorcnt`), then
`{TTMP1,TTMP0} = {TrapID[3:0], zeros, PC[56:0]}`, PRIV=1, jump to TBA. A trap breaks out of `s_wait_idle`, `s_wait_tensorcnt`,
`s_barrier_wait`, `s_wait_event` and sleeps; the wait re-executes after S_RFE (§7.1.3, p277).

**Group replayability (§6.9.4, pp256-257)**: a GROUP is a run of consecutive memory instructions of one kind (VMEM or SMEM); any other
instruction (incl. `s_nop`, `s_wait_*cnt`) ends it. Hardware issues the group, then waits XCNT==0 at its end. Groups, not clauses, matter.
VMEM replay restarts at the failing instruction (failed lanes via XNACK_MASK, later ones via EXEC); SMEM replays the whole group. No SMEM,
VMEM-Flat or block-load instruction may overwrite a source of another instruction in its group. Replay sleeps ~1000 clocks (p261).

**Implicit XCNT waits (§6.9.1 p253, §6.9.7 p262, §6.9.7.2 p265)**: any `s_wait_*cnt N` on a memory counter also waits XCNT<=N. On
MI450 the UTC-L0 sits after the cache, so VMEM data and "done" can return before XACK/XNACK-error (data then invalid); S_WAIT_ASYNCCNT,
S_WAIT_IDLE, S_WAIT_STORECNT, S_WAIT_STORECNT_DSCNT, trap entry and wave end therefore also wait XCNT. Single-group mode inserts
`S_WAIT_XCNT 0` between VMEM, SMEM and "other"; multi-group mode only at VMEM/SMEM switches (TDM and LDS count as VMEM). In replay modes
hardware also drains XCNT and any replay before S_ENDPGM, trap entry, S_GETREG/S_SETREG, S_SET_VGPR_MSB, `s_sendmsg*`, S_BARRIER_WAIT,
S_BARRIER_SIGNAL/_ISFIRST and **any PC change** (jump, branch, call, setpc, add_pc) (p265).

## Key Concepts
- **TTMP0-15**: trap-temp SGPRs, writable only with PRIV=1, readable by user code (pp240-241); CS waves get IDs in TTMP6-9 (ch07, Table 89).
- **EXCP_FLAG_USER**: user-writable sticky flags alu_invalid, alu_float_div0, alu_int_div0, alu_input_denorm, alu_overflow, alu_underflow, alu_inexact, plus buffer_oob and LOD_clamped (never trap). Writing an enabled flag with S_SETREG_B32 traps (pp241, 245).
- **EXCP_FLAG_PRIV**: memviol, xnack_error, illegal_inst, save_context, host_trap, wave_start/end, trap_after_inst, perf_snapshot, addr_watch[4], first_memviol_source (0=InstCache, 1=SMEM, 2=LDS, 3=Tex) (pp241, 250).
- **S_GETREG_B32 / S_SETREG**: each has an implicit wait-idle before executing (p241).
- **XNACK-retry / XNACK-error**: translation miss to replay vs fatal failure (unmapped page, permissions); VMEM = flat, global, scratch, buffer, async, not LDS or TDM (p252).
- **XCNT**: memory ops issued but not yet XACK/XNACK'd; in-order for VMEM, out of order for SMEM (p257).
- **REPLAY_MODE (MODE)**: 0 = single-group (wave-start value), 1 = multi-group; change only before the first SMEM/VMEM or right after S_WAIT_IDLE (pp254, 257).
- **Block load**: one XACK/XNACK for the whole op, replays entirely (p261). **Transpose load**: replays all lanes, ignoring XNACK_MASK (p261).

## Mental Models
- Treat every memory op's address/data source registers as **borrowed until translated**: single-group mode returns them at group end; in multi-group mode you return them with `s_wait_xcnt` or a counter wait.
- Think of a Flat op as two ops: LDS-aperture lanes execute at once and never XNACK; global lanes may replay. The LDS lanes can write VGPRs before an older op learns it XNACK'd.
- Use single-group mode (default) unless replay safety is proven; then each VMEM-to-ALU transition stalls for translation, so keep loads back-to-back in one group.

## Anti-patterns
- **SMEM overwriting a source of another SMEM in its group**: SMEM completes out of order and the whole group replays. Break with a non-SMEM op (`s_nop`, `S_WAIT_XCNT 0`) (pp259-260).
- **Multi-dword SMEM load overwriting its own source SGPRs** (partial completion); a lone single-dword S_LOAD/S_BUFFER_LOAD may. **SMEM atomics** must be alone in their group (p260).
- **Flat op overwriting a source of an earlier op in the group** (any VMEM type): break the group or `S_WAIT_XCNT 0`. A flat op alone in its group may overwrite its own sources; non-flat VMEM may overwrite own or others' sources (in order) (p264).
- **Block load overwriting any of its own sources** (p261).
- **Multi-group: overwriting a memory-op source after only a VM_VSRC wait** ("issued", not "translated"); changing EXEC without `S_WAIT_XCNT`; sleep-forever without `s_wait_xcnt 0` (p265; also a MI450 A0/B0 bug, §4.3.2, p67).
- **Barrier-state ops between replayable memory ops**: `s_barrier_init`, get_barrier/lock_state, `s_barrier_join` are not re-executed on replay (p265).
- **V_CMP with its SGPR destination also a source** (illegal, blocks exception replay); **DPP with src VGPR == dst VGPR** is not replayable after a numeric exception; V_CMPX leaves EXEC unchanged on an exception (p247).
- **`S_TRAP 0`** is an illegal instruction; S_TRAP inside the trap handler is illegal (pp240, 248).

## Reference Tables
**Trap causes** (§6.2, p242): non-maskable: S_TRAP, host trap, context save, memviol, xnack error, illegal instruction, perf snapshot, trap at wave start. Maskable via TRAP_CTRL: ALU exceptions[7], address watch (1 bit for 4 units), trap after inst, trap at wave end. Never trap: buffer OOB, LOD clamped. Memory, ALU, address-watch and illegal-instruction causes are "sync deferred" (reported later).

**MEMVIOL sources** (§6.8, pp250-251; rebuilt from page image). Every XNACK-error also sets MEMVIOL (p251).

| Source | Reported by / as |
|---|---|
| LDS misalignment, misaligned 64-bit atomic, out of range | LDS; only if SQ_DEBUG.ADDR_OUT_OF_RANGE_REPORTING set and alignment mode != unaligned; never LDS_DIRECT |
| VMEM atomic misalignment; write to read-only page; atomic_B64 to swizzled flat/scratch/buffer; UTC-L1 bad address; FLAT outside any aperture; FLAT B64 atomic into scratch | Tex (UTC-L0), as XNACK_ERROR |
| VMEM ld/store_FMT_X* > 4 bytes to scratch/swizzled | Tex (UTC-L0) |
| T#/V# resource level violation; FORMAT op not aligned to full payload (e.g. STORE_FORMAT_XYZW) | Tex |
| SMEM SDATA misaligned (2 DWORDs: even SGPR; 3+ DWORDs: 4-aligned SGPR); address in the 'hole'; SGPRs crossing a range (S0-S107 / M0,NULL,EXEC / TTMPs); S_BUFFER with negative INST_OFFSET | SQ |
| Instruction / scalar data cache UTC-L1 error | SQC-I$ / SQC-D$ (D$: also Xnack_Error) |

ALIGNMENT_MODE 0 ("DWORD") forces atomics to DWORD (B64: 2-DWORD) alignment so they do not MEMVIOL, except atomic-B64 in scratch cases
(p252). LDS can MEMVIOL but never raises ALU exceptions (p245).

**XNACK modes** (§6.9.1, pp253-254).

| Mode | Setting | Behavior |
|---|---|---|
| Stall on fault | SH_MEM_CONFIG.RETRY_DISABLE=1 (per VMID) | UTC stalls; no replay, no XCNT stalls (XCNT still tracked for trap entry / wave end); xnack-error imprecise |
| Single-group retry | RETRY_DISABLE=0, MODE.REPLAY_MODE=0 | MI300 mode; HW stops at first non-VMEM op, waits all XACK |
| Multi-group retry | RETRY_DISABLE=0, MODE.REPLAY_MODE=1 | memory groups interleave with ALU; software inserts S_WAIT_XCNT |

Debug forcing: SH_MEM_CONFIG.RETRY_DEBUG (force single-group), SH_MEM_CONFIG.XCNT_DEBUG (XCNT==0 after every instruction),
SQ_DEBUG.SINGLE_MEMOP (p253). PC rewind (p255): SMEM/VMEM rewind on XNACK-retry, XNACK-error or MEMVIOL; TDM and instruction fetch never.

## Code Examples
SMEM group (§6.9.6.1, p260; from page image). Single-group: group 1 XACKs before `S_ADD_U32`; replay restarts at `Label1`.
```
    S_MOV_B32  S0, S1
Label1:
    S_LOAD_B32 S4, S0, ...   // SMEM group 1
    S_LOAD_B32 S5, ...
    S_LOAD_B32 S6, S0, ...
    S_LOAD_B32 S7, ...
    S_LOAD_B32 S0, ...       // This is illegal: overwriting a source of another SMEM in the group
    S_LOAD_B32 S9, ...
    S_ADD_U32  S20, S21      // independent SALU op
    V_MOV_B32  V0, V1        // independent VALU op
    S_WAIT_XCNT 0            // only wait 0, no larger values
    S_MOV_B32  S0, S2        // now it's safe to overwrite S0
```
In multi-group mode, a second group after the ALU ops may issue before the XNACK arrives and replay restarts at `Label1` either way, so nothing up to the next VMEM or `S_WAIT_XCNT` may overwrite an SMEM source (p260).

VMEM group (§6.9.7, p261; from page image):
```
L1: BUFFER_LOAD V0   - XACK - all executed
    BUFFER_LOAD V1   - XACK - all executed
    BUFFER_LOAD V2   - XNACK - some threads failed   (replay restarts here)
    BUFFER_LOAD V3   - not executed
    BUFFER_LOAD V4   - not executed
    V_ADD_U32        -- H/w waits for mem ops to XACK (group ends)
```
Flat overwriting a source (§6.9.7.1, p264); fix: group break or `S_WAIT_XCNT 0` between #1 and #2.
```
#1 flat_load_dword v9, v[7:8]  // this op got the XNACK
#2 flat_load_dword v4, v[0:1]  // may replay incorrectly since V0 is overwritten by the next op's
#3 flat_load_dword v0, v[2:3]  //   threads going to LDS before the first Flat has XNACK'd
```

## Key Takeaways
- MEMVIOL / XNACK-error / illegal instruction trap (or interrupt + FATAL_HALT) and the wave cannot resume normally; buffer OOB and LOD clamp never trap; masked ALU exceptions only set sticky EXCP_FLAG_USER bits (pp242-243).
- Fault PCs are imprecise; use SINGLE_ALU_OP / SINGLE_MEM_OP to locate the culprit (p246).
- Under XNACK replay keep memory-op sources intact until translated: no intra-group source overwrite for SMEM, Flat, block loads; guard with `s_wait_xcnt` in multi-group mode (pp256-265).
- Memory-counter waits are also XCNT waits; branches, barriers, getreg/setreg, sendmsg and S_SET_VGPR_MSB drain XCNT in replay mode (pp253, 262, 265).
- Trap entry (incl. context save) does not wait for TENSORcnt; TDM ops do not use XCNT and are never replayed (pp243, 255-256).

## Connects To
- ch04b-dependencies-and-scheduling.md: XCNT and the other wait counters.
- ch04a-formats-flow-control-barriers.md: clauses, `s_sleep`, barriers, S_SETREG/S_GETREG.
- ch04c-salu-and-smem.md, ch04f-lds-and-buffer.md, ch04g-global-flat-async.md: the instructions these replay and alignment rules govern.
- ch04h-tdm-and-float-atomics.md: TENSORcnt, TDM errors.
- ch03-wave-state.md: MODE, STATUS, TRAP_CTRL, EXCP_FLAG, XNACK_STATE_PRIV fields.
- ch07-debug-profiling-examples-ecc.md: debug modes, illegal-instruction table, TTMP init values, poison halts.

## Source notes
- Rebuilt from page images: MEMVIOL tables (p251, "Reported by" cells span rows), SMEM group examples (p260, image only), VMEM group figure (p261).
- p240 BUG: HOST_TRAP_ID still exists on GFX12/MI400, so upper TTMP1 bits may be non-zero for host traps.
- p244: auto trap re-entry "doesn't work as intended" for save-context/host-trap that arrived before trap entry.
- p245: prose says a user EFU write traps if `(EFP & TRAPCTRL) != 0`; the pseudo-code says `new_EFU & TRAPCTRL` (likely typo).
- p252 announces 4 UTC responses but lists 3. p255 FIXME (stall-on-fault XNACK-retry should set XNACK_ERROR); p262 FIXME (redundant text).
- p265 barrier replay list is unfinished ("< list others >", "s_barrier_leave is harmless to not re-execute (???)").
- p258 keeps wave64 XNACK_MASK text though MI400 has no wave64.
- §6.10-6.11 (pp265-272: CWSR save/restore order, TTMP usage, reserved debugger TTMPs, VMID-reset kill sequences) are trap-handler/driver material with AMD-only notes and open questions; omitted except: waves restore to the same CU, and to the same SIMD only if the workgroup has a multiple of 4 waves (p266).
- p267 TTMP8 layout lists "InCluster"; Table 89 (p282) lists GridYZvalid instead.
