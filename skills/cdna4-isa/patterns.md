# Patterns: CDNA4 (gfx950) ISA

## Software-pipelined loads (ch04)
**When to use**: Loop where VMEM loads feed compute.
**How**: Issue tile i+1's loads, compute tile i, then `s_waitcnt vmcnt(N)`, N = loads issued after the ones you need (VM_CNT retires in issue order).
**Trade-offs**: Double buffers cost VGPRs. FLAT in flight forces `vmcnt(0) lgkmcnt(0)`; SMEM allows only `lgkmcnt(0)`.

## Divergent if/else via SAVEEXEC (ch02, ch05)
**When to use**: Per-lane conditionals.
**How**: `v_cmp_* vcc` -> `s_and_saveexec_b64 s[a:b], vcc` (SCC = new EXEC != 0) -> `s_cbranch_execz` past the then-side -> else: `s_andn2_b64 exec, s[a:b], exec` -> join: `s_mov_b64 exec, s[a:b]`.
**Trade-offs**: Masked lanes still cost issue slots; branch over empty sides. Fork/join only for irreducible flow (slower).

## Waterfall loop (ch05, ch12)
**When to use**: A must-be-uniform value (V#, SGPR offset) varies per lane.
**How**: Save EXEC. Loop: `v_readfirstlane_b32 s0, v0` -> `v_cmpx_eq_u32 s0, v0` -> body -> `s_andn2_wrexec_b64 s4, s4` (EXEC = s4 = s4 & ~EXEC) -> `s_cbranch_scc1 loop`. Restore EXEC.
**Trade-offs**: One pass per distinct value. s0 needs 2 waits before a VALU reads it, 5 before a VMEM does.

## Hazard padding, Table 11 (ch04)
**When to use**: Hand-written or inline asm.
**How**: W independent instructions, else `s_nop W-1`. Top cases: VALU->SGPR->VMEM 5, ->lane select 4, ->VALU 2. EXEC->DPP 5. VGPR->DPP 2. v_cmpx->V_PERMLANE* 4. SALU M0->LDS-DMA 1. Trans or OPSEL/SDWA result->consumer 1. Full list: cheatsheet.
**Trade-offs**: NOPs waste slots; interleaving is free but fragile under reordering.

## MFMA accumulation chain (ch07)
**When to use**: K loop into one accumulator tile.
**How**: Same opcode back to back, SrcC exactly = vDst (same passes, start, size): 0 waits (2 for 2-pass ops). Hide the 5/8/12/20-wait result latency (2/4/8/16 passes, mapping inferred) with independent MFMAs.
**Trade-offs**: Partial SrcC overlap costs 4/6/10/18. VALU overwriting a pending SrcC needs 1/3/7/15. 32x32 has 2x the passes of 16x16.

## Fragment mapping (ch07)
**When to use**: Placing A/B and reading D.
**How**: K_L = K/(64/(M*B)). A[b,i,k] -> item k%K_L, lane i + M*(b + B*(k/K_L)); B likewise with j, N. D 16x16: reg i%4, lane j + 16*(i/4). D 32x32: reg 4*(i/8) + i%4, lane j + 32*((i/4)%2).
**Trade-offs**: 8-VGPR operands (FP8 F8F6F4, newer SMFMAC B) follow split-K tables (ch07), not the formula. Unit-test.

## Block-scaled MX MFMA (ch07, ch13)
**When to use**: MXFP8/6/4 GEMM, one E8M0 scale per 32 K.
**How**: `V_MFMA_SCALE_F32_16X16X128_F8F6F4` / `_32X32X64_`: SRC0 = A scales, SRC1 = B scales; {OP_SEL_HI[i], OP_SEL[i]} picks the byte (4 scale sets per VGPR). CBSZ/BLGP = A/B format (0 FP8, 1 BF8, 2 FP6, 3 BF6, 4 FP4). ABID[0]=1. 16x16x128 scale lane l = row l%16, K block l/16.
**Trade-offs**: ABID[0]=0 silently forces scales to 1.0. Any FP8/BF8 operand doubles cycles. Load-scale word and OPSEL_HI bit order are source conflicts (ch13); check with llvm-mc.

## MX quantization with SCALEF32 converts (ch06, ch07, ch12)
**When to use**: Packing/unpacking FP8/BF8/FP6/BF6/FP4 with a scale.
**How**: `V_CVT_SCALEF32_*` (VOP3). Scale = f32 exponent from S2 if the op has a second value or a seed (F32 pairs, 2XPK16, SR_*), else S1. OPSEL[3] (word) or [3:2] (byte) picks the dst slice; the rest of VDST is kept.
**Trade-offs**: No literal; >32-bit operands must be VGPRs. Two converts into one VGPR need an instruction between them. F4/F6 saturate; FP16_OVFL affects F8 outputs only.

## Direct-to-LDS staging (ch09, ch10)
**When to use**: Global -> LDS tiles that skip VGPRs.
**How**: `s_mov_b32 m0, off`, 1 wait state, then `global_load_lds_dwordx4` (GLOBAL only) or `buffer_load_dword ... lds`. LDS addr = base + M0 + inst_offset + TID*4 (x3/x4: *16). Wait on vmcnt.
**Trade-offs**: Lanes land contiguous; swizzle on the read side. Mask lanes past the LDS allocation with EXEC.

## LDS transpose reads (ch11, ch12)
**When to use**: 16/8/6/4-bit A column-major or B row-major in LDS.
**How**: Two `DS_READ_B64_TR_B16/B8/B4` (or `B96_TR_B6`) per matrix, different addresses and VGPRs, each half the K values (B16: K 0-3, 8-11 then 4-7, 12-15). EXEC all 1s, address size-aligned, B64 forms even VGPR.
**Trade-offs**: Full-matrix lane layout is underspecified; verify with a lane dump.

## LDS bank-conflict avoidance (ch02, ch11)
**When to use**: Strided DS access.
**How**: bank = (byte_addr/4) % 64 (derived), repeating every 256 B. Pad rows or XOR-swizzle across 64 banks. Fold constants into the 16-bit offset; READ2/WRITE2 offsets are 8-bit x4/x8 B (x64 more for ST64).
**Trade-offs**: Up to 64 cycles per conflicted op. Layouts tuned for other bank counts are wrong here.

## Free tail masking with raw buffers (ch09)
**When to use**: Last tile runs past the end.
**How**: Raw buffer (IDXEN=0, no ADD_TID/swizzle), num_records = valid bytes: OOB loads return 0, OOB stores/atomics drop. Keep DFMT non-zero (word3 = 0x00020000).
**Trade-offs**: SOFFSET is unchecked. DWORDx2-4 check per component; format ops and atomics all-or-nothing.

## Cross-lane movement (ch06, ch12)
**When to use**: Reductions, transposes, broadcasts.
**How**: DPP for row shifts/broadcasts; `V_PERMLANE32_SWAP`/`16_SWAP` to swap half-waves/rows of two VGPRs (regroup MFMA output); `DS_SWIZZLE_B32` fixed patterns; `DS_BPERMUTE_B32` arbitrary pull (addr = lane*4); `V_READLANE` one lane.
**Trade-offs**: 64-bit DPP: DPP_ROW* only. DS permutes touch no LDS memory but wait on lgkmcnt.

## Cross-CU publication (ch02, ch09)
**When to use**: Producer/consumer across work-groups or with the host.
**How**: Store with SC1=1 or follow with BUFFER_WBL2; consumers use device scope or BUFFER_INV; `vmcnt(0)` before signaling.
**Trade-offs**: Order holds only per PE per channel; S_BARRIER drains nothing.

## BITOP3 truth tables (ch12)
**When to use**: Any 3-input bitwise function in one op.
**How**: TTBL = f(S0=0xF0, S1=0xCC, S2=0xAA): XOR3 0x96, OR3 0xFE, (A&B)|C 0xEA (derived).
**Trade-offs**: TTBL fills OMOD/ABS/NEG, so no modifiers.
