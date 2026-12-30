# Chapter 4, part E: Wave Matrix Multiply Accumulate (WMMA, SWMMAC, block-scaled WMMA)
*Guide section 4.6.12 (4.6.12.1-4.6.12.6.2), printed pp 143-158 (PDF 152-167). Rate, scoreboard and co-execution facts are pulled in from §1.1.2, §1.2, §3.4.9, §4.3.7-4.3.8, §5.3.5.2.2 and §11.3.7, with their pages.*

## Core Idea
gfx1250 has no MFMA and no AGPRs. Matrix math uses wave32-only VOP3P **WMMA** ops (D = A*B + C, one matrix spread across all 32 lanes) and **SWMMAC** ops (4:2 structured-sparse A, index in SRC2, C/D in VDST) (§4.6.12, p143-144). Block-scaled MX math is **V_WMMA_SCALE[16]_*:** a 4-dword VOP3PX2 instruction. Hardware splits it into a scale load (LD_SCALE) followed by the WMMA (p153-158). WMMA/DOT on 16-bit or smaller data are **XDL** ops. They run on a separate XDL pipe that can co-execute with VALU, and hardware does **not** detect hazards between them and co-executing VALU ops. Software must insert V_NOPs or independent VALU ops (§4.6.12.1, p148-149).

## Frameworks Introduced
**WMMA execution rules (§4.6.12, p144, p147)**: wave32 only. EXEC must be all 1s: the wave does not skip WMMA when EXEC==0, and the math forces all EXEC bits to 1. No DPP. No exceptions are generated. Mode.Denorm is ignored and denorms are preserved. Float ops round to nearest even only; integer ops do not round. Any NaN input gives NaN, and 0*Inf gives NaN. FP16_OVFL=1 makes F16/BF16/FP8/BF8/FP6/BF6/FP4 overflow to +/-MAX instead of Inf and makes IU8 saturate; F32/F64 ignore it.
**Operand roles (Table 60, p152)**: SRC0=A, SRC1=B. WMMA: SRC2=C, VDST=D. SWMMAC: SRC2 = sparse index VGPR, and VDST is both C and D (it reads VDST and accumulates into it). SRC0, SRC1 and VDST must be even VGPRs. WMMA SRC2 may be an even VGPR or the inline constant 0 (p146). A and B must be VGPRs (§4.6.7, p133).
**Modifier repurposing (p145-147)**: NEG/NEG_HI become per-matrix negate, abs or signedness bits. OPSEL/OPSEL_HI become reuse hints (RA/RB) or, for F8F6F4, the A/B data types. CM (clamp) is used only for integer results (clamps to [INT_MIN, INT_MAX]) and must be 0 for float results.
**Layout rule (§4.6.12.2, p150)**: the A matrix keeps a row (one M) inside one lane, with K striped across VGPRs (wrapping into lane+16). B, C and D keep a row across lanes inside one VGPR. The A tables also describe B with M replaced by N. For sparse A the tables apply to the packed (pre-expansion) data.
**Software WMMA hazard rule (§4.6.12.1, p148)**: a "V_NOP" is either a V_NOP or an independent VALU op. "Same" also covers partial VGPR overlap. The V_NOPs required correspond to the number of co-execution slots of the first instruction. The general form of the rule is in §5.3.5.2.2 (p221): issue as many V_NOPs or independent VALU ops as the hazarding earlier instruction has co-execution cycles. Single-cycle then multi-cycle has no hazard. Trans then core/side is interlocked by hardware.
**Scoreboard and S_DELAY_ALU (§4.3.8, p94; §5.3.1.2, p215; §1.1.3.2, p9)**: XDL WMMA/SWMMAC are tracked as TRANS ops, so use DEP codes 5-7 ("previous transcendental"). F32/F64 WMMA are tracked as normal VALU. LD_SCALE+WMMA counts as one instruction, and LD_SCALE is not put in the scoreboard. WMMA ops complete in order among themselves but out of order with other VALU ops, so waits on a non-zero VA_VDST are tricky (§4.3.7, p91).
**Back-to-back WMMA issue (§3.4.9, p43; §4.3.7.4.2, p93)**: normally the arbiter stalls a wave after a multi-cycle WMMA until it has executed (example: a 16-cycle WMMA blocks that wave for 16 cycles). SCHED_MODE bit 4 (DISABLE_XDL_ARB_STALL on p43, DISABLE_VALU_STALL on p93) lets one wave issue about 5 WMMAs back to back. It likely prevents co-execution, so use it mainly when one wave owns the SIMD.

## Key Concepts
- **XDL**: WMMA and DOT on 16-bit or smaller inputs. Runs on the XDL macc and co-executes with core/side (and, per p221, trans) VALU ops (p144, p147).
- **SGEMM/DGEMM**: F32 and F64 WMMA. They cannot co-execute with other ops (p147) and are not in the co-execution list (p221).
- **Co-exec slot**: a cycle of a running XDL op in which another VALU op can issue. E = exec co-exec, I = issue co-exec, - = none (p221).
- **RA/RB**: reuse-A/B hints that the matrix will be reused by the next instruction. The reuse-A bit currently has no effect (p147).
- **4:2 structured sparsity**: 2 of every 4 K-elements of A are zero. Two 2-bit indices per group, Idx0 < Idx1 (p152).
- **VOP3PX2**: a 4-dword encoding. Bits [63:0] are the load-scale half, bits [127:64] are the WMMA half (§11.3.7, p321-322).
- **Block scale**: one 8-bit scale per 32 (SCALE) or 16 (SCALE16) contiguous K values of an A row or B column. It is applied after the dot product and before accumulation (p154).
- **E8M0/E5M3/E4M3**: the scale formats, valid only with FP8/BF8, FP6/BF6 and FP4 data (p154).

## Mental Models
- Think of a 16x16 fp32 accumulator as 8 VGPRs: VGPR r, lane l holds D[r + 8*(l>>4)][l & 15]. Lanes 0-15 own rows 0-7 and lanes 16-31 own rows 8-15.
- Think of A (and B) as "lane = row (or column) mod 16, with K spread over VGPRs then wrapped into lanes 16-31". The wrap granule depends on the data width and the instruction family. Use the formulas below; do not assume one layout for all 8-bit ops.
- Use the inline-0 C operand (WMMA only) for the first K-step instead of zeroing 8 VGPRs.
- Use SWMMAC when A is 4:2 sparse. It doubles effective K at the same VGPR cost for A, but B is the full dense K x 16.
- Think of V_WMMA_SCALE as "LD_SCALE (latch scales) + WMMA" fused by the SQ into an implicit clause. A plain V_WMMA_F32_16X16X128_F8F6F4 without a preceding LD_SCALE uses scale 1.0 (p158).

## Anti-patterns
- **Reading a WMMA result in VALU (or feeding it back as A/B) without the V_NOP gap.** Hardware does not interlock co-executing XDL and VALU, so you get stale data. This covers RAW on D, WAW on D, and WAR on A/B/Index (p148-149).
- **Partial EXEC around WMMA.** EXEC must be all 1s. WMMA ignores EXEC and computes all lanes (p144, p147).
- **Using NEG on FP8/BF8 A/B, or NEG_HI with IU8.** These must be 0 (p145).
- **Using IU4 WMMA on MI450-A0.** It is removed in B0 (front matter; Table 4, p8).
- **Putting scale VGPRs above v255.** The scale SRC0/SRC1 fields ignore the VGPR-MSB bits and treat them as 0, so keep scale VGPRs in v0-v255 (derived; p156; §3.3.2, p35).
- **Leaving the unused SRC2 field of the scale dwords (bits [58:50]) at 0.** Set it to 0x100 (VGPR0). Values 0..127 make the SQ think an SGPR is read and add stall cycles (BUG MI450 and MI430, DEGFXMI400-12891; p158, p11).
- **Ending a clause with a VOP3PX2 op, a clause shorter than 3 instructions, or EXEC that becomes 0 in a clause containing VOP3PX2** (MI450 bug DEMI400-6683; p155). Ensure no EXEC-writing VALU op is in flight, or read EXEC with an SALU op first.

## Reference Tables

### WMMA / SWMMAC opcodes (Table 59, p144-145; opcode numbers from §11 VOP3P table, p320)
VGPR counts are (derived) from shape x width / 128 bytes per VGPR. They match the stated counts where the guide gives them (F8F6F4: 16/12/8, p155-156).

| Op# | Mnemonic | MxNxK | A x B types | C -> D | VGPRs A/B/C/D | Notes |
|---|---|---|---|---|---|---|
| 91 | V_WMMA_F64_16X16X4_F64 | 16x16x4 | F64 | F64 | 4/4/16/16 | **MI430 only** (not MI450 or Arcadia) |
| 93 | V_WMMA_F32_16X16X4_F32 | 16x16x4 | F32 | F32 | 2/2/8/8 | SGEMM |
| 96 / 98 | V_WMMA_F32_16X16X32_F16 / _BF16 | 16x16x32 | F16 / BF16 | F32 | 8/8/8/8 | XDL |
| 97 / 99 | V_WMMA_F16_16X16X32_F16 / V_WMMA_BF16_16X16X32_BF16 | 16x16x32 | F16 / BF16 | F16 / BF16 | 8/8/4/4 | |
| 100 | V_WMMA_BF16F32_16X16X32_BF16 | 16x16x32 | BF16 | C=F32, D=BF16 | 8/8/8/4 | |
| 106-109 | V_WMMA_F32_16X16X64_{FP8_FP8,FP8_BF8,BF8_FP8,BF8_BF8} | 16x16x64 | FP8/BF8 (A_B) | F32 | 8/8/8/8 | faster in B0 |
| 110-113 | V_WMMA_F16_16X16X64_{same 4} | 16x16x64 | FP8/BF8 | F16 | 8/8/4/4 | faster in B0 |
| 128-131 | V_WMMA_F32_16X16X128_{same 4} | 16x16x128 | FP8/BF8 | F32 | 16/16/8/8 | "new" in B0 per Table 4 (p8) |
| 132-135 | V_WMMA_F16_16X16X128_{same 4} | 16x16x128 | FP8/BF8 | F16 | 16/16/4/4 | "new" in B0 per Table 4 (p8) |
| 114 | V_WMMA_I32_16X16X64_IU8 | 16x16x64 | IU8 | I32 | 8/8/8/8 | CM usable |
| 101 / 102 | V_SWMMAC_F32_16X16X64_F16 / _BF16 | 16x16x64 | F16 / BF16 | F32 | 8 (packed)/16/VDST 8 + idx 1 | |
| 103 / 104 | V_SWMMAC_F16_16X16X64_F16 / V_SWMMAC_BF16_16X16X64_BF16 | 16x16x64 | F16 / BF16 | F16 / BF16 | 8/16/VDST 4 + idx 1 | |
| 105 | V_SWMMAC_BF16F32_16X16X64_BF16 | 16x16x64 | BF16 | C=F32, D=BF16 | 8/16/VDST + idx 1 | see Source notes |
| 115-118 | V_SWMMAC_F32_16X16X128_{FP8_FP8,FP8_BF8,BF8_FP8,BF8_BF8} | 16x16x128 | FP8/BF8 | F32 | 8/16/VDST 8 + idx | |
| 119-122 | V_SWMMAC_F16_16X16X128_{same 4} | 16x16x128 | FP8/BF8 | F16 | 8/16/VDST 4 + idx | |
| 123 | V_SWMMAC_I32_16X16X128_IU8 | 16x16x128 | IU8 | I32 | 8/16/VDST 8 + idx | |
| 51 | V_WMMA_F32_16X16X128_F8F6F4 | 16x16x128 | FP8/BF8/FP6/BF6/FP4 (mixed) | F32 | 16, 12 or 8 per matrix / 8/8 | no scale unless preceded by LD_SCALE |
| 136 | V_WMMA_F32_32X16X128_F4 | 32x16x128 | FP4 | F32 | 16/8/16/16 | |
| VOP3PX2 | V_WMMA_SCALE_F32_16X16X128_F8F6F4 / V_WMMA_SCALE16_... | 16x16x128 | FP4/6/8 | F32 | as op 51, + scales 1+1 / 2+2 VGPRs | block 32 / block 16 |
| VOP3PX2 | V_WMMA_SCALE_F32_32X16X128_F4 / V_WMMA_SCALE16_F32_32X16X128_F4 | 32x16x128 | FP4 | F32 | as op 136, + scales | **MI450-B0 only, not A0** (p145) |
| (HW only) | V_WMMA_LD_SCALE_B32 / V_WMMA_LD_SCALE16_B64 | - | 1 8-bit scale per 32 / 16 K | - | - | the SP sees LD_SCALE + WMMA as two 2-dword ops |

### NEG / NEG_HI per type (VOP3P field table, p146). Columns are bits [2],[1],[0]; 0 = must be zero
| Opcodes | NEG[2:0] | NEG_HI[2:0] |
|---|---|---|
| IU8 | 0, BSgn, ASgn | 0, 0, 0 |
| FP8/BF8 | CNeg, 0, 0 | CAbs, 0, 0 |
| FP16/BF16 | CNeg, BNe, ANe | CAbs, BNo, ANo |
| F32 / F64 | CNeg, BNeg, ANeg | CAbs, 0, 0 |
| F8F6F4 / F4 | CNeg, 0, 0 | CAbs, 0, 0 |
| LD_SCALE | 0, AScType[1:0] | 0, BScType[1:0] (p147 and Table 116; p146 shows all 0) |

Ne/No = negate even/odd K elements, i.e. the low/high 16 bits of each VGPR. {NEG_HI[2], NEG[2]} act as {ABS, NEG} on C. Sgn: 1 = signed (p145).

### OPSEL / OPSEL_HI per type (p146)
| Opcodes | OPSEL[2:0] | OPSEL_HI[2:0] |
|---|---|---|
| V_SWMMAC_*, IU8, FP8/BF8, FP16/BF16, F32/F64 | RA, 0, 0 | RB, 0, 0 |
| F8F6F4 / F4 | Atype[2:0] | Btype[2:0] |
| LD_SCALE | RA, -, AscSel | RB, -, BscSel |

Atype/Btype (p154): 0 FP8 E4M3, 1 BF8 E5M2, 2 FP6 E2M3, 3 BF6 E3M2, 4 FP4 E2M1. SWMMAC uses no extra OPSEL bits for index-set selection, unlike other chips (p147). For F8F6F4 the reuse bits live in the LD_SCALE half.

### VOP3P bit positions used by WMMA (diagram p146; same positions in the VOP3PX2 WMMA half, Table 117, p321-322)
VDST [7:0], NEG_HI [10:8], OPSEL [13:11], OPSEL_HI[2] [14], CM [15], OP [23:16] (8 bits in B0), ENCODING [31:24]='b11001100. Second dword: SRC0 [40:32], SRC1 [49:41], SRC2 [58:50], OPSEL_HI[1:0] [60:59], NEG [63:61].

**VOP3PX2 load-scale half, bits [63:0] (Table 116, p321)**: SCL_NEG_HI[9:8] = B scale format (0 E8M0, 1 E5M3, 2 E4M3). SCL_OPSEL [13] = reuse A, [11] = A scale select. [14] = reuse B. SCLOP [19:16] = 'b0101 for SCALE or 'b1010 for SCALE16. ENCODING [31:20] = 'b11001100_0011. SCL_SRC0 [40:32] and SCL_SRC1 [49:41] are the first and second scale inputs: VGPR, SGPR or inline 0, with VGPR-MSB ignored. [59] = B scale select. SCL_NEG[62:61] = A scale format. **WMMA half, bits [127:64] (Table 117)**: OP = 0x33 (V_WMMA_F32_16X16X128_F8F6F4) for both SCALE and SCALE16. NEG_HI[10] = abs C and NEG[63] = negate C. OPSEL/OPSEL_HI give the A/B types.

### C/D layouts (§4.6.12.2, p150-151; rebuilt from page images)
| Width | VGPRs | Element D[m][n] |
|---|---|---|
| 32-bit 16x16 | 8 | VGPR m&7, lane n + 16*(m>>3) |
| 16-bit 16x16 | 4 | VGPR (m&7)>>1, lane n + 16*(m>>3), bits [15:0] if m even, [31:16] if odd |
| 64-bit 16x16 | 16 | VGPR pair {2*(m&7)+1, 2*(m&7)}, lane n + 16*(m>>3); low dword in the even VGPR |

32x16 F32 (op 136): the guide gives no table. Presumably two 16x16 tiles, M=16..31 in the second 8 VGPRs (unverified).

### A-matrix layouts (B: replace m by n). §4.6.12.2, p151-152, rebuilt from page images
Element A[m][k] sits in lane `m + 16*h` (h = 0 or 1), VGPR `r`, bit offset `b`:

| Width / ops | VGPRs | h | r | b |
|---|---|---|---|---|
| 32-bit 16x4 (F32) | 2 | k>>1 | k&1 | 0 |
| 64-bit (F64; the guide's table is 16x8) | 4 (16x4) | (k>>1)&1 | pair 2*((k&1) + 2*(k>>2)) | 0 |
| 16-bit 16x32 (F16/BF16 dense) | 8 | (k>>3)&1 | ((k>>1)&3) + 4*(k>>4) | 16*(k&1) |
| 8-bit 16x64 / 16x128 (dense FP8/BF8, IU8) | 8 / 16 | (k>>3)&1 | ((k>>2)&1) + 2*((k>>4)&3) + 8*(k>>6) | 8*(k&3) |
| 4-bit 16x128 | 8 | (k>>5)&1 | ((k>>3)&3) + 4*(k>>6) | 4*(k&7) |

Table rows as printed. 16-bit: V0 = K0,1 / K8,9 (lanes 0-15 / 16-31), V1 = K2,3 / K10,11, V3 = K6,7 / K14,15, V4-7 = K16-23 / K24-31. 8-bit: V0 = K0-3 / K8-11, V1 = K4-7 / K12-15, V2 = K16-19 / K24-27, V3 = K20-23 / K28-31, V4-7 = previous +32. 16x128 8-bit is two 16x64 matrices in consecutive VGPRs. 4-bit: V0 = K0-7 / K32-39, ..., V3 = K24-31 / K56-63, V4-7 = previous +64. A 32x128 A matrix is two 16x128 matrices, M=16..31 in the second set of VGPRs.

### F8F6F4 / block-scale data layouts (§4.6.12.6.1, p155-156; rebuilt from page images)
| Type | VGPRs | h | r and bit |
|---|---|---|---|
| FP8/BF8 | 16 | (k>>4)&1 | r = ((k>>2)&3) + 4*(k>>5), byte k&3 (V0 = K0-3 / K16-19, V4 = K32-35 / K48-51, V15 = K108-111 / K124-127) |
| FP6/BF6 | 12 | (k>>5)&1 | 6-VGPR group g = k>>6; inside {V(6g+5)..V(6g)} element k sits at bits 6*(k&31) of the 192-bit concatenation, so elements straddle VGPRs |
| FP4 | 8 | (k>>5)&1 | r = ((k>>3)&3) + 4*(k>>6), nibble 4*(k&7) (same as the 4-bit table above) |

**This FP8 layout differs from the dense FP8/IU8 table above.** The F8F6F4 layout puts 16 contiguous K per lane-half; the dense table puts 8 (see Source notes).

### Sparse (SWMMAC) layouts and index (§4.6.12.3-4.6.12.5, p152-153)
- **B 64x16, 16-bit** (2 groups of K=32): Vn = K0,1 / K16,17, Vn+7 = K14,15 / K30,31, Vn+8 = K32,33 / K48,49, Vn+15 = K46,47 / K62,63. Formula: lane n + 16*((k>>4)&1), r = ((k>>1)&7) + 8*(k>>5), half k&1 (derived).
- **B 128x16, 8-bit**: Vn = K0-3 / K16-19, Vn+3 = K12-15 / K28-31, Vn+4 = K32-35 / K48-51, Vn+7 = K44-47 / K60-63, then Vn+8..15 for K+64. This is the same formula as F8F6F4 FP8 (derived).
- **Packed A**: 16-bit sparse A is 16x32 packed (8 VGPRs) and expands to 16x64. 8-bit sparse A is 16x64 packed (8 VGPRs) and expands to 16x128. B must be dense KxN.
- **16-bit index (one VGPR, SRC2)**: each lane holds 16 two-bit codes. In lane L, code j (bits [2j+1:2j]) applies to A VGPR j>>1, half j&1, of the same lane: bits[1:0] -> V0[15:0], bits[3:2] -> V0[31:16], bits[5:4] -> V1[15:0]. The two codes of a 4-element group are idx0 (lower bits) and idx1, with idx0 < idx1. By the pseudocode, lanes 0-15 cover expanded K 0..31 of row M=lane, and lanes 16-31 cover K 32..63.
- **8-bit index**: bits[1:0] -> V0[7:0], bits[3:2] -> V0[15:8], ... bits[31:30] -> V3[31:24], for lanes 0..31.

### Block-scale formats and combinations (p154-155, table rebuilt from page image)
| | E4M3 scale | E5M3 scale | E8M0 scale |
|---|---|---|---|
| Bias | 7 | 15 | 127 |
| Inf | N/A | N/A | N/A |
| NaN | 111_1111 | 1111_1111 | 11111111 |
| Zero | 000_0000 | 0000_0000 | N/A |
| Max normal | 111_1110 = 1.875*2^8 (as printed) | 1111_1110 = 114688 | 11111111b = 2^127 |
| Min normal | 000_1000 = 2^-6 | 0000_1000 = 2^-14 | 00000000b = 2^-127 |
| Max denorm | 000_0111 = 0.875*2^-6 | 0000_0111 = 0.875*2^-14 | N/A |
| Min denorm | 000_0001 = 2^-9 | 0000_0001 = 2^-17 | N/A |

Legal combinations (A data, A scale -> B data, B scale): {F8,F6,F4}, E8M0 with {F8,F6,F4}, E8M0. {F8,F6}, E8M0 with F4, {E5M3 or E4M3}. F4, {E5M3 or E4M3} with {F8,F6}, E8M0. F4, E5M3 with F4, E5M3. F4, E4M3 with F4, E4M3. Any value in a multi-valued cell is legal. To produce E5M3 scales, use V_CVT_PK_FP8_F32, V_CVT_F32_FP8 or V_CVT_SR_FP8_F32 with CLAMP=1. The result is in [7:0], and FP16_OVFL controls overflow (p155).

### Scale VGPR layouts (§4.6.12.6.2, p156-157; rebuilt from page images)
- **SCALE (block 32), 16-row matrix**: 1 VGPR. Lane m (0-15) holds row m, byte j = K 32j..32j+31. Lanes 16-31 are "unused" in the OPSEL[0]==0 table. The guide says one VGPR holds two sets of 16x4 scales, so the select bit presumably picks lanes 16-31 (inferred).
- **SCALE16 (block 16), 16-row matrix**: 2 even-aligned VGPRs. Lane l holds row l&15. v0 byte j = K 16j..16j+15 and v1 byte j = K 64+16j... Lanes 0-15 and 16-31 each hold a full set.
- **F4 32x128 A, block 32**: 1 VGPR. Lane = M (0..31), byte j = K 32j... **Block 16**: 2 VGPRs, lane = M, v0/v1 bytes as above.
- An SGPR scale source uses only bits [7:0]. Inline constant 0 supplies 0x7F (scale 1.0) (p157).
- Semantics (figure p154): D[m][n] = Ax[m]*Bx[n]*(sum over k in the block of A[m][k]*B[k][n]), summed over blocks, + C.

### MI450 V_NOPs required (§4.6.12.1, p148-149; rebuilt from page images)
| 1st instruction (XDL) | 2nd = XDL WMMA/SWMMAC whose A/B/Index = 1st's D (RAW) | 2nd = VALU reading 1st's D (RAW), writing D (WAW), or writing 1st's A/B/Index (WAR) |
|---|---|---|
| Dense WMMA *F16, *BF16, FP8/BF8 (all 4 combos); F8F6F4/F4 when neither A nor B is F8 | 5 (1 NOP + 4 co-exec slots) | 4 |
| WMMA_IU8; F8F6F4/F4 when A or B is F8 | 9 (1 + 8) | 8 |
| SWMMAC *F16, *BF16, FP8/BF8 (labelled "Dense SWMMAC") | 3 (1 + 2) | 2 |
| SWMMAC_IU8 | 5 (1 + 4) | 4 |

With co-exec disabled: 1 V_NOP for XDL->XDL and none for XDL->VALU. The MI450 table has no row for C (SRC2) = previous D.

### MI430 V_NOPs required (p149)
| 1st | 2nd | Requirement |
|---|---|---|
| any XDL | XDL with C = previous D | no stall if same type, otherwise HW stalls |
| any XDL | XDL with C overlapping previous D | HW stalls until D is written back |
| 16-pass: V_WMMA_*_16X16X32_{F16,BF16}, V_WMMA_{F32,F16}_16X16X64_{FP8,BF8}*, V_WMMA_F32_16x16x128_F8F6F4 (F4 only), V_SWMMAC_*_16X16X64_{F16,BF16}, V_SWMMAC_{F32,F16}_16X16X128_{FP8,BF8}* | XDL A/B/Index overlapping D / VALU RAW, WAW, WAR | 9 (1+8) / 8 |
| 32-pass: V_WMMA_F32_16x16x128_F8F6F4, V_WMMA_{F32,F16}_16X16X128_{FP8,BF8}*, V_WMMA_F32_32X16X128_F4 (not all F4), V_WMMA_I32_16X16X64_IU8, V_SWMMAC_I32_16X16X128_IU8 | same | 17 (1+16) / 16 |
| DGEMM/SGEMM | DGEMM/SGEMM with A/B/Index overlapping previous WMMA D | 1 V_NOP or unrelated VALU |

### MI450-B0 co-execution cycles (§5.3.5.2.2, p221; rebuilt from page image; MI430/Arcadia tables in ch05)
| Op | Data | cycles 0-7 | 8-15 | length (derived) |
|---|---|---|---|---|
| WMMA | F16/BF16 | E E I I E E I I | | 8 |
| WMMA | INT8 | E E I I E E I I | --II--II | 16 |
| SWMMA | F16/BF16/F8 | E E E I E E E I | | 8 |
| SWMMA | INT8 | E E E I E E E I | ---I---I | 16 |
| WMMA 16x16x64 | FP8/BF8 | E E E I | | 4 |
| WMMA 16x16x128 | FP8/BF8; F8F6F4 not both F4 | E E E I E E I I | - | 8 |
| WMMA 16x16x128 | F8F6F4 both F4 | E E E I | | 4 |
| WMMA 32x16x128 | F4 | E E E I E E I I | - | 8 |

WMMA_LD_SCALE normally co-executes in the final cycle of the previous WMMA (stated in the Arcadia part of p222). On MI430, 16x16x128_F8F6F4, F4 and Int8 take 32 cycles (p222).

### Rates and versions
- FP16 WMMA (XDL): MI450 8192, MI430 4096 ops/clk/WGP. FP64 DGEMM: MI450 none, MI430 512 ops/clk/WGP. MI430 has half- or quarter-rate XDL (§1.2, p11).
- B0 doubles F8 and F4 WMMA throughput over A0 and cuts the F8 intermediate accumulator mantissa from 17 to 13 bits (§1.1.2, p7). A0 lacks the _F4 op and has IU4 WMMA, which should not be used (front matter).
- F8/F6/F4 XDL adders are 24-bit, with a low-precision mode used only when SRCA or SRCB is F8/F6/F4 (p2). TF32 WMMA was removed and block-size-16 MX was added (p1).

## Code Examples
Sparse A expansion from the guide (§4.6.12.4, p153), condensed:
```
for row in 0..15: for col in 0..63 step 4:          // col = expanded K
  bit  = col[4:2]*4 ;  lane = col[5]*16 + row
  idx0 = VGPR[SRC2][lane][bit+1:bit] ; idx1 = VGPR[SRC2][lane][bit+3:bit+2]
  v0 = Packed_A[row][col/2] ; v1 = Packed_A[row][col/2+1]
  A[row][col+0] = idx0==0 ? v0 : 0
  A[row][col+1] = idx0==1 ? v0 : idx1==1 ? v1 : 0
  A[row][col+2] = idx0==2 ? v0 : idx1==2 ? v1 : 0
  A[row][col+3] = idx1==3 ? v1 : 0
```
Hazard spacing on MI450 (illustrative, counts from p148; not a guide listing):
```
v_wmma_f32_16x16x32_f16 v[0:7], v[8:15], v[16:23], 0       ; C = inline 0
v_wmma_f32_16x16x32_f16 v[0:7], v[24:31], v[32:39], v[0:7] ; C = previous D: no MI450 rule listed
v_nop                                                       ; 4 V_NOPs or 4 independent VALU ops
v_nop
v_nop
v_nop
v_add_f32 v40, v0, v41                                      ; VALU RAW on D
```

## Key Takeaways
1. Every WMMA operand is an even-aligned VGPR block, and EXEC must be all 1s. C can be inline 0. For SWMMAC, C lives in VDST and SRC2 is the index.
2. Hardware does not interlock XDL with co-executing VALU. Pad with V_NOPs or independent VALU ops as the per-op tables say: MI450 4/8/2/4 for VALU and 5/9/3/5 for XDL A/B consumers. MI430 is 8/16 and 9/17.
3. S_DELAY_ALU treats XDL WMMA as TRANS (DEP codes 5-7). It is a performance hint, and the guide lists only V_NOP or independent VALU ops as satisfying the hazard rules.
4. 8-bit layouts differ between dense FP8/IU8 WMMA, F8F6F4 and sparse B. Build each from its own formula.
5. Block-scaled MX: V_WMMA_SCALE (block 32, 1 VGPR per matrix) or SCALE16 (block 16, 2 VGPRs), with E8M0/E5M3/E4M3 scales. Apply the VOP3PX2 bug workarounds (SRC2 = 0x100, clause rules).
6. Check MI450-A0, MI450-B0 and MI430 differences: F64 WMMA is MI430-only. The 32x16x128 F4 ops are B0-only. FP8 runs 2x faster in B0.

## Connects To
- ch01-introduction.md: A0 vs B0 table, MI430 rates, known bugs (VOP3PX2), co-execution overview.
- ch03-wave-state.md: SCHED_MODE DISABLE_XDL_ARB_STALL, FP16_OVFL mode bit, VGPR-MSB addressing.
- ch04b-dependencies-and-scheduling.md: S_DELAY_ALU codes, VA_VDST ordering, co-execution hazards.
- ch04d-valu.md: VOP3P packed-math fields, inline-constant rules for WMMA.
- ch04f-lds-and-buffer.md: DS_LOAD_TR16_B128, DS_LOAD_TR4_B64, DS_LOAD_TR6_B6_B96, DS_LOAD_TR8_B4_B64 (LDS-to-VGPR load with transpose, §4.7.2.4, p166).
- ch04g-global-flat-async.md: GLOBAL_LOAD_TR_* (§4.9.10, p193-195). The sparse-matrix load is two 16x16 loads into consecutive VGPRs (p152).
- ch05-shader-performance.md: full co-execution cycle tables (MI430, Arcadia).
- ch11-microcode-formats.md, ch11b-opcode-index.md: VOP3P and VOP3PX2 encodings and opcodes.

## Source notes
- **Rebuilt from page images**: Table 59, the NEG/OPSEL tables (p146-147), both hazard tables (p148-149), all C/D, A and F8F6F4 layout tables (p150-156), the scale-format table (p154), the scale layouts (p157) and the co-exec table (p221). Mappings marked "Formula" or (derived) were turned into bit formulas from those tables and checked against every printed row.
- The 8-bit A table prints "K=3 in [31:16]"; it should be [31:24]. The 64-bit C/D bullet says "K=0, M=0" where it means N=0, M=0.
- The 64-bit A table is titled 16x8 (8 VGPRs), but the F64 op is 16x16x4. The use of only its first 4 VGPRs is (derived).
- Dense FP8/IU8 8-bit layout (K bit 3 selects the lane half) differs from the F8F6F4 and sparse-B 8-bit layouts (K bit 4). The dense 16-bit layout likewise differs from the sparse 16-bit B layout. Verify with the AMD Matrix Instruction Calculator (p144) before reusing loaders.
- The 16-bit index pseudocode (lane 0 covers packed K 0..15) conflicts with the dense 16x32 A table (packed K 8..15 in lanes 16-31). The bit-to-VGPR wording (code j -> V(j>>1) half j&1) is consistent with the pseudocode only if packed A uses the sparse-B-style layout.
- 8-bit index: one 32-bit VGPR covers only packed A V0..V3 (16 codes per lane), but packed A takes 8 VGPRs. The guide does not say where the codes for V4..V7 come from. The text also says "V0[31:30]" where it means index bits [31:30].
- SWMMAC_BF16F32 reads C as F32 and writes BF16 through the same VDST. The VGPR count for that is not explained.
- p147 table: AMR/BMR/PRED and ISA[23] are Arcadia-only. Its FP16 row shows "-" for C neg/abs, unlike p145-146. p146 shows LD_SCALE NEG = 0, but p147 and Table 116 use the NEG bits as the scale format.
- p146 gives OP as 7 bits. B0 grew it to 8 (p8), and opcodes 128-136 need 8 bits.
- p147 says XDL does not co-execute with transcendental ops. §5.3.5.2.2 (p221) allows WMMA then trans.
- The hazard tables say V_NOP count = co-exec slots. That matches the I-slot count for F16/INT8 and the SWMMAC rows but not for FP8/F8F6F4 (1 or 3 I slots vs 4 or 8 V_NOPs). Use the hazard table. The guide does not say how co-exec is "disabled". "-" in the cycle 8-15 column was read as "no further cycles".
- E4M3 max normal 111_1110 is printed as 1.875*2^8; by the bit pattern it is 1.75*2^8 = 448 (derived). E8M0 11111111 is listed as both NaN and max normal 2^127.
- Clause bug: §1.1.4 (p10) lists it under MI450-A0 and says LD_SCALE+WMMA counts as 1 instruction. p155 says "MI450" and that it counts as 2.
- Table 116 says unlisted bits must be 0, but the bug workaround (p158) requires SRC2 bits [58:50] = 0x100. VOP3PX2 is described (p321) as used only for the 16x16x128 SCALE ops. The WMMA-half opcode for the SCALE 32x16x128_F4 ops is not given (presumably 136).
- Flagged text: "AMD: has this statement below been verified?" on the VGPR-MSB rule (p156). "(or maybe: V_WMMA_LD_SCALE_PAIRED_B32 ...)" (p158). The block-16 scale table is titled OPSEL[0]==0 yet shows both lane halves filled. The AscSel/BscSel semantics are not spelled out. Table 4 (p8) lists the 16x16x128 FP8/BF8 WMMAs as new in B0, but §4.6.12 does not mark them B0-only.
- "EXEC must be all 1s" (p147) vs "math forces EXEC to all 1s" (p144).
