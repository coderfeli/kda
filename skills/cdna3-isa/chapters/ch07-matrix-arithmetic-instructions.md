# Chapter 7: Matrix Arithmetic Instructions

## Core Idea
MFMA/SMFMAC ops run on the matrix core (a 4x1 by 1x4 outer-product engine) for several cycles. Their operand placement across lanes and registers is fixed and given by closed-form formulas. Their results are not forwarded, so software must insert the wait states in Table 37 before a dependent read or overwrite.

## Frameworks Introduced
- **Naming `V_MFMA_[out]_[M]X[N]X[K][_[B]B]_[in]`**: B = number of independent blocks (1 if omitted). Semantics: `D[b,i,j] = C[b,i,j] + sum_k A[b,i,k]*B[b,k,j]` with A M×K, B K×N, C/D M×N.
  - When to use: decode any MFMA mnemonic into shape, block count and operand sizes.
- **General input layout (§7.1.4.1)**: `K_L = K / (64 / (M*B))` is the number of consecutive K values each lane holds. The lane and item formulas are under Code Examples.
- **General output layout (§7.1.4.2)**: H = 4 (H = 1 for F64), `B_I = ceil(64/(N*M/H))`, `M_I = (64/B_I)/N`, `G = M/(H*M_I)`. The placement formula is under Code Examples.
  - Items pack little-endian: a 64-bit item takes 2 regs (low half first), a 32-bit item 1 reg, 16-bit items are 2 per reg (even item in [15:0], odd in [31:16]), and 8-bit items are 4 per reg. `/` means floor division.
- **Broadcast controls CBSZ / ABID / BLGP (§7.1.5)**: these remap the source lane of A or B, for example to emulate 32×1 × 1×64 using `32x32x1_2B`.

## Key Concepts
- **AccVGPRs (AGPRs)**: a separate register file owned by the matrix core. Move data with `V_ACCVGPR_READ` / `V_ACCVGPR_WRITE`. The two ACC bits pick the file for A (low bit) and B (high bit), and `ACC_CD` picks it for C and D (0 = arch VGPR, 1 = AccVGPR).
- **Register alignment**: operand registers must be contiguous. The text says the first register is aligned to the operand's register count (a 4-reg A may use v4..v7 but not v5..v8). The control table says Src0/Src1/Src2/VDST VGPRs must be even-aligned.
- **Pass**: 4 clock cycles, so passes = Cycles/4. Dependency waits are keyed on the passes of the first MFMA.
- **XDL / SGEMM / DGEMM / DLops**: XDL is matrix math on {I8, F16, BF16}. DGEMM is `V_MFMA…F64`. DLops are dot products. SGEMM is used in Table 37 without a definition (it most likely means the `V_MFMA_F32_*_F32` ops).
- **XF32**: takes F32 inputs but rounds the mantissa to 10 bits before multiplying.
- **SMFMAC**: sparse A in 4:2 form (2 of every 4 K values are zero). A is stored compressed (2:1), and 2-bit indices in a separate VGPR say where the nonzeros go. Only A can be sparse.
- **EXEC**: MFMA ignores EXEC and always runs all 64 lanes.

## Mental Models
- Think of the C/D layout as **4-row × N tiles**. Each register of a lane holds 4 consecutive rows (H = 4). Tiles fill lanes by row group, then by block.
  - 32x32 (per block): D[b,i,j] is in reg `16b + 4(i/8) + (i%4)`, lane `j + 32*((i/4)%2)`.
  - 16x16x16 (1 block): reg `i%4`, lane `j + 16*(i/4)`.
  - 4x4x4_16B: reg `i%4`, lane `j + 4b`.
- Think of A as **column-per-lane-group** and B as **row-per-lane-group**. A lane holds `K_L` consecutive K values. For example, 16x16x16 F16 has K_L = 4: lane l holds row `l%16` and k = `4*(l/16)..+3`, packed into 2 VGPRs.
- Use **F64 MFMA** knowing its output is different. H = 1, rows are packed contiguously across lanes, and each item is a register pair. For 16x16x4_F64, D[i,j] is in regs `2*(i/4)` (low) and `2*(i/4)+1` (high), lane `j + 16*(i%4)`.
- Use **"exactly same vDst/SrcC" back-to-back accumulation** (same pass count, same offset, same size) to get 0 to 2 waits. Any partial overlap costs the full wait.

## Anti-patterns
- **Reading MFMA results with VALU, VMEM, LDS or export too early**: there is no forwarding path. XDL needs 5/7/11/19 waits for 2/4/8/16 passes.
- **Writing a VGPR that an in-flight MFMA still reads as SrcC (WAR)**: needs 1/3/7/15 waits.
- **`V_CMPX` writing EXEC immediately before `V_MFMA`**: needs 4 waits, because there is no EXEC forwarding into XDL/DGEMM.
- **Back-to-back `V_CVT_*_FP8/BF8` writes into different bytes or halves of the same VGPR**: these ops have no 4-cycle forwarding. Put a NOP or an instruction that writes another VGPR between them.
- **Illegal broadcast settings**: `(1<<CBSZ)` greater than the block count, `ABID >= (1<<CBSZ)`, or CBSZ > 4 are undefined or illegal.
- **SMFMAC index operand in AGPRs**: Src2 (the index) must be an arch VGPR. For SMFMAC, ACC_CD selects only the dest file.
- **Running FP8/BF8 code without `SH_MEM_CONFIG[8] = 1`**: BF8 and FP8 results are wrong.

## Code Examples
```
// placement formulas (integer division = floor)
K_L      = K / (64 / (M * B))
A[b,i,k] -> item k % K_L, lane i + M*(b + B*(k / K_L))
B[b,k,j] -> item k % K_L, lane j + N*(b + B*(k / K_L))
D[b,i,j] -> item (i%H) + H*(i/(H*M_I) + G*(b/B_I)),
            lane j + N*((i/H)%M_I + M_I*(b%B_I))
// broadcast of A: S = 64 / (1 << CBSZ)
p_a(l_a) = (l_a % S) + (S * ABID)
// CBSZ=1, ABID=1 on V_MFMA_F32_32X32X1_2B_F32:
D[b,i,j] = C[b,i,j] + A[1,i,0] * B[b,0,j]   // 32x1 * 1x64
```
- **What it demonstrates**: every lane, item and register mapping for dense MFMA (C/D share the D layout), plus how A-broadcast rewrites the math.

## Reference Tables
**Dense MFMA (Table 28).** The VGPRs/lane columns are derived from §7.1.4: A and B each use `K_L*bytes/4` regs, and C/D use `M*N*B/64` items (×2 regs for F64).

| Instruction | Variant | Blocks | Cycles | Passes | A/B VGPRs | C/D VGPRs |
|---|---|---|---|---|---|---|
| V_MFMA_F32_{*}_F32 | 32x32x1_2B / 16x16x1_4B / 4x4x1_16B | 2/4/16 | 64/32/8 | 16/8/2 | 1 | 32/16/4 |
| V_MFMA_F32_{*}_F32 | 32x32x2 / 16x16x4 | 1 | 64/32 | 16/8 | 1 | 16/4 |
| V_MFMA_F32_{*}_F16, _BF16 | 32x32x4_2B / 16x16x4_4B / 4x4x4_16B | 2/4/16 | 64/32/8 | 16/8/2 | 2 | 32/16/4 |
| V_MFMA_F32_{*}_F16, _BF16 | 32x32x8 / 16x16x16 | 1 | 32/16 | 8/4 | 2 | 16/4 |
| V_MFMA_I32_{*}_I8 | 32x32x4_2B / 16x16x4_4B / 4x4x4_16B | 2/4/16 | 64/32/8 | 16/8/2 | 1 | 32/16/4 |
| V_MFMA_I32_{*}_I8 | 32x32x16 / 16x16x32 | 1 | 32/16 | 8/4 | 2 | 16/4 |
| V_MFMA_F32_{*}_XF32 | 32x32x4 / 16x16x8 | 1 | 32/16 | 8/4 | 2 | 16/4 |
| V_MFMA_F64_{*}_F64 | 16x16x4 / 4x4x4_4B | 1/4 | 32/16 | 8/4 | 2 | 8/2 |
| V_MFMA_F32_{*}_{BF8,FP8}_{BF8,FP8} | 32x32x16 / 16x16x32 | 1 | 32/16 | 8/4 | 2 | 16/4 |

**MFMA controls**:
- Round mode: forced to RNE (MODE is ignored).
- Exceptions: not supported, except for DGEMM.
- Clamp: supported and uses MODE.FP16_OVFL. If set, F32 overflow clamps to ±MAX (otherwise ±INF) and I32 saturates to ±MAX (otherwise carry-out is dropped).
- Src0/Src1 must be VGPRs. Src2 may be an inline constant.
- Denorms: the control table says MODE denorm is ignored, but §7.3 says the `_F32` inputs honor MODE.denorm. XF32, F16, BF16, FP8, BF8, the C input and the D output never flush denorms. F64 ignores MODE, uses RNE and keeps denorms. For I8, products are sign-extended to 32 bits before accumulation.

**BLGP (B lane permutation, 3-bit)**:

| Value | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| Source lane | l_b | l_b%32 | l_b%32+32 | (l_b+16)%64 | l_b%16 | l_b%16+16 | l_b%16+32 | l_b%16+48 |

For F64 MFMA, CBSZ and ABID are ignored. BLGP[0], [1] and [2] negate A, B and C respectively.

**Sparse SMFMAC (Table 32)**. A uses 2 VGPRs at srcA. B is dense and uses 4 VGPRs at srcB. C = D at VDST (16 regs for 32x32, 4 for 16x16). Src2 holds the index VGPR. Src0, Src1 and VDST must be even-aligned.

| Instruction | 16x16 variant (16 cyc) | 32x32 variant (32 cyc) |
|---|---|---|
| V_SMFMAC_F32_{*}_F16 / _BF16 | 16x16x32 | 32x32x16 |
| V_SMFMAC_I32_{*}_I8 | 16x16x64 | 32x32x32 |
| V_SMFMAC_F32_{*}_{BF8,FP8}_{BF8,FP8} | 16x16x64 | 32x32x32 |

- **SMFMAC B layout**: the general formula with K_L = 8 (16-bit data) or 16 (8-bit data). For 16x16, lane group g (16 lanes) holds k = 8g..8g+7 (16-bit) or 16g..16g+15 (8-bit) across v0..v3. For 32x32, lanes 0-31 hold the low K half and lanes 32-63 the high half.
- **SMFMAC indices**: each 2-bit index is the K position (0-3) of one stored nonzero, and each index pair must satisfy idx0 < idx1.
  - 16-bit data: each set is 8 bits. Bits [1:0], [3:2], [5:4], [7:6] map to A V0[15:0], V0[31:16], V1[15:0], V1[31:16]. With CBSZ[1:0] = 0, ABID[1:0] picks one of 4 sets in the VGPR. Otherwise set 0 (bits [7:0]) is used.
  - 8-bit data: each set is 16 bits, one 2-bit index per byte V0[7:0] through V1[31:24]. With CBSZ[1:0] = 0, ABID[0] picks one of 2 sets. Otherwise bits [15:0] are used.
  - For SMFMAC, CBSZ and ABID only select the index set and do not broadcast A.

**Small floats (Table 30)**:

| Fmt | S-E-M | Bias | Zero | Inf | NaN | Max | Min norm | Min denorm |
|---|---|---|---|---|---|---|---|---|
| FP16 | E5M10 | 15 | 0x0000/0x8000 | 0x7C00/0xFC00 | (normal) | 65504 | 6.10352E-05 | 5.96046E-08 |
| FP8 | E4M3 | 8 | 0x00 only | N/A | 0x80 | 240 | ±2^-7 | ±2^-10 |
| BF8 | E5M2 | 16 | 0x00 only | 0x80 (per table) | 0x80 | 57344 | ±2^-15 | 2^-17 |

**FP8/BF8 conversions (Table 31; `V_` prefix in assembly)**:

| Op | Dst ← Src | Enc | Notes |
|---|---|---|---|
| CVT_PK_FP8_F32 / CVT_PK_BF8_F32 | 2×F32 → 2×8-bit | VOP3 | RNE. Op_Sel[3] selects the destination half. Supports neg and abs; ignores clamp and omod. |
| CVT_SR_FP8_F32 / CVT_SR_BF8_F32 | F32 + U32 random → 8-bit | VOP3 | Stochastic rounding: adds the random value, then truncates. Op_Sel[3:2] selects the destination byte (below). |
| CVT_PK_F32_FP8 / CVT_PK_F32_BF8 | 2×8-bit → F32 in dst, dst+1 | VOP1 | Uses SDWA. Op_Sel[0] selects the source half. dst must be even. |
| CVT_F32_FP8 / CVT_F32_BF8 | 8-bit → F32 | VOP1 | Uses SDWA; SRC0_SELECT picks the byte. |

- **CVT_SR byte select**: Op_Sel[3:2] = 00 writes result[7:0] to bits [7:0], 01 to [15:8], 10 to [23:16], 11 to [31:24]. The other 24 destination bits are preserved.
- **Operand rules**: CVT_SR_* and CVT_PK_* accept VGPR inputs only (no SGPR, literal or inline constant). VOP3 cannot use SDWA. For the VOP1 forms, SRC0 is set to "SDWA" and the VGPR goes in the SDWA word.
- **F32→FP8/BF8 overflow (MODE.FP16_OVFL)**: NaN stays NaN. ±Inf or values above the max become ±max_E4M3 (FP8) or ±max_E5M2 (BF8) when FP16_OVFL = 1. When it is 0, they become NaN (FP8) or ±Inf (BF8).

**Required independent instructions (Table 37).** These are NOPs or independent VALU ops. Values are listed per pass count of the first MFMA (2 / 4 / 8 / 16 passes). The table's examples of each pass count are F16 4x4x4, 16x16x16, 32x32x8 and 32x32x4(2B).

| First (writes VGPR) | Second | Waits |
|---|---|---|
| Non-DLops VALU | V_MFMA*/V_SMFMA* reads it | 2 |
| DLops | same DLops opcode, as SrcC | 0 |
| DLops | same DLops opcode, as SrcA/B | 3 |
| DLops | any other opcode R/W (RAW+WAW) | 3 |
| XDL or SMFMAC | XDL SrcC / SMFMAC C, **exactly same** as vDst | 2 / 0 / 0 / 0 |
| XDL or SMFMAC | XDL SrcC / SMFMAC C, overlapped | 3 / 5 / 9 / 17 |
| XDL or SMFMAC | S/DGEMM SrcC | 3 / 5 / 9 / 17 |
| XDL or SMFMAC | MFMA SrcA/B, SMFMAC SrcA/B/index SrcC | 5 / 7 / 11 / 19 |
| XDL or SMFMAC | VM, L/GDS, FLAT, Export read (overlap); VALU RAW/WAW | 5 / 7 / 11 / 19 |
| SGEMM | XDL SrcC / SMFMAC C, exactly same | 0 |
| SGEMM | XDL SrcC / SMFMAC C overlapped; S/DGEMM SrcC | 2 / 4 / 8 / 16 |
| SGEMM | MFMA SrcA/B, SMFMAC SrcA/B/index | 4 / 6 / 10 / 18 |
| SGEMM | VM, L/GDS, FLAT, Export read; VALU RAW/WAW | 4 / 6 / 10 / 18 |
| V_MFMA_16x16x4_F64 | same op SrcC exactly same: 0. S/DGEMM SrcC overlap: 9. XDL SrcC or SMFMAC C overlap: 0 | — |
| V_MFMA_16x16x4_F64 | SrcA/B (S/DGEMM, XDL, SMFMAC incl. index); VALU RAW/WAW: 11. VM/LDS/FLAT/Export read: 18 | — |
| V_MFMA_4x4x4_F64 | same op SrcC exactly same: 4. S/DGEMM SrcC overlap: 4. XDL SrcC or SMFMAC C overlap: 0 | — |
| V_MFMA_4x4x4_F64 | SrcA/B (any) or VALU RAW/WAW: 6. VM/LDS/FLAT/Export read: 9 | — |
| V_CMPX* (writes EXEC) | V_MFMA* | 4 |
| XDL/SMFMAC reads SrcC | VALU writes overlapping VGPR (WAR) | 1 / 3 / 7 / 15 |

For the "exactly same" rows, both ops must have the same pass count and the same vDst/SrcC offset and size. SMFMAC reads Matrix C from vdst.

## Key Takeaways
1. Get the shape, cycles and register counts from the naming scheme and Table 28. Passes = Cycles/4, and passes decide every hazard wait.
2. Map fragments with the closed-form `K_L` input formula and the `H/B_I/M_I/G` output formula, not by guessing. C and D share one layout.
3. Chain accumulations through an identical vDst/SrcC so they forward for free. Reading the result anywhere else (VALU, VMEM, LDS, as SrcA/B) costs up to 19 waits on XDL.
4. MFMA always uses all 64 lanes (EXEC is ignored), always rounds RNE, and keeps denorms except on the `_F32` inputs.
5. FP8 here is E4M3 bias 8 (max 240) and BF8 is E5M2 bias 16 (max 57344), with 0x80 = NaN and no -0. Set `SH_MEM_CONFIG[8]` and control overflow with MODE.FP16_OVFL.
6. SMFMAC: A takes 2 VGPRs plus an index VGPR in Src2 (arch VGPR only), B takes 4 VGPRs, and C = D. CBSZ/ABID only pick the index set.

## Connects To
- **ch03**: the MODE register (FP16_OVFL, denorm and round fields) and AccVGPR allocation in kernel state.
- **ch04**: S_NOP and manually inserted wait states, used to satisfy Table 37.
- **ch06**: VALU encodings (VOP3P, VOP1, SDWA, op_sel) that the MFMA and CVT ops use, and VALU hazards.
- **ch09 / ch10 / ch11**: buffer, flat and LDS ops that load MFMA fragments or store results, subject to the VM/LDS/FLAT read waits.
- **ch12**: per-opcode entries for V_MFMA_*, V_SMFMAC_*, V_ACCVGPR_* and V_CVT_*_FP8/BF8.
- **ch13**: the VOP3P-MAI microcode fields ACC, ACC_CD, CBSZ, ABID and BLGP.
- **AMD Matrix Instruction Calculator**: a tool that gives the per-instruction register and lane mappings and throughput.
