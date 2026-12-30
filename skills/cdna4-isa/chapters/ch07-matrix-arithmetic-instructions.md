# Chapter 7: Matrix Arithmetic Instructions

## Core Idea
MFMA, block-scaled MFMA (`V_MFMA_SCALE_*`) and sparse SMFMAC ops run for 8 to 64 cycles on the matrix core, an engine built from 4x1 by 1x4 outer products. Operands are placed by closed-form lane/item formulas, except some 8-VGPR operands, which follow per-type tables. Results are not forwarded, so software inserts the Table 38 waits, keyed on the first op's pass count (1 pass = 4 clocks).

## Frameworks Introduced
- **Naming `V_MFMA_[out]_[M]X[N]X[K][_[B]B]_[in]`**: B is the number of blocks (1 if omitted). The op computes `D[b,i,j] = C[b,i,j] + sum_k A[b,i,k]*B[b,k,j]`, where A is MxK, B is KxN and C/D are MxN. `_F8F6F4` ops pick the A and B formats per instruction. The `V_MFMA_SCALE_` prefix adds per-32-K block scales.
- **General input layout (Sec. 7.1.4.1)**: each lane holds `K_L = K/(64/(M*B))` consecutive K values. The formula is under Code Examples. For one block, K_L = K/4 on 16x16 shapes and K/2 on 32x32 shapes (derived).
- **General output layout (Sec. 7.1.4.2)**: H = 4 (H = 1 for F64), `B_I = ceil(64/(N*M/H))`, `M_I = (64/B_I)/N` and `G = M/(H*M_I)`. C uses the same layout as D. `/` means floor.
- **Item packing (Sec. 7.1.4)**: items are packed little-endian into 32-bit registers.
  - 64-bit: register pair, low half first. 32-bit: 1 per register. 16-bit: 2 per register (even item in [15:0]). 8-bit: 4 per register. 4-bit: 8 per register (item 0 in [3:0]).
  - 6-bit: six contiguous registers act as one 192-bit value of 32 items, with item n at bits [6n+5:6n] (items can straddle registers).
- **Block scaling (Sec. 7.2)**: one E8M0 scale per 32 consecutive K values of each A row or B column, applied after the dot product and before accumulation. Only the 4-dword `V_MFMA_SCALE_F32_*_F8F6F4` ops load scales, and the scales do not carry over to later MFMAs.
- **Broadcast fields CBSZ / ABID / BLGP (Sec. 7.1.6)**: on ordinary MFMAs they remap which lane A (CBSZ/ABID) or B (BLGP) is read from. F64 repurposes them for negation, F8F6F4 for formats and scale enable, and SMFMAC for index-set selection.

## Key Concepts
- **AccVGPRs**: the matrix core's own register file. ACC[0]/ACC[1] pick the file for A/B and ACC_CD for C/D (0 = arch, 1 = Acc). Move data with V_ACCVGPR_READ/WRITE.
- **Alignment**: operand registers must be contiguous. Sec. 7.1 aligns the first register to the operand's register count (v4..v7 is allowed for a 4-register A, v5..v8 is not). The control tables only require even alignment.
- **Pass**: 4 clocks, so passes = cycles/4. F8F6F4 cycles double (16->32, 32->64) when A or B is FP8/BF8.
- **XDLOP / DGEMM / DLop (Sec. 7.6)**: matrix math on {I8, F16, BF16} / V_MFMA...F64 / dot products. Table 38 also uses SGEMM, which it never defines.
- **F8F6F4 formats**: CBSZ[2:0] sets the A format and BLGP[2:0] the B format, in any mix. Codes: 0 = E4M3 FP8, 1 = E5M2 BF8, 2 = E2M3 FP6, 3 = E3M2 BF6, 4 = E2M1 FP4. A and B each take 8 VGPRs for F8, 6 for F6 and 4 for F4.
- **E8M0 scale**: 8-bit exponent, bias 127. Valid values are -127..127, 0xFF is NaN, and 0x7F means 1.0.
- **SMFMAC**: A is 4:2 structured-sparse (2 of every 4 K values are zero) and stored compressed 2:1. 2-bit position indices sit in the Src2 VGPR. C and D are the same registers (VDST). Only A can be sparse.

## Mental Models
- **Think of C/D as 4-row x N tiles.**
  - 32x32 (Sec. 7.1.3.1): D[b,i,j] is in reg `16b + 4(i/8) + i%4`, lane `j + 32*((i/4)%2)`.
  - 16x16 with 1 block: reg `i%4`, lane `j + 16*(i/4)` (derived).
  - 4x4x4_16B: reg `i%4`, lane `j + 4b`.
- **Think of lanes as indexing A's rows and B's columns.** With g = l/M, lane l holds A row (or B column) l%M and k = g*K_L .. g*K_L+K_L-1.
- **Treat 8-VGPR operands as two K halves.** FP8 F8F6F4 and the newer SMFMAC B operands follow the split-K tables below, not the formula. The guide does not reconcile the two, so verify with a unit test. FP4 and FP6 do follow the formula (K_L = 32).
- **F64 output has H = 1.** For 16x16x4_F64, D[i,j] is in regs `2*(i/4)` (low) and `+1` (high), lane `j + 16*(i%4)`.
- **Chain accumulations through an identical vDst/SrcC**: same pass count, same start and same size. That costs 0 waits (2 for a 2-pass op). Any partial overlap costs the full wait.

## Anti-patterns
- **Using an XDL result too early**: reading it with VALU, VM, LDS, FLAT or export, or feeding it as SrcA/B, needs 5/8/12/20 waits at 2/4/8/16 passes.
- **VALU overwriting a VGPR an in-flight XDL/SMFMAC still reads as SrcC (WAR)**: needs 1/3/7/15 waits.
- **`V_CMPX` writing EXEC right before `V_MFMA`**: needs 4 waits.
- **`V_MFMA_SCALE_*` with ABID[0] = 0**: every scale is silently forced to 1.0 (exponent 0x7F).
- **Expecting broadcast on F8F6F4**: CBSZ and BLGP hold the formats there, so no broadcast happens.
- **Back-to-back conversions from F32 into different halves or bytes of one VGPR**: no 4-cycle forwarding. Put a NOP or another VGPR's write between them.
- **SMFMAC index in AccVGPRs**: Src2 must be an arch VGPR (it acts as if ACC_CD = 0). ACC_CD selects only D's register file.
- **Illegal broadcast settings**: `(1<<CBSZ)` greater than the block count (undefined), CBSZ > 4, or `ABID >= (1<<CBSZ)`.
- **Running FP8/BF8 without `SH_MEM_CONFIG[8] = 1`**: results are wrong.

## Code Examples
```
// Sec. 7.1.4 placement formulas (integer division = floor)
K_L      = K / (64 / (M * B))
A[b,i,k] -> item k % K_L, lane i + M*(b + B*(k / K_L))
B[b,k,j] -> item k % K_L, lane j + N*(b + B*(k / K_L))
D[b,i,j] -> item (i%H) + H*(i/(H*M_I) + G*(b/B_I)),
            lane j + N*((i/H)%M_I + M_I*(b%B_I))
// 32x32x1_2B: H=4 B_I=1 M_I=2 G=4    4x4x4_16B: H=4 B_I=16 M_I=1 G=1
// 32x32x64 FP4 (Sec. 7.1.5.1): K_L = 32; A[i,k] -> item k%32, lane i + 32*(k/32)
// A broadcast: S = 64/(1<<CBSZ);  p_a(l_a) = (l_a % S) + S*ABID
// CBSZ=1, ABID=1 on V_MFMA_F32_32X32X1_2B_F32:  D[b,i,j] = C[b,i,j] + A[1,i,0]*B[b,0,j]
```
```
; illustrative, not from the guide (LLVM-style syntax; s_nop N = N+1 wait states per ch12)
v_mfma_f32_32x32x16_bf16 v[0:15], v[16:19], v[20:23], v[0:15]  ; 32 cyc = 8 passes
v_mfma_f32_32x32x16_bf16 v[0:15], v[24:27], v[28:31], v[0:15]  ; identical vDst/SrcC: 0 waits
s_nop 7
s_nop 3                                   ; 8+4 = 12 waits: XDL 8-pass -> VALU RAW
v_cvt_pk_bf16_f32 v40, v0, v1
```
- **What it demonstrates**: the lane/item/register mappings, the broadcast rewrite, and how a pass count turns into NOPs.

## Reference Tables
**Dense MFMA (Table 28; reconstructed from page 43, where Docling split the grouped type cells).** Passes = cycles/4. VGPR counts are derived from Sec. 7.1.4, except the F8F6F4 counts, which are printed.

| Opcode(s) | Variant (blocks, cycles) | A/B VGPRs | C/D VGPRs |
|---|---|---|---|
| `V_MFMA_F32_{*}_F32` | 32x32x1_2B (2,64), 16x16x1_4B (4,32), 4x4x1_16B (16,8), 32x32x2 (1,64), 16x16x4 (1,32) | 1 | 32/16/4/16/4 |
| `_F16`, `_BF16` | 32x32x4_2B (2,64), 16x16x4_4B (4,32), 4x4x4_16B (16,8), 32x32x8 (1,32), 16x16x16 (1,16) | 2 | 32/16/4/16/4 |
| `_F16`, `_BF16` | 16x16x32 (1,16), 32x32x16 (1,32) | 4 | 4/16 |
| `V_MFMA_I32_{*}_I8` | 32x32x4_2B (2,64), 16x16x4_4B (4,32), 4x4x4_16B (16,8) | 1 | 32/16/4 |
| `V_MFMA_I32_{*}_I8` | 32x32x16 (1,32), 16x16x32 (1,16) | 2 | 16/4 |
| `V_MFMA_I32_{*}_I8` | 16x16x64 (1,16), 32x32x32 (1,32) | 4 | 4/16 |
| `V_MFMA_F64_{*}_F64` | 16x16x4 (1,64), 4x4x4_4B (4,32) | 2 | 8/2 |
| `V_MFMA_F32_{*}_{BF8,FP8}_{BF8,FP8}` | 16x16x32 (1,16), 32x32x16 (1,32) | 2 | 4/16 |
| `V_MFMA_[SCALE_]F32_16X16X128_F8F6F4` | (1, 16 or 32) | F8 8, F6 6, F4 4 | 4 |
| `V_MFMA_[SCALE_]F32_32X32X64_F8F6F4` | (1, 32 or 64) | F8 8, F6 6, F4 4 | 16 |

**Controls.**

| Control | Non-F8F6F4 MFMA | F8F6F4 (incl. SCALE) | SMFMAC |
|---|---|---|---|
| Denorm | MODE ignored, denorms kept | same | same |
| Clamp | MODE.FP16_OVFL: F32 overflow -> +/-MAX (else +/-INF); I32 saturates (else carry dropped) | same | same |
| Round | forced RNE | same | same |
| Exceptions | none | none; no imod/omod | none |
| Sources | Src0/1 VGPR only; Src2 may be a constant; even-aligned | Src0/1 VGPR/AccVGPR; Src2 VGPR/AccVGPR/constant; even-aligned | Src0/1/VDST VGPR/AccVGPR, even-aligned; Src2 arch VGPR, any alignment |
| Scale | not supported (F16/BF16/I8) | E8M0; ABID[0]=1 required on SCALE ops | not supported |

Sec. 7.4 contradicts two cells: `V_MFMA_F32_*_F32` inputs honor MODE denorm control, and DGEMM supports exceptions. C, D and F16/BF16/FP8/BF8 inputs never flush denorms. F64 ignores MODE (RNE, denorms kept). I8 products are sign-extended to 32 bits before accumulation.

**Dense FP4/FP6/FP8 A/B layouts (Sec. 7.1.5.1; reconstructed from the page images on pages 51-52).** Entries are k ranges per lane group. The row/column index is l%16 on 16x16 and l%32 on 32x32.

| Type, shape | Regs | Lanes 0-15 | 16-31 | 32-47 | 48-63 |
|---|---|---|---|---|---|
| FP4 16x16x128 | v0-v3 | 0-31 | 32-63 | 64-95 | 96-127 |
| FP4 32x32x64 | v0-v3 | 0-31 | 0-31 | 32-63 | 32-63 |
| FP6 16x16x128 | v0-v2 / v3-v5 | 0-15 / 16-31 | 32-47 / 48-63 | 64-79 / 80-95 | 96-111 / 112-127 |
| FP6 32x32x64 | v0-v2 / v3-v5 | 0-15 / 16-31 | 0-15 / 16-31 | 32-47 / 48-63 | 32-47 / 48-63 |
| FP8 16x16x128 | v0-v3 / v4-v7 | 0-15 / 64-79 | 16-31 / 80-95 | 32-47 / 96-111 | 48-63 / 112-127 |
| FP8 32x32x64 | v0-v3 / v4-v7 | 0-15 / 32-47 | 0-15 / 32-47 | 16-31 / 48-63 | 16-31 / 48-63 |

The BF16 and IU8 layouts printed in the same section match the general formula (derived check).

**BLGP (Table 29)**: the source lane for B is

| Value | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| Lane | l_b | l_b%32 | l_b%32+32 | (l_b+16)%64 | l_b%16 | l_b%16+16 | l_b%16+32 | l_b%16+48 |

CBSZ is 3 bits (largest legal value 4). ABID is 4 bits and picks source lanes `S*ABID .. S*ABID+S-1`. F64 MFMAs ignore CBSZ and ABID, and BLGP[0], [1] and [2] negate A, B and C.

**Scaled MFMA (Sec. 7.2.1)**:
- **Encoding**: 4 dwords, a "load-scale" VOP3P followed by the MFMA VOP3P (OP = the SCALE opcode). Dword 0 bits [31:16] are 0xD3AC per the prose, but 0xCC35 per the operand table.
- **Scale operands**: SRC0 is the A scale and SRC1 the B scale. Each is a VGPR or an inline float, of which only the exponent is used.
- **Byte select**: `{OP_SEL_HI[0],OP_SEL[0]}` (A) and `{OP_SEL_HI[1],OP_SEL[1]}` (B) pick byte 00 = [7:0], 01 = [15:8], 10 = [23:16] or 11 = [31:24] for all lanes. One VGPR therefore holds 4 sets of scales.
- **Scale lane layout**: on 16x16x128, lane l carries row `l%16`, K block `l/16` (64 bytes, a quarter of a VGPR). On 32x32x64 it carries row `l%32`, K block `l/32`. Only A (M) is shown; B presumably uses N the same way.

**Small floats (Table 30)**:

| Fmt | Type | Bias | +/-0 | +/-Inf | NaN | Max | Min norm | Min denorm |
|---|---|---|---|---|---|---|---|---|
| FP16 | E5M10 | 15 | 0x0000/0x8000 | 0x7C00/0xFC00 | IEEE | 65504 | 6.10352E-05 | 5.96046E-08 |
| FP8 | E4M3 | 7 | 0x00/0x80 | none | 0x7F/0xFF | 448 | +/-2^-6 | +/-2^-9 |
| BF8 | E5M2 | 15 | 0x00/0x80 | 0x7C/0xFC | 0x7D-7F/0xFD-FF | 57344 | +/-2^-14 | 2^-16 |
| FP6 | E2M3 | 1 | 0 | none | none | 7.5 | 1.0 | 0.125 |
| BF6 | E3M2 | 3 | 0 | none | none | 28.0 | 0.25 | printed 0.0675 (S.000.11); derived 0.0625 (S.000.01) |
| FP4 | E2M1 | 1 | 0 | none | none | 6.0 | 1.0 | 0.5 |

**Conversions (Table 31; VOP3 unless noted)**:
- **CVT_PK_FP8_F32 / _BF8_F32**: two F32 to two 8-bit values, RNE. Op_Sel[3] picks the destination half (0 = [15:0], 1 = [31:16]); the other half is kept (ch12). Neg/abs are honored; clamp/omod are ignored.
- **CVT_SR_FP8_F32 / _BF8_F32**: Src1 is a U32 random value, added before truncation. Op_Sel[3:2] = 00/01/10/11 writes byte [7:0]/[15:8]/[23:16]/[31:24] and keeps the other 24 bits.
- **CVT_SR_FP16_F32 (mnemonic V_CVT_SR_F16_F32) / _BF16_F32**: Op_Sel[3] picks the half.
- **CVT_PK_F32_FP8 / _BF8** and **CVT_F32_FP8 / _BF8**: VOP1 with SRC0 = "SDWA". The VGPR and SRC0_SELECT go in the SDWA word. The PK form uses Op_Sel[0] to pick the source half and writes dst, dst+1 (dst must be even).
- **Inputs**: CVT_SR_* and CVT_PK_* accept VGPRs only.
- **F32 to FP8/BF8 overflow (MODE.FP16_OVFL)**: NaN stays NaN. +/-Inf or out-of-range values become +/-max_E4M3 / +/-max_E5M2 if the flag is 1, else NaN (FP8) / +/-Inf (BF8).

**Scaled converts (Table 32, all VOP3)**:
- **Names**: the table's `CVT_SCALE_*` are the `V_CVT_SCALEF32_*` mnemonics, with `PK32`/`2XPK16` for 6-bit (e.g. `V_CVT_SCALEF32_2XPK16_FP6_F32`).
- **Coverage**: PK and SR forms convert FP4/FP6/BF6/FP8/BF8 to and from F32/F16/BF16. Also listed: `CVT_PK_F16_F32`, `CVT_PK_BF16_F32`, `CVT_F32_BF16`, `ASHR_PK_{I8,U8}_I32`.
- **Rules**:
  - Scale: E8M0, bias 127.
  - Modifiers: none on F4/F6/F8 sources. No OMOD or DPP.
  - Denorms: F32 sources follow MODE; F4/F6/F8 always keep denorms.
  - FP16_OVFL: affects F8 destinations only.
  - F4/F6 results saturate (sign kept), and results below the minimum subnormal become 0.
  - Multi-pass SR (to FP4/FP6): a new random value is made each pass via V_PRNG_B32; the random VGPR is not written.

**Sparse SMFMAC (Table 33).** 16x16 shapes take 16 cycles and 32x32 shapes 32. C/D is 4 VGPRs for 16x16 and 16 for 32x32 (derived).

| Ops | Shapes | A / B VGPRs | Index sets per Src2 VGPR |
|---|---|---|---|
| `_F16`, `_BF16` | 16x16x32, 32x32x16 | 2 / 4 | 4 x 8-bit; ABID[1:0] picks if CBSZ[1:0]=0, else [7:0] |
| `_I8`, `_{BF8,FP8}_{BF8,FP8}` | 16x16x64, 32x32x32 | 2 / 4 | 2 x 16-bit; ABID[0] picks if CBSZ[1:0]=0, else [15:0] |
| `_F16`, `_BF16` | 16x16x64, 32x32x32 | 4 / 8 | 2 x 16-bit per layout (Set1 = [31:16]); ABID[0] picks if CBSZ[1:0]=0 |
| `_I8`, `_{BF8,FP8}_{BF8,FP8}` | 16x16x128, 32x32x64 | 4 / 8 | 1 x 32-bit; CBSZ/ABID ignored |

- **Index bits**: bits [2n+1:2n] of a set give the K position (0-3) of stored A element n: the 16-bit halves V0[15:0], V0[31:16], ... or the bytes. Within each pair, idx0 < idx1.
- **B layouts**: 4-VGPR B follows the formula. 8-VGPR B is split into K halves: 16x16x64 F16 uses v0-v3 for k = 8g.. and v4-v7 for 32+8g..; 16x16x128 I8 uses 16g.. and 64+16g...
- CBSZ and ABID only pick the index set and never broadcast A.

**Required independent instructions (Table 38; reconstructed from page images 66-69, where Docling jumbled the XDL/SGEMM values).** The four values per condition are unlabeled. The pass mapping is **inferred** from one Comments cell, which pairs 4/6/10/18 with V_MFMA_F32_4X4X4F16, _16X16X16F16, _32X32X8F16 and _32X32X4F16 (8/16/32/64 cycles in Table 28).

| First (writes VGPR unless noted) | Second | Waits (2/4/8/16 passes) |
|---|---|---|
| Non-DLops VALU | V_MFMA*/V_SMFMA* reads it | 2 |
| DLops | same opcode reads as SrcC / as SrcA,B; any other op R/W | 0 / 3 / 3 |
| XDL or SMFMAC | XDL SrcC or SMFMAC C, **exactly same** as 1st vDst | 2 / 0 / 0 / 0 |
| XDL or SMFMAC | XDL SrcC or SMFMAC C, overlapped | 4 / 6 / 10 / 18 |
| XDL or SMFMAC | S/DGEMM SrcC | 3 / 6 / 10 / 18 |
| XDL or SMFMAC | V_MFMA SrcA/B; SMFMAC SrcA/B/index | 5 / 8 / 12 / 20 |
| XDL or SMFMAC | VM/LDS/FLAT/Export read (overlap); VALU RAW/WAW | 5 / 8 / 12 / 20 |
| SGEMM | SGEMM SrcC exactly same | 2 / 0 / 0 / 0 |
| SGEMM | S/DGEMM SrcC overlapped | 2 / 4 / 8 / 16 |
| SGEMM | XDL SrcC or SMFMAC C overlapped | 0 |
| SGEMM | S/DGEMM or V_MFMA SrcA/B; SMFMAC SrcA/B/index | 4 / 6 / 10 / 18 |
| SGEMM | VM/LDS/FLAT/Export read; VALU RAW/WAW | 4 / 6 / 10 / 18 |
| V_MFMA_16x16x4_F64 | same-op SrcC exact 0; S/DGEMM SrcC overlap 17; XDL SrcC or SMFMAC C overlap 0; any SrcA/B (incl. index) 19; VALU RAW/WAW 19; VM/LDS/FLAT/Export read 18 | - |
| V_MFMA_4x4x4_F64 | same-op SrcC exact 4; S/DGEMM SrcC overlap 4; XDL/SMFMAC C overlap 0; any SrcA/B 6; VALU RAW/WAW 6; VM/LDS/FLAT/Export read 9 | - |
| V_CMPX* (writes EXEC) | V_MFMA* | 4 |
| XDL/SMFMAC reads SrcC | VALU writes an overlapping VGPR (WAR) | 1 / 3 / 7 / 15 |

"Exactly same" means the same pass count and the same vDst/SrcC start and size. SMFMAC reads C from vdst.

**Source issues (flagged)**, besides the alignment, denorm/exception, SGEMM and FP8-layout conflicts noted above:
- **Scale encoding (Sec. 7.2.1)**: given as both 0xD3AC and 0xCC35. Only 0xD3AC decodes as a VOP3P (OP = 44, derived from ch13).
- **Table 38, 4x4x4_F64**: the comment "only 1 software wait" sits next to the value 6.
- **Text errors**:
  - Sec. 7.1.4: "item 4 in bits 35-30" should be item 5.
  - Sec. 7.1.6.1: the ABID = 1 source is lanes 32-63, not "the first 32 lanes".
  - Sec. 7.1.6.2: "as if BLGP==0" presumably means CBSZ==0.
  - Table 30: the FP4 min denorm is printed "S.0.01".
- **SMFMAC (Sec. 7.5)**: "A 2 / B 4 / C 16 VGPRs" holds only for the older shapes and 32x32. "8 bit sets" for the newer 16-bit shapes conflicts with the layout table. "[16:8]" means [15:8].

## Key Takeaways
1. Passes = cycles/4 and key every wait. XDL-to-VALU/VMEM RAW costs 5/8/12/20 waits; SGEMM costs 4/6/10/18.
2. Map fragments with the K_L and H/B_I/M_I/G formulas, but use the printed split-K tables for 8-VGPR operands.
3. F8F6F4: CBSZ sets the A format, BLGP the B format, and ABID[0] = 1 enables scales. Ops with FP8/BF8 on either side take 2x the cycles.
4. Block scales are E8M0, one per 32 K values per row or column, delivered only by the 4-dword `V_MFMA_SCALE_*`. OPSEL picks the byte, so one VGPR holds 4 scale sets.
5. FP8 is E4M3 (bias 7, max 448, NaN 0x7F/0xFF, no Inf) and BF8 is E5M2 (bias 15, has Inf). Set `SH_MEM_CONFIG[8]` and choose saturation with MODE.FP16_OVFL.
6. MFMA ignores EXEC, always rounds RNE, and keeps denorms except on `_F32` inputs.

## Connects To
- **ch03**: the MODE register (FP16_OVFL, denorm, round) and AccVGPR allocation.
- **ch04**: Table 11 software wait states and S_NOP (manual hazards beyond Table 38).
- **ch06**: VOP3P/SDWA/OPSEL encodings, packed converts and the V_CVT_SCALEF32_* list.
- **ch09 / ch10 / ch11**: buffer/global/LDS loads (including DS_READ_*_TR_*) that feed fragments.
- **ch12**: pseudocode for V_MFMA*, V_SMFMAC*, V_CVT_* and V_PRNG_B32.
- **ch13**: VOP3P-MAI fields CBSZ [10:8], ABID [14:11], ACC_CD [15], ACC and BLGP, and the Table 90 opcodes.
- **AMD Matrix Instruction Calculator**: per-instruction register/lane maps.
