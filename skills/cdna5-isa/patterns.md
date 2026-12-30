# Patterns: MI400 Shader Programming Guide (gfx1250)

## Software-pipelined async loads into LDS (ch04g, ch04b)
**When to use**: Global -> LDS staging of WMMA tiles without VGPR traffic.
**How**: Per stage each lane issues `global_load_async_to_lds_b128` (GVS address; VDST VGPR = its LDS byte address). Keep N stages in flight; before using stage i, `s_wait_asynccnt <ops issued after stage i>` (async loads finish in order among loads), then a WG barrier, then DS_LOAD / DS_LOAD_TR. Before refilling a buffer that DS ops read, `s_wait_dscnt 0` (Table 36).
**Trade-offs**: Saves VGPRs and VALU slots; 128-B-aligned copies take the direct path. LOADcnt does not cover them, LDS writes land out of order, async loads vs stores are unordered, writes outside the LDS allocation drop. Alternative: `ds_atomic_async_barrier_arrive_b64` (runs after earlier async loads) on an LDS barrier whose phase consumers poll (ch04f).

## TDM tile loads (ch04h)
**When to use**: 2D-5D tiles, ragged edges, padded LDS, gathered rows (MoE).
**How**: D# group 0 (count=1, lds_addr [63:32], global_addr [120:64] = tile start, type=2) and group 1 (data_size, dims, tile dims, strides, pad, workgroup_mask) in SGPRs; VADDR2/3 = NULL for <= 2D. Issue `tensor_load_to_lds`, compute, then `s_wait_tensorcnt N` plus a barrier, or let atomic_barrier_enable arrive on an LDS barrier.
**Trade-offs**: <= 3 in flight per wave, 6 per SIMD (until XACK): deeper pipelines stall at issue. EXEC ignored (branch, or count=0); not in clauses; unordered with other memory ops; OOB reads 0.

## Cluster multicast (ch04g, ch04h, ch02)
**When to use**: WGs of one cluster read the same panel (shared GEMM B tile).
**How**: Launch clusters (<= 16 WGs, one per WGP, one SE). M0[15:0] = WG_in_Cluster mask, M0[16] = early timeout. One wave per masked WG issues the same `cluster_load_async_to_lds_b128` with the same M0 (or TDM workgroup_mask). Sync receivers with a WG barrier, then one wave per WG `s_barrier_signal -3`, all `s_barrier_wait -3`.
**Trade-offs**: Only the requester's counter decrements. Always misses the WGP$; <= 5x fan-out; differing M0 defeats combining. Cluster barrier ~30-81 cycles vs ~11 for a WG barrier (p238).

## WMMA accumulation chain (ch04e, ch05)
**When to use**: K loop into one accumulator tile.
**How**: First step C = inline 0, then back-to-back WMMAs with C = previous D: no MI450 V_NOP rule, and D->C forwarding skips a VGPR write. Before a VALU reads or writes D, or writes A/B of an in-flight WMMA: 4 (F16/BF16/FP8, F8F6F4 without FP8), 8 (IU8, F8F6F4 with FP8), 2 (SWMMAC), 4 (SWMMAC IU8) independent VALU ops or V_NOPs. D as the next WMMA's A/B: 5/9/3/5. MI430: VALU 8/16, XDL 9/17 (16/32-pass).
**Trade-offs**: Not interlocked: missing pads give stale data silently. Alternate two accumulator tiles instead of V_NOPs. SCHED_MODE bit 4 suits one wave per SIMD only.

## Co-executing VALU with WMMA (ch05, ch04e)
**When to use**: Softmax, dequant, address math next to WMMA.
**How**: After a WMMA, issue independent core/side VALU (incl. non-F64 VOPD) or TRANS: 4 slots in an 8-cycle dense WMMA, 8 in 16-cycle, 3/6 scaled, 2 sparse (p234); TRANS and `v_perm_pk16` take I cycles.
**Trade-offs**: At most 2 ops co-execute; F32/F64 WMMA and ncx ops (64-bit mad, V_MUL_U64) never do. LD_SCALE takes the previous WMMA's last cycle.

## Scaled MX WMMA (ch04e, ch11)
**When to use**: MXFP8/6/4 GEMM with per-32 or per-16 K scales.
**How**: `v_wmma_scale_f32_16x16x128_f8f6f4` (block 32) or `scale16` (block 16). A/B types in OPSEL/OPSEL_HI; scale VGPRs SCL_SRC0/1 (SCALE: 1 VGPR, lane m holds row m, byte j = K 32j..32j+31; SCALE16: 2 VGPRs); formats (0 E8M0, 1 E5M3, 2 E4M3) in SCL_NEG[62:61] (A) and SCL_NEG_HI[9:8] (B). Inline 0 = scale 1.0. B0 adds `_32x16x128_f4`.
**Trade-offs**: Scale VGPRs ignore VGPR-MSB (keep in v0-v255). Set load-scale SRC2 [58:50] to VGPR0 (0x100) or eat SGPR-read stalls. A0: clause >= 3 instructions, not ending in the scaled WMMA, EXEC never 0. Any FP6/FP8 operand doubles cycles vs FP4-only.

## s_delay_alu placement (ch04b)
**When to use**: Dependent VALU/TRANS/SALU chains with few waves.
**How**: Before the consumer: InstID0 = 1-4 (VALU back), 5-7 (TRANS or XDL WMMA back), 9-11 (SALU cycles); a second dependency in InstID1 with InstSkip. `s_delay_alu instid0(VALU_DEP_3) | instskip(SKIP_1) | instid1(VALU_DEP_1)` = 0x00a3.
**Trade-offs**: Hint only. A second S_DELAY_ALU replaces an unconsumed first. Not right after S_CLAUSE or inside VALU clauses. S_SET_VGPR_MSB counts in InstSkip.

## VOPD / VOPD3 dual issue (ch04d)
**When to use**: Two independent FP32/INT32 ops in one wave32 slot.
**How**: OPX = F32 FMAC/FMAAK/FMAMK/MUL/ADD/SUB/MOV/CNDMASK/MIN/MAX; OPY adds integer add/sub/shift/min/max. SRC0X/SRC0Y and VSRC1X/VSRC1Y in different banks (VGPR % 4) or the same VGPR; one even, one odd destination; <= 2 SGPRs, one shared literal; OPX must not overwrite OPY sources. VOPD3: 3 sources, NEG bits, F64 X ops, no literal.
**Trade-offs**: Broken rules make the hardware "not function", with no fault. No DPP.

## Transpose loads for WMMA operands (ch04f, ch04g)
**When to use**: The tile is contiguous along M (A) or N (B) but WMMA wants K per lane.
**How**: `GLOBAL_LOAD_TR16_B128` (16-bit, 4 VGPRs), `TR8_B64` (2), `TR6_B96` (3), `TR4_B64` (2), or `DS_LOAD_TR*`. Each lane points at a run of 8 (TR16, TR8) or 16 (TR6, TR4) M at one K; TR16: K = (L&7) + 8*((L>>4)&1), Mstart = 8*((L>>3)&1) (derived).
**Trade-offs**: Wave32 only. GLOBAL: EXEC all 1s (else undefined), LOADcnt, replays all lanes. DS: EXEC ignored, DScnt.

## LDS bank-conflict avoidance (ch04f, ch04h, ch05)
**When to use**: Strided or transposed DS access.
**How**: bank = (addr>>2)&63, 256-B bank row (derived). Make one op's 32 lanes hit distinct addr[7:2]: pad rows, XOR-swizzle, or let TDM pad (16 DWORDs + 4 pad = pad_interval 3, pad_amount 3). Fold constants into the 16-bit offset; 2ADDR offsets are 8-bit x4/x8.
**Trade-offs**: The guide gives no conflict cost or broadcast rule. Dependent DS load ~52-58 cycles; DS_ADD_F32 repeats at 96 (one adder per CU): reduce in VGPRs first.

## Buffer OOB predication (ch04f)
**When to use**: Tail tiles without branches.
**How**: Raw buffer (IDXEN=0, swizzle=0, OOB_SELECT=0), num_records = valid bytes: OOB loads return 0, stores/atomics drop, B64-B128 per DWORD. SOFFSET counts toward the bound.
**Trade-offs**: OOB_SELECT=1 with stride 0 makes everything OOB. IOFFSET >= 0. BUFFER_LOAD_B64 OOB bug (DEGFXMI400-12138). S_BUFFER_LOAD bounds use num_records x stride (bug).

## Barriers: signal early, wait late (ch04a, ch05)
**When to use**: WG sync and producer/consumer subsets.
**How**: Wait on the producing counter, `s_barrier_signal -1`, independent work, `s_barrier_wait -1`. Subset: `S_BARRIER_JOIN A`; `S_BARRIER_SIGNAL M0` (M0[4:0] = A, M0[22:16] = wave count); `S_BARRIER_WAIT`. Arrive-only: `S_BARRIER_SIGNAL A`.
**Trade-offs**: Barriers wait on no memory counter. WAIT takes an inline ID; one named barrier per wave. Single-wave WGs: NOPs. Never signal then exit. Illegal in clauses.

## Waterfall loop, wave32 (ch07, ch04c)
**When to use**: A must-be-uniform value (descriptor, SGPR index) varies per lane.
**How** (derived wave32 form): `s_mov_b32 s2, exec_lo`; `s_mov_b32 s4, exec_lo`; loop: `v_readfirstlane_b32 s0, v0`; `v_cmpx_eq_u32 s0, v0`; body; `s_and_not1_wrexec_b32 s4, s4` (EXEC = s4 = s4 & ~EXEC); `s_cbranch_execnz loop`; `s_mov_b32 exec_lo, s2`.
**Trade-offs**: One pass per distinct value. VALU -> SGPR -> SALU/SMEM/VMEM costs 16 wait states (p238).

## Using v256-v1023 (ch03, ch05, ch06)
**When to use**: Large accumulators beyond 256 VGPRs.
**How**: `s_set_vgpr_msb imm8`, imm8 = {dst, src2, src1, src0}, 2 bits each; reset with `s_set_vgpr_msb 0`. It co-issues after an SALU/VALU op.
**Trade-offs**: Sticky state. Ignored by WMMA scale sources, VBUFFER RSRC, VIMAGE VADDR3-4. Under XNACK replay it drains XCNT. Occupancy falls (cheatsheet).

## Release/acquire across work-groups (ch04a)
**When to use**: Publishing data to another WG, SE or the host.
**How**: Store with a SCOPE covering the consumer (SE, DEV, SYS), `s_wait_storecnt 0`, set a flag; the consumer does GLOBAL_INV at that scope, then loads.
**Trade-offs**: SCOPE 0 is coherent only in the WGP; SMEM at scope CU misses VMEM stores; NV=0 WB/INV skip NV=1 lines.
