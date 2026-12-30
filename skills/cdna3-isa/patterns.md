# Patterns: CDNA3 (gfx942) ISA

## Software-pipelined loads (ch04)
**When to use**: Loop where VMEM loads feed compute.
**How**: Issue tile i+1's loads, compute tile i, then `s_waitcnt vmcnt(N)`, N = loads issued after the ones you need. VM_CNT retires in issue order.
**Trade-offs**: Double buffers cost VGPRs. Any FLAT op in flight forces `vmcnt(0)`; use GLOBAL_*/buffer.

## Divergent if/else via SAVEEXEC (ch02, ch05)
**When to use**: Per-lane conditionals.
**How**: `v_cmp_* vcc` → `s_and_saveexec_b64 s[a:b], vcc` (SCC = EXEC≠0) → `s_cbranch_execz` → then-side → else: `s_andn2_b64 exec, s[a:b], exec` → join: `s_mov_b64 exec, s[a:b]`.
**Trade-offs**: Both sides issue even with EXEC=0; branch over empty regions. Fork/join only for irreducible flow.

## Waterfall loop (ch05, ch12)
**When to use**: A must-be-uniform value (V#, scalar index) varies per lane.
**How**: Save EXEC. Then loop: `v_readfirstlane_b32 s0, v0` → `v_cmpx_eq_u32 s0, v0` → op → `s_andn2_wrexec_b64 s4, s4` → `s_cbranch_scc1 loop`. Restore EXEC.
**Trade-offs**: One iteration per distinct value. s0 feeding VMEM needs 5 wait states.

## Hazard padding, Table 11 (ch04)
**When to use**: Hand-written or inline asm, where the compiler won't insert NOPs.
**How**: Fill the slots between producer and consumer with independent instructions, else `s_nop N` (= N+1). Top cases: VALU→SGPR→VMEM 5, →lane select 4, →VALU operand 2. EXEC write→DPP 5. VGPR→DPP 2. SALU M0→LDS-DMA/add-TID 1. Trans op or SDWA/OPSEL result→consumer 1.
**Trade-offs**: NOPs waste issue slots; interleaving is free but fragile under reordering.

## MFMA accumulation chain (ch07)
**When to use**: K loop into one accumulator tile.
**How**: Same opcode back to back with SrcC exactly = vDst (same start, size): 0 waits (2 for 2-pass ops). Interleave independent tiles to cover result-read waits.
**Trade-offs**: Partial overlap costs 3/5/9/17. D read by VALU/VMEM/LDS or as SrcA/B costs 5/7/11/19 (XDL; passes 2/4/8/16).

## Fragment mapping from the layout formulas (ch07)
**When to use**: A/B loads or C/D stores for any MFMA.
**How**: K_L = K/(64/(M·B)). A[b,i,k] → item k%K_L, lane i + M(b + B(k/K_L)); B the same with j, N. For D: H=4 (1 for F64), B_I = ceil(64/(N·M/H)), M_I = (64/B_I)/N, G = M/(H·M_I). D[b,i,j] → item (i%H) + H(i/(H·M_I) + G(b/B_I)), lane j + N((i/H)%M_I + M_I(b%B_I)).
**Trade-offs**: Verify with the AMD Matrix Instruction Calculator; F64 uses register pairs.

## Broadcast and lane permute, CBSZ/ABID/BLGP (ch07)
**When to use**: `_nB` MFMAs sharing one A block, or remapping B lanes without VALU moves.
**How**: CBSZ = log2(blocks sharing A) and ABID = the source block. BLGP 0-7 picks a B lane remap (e.g. 1 = l%32).
**Trade-offs**: 2^CBSZ > blocks or ABID ≥ 2^CBSZ is illegal. F64: BLGP = NEG. SMFMAC: CBSZ/ABID select the index set.

## Free tail masking with raw buffers (ch09)
**When to use**: Tiles overrun tensor edges.
**How**: V# num_records = bytes, no swizzle, idxen=0; per-lane offset in VADDR (OFFEN) + inst_offset. OOB loads return 0; OOB stores/atomics are dropped. No EXEC branch.
**Trade-offs**: SOFFSET is unchecked. FORMAT/atomic ops are all-or-nothing (DWORDx2-4 check per component). Dword+ accesses drop 2 address LSBs.

## Direct-to-LDS staging (ch09, ch10)
**When to use**: Copying global tiles into LDS without VGPRs.
**How**: SALU sets M0 = LDS byte offset (1 wait state), then `buffer_load_dword … lds` or `global_load_lds_dword`; lane t writes M0 + inst_offset + t·size. `vmcnt(0)` + `s_barrier` before DS reads.
**Trade-offs**: ≤1 dword per lane on gfx942; lane-contiguous only, so swizzle on the read side. FLAT cannot target LDS.

## SGPR-base global addressing (ch10)
**When to use**: Uniform base + per-lane offset.
**How**: GLOBAL with SADDR = SGPR-pair base, ADDR = 32-bit VGPR offset, signed 13-bit immediate.
**Trade-offs**: Saves a VGPR and a 64-bit add per address; offset is 32-bit unsigned.

## Conflict-free LDS layouts (ch11)
**When to use**: DS ops stall on lgkmcnt.
**How**: bank = (addr>>2)&31. Pad rows or XOR-swizzle so each access phase hits distinct banks. Prefer b64/b128 and READ2/ST64 forms; fold constants into the 16-bit offset.
**Trade-offs**: Padding costs LDS (occupancy); swizzling costs VALU math.

## Cross-lane exchange (ch06, ch11, ch12)
**When to use**: In-wave reductions, transposes, shuffles.
**How**: DPP (row shift/bcast, quad_perm) at VALU speed; DS_SWIZZLE for fixed 32-lane/quad patterns; DS_BPERMUTE (pull) / DS_PERMUTE (push) for arbitrary maps (address = lane·4); v_readlane/v_writelane for one lane. Lane id: `v_mbcnt_lo_u32_b32 v0, -1, 0; v_mbcnt_hi_u32_b32 v0, -1, v0`.
**Trade-offs**: DPP: 2 waits after a VGPR write, 5 after EXEC; 64-bit allows only DPP_ROW*. Permutes use lgkmcnt but no LDS allocation.

## FP8/BF8 quantize and unpack (ch07, ch12)
**When to use**: Converting F32 to E4M3/E5M2 or back.
**How**: Two `v_cvt_pk_fp8_f32` (RNE; op_sel[3] picks the word) fill a dword. `v_cvt_sr_fp8_f32` rounds stochastically with a random U32 (op_sel[3:2] picks the byte). Unpack with `v_cvt_f32_fp8` + SDWA byte select, or `v_cvt_pk_f32_fp8` per word.
**Trade-offs**: Partial writes make dst a source, and writes to one VGPR need another instruction between them. Overflow follows MODE.FP16_OVFL; SH_MEM_CONFIG[8] must be 1.

## Cross-CU visibility (ch02, ch09)
**When to use**: Producer/consumer across workgroups, XCDs or host.
**How**: Store with SC1:SC0 = device (10) or system (11), `s_waitcnt vmcnt(0)` (writes retire at L2), then signal with an atomic; the reader loads at the same scope. Or use `buffer_wbl2` / `buffer_inv` at that scope.
**Trade-offs**: Device/system scope misses the CU cache. `s_barrier` is not a fence.
