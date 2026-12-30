# Chapter 13: Microcode Formats

## Core Idea
Every gfx942 instruction is a 32- or 64-bit word. Its high bits identify the format, and its fields name operands from one shared 9-bit operand-code space. Use this chapter to hand-decode ISA dumps and ATT traces, to check which operand kinds an encoding accepts (MFMA takes no SGPRs, VOPC always writes VCC), and to look up modifier bits (OPSEL, NEG, CBSZ/ABID/BLGP, SC0/SC1/NT, SADDR).

## Key Concepts
- **Little endian**: The LSB byte is at the lowest address and bit 0 is the LSB. In this chapter, bits [63:32] of a 64-bit format are its second dword.
- **Field defaults**: Every field defaults to 0. Any bit not listed is reserved.
- **Type suffixes**: B = binary, F = float, U = unsigned, S/I = signed, plus a size (F32, B16). The text says the *last* suffix is the result type. The opcode names in these tables put the result *first*, though (V_CVT_F32_F16, V_DOT2_F32_F16, V_MFMA_F32_*_F16). Read names destination-first.
- **Literal constant**: Operand code 255. A 32-bit dword follows the instruction (SOP2/SOP1/SOPC/VOP1/VOP2/VOPC).
- **SDWA / DPP escape**: VALU SRC0 = 249 (SDWA) or 250 (DPP). The real VGPR SRC0 then sits in a second dword that takes the place of the literal, so a literal and SDWA/DPP cannot be used together.
- **e32 vs e64**: VOP1/VOP2/VOPC are 32-bit. SRC1 must be a VGPR (8-bit VSRC1) and compares write VCC. VOP3A/B is 64-bit: 3 sources, any operand code in each, and ABS/NEG/OMOD/CLMP/OPSEL. A VOP3 compare can write any SGPR pair.
- **VOP3B**: A VOP3 variant whose SDST [14:8] replaces ABS/OPSEL. It is used only by V_ADD_CO_U32 (281), V_SUB_CO_U32 (282), V_SUBREV_CO_U32 (283), V_ADDC_CO_U32 (284), V_SUBB_CO_U32 (285), V_SUBBREV_CO_U32 (286), V_DIV_SCALE_F32/F64 (480/481), V_MAD_U64_U32 (488) and V_MAD_I64_I32 (489).
- **ACC bits**: Set DS [25], MUBUF/MTBUF/FLAT [55] when VDATA/VDST is an AccVGPR. Set MAI ACC_CD [15] when SRC-C and VDST are AccVGPRs.
- **Scope bits**: Buffer and flat instructions use SC0, SC1 and NT (non-temporal) for cache policy. SMEM still uses GLC.

## Reference Tables

**Format identification (match the most specific prefix first)**

| Format | Bits | Identifying field | OP field |
|---|---|---|---|
| SOP1 / SOPC / SOPP | 32 | [31:23] = 10_1111101 / 10_1111110 / 10_1111111 | [15:8] / [22:16] / [22:16] |
| SOPK | 32 | [31:28] = 1011 | [27:23]; SIMM16 [15:0], SDST [22:16] |
| SOP2 | 32 | [31:30] = 10 | [29:23]; SSRC0 [7:0], SSRC1 [15:8], SDST [22:16] |
| VOP1 | 32 | [31:25] = 0_111111 | [16:9]; SRC0 [8:0], VDST [24:17] |
| VOPC | 32 | [31:25] = 0_111110 | [24:17]; SRC0 [8:0], VSRC1 [16:9] |
| VOP2 | 32 | [31] = 0 | [30:25]; SRC0 [8:0], VSRC1 [16:9], VDST [24:17] |
| VOP3P / VOP3P-MAI | 64 | [31:23] = 110100111 (the doc prints [31:24]) | [22:16] |
| VOP3A / VOP3B | 64 | [31:26] = 110100 | [25:16] |
| SMEM | 64 | [31:26] = 110000 | [25:18] |
| DS | 64 | [31:26] = 110110 | [24:17] |
| FLAT/GLOBAL/SCRATCH | 64 | [31:26] = 110111, SEG [15:14] = 0 flat / 1 scratch / 2 global | [24:18] |
| MUBUF | 64 | [31:26] = 111000 | [24:18] |
| MTBUF | 64 | [31:26] = 111010 | [18:15] |

**Operand codes** (VALU SRC 9-bit; SALU SSRC 8-bit; SDST 7-bit, so only 0-127 are valid destinations)

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-101 | SGPR0-101 | 128 | 0 |
| 102/103 | FLAT_SCRATCH_LO/HI | 129-192 | int 1..64 |
| 104/105 | XNACK_MASK_LO/HI | 193-208 | int -1..-16 |
| 106/107 | VCC_LO/VCC_HI | 235-238 | SHARED_BASE, SHARED_LIMIT, PRIVATE_BASE, PRIVATE_LIMIT |
| 108-123 | TTMP0-15 | 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 |
| 124 | M0 | 248 | 1/(2*PI) |
| 126/127 | EXEC_LO/EXEC_HI | 249 / 250 | SDWA / DPP (VALU SRC0 only) |
| 251/252/253 | VCCZ / EXECZ / SCC | 255 | literal |
| 125, 209-234, 239, 254 | reserved | 256-511 | VGPR0-255 |

**VOP3A modifiers**: ABS [10:8] (src0, src1, src2). OPSEL [14:11] = src0, src1, src2, dst (0 = low half, 1 = high half). CLMP [15]. SRC0 [40:32], SRC1 [49:41], SRC2 [58:50]. OMOD [60:59] (0 = none, 1 = *2, 2 = *4, 3 = /2). NEG [63:61].

**VOP3P (packed)**: NEG_HI [10:8] negates the high 16 bits. OPSEL [13:11] selects the half for the low-result sources. The high-result selects are OPSEL_HI [60:59] and OPSEL_HI2 [14]; the doc maps them 0 = [14], 1 = [60], 2 = [59]. CLMP [15]. NEG [63:61] negates the low 16 bits.

**VOP3P-MAI fields (MFMA)**

| Field | Bits | Meaning |
|---|---|---|
| CBSZ | [10:8] | Broadcasts one A block to 2^CBSZ blocks. Legal values 0-4, and never more than log2(blocks) for the instruction. |
| ABID | [14:11] | Picks which A block in each 2^CBSZ group is broadcast. |
| ACC_CD | [15] | SRC-C and VDST are AccVGPRs. For SMFMAC it affects D only; the SRC2 compression indices come from Arch VGPRs. |
| SRC0/1/2 | [40:32]/[49:41]/[58:50] | Only 128-208 (int constants), 240-248 (f32 constants) and 256-511 (VGPR) are legal. Codes 0-107 (all SGPRs) and 249-255 (including literal) are reserved. |
| ACC | [60:59] | ACC[0] = 1 reads SRC-A from AccVGPR; ACC[1] = 1 reads SRC-B from AccVGPR. |
| BLGP | [63:61] | B-matrix lane-group swizzle. On V_MFMA_F64_4X4X4F64 and V_MFMA_F64_16X16X4F64 this field is the NEG modifier instead. |

**VOP3P opcodes**
- Packed and dot: V_PK_MAD_I16 0 … V_PK_MAX_F16 18, V_MAD_MIX_F32 32, V_MAD_MIXLO_F16 33, V_MAD_MIXHI_F16 34, V_DOT2_F32_F16 35, V_DOT2_I32_I16 38, V_DOT2_U32_U16 39, V_DOT4_I32_I8 40, V_DOT4_U32_U8 41, V_DOT8_I32_I4 42, V_DOT8_U32_U4 43, V_PK_FMA_F32 48, V_PK_MUL_F32 49, V_PK_ADD_F32 50, V_PK_MOV_B32 51.
- MFMA:

| Op | Name | Op | Name |
|---|---|---|---|
| 62 / 63 | V_MFMA_F32_16X16X8_XF32 / _32X32X4_XF32 | 93 / 94 / 95 | V_MFMA_F32_32X32X4_2B_BF16 / _16X16X4_4B_BF16 / _4X4X4_16B_BF16 |
| 64 / 65 / 66 | V_MFMA_F32_32X32X1_2B_F32 / _16X16X1_4B_F32 / _4X4X1_16B_F32 | 96 / 97 | V_MFMA_F32_32X32X8_BF16 / _16X16X16_BF16 |
| 68 / 69 | V_MFMA_F32_32X32X2_F32 / _16X16X4_F32 | 110 / 111 | V_MFMA_F64_16X16X4_F64 / V_MFMA_F64_4X4X4_4B_F64 |
| 72 / 73 / 74 | V_MFMA_F32_32X32X4_2B_F16 / _16X16X4_4B_F16 / _4X4X4_16B_F16 | 112-115 | V_MFMA_F32_16X16X32_{BF8_BF8, BF8_FP8, FP8_BF8, FP8_FP8} |
| 76 / 77 | V_MFMA_F32_32X32X8_F16 / _16X16X16_F16 | 116-119 | V_MFMA_F32_32X32X16_{BF8_BF8, BF8_FP8, FP8_BF8, FP8_FP8} |
| 80 / 81 / 82 | V_MFMA_I32_32X32X4_2B_I8 / _16X16X4_4B_I8 / _4X4X4_16B_I8 | 98 / 100 | V_SMFMAC_F32_16X16X32_F16 / _32X32X16_F16 |
| 86 / 87 | V_MFMA_I32_32X32X16_I8 / _16X16X32_I8 | 102 / 104 | V_SMFMAC_F32_16X16X32_BF16 / _32X32X16_BF16 |
| 88 / 89 | V_ACCVGPR_READ / V_ACCVGPR_WRITE | 106 / 108 | V_SMFMAC_I32_16X16X64_I8 / _32X32X32_I8 |
| | | 120-123 / 124-127 | V_SMFMAC_F32_16X16X64_* / V_SMFMAC_F32_32X32X32_* (same 4 FP8/BF8 orders) |

**VALU opcode space in VOP3 (10-bit OP)**
- 0-255 are VOPC, with the same numbers.
- 256 + op is VOP2: V_ADD_F32 257, V_FMAC_F32 315, V_DOT2C_F32_F16 311, V_PK_FMAC_F16 316.
- Table 84 lists VOP1 at 384 + op (V_NOP 384 … V_CVT_PK_F32_BF8 471). Those numbers collide with native VOP3 opcodes 450-471 in the same table, so confirm them with `llvm-mc -mcpu=gfx942 --show-encoding`.
- Native VOP3:

| Op | Name | Op | Name |
|---|---|---|---|
| 459 / 460 | V_FMA_F32 / V_FMA_F64 | 640 / 641 | V_ADD_F64 / V_MUL_F64 |
| 493 | V_PERM_B32 | 645 / 646 / 647 | V_MUL_LO_U32 / V_MUL_HI_U32 / V_MUL_HI_I32 |
| 509 / 510 / 511 | V_LSHL_ADD_U32 / V_ADD_LSHL_U32 / V_ADD3_U32 | 649 / 650 | V_READLANE_B32 / V_WRITELANE_B32 |
| 512 / 513 / 514 | V_LSHL_OR_B32 / V_AND_OR_B32 / V_OR3_B32 | 652 / 653 | V_MBCNT_LO_U32_B32 / V_MBCNT_HI_U32_B32 |
| 520 | V_LSHL_ADD_U64 | 662 | V_CVT_PKRTZ_F16_F32 |
| 672 | V_PACK_B32_F16 | 674 / 675 | V_CVT_PK_FP8_F32 / V_CVT_PK_BF8_F32 |
| 673 | V_MUL_LEGACY_F32 | 676 / 677 | V_CVT_SR_FP8_F32 / V_CVT_SR_BF8_F32 |

- VOP1 FP8 converts: V_CVT_F32_FP8 84, V_CVT_F32_BF8 85, V_CVT_PK_F32_FP8 86, V_CVT_PK_F32_BF8 87. Also V_MOV_B64 56, V_SWAP_B32 81, V_ACCVGPR_MOV_B32 82.

**VOPC compares**: opcode = family base + compare offset.
- OP16 offsets (float): F 0, LT 1, EQ 2, LE 3, GT 4, LG 5, GE 6, O 7, U 8, NGE 9, NLG 10, NGT 11, NLE 12, NEQ 13, NLT 14, TRU 15.
- OP8 offsets (integer): F, LT, EQ, LE, GT, NE, GE, T at offsets 0-7.
- Bases: CLASS 16-21; F16 32 / CMPX 48; F32 64 / 80; F64 96 / 112; I16 160, U16 168, CMPX 176 / 184; I32 192, U32 200, CMPX 208 / 216; I64 224, U64 232, CMPX 240 / 248.
- V_CMPX_* also writes EXEC.

**SDWA second dword** (follows VOP1/VOP2): SRC0 [39:32]. DST_SEL [42:40]: 4 = [15:0], 5 = [31:16], 6 = [31:0]; the doc marks 0-3 reserved. DST_U [44:43]: 0 = pad zeros, 1 = sign-extend, 2 = preserve. CLMP [45], OMOD [47:46]. SRC0_SEL [50:48], SEXT [51], NEG [52], ABS [53], S0 [55] (1 = SGPR). SRC1_SEL [58:56], SEXT [59], NEG [60], ABS [61], S1 [63].
- **SDWAB** (follows VOPC) replaces DST_* with SDST [46:40] and SD [47] (0 = VCC, 1 = SGPR).

**DPP second dword**: SRC0 [39:32], DPP_CTRL [48:40], BC [51] (1 = write even if the source lane is out of range), SRC0_NEG/ABS [52]/[53], SRC1_NEG/ABS [54]/[55].
- BANK_MASK [59:56]: bit b = 0 disables lanes 4b..4b+3 of every 16-lane row.
- ROW_MASK [63:60]: bit r = 0 disables lanes 16r..16r+15.
- Both masks gate only the VGPR write, not the source fetch.

| DPP_CTRL | Function |
|---|---|
| 000-0FF | QUAD_PERM: full permute within 4 lanes (2 bits per lane) |
| 101-10F / 111-11F / 121-12F | ROW_SL / ROW_SR (shift) / ROW_RR (rotate) by 1-15 within a 16-lane row |
| 130 / 134 / 138 / 13C | WF_SL1 / WF_RL1 / WF_SR1 / WF_RR1 (whole wave, shift or rotate by 1) |
| 140 / 141 | ROW_MIRROR / ROW_HALF_MIRROR (8 lanes) |
| 142 / 143 | ROW_BCAST15 (lane 15 of each row to the next row) / ROW_BCAST31 (lane 31 to rows 2-3) |
| 150-15F | DPP_ROW*: broadcast lane 0-15 of a row to the whole row. **Only DPP_ROW* is legal for 64-bit data.** |

**Memory formats**

| Format | Fields |
|---|---|
| SMEM | SBASE [5:0] (SGPR pair; LSB omitted, so field = sgpr/2), SDATA [12:6], SOE [14], NV [15], GLC [16], IMM [17], OFFSET [52:32] (21-bit; signed only for S_LOAD/S_STORE), SOFFSET [63:57] (SGPR or M0, used when SOE = 1) |
| DS | OFFSET0 [7:0], OFFSET1 [15:8] (concatenated with OFFSET0 for single-address ops), GDS [16], ACC [25], ADDR [39:32], DATA0 [47:40], DATA1 [55:48], VDST [63:56] |
| MUBUF | OFFSET [11:0] (unsigned bytes), OFFEN [12], IDXEN [13], SC0 [14], SC1 [15], LDS [16], NT [17], VADDR [39:32] (with both enabled: index in VADDR, offset in VADDR+1), VDATA [47:40], SRSRC [52:48] (field = sgpr/4, V# in 4 aligned SGPRs), ACC [55], SOFFSET [63:56] |
| MTBUF | OFFSET/OFFEN/IDXEN/SC0 as MUBUF, OP [18:15], DFMT [22:19], NFMT [25:23], SC1 [53], NT [54], ACC [55] |
| FLAT | OFFSET [12:0] (GLOBAL/SCRATCH: 13-bit signed; FLAT: 12-bit unsigned, MSB ignored), LDS [13], SEG [15:14], SC0 [16], NT [17], SC1 [25], ADDR [39:32], DATA [47:40], SADDR [54:48], ACC [55], VDST [63:56] |

- **FLAT SADDR**: 0x7f means off, and ADDR is a 64-bit VGPR pair address. For GLOBAL, a value other than 0x7f gives an SGPR-pair base plus a 32-bit unsigned VGPR byte offset in ADDR. For SCRATCH, it is an SGPR address instead of a VGPR. FLAT ignores SADDR.
- **DFMT**: 1 = 8, 2 = 16, 3 = 8_8, 4 = 32, 5 = 16_16, 6 = 10_11_11, 8 = 10_10_10_2, 9 = 2_10_10_10, 10 = 8_8_8_8, 11 = 32_32, 12 = 16_16_16_16, 13 = 32_32_32, 14 = 32_32_32_32.
- **NFMT**: 0 = unorm, 1 = snorm, 2 = uscaled, 3 = sscaled, 4 = uint, 5 = sint, 7 = float.

**Hot memory opcodes**
- DS: DS_WRITE_B32/WRITE2_B32/WRITE2ST64_B32 13-15, DS_READ_B32/READ2_B32/READ2ST64_B32 54-56, DS_WRITE_B64/WRITE2_B64/WRITE2ST64_B64 77-79, DS_READ_B64/READ2_B64/READ2ST64_B64 118-120, DS_WRITE_B96/B128 222/223, DS_READ_B96/B128 254/255, DS_SWIZZLE_B32 61, DS_PERMUTE_B32 62, DS_BPERMUTE_B32 63, DS_READ_U16_D16(_HI) 90/91, DS_ADD_F32 21, DS_PK_ADD_F16 23, DS_PK_ADD_BF16 24, DS_ADD_F64 92.
- MUBUF: BUFFER_LOAD_DWORD{,X2,X3,X4} 20-23, BUFFER_STORE_DWORD{,X2,X3,X4} 28-31, BUFFER_LOAD_SHORT_D16 36, BUFFER_LOAD_SHORT_D16_HI 37, BUFFER_WBL2 40, BUFFER_INV 41, BUFFER_ATOMIC_ADD_F32 77, BUFFER_ATOMIC_PK_ADD_F16 78, BUFFER_ATOMIC_ADD_F64 79. MUBUF has no PK_ADD_BF16.
- FLAT and GLOBAL use the same numbers for loads, stores and atomics, and add *_ATOMIC_PK_ADD_BF16 82. GLOBAL_LOAD_LDS_{UBYTE, SBYTE, USHORT, SSHORT, DWORD} are 38-42 (SCRATCH has the same set). There are no DWORDX3/X4 LDS loads on gfx942.

**Notable scalar opcodes**: SOPP S_NOP 0, S_ENDPGM 1, S_BARRIER 10, S_WAITCNT 12, S_SLEEP 14, S_SETPRIO 15. SMEM S_LOAD_DWORD{,X2,X4,X8,X16} 0-4, S_MEMTIME 36, S_MEMREALTIME 37.

## Code Examples
```c
// Classify a gfx942 instruction from its first dword w (most specific test first).
uint32_t hi9 = w >> 23, hi6 = w >> 26, hi7 = w >> 25;
if      (hi9 == 0x17D) fmt = SOP1;   // 10_1111101
else if (hi9 == 0x17E) fmt = SOPC;   // 10_1111110
else if (hi9 == 0x17F) fmt = SOPP;   // 10_1111111
else if ((w >> 28) == 0xB) fmt = SOPK;
else if ((w >> 30) == 0x2) fmt = SOP2;
else if (hi7 == 0x3F) fmt = VOP1;    // 0_111111
else if (hi7 == 0x3E) fmt = VOPC;    // 0_111110
else if ((w >> 31) == 0) fmt = VOP2;
else if (hi9 == 0x1A7) fmt = VOP3P;  // 110100111 (incl. MFMA)
else if (hi6 == 0x34) fmt = VOP3;    // 110100: A or B, chosen by opcode
else if (hi6 == 0x30) fmt = SMEM;
else if (hi6 == 0x36) fmt = DS;
else if (hi6 == 0x37) fmt = FLAT;    // SEG=(w>>14)&3: 0 flat, 1 scratch, 2 global
else if (hi6 == 0x38) fmt = MUBUF;
else if (hi6 == 0x3A) fmt = MTBUF;
// 32-bit VALU with (w & 0x1FF) == 249/250 -> next dword is SDWA/DPP; == 255 -> literal
```
- **What it demonstrates**: These encoding prefixes from the chapter are enough to split a raw dump into instructions of the right length.

## Anti-patterns
- **Feeding MFMA from SGPRs or a literal**: The MAI SRC codes 0-107 and 249-255 are reserved. Copy scalars into VGPRs first, or use an inline constant.
- **Using a negative offset with FLAT_***: Only GLOBAL/SCRATCH offsets are signed 13-bit. FLAT is 12-bit unsigned.
- **Using a negative SMEM offset on S_BUFFER_***: Signed offsets only work with S_LOAD/S_STORE.
- **Using DPP on 64-bit data with QUAD_PERM, shift or mirror controls**: Only DPP_ROW* is legal.
- **Setting CBSZ larger than log2(blocks)**: This is illegal even though the field accepts 0-4.
- **Expecting BLGP to swizzle F64 MFMA operands**: On V_MFMA_F64_* the field is the NEG modifier.
- **Trusting the printed tables blindly**: The VOP1-in-VOP3 numbers collide with native opcodes. The VOP3P encoding range is printed as [31:24]. The U compare formula is printed as `!isNaN(S0) || !isNaN(S1)` (unordered means a NaN is present). Cross-check with the assembler.

## Key Takeaways
1. Use e64 (VOP3) when you need an SGPR compare destination, a third source, an SGPR or constant in SRC1, or ABS/NEG/OMOD/CLMP/OPSEL. VOP3B adds an SDST for carry-out, DIV_SCALE and MAD_U64/I64.
2. MFMA tuning knobs live in the encoding: CBSZ/ABID (broadcast A), BLGP (B lane groups), ACC/ACC_CD (AccVGPR placement). Sources are VGPRs or inline constants only.
3. Buffer and flat cache policy uses SC0/SC1/NT. The ACC bit [55] lets loads land directly in AccVGPRs.
4. For GLOBAL with SADDR, pass an SGPR base plus a 32-bit VGPR offset. This needs one VGPR per address instead of a 64-bit VGPR pair. SADDR = 0x7f turns it off.
5. MUBUF OFFSET is 12-bit unsigned, so fold larger constant offsets into SOFFSET or VADDR.

## Connects To
- **Ch03**: The registers named by the operand codes (VCC, EXEC, M0, TTMP, FLAT_SCRATCH, AccVGPRs).
- **Ch04 / Ch05**: SOPP/SOPK/SOP1/SOP2 semantics (S_WAITCNT, S_SETPRIO, branches).
- **Ch06**: VOP3 modifiers, VOP3P packed math, SDWA/DPP lane semantics.
- **Ch07**: MFMA shapes, cycles, CBSZ/ABID/BLGP behaviour and AccVGPR dependency rules.
- **Ch08**: SMEM addressing. **Ch09**: MUBUF/MTBUF V#, DFMT/NFMT, scope bits. **Ch10**: FLAT/GLOBAL/SCRATCH addressing and LDS loads. **Ch11**: DS offset0/offset1 use.
- **Ch12**: Per-opcode semantics for every name listed here.
- **LLVM AMDGPU assembler**: `llvm-mc -mcpu=gfx942 --show-encoding` and `llvm-objdump` are the ground truth when the printed tables disagree.
