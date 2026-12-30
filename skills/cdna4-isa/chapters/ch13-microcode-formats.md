# Chapter 13: Microcode Formats

## Core Idea
Every gfx950 instruction is a 32- or 64-bit word (a scaled MFMA is two 64-bit VOP3P words). Its high bits (ENCODING) pick the format, and its source fields draw from one shared operand-code space. Use this chapter to hand-decode ISA dumps and ATT traces, to check which operands an encoding accepts, and to find modifier bits: OPSEL, NEG, CBSZ/ABID/BLGP, ACC, SC0/SC1/NT, SADDR, DPP and SDWA.

## Key Concepts
- **Byte order and defaults**: Little endian; in a 64-bit format bits [63:32] are the second dword. Every field defaults to 0, and unlisted bits are reserved.
- **Type suffixes**: B = binary, F = float, U = unsigned, S = signed, plus a size (F32, B16). The text says the *last* suffix is the result type, but the opcode names put the result first (V_CVT_F32_BF16, V_DOT2_F32_BF16). Read names destination-first.
- **Literal (code 255)**: A 32-bit dword that follows SOP2, SOP1, SOPC, VOP1, VOP2 or VOPC.
- **SDWA/DPP escape**: Set VALU SRC0 to 249 (SDWA) or 250 (DPP). The real VGPR SRC0 then moves into a second dword that takes the literal's slot. SALU source lists mark 249-250 reserved.
- **e32 vs e64**: In VOP1/VOP2/VOPC, SRC1 must be a VGPR (8-bit VSRC1) and a compare writes VCC. VOP3A has 3 full 9-bit sources plus ABS/NEG/OMOD/CLMP/OPSEL; a VOP3 compare writes any SGPR pair, placed in VDST [7:0] (llvm-mc, derived check).
- **VOP3B**: A VOP3 layout with SDST [14:8] instead of ABS/OPSEL. Only 10 ops use it: V_ADD_CO_U32 281, V_SUB_CO_U32 282, V_SUBREV_CO_U32 283, V_ADDC_CO_U32 284, V_SUBB_CO_U32 285, V_SUBBREV_CO_U32 286, V_DIV_SCALE_F32/F64 480/481, V_MAD_U64_U32 488, V_MAD_I64_I32 489.
- **ACC bits**: DS [25] and MUBUF/MTBUF/FLAT [55] mean VDATA/VDST is an AccVGPR. MAI ACC_CD [15] means SRC-C and VDST are AccVGPRs. MAI ACC [60:59] selects AccVGPR for SRC-A (bit 0) and SRC-B (bit 1).
- **Scope bits**: Buffer and flat use SC0/SC1 (scope) and NT (non-temporal). SMEM still uses GLC [16].

## Mental Models
- **Decode most-specific prefix first.** SOPK, SOP1, SOPC and SOPP all start with `10`, so test them before SOP2. VOP3P (110100111) also starts with the VOP3 prefix 110100, so test it before VOP3. Seen through a 10-bit VOP3 OP field, VOP3P op N reads as 896 + N (derived).
- **One VALU opcode space in VOP3**: 0-255 = VOPC (same numbers), 256 + op = VOP2, native VOP3 ops start at 450 in Table 85. The guide prints VOP1 at 384 + op, but see the anti-pattern below.
- **Treat F8F6F4 MFMA fields as different fields.** On the *_F8F6F4 MFMAs (plain and SCALE), CBSZ and BLGP select the A and B data formats instead of broadcast and swizzle, and on the SCALE variants ABID[0] must be 1 to apply the scales (Ch 7, section 7.1.5).

## Anti-patterns
- **Trusting the guide's VOP1-in-VOP3 numbers (Table 85)**: The guide prints 384 + op (V_MOV_B32 385, V_CVT_F32_FP8 468), which collides with native ops 450-475 (V_MAD_I32_I24 450 ... V_SAD_U16 475). `llvm-mc -mcpu=gfx950` encodes VOP1 e64 as **320 + op** (v_mov_b32_e64 = 321, v_cvt_f32_fp8_e64 = 404; derived check). VOP2 (256 + op) and spot-checked native VOP3 numbers match llvm-mc.
- **Trusting the printed VOP3P OPSEL_HI map**: The guide says src0 = [14], src1 = [60], src2 = [59]. llvm-mc for gfx950 puts op_sel_hi src0 at [59], src1 at [60] and src2 at [14] (derived check). This also decides which bits pick the A and B scale bytes on scaled MFMA.
- **Using a literal or SGPRs as MFMA sources**: The MAI SRC tables mark codes 0-107, 209-239 and 249-255 reserved, and 108-127 are not listed. Only 128-208, 240-248 (as float32) and VGPRs are legal. F8F6F4 SRC0/1 take only VGPRs or AccVGPRs.
- **Putting a literal in an e64 instruction**: The VOP3A/B/P source tables still list 249 SDWA, 250 DPP and 255 literal. llvm-mc rejects literal operands in gfx950 VOP3 (derived check).
- **Using DPP on 64-bit data with anything but DPP_ROW* (150-15F)**: The guide says DPP_ROW* is the only legal control for 64-bit data.
- **Using a negative offset on FLAT_* or on S_BUFFER_***: FLAT offsets are 12-bit unsigned, and signed SMEM offsets work only with S_LOAD/S_STORE.
- **Setting CBSZ above log2(blocks)**: It is illegal even though the field accepts 0-4.

## Code Examples
```c
// Illustrative, not from the guide: classify by first dword w (most specific first).
if      ((w >> 23) == 0x17D) fmt = SOP1;   // 10_1111101
else if ((w >> 23) == 0x17E) fmt = SOPC;   // 10_1111110
else if ((w >> 23) == 0x17F) fmt = SOPP;   // 10_1111111
else if ((w >> 28) == 0xB)   fmt = SOPK;   // 1011
else if ((w >> 30) == 0x2)   fmt = SOP2;   // 10
else if ((w >> 25) == 0x3F)  fmt = VOP1;   // 0_111111
else if ((w >> 25) == 0x3E)  fmt = VOPC;   // 0_111110
else if ((w >> 31) == 0)     fmt = VOP2;
else if ((w >> 23) == 0x1A7) fmt = VOP3P;  // 110100111, incl. MFMA; OP=0x2C(44) here = scale prefix
else if ((w >> 26) == 0x34)  fmt = VOP3;   // 110100: A or B chosen by opcode
else if ((w >> 26) == 0x30)  fmt = SMEM;
else if ((w >> 26) == 0x36)  fmt = DS;
else if ((w >> 26) == 0x37)  fmt = FLAT;   // SEG=(w>>14)&3: 0 flat, 1 scratch, 2 global
else if ((w >> 26) == 0x38)  fmt = MUBUF;
else if ((w >> 26) == 0x3A)  fmt = MTBUF;
// 32-bit VALU: (w & 0x1FF) == 249 -> SDWA dword, 250 -> DPP dword, 255 -> literal dword
```
```text
# Illustrative, from llvm-mc -mcpu=gfx950 (not from the guide): scaled MFMA = 2 x VOP3P
v_mfma_scale_f32_16x16x128_f8f6f4 v[0:3], v[4:11], v[12:19], v[0:3], v20, v21
  [0x00,0x00,0xac,0xd3, 0x14,0x2b,0x02,0x00,  0x00,0x08,0xad,0xd3, 0x04,0x19,0x02,0x04]
#  dword0 0xD3AC0000: VOP3P OP 44 (load-scale), SRC0 = v20 (A scale), SRC1 = v21 (B scale)
#  dword2 0xD3AD0800: VOP3P OP 45 (16X16X128_F8F6F4), ABID[0] = bit 11 = 1 (scale enabled)
```

## Reference Tables

**Format summary** (OP field and fixed ENCODING)

| Format | Bits | ENCODING | OP | Other fields |
|---|---|---|---|---|
| SOP2 | 32 | [31:30]=10 | [29:23] | SSRC0 [7:0], SSRC1 [15:8], SDST [22:16] |
| SOPK | 32 | [31:28]=1011 | [27:23] | SIMM16 [15:0], SDST [22:16] (also the 2nd source) |
| SOP1 | 32 | [31:23]=10_1111101 | [15:8] | SSRC0 [7:0], SDST [22:16] |
| SOPC | 32 | [31:23]=10_1111110 | [22:16] | SSRC0 [7:0], SSRC1 [15:8]; result in SCC |
| SOPP | 32 | [31:23]=10_1111111 | [22:16] | SIMM16 [15:0] |
| VOP2 | 32 | [31]=0 | [30:25] | SRC0 [8:0], VSRC1 [16:9], VDST [24:17] |
| VOP1 | 32 | [31:25]=0_111111 | [16:9] | SRC0 [8:0], VDST [24:17] |
| VOPC | 32 | [31:25]=0_111110 | [24:17] | SRC0 [8:0], VSRC1 [16:9] |
| VOP3A/B | 64 | [31:26]=110100 | [25:16] | see below |
| VOP3P/-MAI | 64 | [31:23]=110100111 (printed as [31:24]) | [22:16] | see below |
| SMEM | 64 | [31:26]=110000 | [25:18] | see memory table |
| DS | 64 | [31:26]=110110 | [24:17] | |
| MUBUF | 64 | [31:26]=111000 | [24:18] | |
| MTBUF | 64 | [31:26]=111010 | [18:15] | |
| FLAT/GLOBAL/SCRATCH | 64 | [31:26]=110111 | [24:18] | SEG [15:14] 0/1/2 = flat/scratch/global |

**Operand codes** (VALU SRC is 9 bits, SALU SSRC is 8 bits, and SDST is 7 bits, so only 0-127 are valid destinations)

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-101 | SGPR0-101 | 128 | 0 |
| 102/103 | FLAT_SCRATCH_LO/HI | 129-192 | int 1..64 |
| 104/105 | XNACK_MASK_LO/HI | 193-208 | int -1..-16 |
| 106/107 | VCC_LO/VCC_HI | 235-238 | SHARED_BASE, SHARED_LIMIT, PRIVATE_BASE, PRIVATE_LIMIT |
| 108-123 | TTMP0-15 | 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 |
| 124 | M0 | 248 | 1/(2*PI) |
| 126/127 | EXEC_LO/EXEC_HI | 249 / 250 | SDWA / DPP (VALU only; reserved in SALU) |
| 251/252/253 | VCCZ / EXECZ / SCC | 255 | literal |
| 125, 209-234, 239, 254 | reserved (254 is reserved, so there is no LDS_DIRECT code) | 256-511 | VGPR0-255 |

**VOP3A**: VDST [7:0]. ABS [10:8] (src0/1/2). OPSEL [14:11] = src0, src1, src2, dst (1 = high half). CLMP [15]. SRC0 [40:32], SRC1 [49:41], SRC2 [58:50]. OMOD [60:59] (0 = none, 1 = *2, 2 = *4, 3 = /2). NEG [63:61]. VOP3B is the same, except SDST [14:8] replaces ABS and OPSEL.

**VOP3P**: VDST [7:0]. NEG_HI [10:8] negates the high 16 bits of src0/1/2. OPSEL [13:11] picks the half for the low-result sources. OPSEL_HI2 [14] and OPSEL_HI [60:59] pick it for the high-result sources (see the anti-pattern on bit order). CLMP [15]. SRC0-2 as in VOP3A. NEG [63:61] negates the low 16 bits.

**VOP3P-MAI fields**

| Field | Bits | Meaning |
|---|---|---|
| CBSZ | [10:8] | Broadcasts one chosen A block to 2^CBSZ blocks. Legal values are 0-4, and never more than log2(blocks). On F8F6F4 ops this field is the A format instead. |
| ABID | [14:11] | Picks which A block in each 2^CBSZ group is broadcast. On SCALE ops, ABID[0] = 1 is required; with ABID[0] = 0 every scale is forced to 1.0 (Ch 7). |
| ACC_CD | [15] | SRC-C and VDST are AccVGPRs. For SMFMAC it affects D only, and the SRC2 compression indices come from Arch VGPRs. |
| SRC0/1/2 | [40:32]/[49:41]/[58:50] | Legal codes: 128-208, 240-248 (as float32), 256-511. |
| ACC | [60:59] | Bit 0 = 1 reads SRC-A from AccVGPR. Bit 1 = 1 reads SRC-B from AccVGPR. |
| BLGP | [63:61] | B-matrix lane-group swizzle. On the two F64 MFMAs it is the NEG modifier instead. On F8F6F4 ops it is the B format. |

- **F8F6F4 format codes (CBSZ for A, BLGP for B)**: 0 = E4M3 (FP8), 1 = E5M2 (BF8), 2 = E2M3 (FP6), 3 = E3M2 (BF6), 4 = E2M1 (FP4). Src0/1/2/VDST VGPRs must be even-aligned (section 7.1.5).
- **Scaled MFMA (section 7.2.1)**: This is a 4-dword op. Its first VOP3P word has 0xD3AC in [31:16], which decodes to VOP3P OP 44 (derived; 44 is missing from Table 90). SRC0 holds the A scale and SRC1 the B scale, each a VGPR or an inline constant (only its exponent is used). Each scale's 2-bit byte select is {OP_SEL_HI[i], OP_SEL[i]}: 00 = [7:0], 01 = [15:8], 10 = [23:16], 11 = [31:24]. The second word is the MFMA. Scales are E8M0 and apply to that one instruction only.

**VOP3P opcodes** (Table 90)
- Packed and dot ops: V_PK_MAD_I16 0 ... V_PK_MAX_F16 18, V_DOT2_F32_BF16 26, V_PK_MINIMUM3_F16 27, V_PK_MAXIMUM3_F16 28, V_MAD_MIX_F32/MIXLO/MIXHI 32/33/34, V_DOT2_F32_F16 35, V_DOT2_I32_I16 38, V_DOT2_U32_U16 39, V_DOT4_I32_I8 40, V_DOT4_U32_U8 41, V_DOT8_I32_I4 42, V_DOT8_U32_U4 43, V_PK_FMA_F32 48, V_PK_MUL_F32 49, V_PK_ADD_F32 50, V_PK_MOV_B32 51.

| Op | MFMA | Op | MFMA / SMFMAC |
|---|---|---|---|
| 45 / 46 | V_MFMA_F32_16X16X128_F8F6F4 / _32X32X64_F8F6F4 | 110 / 111 | V_MFMA_F64_16X16X4_F64 / _4X4X4_4B_F64 |
| 53 / 55 | V_MFMA_F32_16X16X32_BF16 / _32X32X16_BF16 | 112-115 | V_MFMA_F32_16X16X32_{BF8_BF8, BF8_FP8, FP8_BF8, FP8_FP8} |
| 54 / 56 | V_MFMA_I32_16X16X64_I8 / _32X32X32_I8 | 116-119 | V_MFMA_F32_32X32X16_{same 4 orders} |
| 84 / 85 | V_MFMA_F32_16X16X32_F16 / _32X32X16_F16 | 88 / 89 | V_ACCVGPR_READ / V_ACCVGPR_WRITE |
| 86 / 87 | V_MFMA_I32_32X32X16_I8 / _16X16X32_I8 | 57 / 70 | V_SMFMAC_F32_16X16X64_BF16 / _32X32X32_BF16 |
| 76 / 77 | V_MFMA_F32_32X32X8_F16 / _16X16X16_F16 | 90 / 91 | V_SMFMAC_F32_16X16X64_F16 / _32X32X32_F16 |
| 96 / 97 | V_MFMA_F32_32X32X8_BF16 / _16X16X16_BF16 | 58 / 71 | V_SMFMAC_I32_16X16X128_I8 / _32X32X64_I8 |
| 68 / 69 | V_MFMA_F32_32X32X2_F32 / _16X16X4_F32 | 59, 60, 61, **67** | V_SMFMAC_F32_16X16X128_{BF8_BF8, BF8_FP8, FP8_BF8, FP8_FP8} |
| 64-66 | V_MFMA_F32_{32X32X1_2B, 16X16X1_4B, 4X4X1_16B}_F32 | 75, 78, 79, **83** | V_SMFMAC_F32_32X32X64_{same 4 orders} |
| 72-74 / 93-95 | F16 / BF16 _2B, _4B, _16B block variants | 98 / 100, 102 / 104 | V_SMFMAC_F32_16X16X32 / 32X32X16 for _F16, then _BF16 |
| 80-82 | V_MFMA_I32_{32X32X4_2B, 16X16X4_4B, 4X4X4_16B}_I8 | 106 / 108; 120-123 / 124-127 | V_SMFMAC_I32_16X16X64_I8 / _32X32X32_I8; F32_16X16X64 / 32X32X32 x 4 FP8/BF8 orders |

**VALU opcodes worth knowing**
- **VOP2** (e64 = 256 + op): V_CNDMASK_B32 0, V_ADD_F32 1, V_FMAC_F64 4, V_MUL_F32 5, V_DOT2C_F32_BF16 22, V_FMAMK/FMAAK_F32 23/24, V_ADD_U32 52, V_DOT2C_F32_F16 55, V_DOT4C_I32_I8 57, V_FMAC_F32 59, V_PK_FMAC_F16 60.
- **VOP1**: V_MOV_B32 1, V_READFIRSTLANE_B32 2, V_CVT_F16_F32 10, V_CVT_F32_F16 11, V_EXP_F32 32, V_RCP_F32 34, V_MOV_B64 56, V_SWAP_B32 81, V_ACCVGPR_MOV_B32 82, V_CVT_F32_FP8 84, V_CVT_F32_BF8 85, V_CVT_PK_F32_FP8 86, V_CVT_PK_F32_BF8 87, V_PRNG_B32 88, V_PERMLANE16_SWAP_B32 89, V_PERMLANE32_SWAP_B32 90, V_CVT_F32_BF16 91.
- **Native VOP3**: V_FMA_F32 459, V_PERM_B32 493, V_LSHL_ADD_U32/ADD_LSHL_U32/ADD3_U32 509-511, V_LSHL_OR_B32/AND_OR_B32/OR3_B32 512-514, V_LSHL_ADD_U64 520, V_BITOP3_B16/B32 563/564, V_ASHR_PK_I8/U8_I32 613/614, V_CVT_PK_F16_F32 615, V_CVT_PK_BF16_F32 616, V_MUL_LO_U32 645, V_READLANE/WRITELANE_B32 649/650, V_MBCNT_LO/HI_U32_B32 652/653, V_CVT_PKRTZ_F16_F32 662, V_PACK_B32_F16 672, V_CVT_PK_FP8/BF8_F32 674/675, V_CVT_SR_FP8/BF8_F32 676/677, V_CVT_SR_F16/BF16_F32 678/679, V_MINIMUM3/MAXIMUM3_F32 680/681.
- **V_CVT_SCALEF32_\* (VOP3, Table 85)**: FP8/BF8 <-> F32 565-572 (PK_FP8_F32 565, PK_BF8_F32 566, SR_FP8/BF8_F32 567/568, PK_F32_FP8/BF8 569/570, F32_FP8/BF8 571/572); FP4 <-> F32 573-575; FP8/BF8 from F16/BF16 576-583; F16 from FP8/BF8 584-587; FP4 <-> F16/BF16 588-593; FP6/BF6 <-> F32 594-599; FP6/BF6 from F16/BF16 600-607; F16/BF16 from FP6/BF6 608-611; PK_BF16_FP8/BF8 617/618.

**VOPC**: opcode = family base + compare offset. A V_CMPX_* also writes EXEC.
- OP16 offsets (float): F 0, LT 1, EQ 2, LE 3, GT 4, LG 5, GE 6, O 7, U 8, NGE 9, NLG 10, NGT 11, NLE 12, NEQ 13, NLT 14, TRU 15.
- OP8 offsets (integer): F, LT, EQ, LE, GT, NE, GE, T at 0-7.
- Bases (CMP / CMPX): CLASS F32 16/17, F64 18/19, F16 20/21; F16 32/48, F32 64/80, F64 96/112; I16 160/176, U16 168/184; I32 192/208, U32 200/216; I64 224/240, U64 232/248.

**SDWA second dword** (follows VOP1/VOP2): SRC0 [39:32]. DST_SEL [42:40]: 4 = [15:0], 5 = [31:16], 6 = [31:0]; the guide marks 0-3 and 7 reserved, yet llvm-mc for gfx950 still encodes BYTE_0..3 as 0-3 (derived check). DST_U [44:43]: 0 = pad zeros, 1 = sign-extend upper / zero lower, 2 = preserve. CLMP [45], OMOD [47:46]. SRC0_SEL [50:48], SRC0_SEXT [51], SRC0_NEG [52], SRC0_ABS [53], S0 [55] (1 = SGPR). SRC1_SEL [58:56], SRC1_SEXT [59], SRC1_NEG [60], SRC1_ABS [61], S1 [63].

**SDWAB** (follows VOPC): Same as SDWA, except SDST [46:40] and SD [47] (0 = VCC, 1 = SGPR) replace the DST fields.

**DPP second dword** (follows VOP1, VOP2 or VOPC): SRC0 [39:32], DPP_CTRL [48:40], BC [51] (1 = write even when the source lane is out of range), SRC0_NEG/ABS [52]/[53], SRC1_NEG/ABS [54]/[55]. BANK_MASK [59:56]: bit b = 0 disables lanes 4b..4b+3 of every 16-lane row. ROW_MASK [63:60]: bit r = 0 disables lanes 16r..16r+15 (rows 2-3 wave64 only). Both masks gate only the VGPR write, not the source fetch.

| DPP_CTRL | Function |
|---|---|
| 000-0FF | QUAD_PERM: full permute within 4 lanes (2 select bits per lane) |
| 100 | reserved |
| 101-10F / 111-11F / 121-12F | ROW_SL / ROW_SR / ROW_RR by 1-15 within a 16-lane row |
| 130 / 134 / 138 / 13C | WF_SL1 / WF_RL1 / WF_SR1 / WF_RR1 (whole wave, shift or rotate by 1) |
| 140 / 141 | ROW_MIRROR / ROW_HALF_MIRROR (within 8 lanes) |
| 142 / 143 | ROW_BCAST15 (lane 15 of each row to the next row) / ROW_BCAST31 (lane 31 to rows 2-3) |
| 150-15F | DPP_ROW*: broadcast lane 0-15 of each row to that whole row. The only legal control for 64-bit data. |

**Memory formats**

| Format | Fields |
|---|---|
| SMEM | SBASE [5:0] (SGPR pair or quad, LSB omitted), SDATA [12:6], SOE [14], NV [15], GLC [16], IMM [17], OFFSET [52:32] (21 bits: an immediate signed byte offset, or an SGPR holding an unsigned offset), SOFFSET [63:57] (an SGPR or M0, used when SOE = 1) |
| DS | OFFSET0 [7:0], OFFSET1 [15:8] (concatenated with OFFSET0 for some ops), ACC [25], ADDR [39:32], DATA0 [47:40], DATA1 [55:48], VDST [63:56]. No GDS bit is listed. |
| MUBUF | OFFSET [11:0] (unsigned bytes), OFFEN [12], IDXEN [13], SC0 [14], SC1 [15], LDS [16], NT [17], VADDR [39:32] (with both enabled, the index is in VADDR and the offset in VADDR+1), VDATA [47:40], SRSRC [52:48] (V# in 4 or 8 SGPRs; field = sgpr/4), ACC [55], SOFFSET [63:56] |
| MTBUF | OFFSET, OFFEN, IDXEN and SC0 as in MUBUF, OP [18:15], DFMT [22:19], NFMT [25:23], VADDR, VDATA and SRSRC as in MUBUF, SC1 [53], NT [54], ACC [55], SOFFSET [63:56] |
| FLAT | OFFSET [12:0] (GLOBAL/SCRATCH: 13-bit signed; FLAT: 12-bit unsigned, MSB ignored), LDS [13], SEG [15:14], SC0 [16], NT [17], SC1 [25], ADDR [39:32], DATA [47:40], SADDR [54:48], ACC [55], VDST [63:56] |

- **SADDR**: 0x7f means off; ADDR is then a 64-bit VGPR-pair address. Otherwise, GLOBAL uses the SGPR pair as the base plus a 32-bit unsigned VGPR byte offset in ADDR, and SCRATCH uses the SGPR as the address. FLAT ignores SADDR.
- **DFMT**: 1 = 8, 2 = 16, 3 = 8_8, 4 = 32, 5 = 16_16, 6 = 10_11_11, 8 = 10_10_10_2, 9 = 2_10_10_10, 10 = 8_8_8_8, 11 = 32_32, 12 = 16_16_16_16, 13 = 32_32_32, 14 = 32_32_32_32.
- **NFMT**: 0 = unorm, 1 = snorm, 2 = uscaled, 3 = sscaled, 4 = uint, 5 = sint, 7 = float.

**Hot memory and scalar opcodes**
- **DS**: WRITE_B32/WRITE2_B32/WRITE2ST64_B32 13-15, READ_B32/READ2_B32/READ2ST64_B32 54-56, WRITE_B64/WRITE2_B64/WRITE2ST64_B64 77-79, READ_B64/READ2_B64/READ2ST64_B64 118-120, WRITE_B96/B128 222/223, READ_B96/B128 254/255, READ_U16_D16(_HI) 90/91, SWIZZLE_B32 61, PERMUTE_B32 62, BPERMUTE_B32 63, ADD_F32 21, PK_ADD_F16 23, PK_ADD_BF16 24, ADD_F64 92. Transpose reads: **DS_READ_B64_TR_B4 224, DS_READ_B96_TR_B6 225, DS_READ_B64_TR_B8 226, DS_READ_B64_TR_B16 227**.
- **MUBUF**: BUFFER_LOAD_UBYTE/SBYTE/USHORT/SSHORT 16-19, BUFFER_LOAD_DWORD{,X2,X3,X4} 20-23, BUFFER_STORE_DWORD{,X2,X3,X4} 28-31, LOAD_SHORT_D16(_HI) 36/37, BUFFER_WBL2 40, BUFFER_INV 41, ATOMIC_ADD 66, ATOMIC_ADD_F32 77, ATOMIC_PK_ADD_F16 78, ATOMIC_ADD_F64 79, ATOMIC_MIN/MAX_F64 80/81, ATOMIC_PK_ADD_BF16 82; 64-bit integer atomics 96-108.
- **FLAT/GLOBAL/SCRATCH** share numbers: loads 16-23, stores 24-31, D16 loads 32-37; FLAT/GLOBAL atomics 64-82 / 96-108 (SCRATCH has none). GLOBAL_LOAD_LDS_{UBYTE, SBYTE, USHORT, SSHORT, DWORD} 38-42 and **GLOBAL_LOAD_LDS_DWORDX4 125, _DWORDX3 126** (note the order). SCRATCH has LDS loads 38-42 only; FLAT has none.
- **SOPP**: S_NOP 0, S_ENDPGM 1, S_BRANCH 2, S_CBRANCH_SCC0/SCC1/VCCZ/VCCNZ/EXECZ/EXECNZ 4-9, S_BARRIER 10, S_WAITCNT 12, S_SLEEP 14, S_SETPRIO 15, S_SENDMSG 16. SOPK: S_GETREG_B32 17, S_SETREG_B32 18.
- **SMEM**: S_LOAD_DWORD{,X2,X4,X8,X16} 0-4, S_BUFFER_LOAD_DWORD{,X2,X4,X8,X16} 8-12, S_STORE_DWORD{,X2,X4} 16-18, S_DCACHE_INV 32, S_MEMTIME 36, S_MEMREALTIME 37.

**Source problems found (printed section/page)**: Besides the three in Anti-patterns (Table 85 pp. 578-584 VOP1 base; Table 88 pp. 586-587 OPSEL_HI order; 249/250/255 in VOP3 source lists): 13.3.6 Tables 88/89 (pp. 586-588) ENCODING printed [31:24] for a 9-bit value; BLGP text names "V_MFMA_F64_4X4X4F64 / 16X16X4F64" unlike the opcode table. 7.2.1 (p. 56) load-scale word is 0xD3AC in the prose but "0xCC35 in bits [31:16]" in its table; only 0xD3AC decodes as gfx950 VOP3P (llvm-mc emits it). 13.3.3 Table 81 (p. 573) U printed as `!isNaN(S0) || !isNaN(S1)` (unordered means a NaN is present); OP8 rows say LG/TRU but opcode names use NE/T. 13.3.7 (p. 590) SDWA DST_SEL 0-3 printed reserved.

## Key Takeaways
1. Use e64 (VOP3) when you need an SGPR compare destination, a third source, a non-VGPR SRC1, or ABS/NEG/OMOD/CLMP/OPSEL. Never put a literal in e64. VOP3B adds an SDST for carry-out, DIV_SCALE and MAD_U64/I64.
2. MFMA knobs live in the encoding: CBSZ/ABID (broadcast A), BLGP (B lane groups), ACC/ACC_CD (AccVGPR placement). On F8F6F4 ops, CBSZ/BLGP become the A/B formats (FP8/BF8/FP6/BF6/FP4 = 0-4).
3. A scaled MFMA is two VOP3P words: OP 44 with the scale VGPRs and byte-select OPSELs, then OP 45/46 with ABID[0] = 1.
4. gfx950-specific opcodes to recognize in dumps: DS_READ_*_TR_* 224-227, GLOBAL_LOAD_LDS_DWORDX3/X4 126/125, V_CVT_SCALEF32_* 565-611 and 617/618, V_PERMLANE16/32_SWAP 89/90, V_BITOP3 563/564, V_DOT2C_F32_BF16 22.
5. For GLOBAL with SADDR, pass an SGPR base plus a 32-bit VGPR offset instead of a 64-bit VGPR pair (0x7f disables SADDR). When a table here and the assembler disagree, `llvm-mc -mcpu=gfx950 --show-encoding` wins.

## Connects To
- **Ch03**: The registers behind the operand codes (VCC, EXEC, M0, TTMP, FLAT_SCRATCH, AccVGPRs).
- **Ch04 / Ch05**: SOPP/SOPK/SOP1/SOP2 semantics (S_WAITCNT, S_SETPRIO, branches).
- **Ch06**: VOP3 modifiers, VOP3P packed math, SDWA/DPP lane semantics, permlane swaps.
- **Ch07**: MFMA shapes, cycles, CBSZ/ABID/BLGP behaviour, F8F6F4 formats, block-scaled MFMA layout.
- **Ch08**: SMEM. **Ch09**: MUBUF/MTBUF V#, DFMT/NFMT, scope bits. **Ch10**: FLAT/GLOBAL/SCRATCH and LDS loads. **Ch11**: DS offsets and transpose reads.
- **Ch12**: Per-opcode semantics for every name listed here.
- **LLVM AMDGPU assembler**: `llvm-mc -mcpu=gfx950 --show-encoding` and `llvm-objdump` are the ground truth for encodings.
