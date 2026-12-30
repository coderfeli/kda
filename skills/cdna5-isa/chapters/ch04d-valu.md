# Chapter 4, part D: Vector ALU (4.6.1-4.6.11)
*Guide sections 4.6-4.6.11, printed pp 113-143 (PDF 122-152).*

## Core Idea
A VALU instruction runs on all 32 lanes of a wave32 wave. It reads VGPRs, SGPRs or constants and writes VGPRs, or
SGPRs for masks and carries. The encoding sets the limits:
- VOP1/2/C are compact.
- VOP3/VOP3SD/VOP3P add modifiers, OPSEL and a 3rd source.
- VOPD/VOPD3 issue two independent ops at once, under hard bank rules (the guide says hardware "does not function correctly" if they are broken).

The rules that most often break kernels are the 2-scalar-value budget, the literal limits, OPSEL and 16-bit
halves, conversion saturation and scale selection, VOPD pairing, and DPP legality.

## Frameworks Introduced
- **Encoding choice (§4.6.1, p114-115)**: prefer the 32-bit forms. VOP3 buys 9-bit sources, NEG/ABS/OMOD/CLAMP
  and a carry in any SGPR. A VOP3 plus a literal is a 96-bit instruction and can cost performance. SWAP,
  SWAPREL, FMAMK, FMAAK and PK_FMAC cannot be promoted to VOP3. VOP3SD is used only for
  V_{ADD,SUB,SUBREV}_CO[_CI]_U32, V_DIV_SCALE_{F32,F64} and V_MAD_CO_{U64_U32,I64_I32}.
- **Literals (§4.6.1 p115, §4.6.2.2.2 p119; §4.2 p58)**: one 32-bit literal is allowed in any format, VOP3 and
  VOP3P included. A 64-bit literal (code 254) is allowed only in VOP1/VOP2/VOPC and only as SRC0, and
  V_FMAAK_F64/V_FMAMK_F64 imply one. A literal and DPP are mutually exclusive (DPP takes the literal's DWORD).
  A 32-bit literal used in 64-bit ops is sign-extended (signed int), zero-extended (unsigned or binary), or
  becomes the high half (F64).
- **Scalar-value budget (§4.6.2.2.2, p119-120)**: at most 2 unique scalar values per instruction. Scalar values
  are SGPR, VCC, M0, EXEC, SCC, the literal and the aperture constants. Inline constants are free.
  - Implicit VCC counts (ADD*_CI, SUB*_CI, DIV_FMAS, CNDMASK).
  - The same value twice counts 1.
  - One literal at two sizes counts 2.
  - S[2n] with S[2n:2n+1] counts 1; S[2n+1] with S[2n:2n+1] counts 2.
  - 64-bit shifts allow one scalar input and cannot repeat it.
- **OPSEL (§4.6.1 p116, Table 50 p120)**: OPSEL[0..2] pick the high (1) or low half of src0..2, and OPSEL[3]
  picks the destination half. With dst=0, bits [31:16] are preserved; with dst=1, bits [15:0] are. OPSEL is
  legal only for 16-bit operands of the Table 50 opcodes and must be 0 elsewhere. It can also select a half of
  an SGPR. V_PERMLANE* reuse it: OPSEL[0] = fetch-invalid, OPSEL[1] = bounds control.
- **16-bit VGPR halves (§4.6.4, p126)**: VOP1/2/C use SRC/DST[6:0] for the VGPR and [7] for hi/lo, reaching
  only v0-v127 .L/.H. VOP3/VOP3P use an 8-bit VGPR plus OPSEL (512 halves). vN.L = [15:0], vN.H = [31:16].
- **Modifiers (§4.6.2.2.1 p118-119, §4.6.2.3.1 p121-122)**:
  - ABS/NEG are float-only, plus V_MOV_B32/B16, V_MOVREL*_B32 and V_CNDMASK. ABS is applied before NEG.
  - OMOD (x2, x4, /2) applies to F16/F32/F64 and reports no underflow or inexact.
  - CLAMP clamps floats to [0, 1.0] and saturates integers; a NaN result becomes 0. On V_CMP it means signaling compare.
  - An out-of-range source VGPR reads VGPR0. An out-of-range destination is not written (§4.6.2.6, p123).
- **Conversions (§4.6.6, p127-130)**: no NEG/ABS/OMOD, and no CLAMP when converting from FP8/BF8 or smaller.
  Rounding is RNE; SR ops add a per-lane random value and truncate. Saturation comes from MODE.FP16_OVFL.
- **VOPD / DPP / PERMLANE**: see the tables. VOPD rules are hard rules: hardware "does not function correctly" if they are broken (§4.6.8, p134). DPP is selected
  by SRC0 = DPP8 (233), DPP8FI (234) or DPP16 (250), and a dependent op needs 1 extra cycle after it (§4.6.9,
  p137-139). Never issue V_PERMLANE* right after V_CMPX; put a V_NOP between them (§4.6.2.7, p123).

## Key Concepts
- **FP16_OVFL**: MODE bit. When 1, overflow saturates to +/-max finite instead of giving Inf/NaN (p129). It also
  applies to PK_{FMA,ADD,MUL}_BF16 (p131).
- **E8M0 scale**: exponent-only 8-bit scale (bias 127). *_SCALE_* (narrow-to-wide) ops take 4 per lane, and
  *_SCALEF32_* (wide-to-narrow) ops take 1 F32 per lane and use its exponent [30:23] (p129).
- **SR (stochastic rounding)**: adds a random value from a VGPR, then truncates. Multi-pass converts to FP4/FP6
  draw a fresh value per pass via an internal V_PRNG_B32, and the VGPR is not written (p128).
- **VGPR bank (VOPD)**: VGPR# % 4. The hardware has 8 banks, but the rules stay 4-bank (p134).
- **DPP row / bank**: a row is 16 lanes, and a DPP "bank" is lanes 4k..4k+3 of each row (p140).
- **Pseudo-scalar trans**: V_S_* VOP3 ops that take SGPR in and give SGPR out (destination in VDST). They run even
  with EXEC==0 (p142).

## Mental Models
- Think of each VALU instruction as having 2 scalar read slots, with inline constants free.
- Think of VOPD as two VOP2 ops sharing one register-file read: distinct banks per source port, destinations of
  opposite parity.
- Use DPP8 for arbitrary 8-lane permutes and DPP16 for row shift, rotate, share or xor. For per-lane arbitrary
  permutes use V_PERMLANE*_VAR, or V_PERMLANE_IDX_GEN + DS_BPERMUTE.
- Use V_S_EXP/LOG/RCP/RSQ/SQRT for uniform transcendentals (the SALU has none).

## Anti-patterns
- A literal with DPP, a 64-bit literal in VOP3/VOP3P/VOPD, or a 64-bit literal outside SRC0 (p58, p119).
- Three scalar values. Example: V_MAD_I64_I32 with s0 plus one literal used at two sizes (p120).
- A non-zero OPSEL on 32-bit operands, except in V_PK_*_F32 and the MIX ops (p116, p132).
- VOPD with both SRC0s in the same bank (v1 and v5), or destinations of equal parity. The guide says the instruction then
  "does not function" (p134).
- FMAMK/FMAAK or any literal in VOPD3 (p136).
- DPP on 64-bit opcodes on MI450 (only MI430 allows 64-bit ROW_SHARE), or on any NO DPP opcode in Table 56 (p138-139).
- DPP_ROW_MIRROR or DPP_ROW_HALF_MIRROR. Both are deprecated; use ROW_XMASK (p141).
- A DPP scan without EXEC all 1s. Preset unused lanes to the identity (p138).
- A scalar SRC0 on V_CVT_SCALE_*, or destinations that overlap the sources (p130).
- V_S_* with OPSEL[3]=1 (garbage data) (p142).
- Inline constants on packed non-WMMA ops whose float sources are narrower than 16 bits (p134).

## Reference Tables

**VALU formats (§4.6.1, p114; encodings from §11.3, pp302-326)**

| Name | Size | Encoding | Function / notable fields | Modifiers |
|---|---|---|---|---|
| VOP2 | 32 | [31]=0, OP[30:25] | SRC0 9b, VSRC1 8b, VDST[24:17] | - |
| VOP1 | 32 | [31:25]=0_111111 | OP[15:9] | - |
| VOPC | 32 | [31:25]=0_111110 | compare to VCC (CMPX: EXEC) | - |
| VOP3 | 64 | [31:26]=110101 | OP[25:16]; 3 sources | abs, neg, omod, clamp, opsel |
| VOP3SD | 64 | [31:26]=110101 | SDST[14:8] in place of OPSEL/ABS | neg, omod, clamp |
| VOP3P | 64 | [31:24]=11001100 | OP[23:16]; packed, MIX, DOT, WMMA | neg, neg_hi, clamp, opsel, opsel_hi |
| VOPD | 64 | [31:26]=110010 | 2 ops x 2 sources | - |
| VOPD3 | 96 | [31:24]=11001111 | 2 ops x 3 sources, NEGX/NEGY | neg |

**Table 49. VALU operand codes (§4.6.2, p117)** (9-bit source fields; VSRC/VDST are 8-bit VGPR numbers)

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-105 | SGPR0..105 | 233 / 234 | DPP8 / DPP8FI (SRC0 only) |
| 106 / 107 | VCC_LO / VCC_HI | 235 / 236 | SHARED_BASE / SHARED_LIMIT |
| 108-123 | TTMP0..15 | 237-239, 249, 251-252 | reserved |
| 124 / 125 | NULL / M0 | 240-248 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0, 1/(2*PI) |
| 126 / 127 | EXEC_LO / EXEC_HI | 250 | DPP16 (SRC0 only) |
| 128, 129-192, 193-208 | 0, 1..64, -1..-16 | 253 | SCC ({31'b0, SCC}) |
| 209-229, 232 | reserved | 254 / 255 | Literal constant64 / Literal constant32 |
| 230 / 231 | FLAT_SCRATCH_BASE_LO / _HI | 256-511 | VGPR0..255 |

Float inlines can be used in F16/F32/F64 math, never for floats <= 8 bits. 1/(2*PI) is 0x3118 (half),
0x3e22f983 (single) and 0x3fc45f306dc9c882 (double). 64-bit or wider VGPR operands must be even-aligned (p116).
VGPRs 256-1023 are reached through the MODE VGPR-MSB bits (S_SET_VGPR_MSB, §3.3.2.3 p34-35), not through these fields.

**Non-standard operand fields (§4.6.2.1, p118)**
- V_{ADD,SUB,SUBREV}_CO_U32 (VOP2): VCC receives the carry-out.
- *_CO_CI_U32 (VOP2): carry-in is VCC. In VOP3SD, carry-in is SRC2 and carry-out is SDST.
- V_MAD_*_CO and V_DIV_SCALE (VOP3SD): carry-out goes to SDST.
- V_READLANE (VOP3): SGPR destination; the lane-select is an SGPR, M0 or inline constant, with upper bits ignored
  (lanes 0-31).
- V_READFIRSTLANE (VOP1): lane = first active lane in EXEC.
- V_WRITELANE (VOP3): SRC0 = SGPR, constant or M0; SRC1 = lane-select.
- V_CNDMASK: the select is VCC in VOP2 and any SGPR (SRC2) in VOP3.

**Scalar-value cases (§4.6.2.2.2, p119-120)**

| Case | Legal | # Consts | Comment |
|---|---|---|---|
| V_MAD_I64_I32 V[0:1], VCC, v0, src_literal, src_literal | yes | 2 | differently sized literals need dedicated gathering slots |
| V_MAD_I64_I32 V[0:1], VCC, v0, s0, s[0:1] | yes | 1 | |
| V_MAD_I64_I32 V[0:1], VCC, v0, s1, s[0:1] | yes | 2 | |
| V_MAD_I64_I32 V[0:1], VCC, src_literal, s0, s[0:1] | yes | 2 | |
| V_MAD_I64_I32 V[0:1], VCC, src_literal, s1, s[0:1] | no | 3 | |
| V_MAD_I64_I32 V[0:1], VCC, s0, src_literal, src_literal | no | 3 | not enough gathering slots |
| V_LSHL_B64 V[0:0], src_literal, src_literal | no | - | shift rule |

**Table 50. Opcodes usable with OPSEL (§4.6.2.2.3, p120)**:
- F16 arithmetic: V_{ADD,SUB,SUBREV,MUL,FMA,FMAC}_F16, V_LDEXP_F16, V_{RNDNE,TRUNC,CEIL,FLOOR,FRACT}_F16,
  V_DIV_FIXUP_F16, V_FREXP_{EXP_I16,MANT}_F16, V_{COS,SIN,EXP,LOG,RCP,RSQ,SQRT,TANH}_{F16,BF16}.
- 16-bit integer: V_{ADD,SUB}_NC_{I16,U16}, V_MAD_{I16,U16,I32_I16,U32_U16}, V_MUL_LO_U16, V_{ASHRREV_I16,
  LSHLREV_B16,LSHRREV_B16}, V_MIN*16, V_MAX*16, V_MED3_*16.
- 16-bit bitwise and moves: V_{AND,NOT,OR,XOR,MOV,SWAP,CNDMASK}_B16, V_BITOP3_B16.
- Compares: V_CMP*_{I16,U16,F16}.
- Other: V_ALIGNBIT_B32, V_ALIGNBYTE_B32, V_PACK_B32_F16, V_ASHR_PK_{I8,U8}_I32, V_SAT_PK4_{I4_I8,U4_U8},
  V_SAT_PK_U8_I16.
- Converts: V_CVT_F16_*, V_CVT_*_{F16,BF16,U16}, V_CVT_PK*, V_CVT_SR*.
- Packed F32: V_PK_{FMA,MUL,ADD}_F32.

**Modifier exclusions (§4.6.2.2.1 p118-119, §4.6.2.3.1 p121-122)**
- No input modifiers: READLANE, READFIRSTLANE, WRITELANE, integer/bitwise ops, PERMLANE, non-VOP3-promotable
  ops, QSAD, SWAP, CVT*_F32_{FP8,BF8}.
- No OMOD: V_SWAP*, V_PERMLANE, integer/bitwise ops, V_CMP*, converts from integers or from FP8/BF8/FP6/BF6/FP4,
  packed or scaled converts.
- CLAMP ignored:
  - bitwise ops, integer MUL/MAD/MIN/MAX/MED, integer V_CMP, V_CMP*_CLASS;
  - V_PERMLANE*, V_PERM_B32, V_PERM_PK16, V_SWAP/SWAPREL, V_MOV, V_MOVREL, V_CNDMASK, V_READLANE,
    V_READFIRSTLANE, V_WRITELANE;
  - float DOT, V_DOT4_I32_IU8, V_DOT4_U32_U8, WMMA;
  - V_ADD3_NC, V_ADD_LSHL, V_ALIGN*, V_FREXP_EXP, V_MAD_U32, V_MUL_U64;
  - V_CVT*F32_{BF8,FP8}, V_CVT_NEAREST, V_CVT_NORM, BF16 trans ops, packed and scaled converts.

**Table 51. Round and denormal modes (§4.6.2.4, p122)** (set by S_SETREG MODE, S_ROUND_MODE or S_DENORM_MODE;
not applied to float global atomics)

| Field | Bits | Meaning |
|---|---|---|
| FP_ROUND | 3:0 | [1:0] F32, [3:2] F64+F16: 0 nearest-even, 1 +inf, 2 -inf, 3 toward zero |
| FP_DENORM | 7:4 | [5:4] F32, [7:6] F64+F16: 0 flush in+out, 1 allow in/flush out, 2 flush in/allow out, 3 allow both |

**Masks and carries (§4.6.2.3 p120, §4.6.2.5 p122-123)**: V_CMP/V_CMPX write all 32 bits regardless of EXEC, and
inactive lanes write 0 (carry-outs too). V_CMPX is the only VALU writer of EXEC. Implicit VCC readers are
V_DIV_FMAS_{F32,F64}, plus V_CNDMASK and *_CO_CI_U32 in VOP2. V_CMP in VOPC writes VCC implicitly.

**Narrow float formats (§4.6.5, p127)** (OCP only, biases 7/15; NANOO biases 8/16 unsupported)

| Fmt | S-E-M | Bias | +0 / -0 | +INF / -INF | NaN | Max | Min (norm) | Min (subnorm) |
|---|---|---|---|---|---|---|---|---|
| FP16 | E5M10 | 15 | 0x0000 / 0x8000 | 0x7C00 / 0xFC00 | (normal) | 65504 | 6.10352E-05 | 5.96046E-08 |
| FP8 | E4M3 | 7 | 0x00 / 0x80 | N/A | 0x7F / 0xFF | 448 | 2.0E-06 | 2.0E-09 |
| BF8 | E5M2 | 15 | 0x00 / 0x80 | 0x7C / 0xFC | 0x7D-7F / 0xFD-FF | 57344 | 2E-14 | 2.0E-16 |
| FP6 | E2M3 | 1 | 0 | N/A | N/A | S.11.111 = 7.5 | S.01.000 = 1.0 | S.00.001 = 0.125 |
| BF6 | E3M2 | 3 | 0 | N/A | N/A | S.111.11 = 28.0 | S.001.00 = 0.25 | S.000.11 = 0.0675 |
| FP4 | E2M1 | 1 | 0 | N/A | N/A | S.11.1 = 6.0 | S01.0 = 1.0 | S.0.01 = 0.5 |

The FP8/BF8 "E-06"/"E-14" values and the BF6 subnormal are as printed; see Source notes.

**Conversion instructions (built from §4.6.3 lists p123-125, §4.6.6 p127-130, Table 56 p139)**

| Family | Opcodes (encoding) | Rounding | Saturation | Selection / notes |
|---|---|---|---|---|
| F32 -> 2x FP8/BF8 | V_CVT_PK_{FP8,BF8}_F32 (VOP3, 2 operands) | RNE | FP16_OVFL table | 16 bits written; OPSEL[3]: 0 = DST[15:0], 1 = DST[31:16]; rest preserved |
| F32 -> FP8/BF8, SR | V_CVT_SR_{FP8,BF8}_F32 (VOP3, 2 operands; src1 = random) | add random, truncate | FP16_OVFL table | OPSEL[3:2] picks DST byte 0-3; rest preserved |
| F16 -> 2x FP8/BF8 | V_CVT_PK_{FP8,BF8}_F16 (VOP3, 1 operand) | RNE | - | OPSEL[3] picks DST half; OPSEL[2:0] must be 0 |
| F16 -> FP8/BF8, SR | V_CVT_SR_{FP8,BF8}_F16 (VOP3, 2 operands) | add random, truncate | - | OPSEL[3:2] picks byte; OPSEL[1] must be 0 |
| FP8/BF8 -> F32 | V_CVT_F32_{FP8,BF8} (VOP1) | exact | - | byte = (SRC0 >> 8*OPSEL[1:0]) & 0xFF; no ABS/NEG/CLAMP |
| 2x FP8/BF8 -> F32 | V_CVT_PK_F32_{FP8,BF8} (VOP1) | exact | - | (SRC0 >> 16*OPSEL[0]) & 0xFFFF; no DPP in VOP3 form |
| FP8/BF8 -> F16 | V_CVT_F16_{FP8,BF8} (VOP1) | exact | - | OPSEL[1:0] picks byte; Dest = {16'h0, F16} |
| 2x FP8/BF8 -> F16 | V_CVT_PK_F16_{FP8,BF8} (VOP1) | exact | - | OPSEL[0] picks source half; writes 32 bits; no DPP (byte order: Code Examples) |
| F32 -> 2x BF16/F16 | V_CVT_PK_BF16_F32, V_CVT_PK_F16_F32 (VOP3, 2 operands); V_CVT_PK_RTZ_F16_F32 (VOP2) | RNE (RTZ) | FP16_OVFL | 2 source VGPRs -> 1 packed VGPR |
| same, SR | V_CVT_SR_PK_BF16_F32, V_CVT_SR_PK_F16_F32 (VOP3) | add random, truncate | FP16_OVFL | |
| scaled narrow -> wide | V_CVT_SCALE_PK8_{F32,F16,BF16}_{FP8,BF8,FP4}, V_CVT_SCALE_PK16_{F32,F16,BF16}_{FP6,BF6} (VOP3, 2 operands) | exact | - | E8M0 scale byte per Table 52 (FP4/FP6) or Table 53 (FP8); inline scale must be replicated to 16 bits; SRC0 VGPR only; dst must not overlap src; no DPP |
| scaled wide -> narrow | V_CVT_SCALEF32_PK8_{FP8,BF8,FP4}_{F32,F16,BF16}, V_CVT_SCALEF32_PK16_{FP6,BF6}_{F32,F16,BF16} (VOP3, 2 operands) | RNE | FP16_OVFL table (Inf -> NaN for FP8) | scale = F32 exponent [30:23], 1 per lane; operand slots > 32 bits must be VGPRs (FP6/BF6/FP4) |
| same, SR | V_CVT_SCALEF32_SR_PK8_*, V_CVT_SCALEF32_SR_PK16_* (VOP3, 3 operands) | add random, truncate; fresh random per pass for FP4/FP6 | as above | as above |
| int saturate-pack | V_ASHR_PK_{I8,U8}_I32 (VOP3) | - | saturate to 8 bits | Result[15:8] = SAT8(src1 >>> src2[4:0]); Result[7:0] = SAT8(src0 >>> src2[4:0]) |
| int narrowing | V_SAT_PK4_{I4_I8,U4_U8}, V_SAT_PK_U8_I16 (VOP1) | - | saturate | 8-bit -> 4-bit, result in [15:0] |
| LUT dequant | V_PERM_PK16_{B4,B6,B8}_U4 (VOP3) | - | - | user table; src0/src1 both VGPRs or both SGPRs (p137) |

- **B0 only (§1.1.2 p7, §4.6.12 p155)**: CLAMP=1 on V_CVT_PK_FP8_F32, V_CVT_SR_FP8_F32 or V_CVT_F32_FP8 selects
  E5M3 in place of E4M3. FP16_OVFL governs overflow, and the result is in bits [7:0].
- **Data footprint (derived)**:

  | Op | VGPRs |
  |---|---|
  | PK8 FP4 | 1 |
  | PK8 FP8/BF8 | 2 |
  | PK16 FP6/BF6 | 3 |
  | PK8 F16/BF16 | 4 |
  | PK8 F32 | 8 |
  | PK16 F16 | 8 |
  | PK16 F32 | 16 |

  The guide's PK16 FP6 example (p130) has 16 F32 VGPRs in and 3 VGPRs out, one N row per lane, lowest M in the
  lowest bits.
- **Other converts** (F16/F32/F64/int, UBYTE0-3, NORM, OFF_F32_I4, FLOOR, NEAREST) follow MODE rounding (§4.6.3, p123-125).

**FP16_OVFL overflow behavior, F32 -> FP8/BF8 (§4.6.6.2, p129)**

| Source value | FP8 OVFL=1 | FP8 OVFL=0 | BF8 OVFL=1 | BF8 OVFL=0 |
|---|---|---|---|---|
| NaN | NaN | NaN | NaN | NaN |
| +/-Inf, CVT_SCALE ops | NaN | NaN | NaN | +/-Inf |
| +/-Inf, other converts | +/-max_E4M3 | NaN | +/-max_E5M2 | +/-Inf |
| > max FP8 magnitude | +/-max_E4M3 | NaN | +/-max_E5M2 | +/-Inf |

**Table 52. Scale selection, convert from F4/F6 (§4.6.6.3, p129)** (columns are SRC0 lanes 0-15 / 16-31; OPSEL[3] ignored)

| OPSEL[1:0] | Block32 (OPSEL[2]=0): lanes 0-15 | lanes 16-31 | Block16 (OPSEL[2]=1): lanes 0-15 | lanes 16-31 |
|---|---|---|---|---|
| 00 | L0-15 of Vscale[7:0] | L0-15 of Vscale[15:8] | L0-15 of Vscale[7:0] | L0-15 of Vscale[23:16] |
| 01 | L16-31 of Vscale[7:0] | L16-31 of Vscale[15:8] | L16-31 of Vscale[7:0] | L16-31 of Vscale[23:16] |
| 10 | L0-15 of Vscale[23:16] | L0-15 of Vscale[31:24] | L0-15 of Vscale[15:8] | L0-15 of Vscale[31:24] |
| 11 | L16-31 of Vscale[23:16] | L16-31 of Vscale[31:24] | L16-31 of Vscale[15:8] | L16-31 of Vscale[31:24] |

**Table 53. Scale selection, convert from F8 (§4.6.6.3, p130)** (Block32: both SRC0 lane halves use the same scale)

| OPSEL[2:0] | Block32 (OPSEL[3]=0) | Block16 (OPSEL[3]=1): lanes 0-15 | lanes 16-31 |
|---|---|---|---|
| 000 | L0-15 of Vscale[7:0] | L0-15 of Vscale[7:0] | L0-15 of Vscale[15:8] |
| 001 | L16-31 of Vscale[7:0] | L0-15 of Vscale[7:0] | L0-15 of Vscale[15:8] |
| 010 | L0-15 of Vscale[23:16] | L16-31 of Vscale[23:16] | L16-31 of Vscale[31:24] |
| 011 | L16-31 of Vscale[23:16] | L16-31 of Vscale[23:16] | L16-31 of Vscale[31:24] |
| 100 / 101 | L0-15 / L16-31 of Vscale[15:8] | reserved | reserved |
| 110 / 111 | L0-15 / L16-31 of Vscale[31:24] | reserved | reserved |

**Packed math, VOP3P (§4.6.7, p130-134)**
- **Opcodes (Table 54)**:
  - V_PK_{MUL,ADD,FMA,FMAC,MINIMUM,MAXIMUM,MIN_NUM,MAX_NUM}_F16, V_PK_{MIN3,MAX3}_NUM_F16, V_PK_{MINIMUM3,MAXIMUM3}_F16.
  - V_PK_{ADD,SUB,MIN,MAX}_{I16,U16}, V_PK_MAD_{I16,U16}, V_PK_MUL_LO_U16, V_PK_{LSHLREV,LSHRREV}_B16,
    V_PK_ASHRREV_I16, V_PK_ADD_{MIN,MAX}_{I16,U16}, V_ADD_{MIN,MAX}_{I32,U32}, V_PK_{MIN,MAX}3_{I16,U16}.
  - V_PK_{ADD,MUL,FMA}_F32, V_PK_{ADD,MUL,FMA,MIN,MAX}_BF16.
  - V_PK_{FMA,MUL,ADD,MAX_NUM,MIN_NUM}_F64, V_PK_{ADD,SUB}_NC_U64, V_PK_LSHL_ADD_NC_U64.
  - V_FMA_MIX_F32[_BF16], V_FMA_MIX{HI,LO}_{F16,BF16}.
  - V_DOT4_I32_IU8, V_DOT4_U32_U8, V_DOT8_I32_IU4, V_DOT8_U32_U4.
- **Removed**: DOT2_F32, DOT2_F16 and DOT4_F32. Use FMA_MIX_F32 or PK_FMA_*16 instead.
- **PK_*_BF16**:
  - RNE only (MODE.round ignored);
  - denormals preserved;
  - no exceptions reported;
  - an inline constant needs OPSEL for the upper half;
  - FMA/ADD/MUL use FP16_OVFL.
- **Packed MIN3/MAX3**: no OMOD or ABS. CLAMP = ReLU on I16 and is ignored on U16. OPSEL[2:0] and OPSEL_HI[2:0] are honored.
- **NEG / NEG_HI**: negate the low / high inputs. For FMA_MIX*, NEG negates every input and NEG_HI acts as ABS.
  For *IU* DOT and WMMA, NEG[1:0] gives per-source signedness (1 = signed), and NEG[2] and NEG_HI must be 0.
- **OPSEL / OPSEL_HI**: pick the half feeding the low / high result. OPSEL_HI = {OPSLH2, OPSLH}. Both must be 0 for
  32-bit operands, except V_PK_*_F32 (where they pick the DWORD). Inline constants need OPSEL = 0, except BF16.
- **MIX source select**: {OPSEL_HI[i], OPSEL[i]} gives 00/01 = [31:0] as F32, 10 = [15:0] as F16, 11 = [31:16] as F16.
- **CM**: V_PK_ADD_{MIN,MAX}_I16 and V_ADD_{MIN,MAX}_I32 clamp overflow before comparing, and CM = ReLU. In the U16/U32
  forms CM is ignored.

**Scalar operands in packed math (§4.6.7.1, p133)**

| Input | PK_F16 (OPSEL picks the 16-bit half) | PK_F32 |
|---|---|---|
| VGPR | 1 VGPR | 2 VGPRs; OPSEL picks the DWORD |
| SGPR | 1 SGPR | 1 SGPR replicated 2x, no OPSEL; SGPR must be even |
| Literal32, M0, {31'h0, SCC} | like SGPR | replicated to 64 bits; no OPSEL |
| Literal64 | illegal | illegal |
| EXEC | invalid | invalid |
| Inline constant | {16'h0, const} | 32-bit const; no OPSEL |

To put an inline constant in both halves of a 16-bit op, point OPSEL and OPSEL_HI at the low half (p133).
DOT4/DOT8 {I32_IU8, I32_IU4, U32_U8, U32_U4} use 32-bit inline values for src0/1 (OPSEL ignored); otherwise OPSEL
and OPSEL_HI apply to src0/1 (p134).

**VOPD rules (§4.6.8, p134-135)** (wave32 only; skipped in wave64)

| Rule | Detail |
|---|---|
| Operands | X: SRCX0 (VGPR/SGPR/constant) + VSRCX1 (VGPR); Y likewise; at most 2 VGPRs per op |
| Scalars | at most 1 SGPR per op; the pair may use 2 SGPRs, or 1 SGPR + 1 literal, or one shared literal; SCC and EXEC as data count as one SGPR |
| Literal | at most one 32-bit literal, which may be shared; no 64-bit literal |
| SRC0 port | SRCX0 and SRCY0 in different banks (VGPR# % 4), or the same VGPR at the same size |
| SRC1 port | VSRCX1 and VSRCY1 likewise |
| SRC0 = SRC1 | only at the same operand size |
| SRC2 port | V_DUAL_FMAMK_F32's 2nd input reads through SRC2. OPY V_MOV_B32 reads SRC2 when OPX is also V_MOV_B32. If both ops use SRC2, one must be even and the other odd |
| Destinations | one even, one odd (VDSTY holds [7:1]; LSB = ~VDSTX[0]) |
| Independence | OPX must not overwrite OPY's sources (OPY may overwrite OPX's). Matters if OPX is multi-cycle (FP64, MOV_B64, ADD_LSHL) on some chips |
| Other | no DPP; one exception reported for the pair |

Fields (Table 118, p323): SRCX0[8:0], VSRCX1[16:9], OPY[21:17], OPX[25:22], SRCY0[40:32], VSRCY1[48:41],
VDSTY[55:49], VDSTX[63:56]. VSRC*1 is ignored for V_MOV_B32.

**VOPD opcodes (p135)** (OPX uses 0-11; OPY uses all of them)

| # | Opcode | # | Opcode | # (OPY only) | Opcode |
|---|---|---|---|---|---|
| 0 | V_DUAL_FMAC_F32 | 6 | V_DUAL_SUBREV_F32 | 16 | V_DUAL_ADD_NC_U32 |
| 1 | V_DUAL_FMAAK_F32 | 7 | V_DUAL_MUL_DX9_ZERO_F32 | 17 | V_DUAL_LSHLREV_B32 |
| 2 | V_DUAL_FMAMK_F32 | 8 | V_DUAL_MOV_B32 | 20 | V_DUAL_SUB_NC_U32 |
| 3 | V_DUAL_MUL_F32 | 9 | V_DUAL_CNDMASK_B32 | 21 | V_DUAL_LSHRREV_B32 |
| 4 | V_DUAL_ADD_F32 | 10 | V_DUAL_MAX_NUM_F32 | 22 | V_DUAL_ASHRREV_I32 |
| 5 | V_DUAL_SUB_F32 | 11 | V_DUAL_MIN_NUM_F32 | 23 / 24 | V_DUAL_MAX_I32 / V_DUAL_MIN_I32 |

**VOPD3 (§4.6.8.1, p136-137)**: VOPD rules apply, with these differences.
- No literal.
- 3 sources per op; NEGX[43:41] and NEGY[46:44] negate per source.
- SRCx vs SRCy must be the same VGPR at the same size or in different banks. An op's own SRC0/1/2 may share a VGPR.
- Destinations may be in any bank but must not be equal or overlap.
- No FMAMK/FMAAK.
- V_DUAL_CNDMASK_B32 takes VCC or any SGPR as the select, and that counts as one SGPR.

Fields (Table 121, p325): SRCX0[8:0], OPY[17:12], OPX[23:18], SRCY0[40:32], VSRCX1[55:48], VSRCX2[63:56],
VDSTX[71:64], VSRCY1[79:72], VSRCY2[87:80], VDSTY[95:88].

| # | OP3X | OP3Y | # | OP3X | OP3Y |
|---|---|---|---|---|---|
| 0 | FMAC_F32 | FMAC_F32 | 17 | LSHLREV_B32 | LSHLREV_B32 |
| 3 | MUL_F32 | MUL_F32 | 18 | - | BITOP2_B32 |
| 4 | ADD_F32 | ADD_F32 | 19 | FMA_F32 | FMA_F32 |
| 5 | SUB_F32 | SUB_F32 | 20 | SUB_NC_U32 | SUB_NC_U32 |
| 6 | SUBREV_F32 | SUBREV_F32 | 21 | LSHRREV_B32 | LSHRREV_B32 |
| 7 | MUL_DX9_ZERO_F32 | MUL_DX9_ZERO_F32 | 22 | ASHRREV_I32 | ASHRREV_I32 |
| 8 | MOV_B32 | MOV_B32 | 23 / 24 | - | MAX_I32 / MIN_I32 |
| 9 | CNDMASK_B32 | CNDMASK_B32 | 32 / 33 | FMA_F64 / ADD_F64 | - |
| 10 | MAX_NUM_F32 | MAX_NUM_F32 | 34 | MUL_F64 | - |
| 11 | MIN_NUM_F32 | MIN_NUM_F32 | 35 / 36 | MAX_NUM_F64 / MIN_NUM_F64 | - |
| 16 | ADD_NC_U32 | ADD_NC_U32 | | | |

(All names carry the V_DUAL_ prefix.)

**Cross-lane operations (§4.6.9, p137)**
- V_PERMLANE16_B32: gather within each 16-lane group under uniform control. V_PERMLANEX16_B32 reads the opposite
  group. The _VAR forms select per lane.
- V_PERMLANE_BCAST_B32 broadcasts one lane to a group, with the group size from an SGPR or constant.
- V_PERMLANE_UP_B32 and _DOWN_B32 rotate within a group; V_PERMLANE_XOR_B32 swaps by lane-ID XOR mask.
- V_PERMLANE_IDX_GEN_B32 generates indices for DS_BPERMUTE.
- V_PERM_B32 swizzles bytes per lane and is not cross-lane.
- PERMLANE16_SWAP, BCAST, UP, DOWN and XOR use EXEC for writes but ignore it for reads.

**Table 55. DPMACC opcodes (§4.6.9, p138-139)**: on MI430 these allow only DPP_ROW_SHARE{0:15}. MI450 (XCD-ML) and
Arcadia have no 64-bit DPP, and these opcodes take no DPP at all there.
- V_CVT_{I32_F64,F64_I32,F32_F64,F64_F32,U32_F64,F64_U32}; V_{TRUNC,CEIL,RNDNE,FLOOR,FRACT}_F64; V_FREXP_{EXP_I32,MANT}_F64.
- V_FMA_F64, V_FMAC_F64, V_ADD_F64, V_MUL_F64, V_{MINIMUM,MAXIMUM,MIN_NUM,MAX_NUM}_F64, V_LDEXP_F64,
  V_DIV_{FIXUP,FMAS,SCALE}_F64, V_MAD_{NC,CO}_{U64_U32,I64_I32}.
- V_MUL_LO_U32, V_MUL_HI_{U32,I32}, V_MAD_U32, V_{LSHLREV,LSHRREV}_B64, V_ASHRREV_I64, V_MOV_B64, V_LSHL_ADD_U64,
  V_{ADD,SUB}_NC_U64, V_{MAX,MIN}_{I64,U64}.
- Never DPP: V_CMP*64, V_FMAAK_F64, V_FMAMK_F64, V_MUL_U64, V_TRIG_PREOP_F64, V_SQRT_F64, V_RCP_F64, V_RSQ_F64.

**Table 56. Which instructions support DPP (§4.6.9, p139)**

| Encoding | Opcodes | Rule |
|---|---|---|
| VOP1 | 64-bit opcodes | Table 55 |
| VOP1 | READFIRSTLANE_B32, SWAP, V_NOP, PERMLANE, WRITELANE_REGWR_B32 | NO DPP |
| VOP2 | 64-bit opcodes | Table 55 |
| VOP2 | FMAMK/AK_F32/F16 | NO DPP |
| VOP3P | V_DOT4_I32_IU8, V_DOT4_U32_U8, V_DOT8_I32_IU4, V_DOT8_U32_U4, V_PK_*, V_DOT4*_FP8, V_DOT4*_BF8, WMMA | NO DPP |
| VOP3P | V_FMA_MIX* | allow DPP |
| VOPD, VOPD3 | all | NO DPP |
| VOP3 | 64-bit opcodes | Table 55 |
| VOP3 | V_TRIG_PREOP_F64, CVT_PK_F16_*, CVT_SCALE_*, CVT_PK_F32_*, QSAD_PK_*, MQSAD_*, READLANE*, WRITELANE*, PERMLANE*, SWAP* | NO DPP |
| VOP3 | MUL_LO_U32, MUL_HI_{U32,I32} | NO DPP except DPP_ROW_SHARE{0:15} |
| VOPC | all 64-bit opcodes | NO DPP |
| VOP1/VOP2/VOP3/VOPC | all others | allow DPP |

**DPP16 DWORD (§4.6.9.1, p140-141)**

| Field | Bits | Meaning |
|---|---|---|
| row_mask | 31:28 | per-row write enable: 28 = lanes 0-15, 29 = lanes 16-31 (30/31 wave64 only); fetch unaffected; VOPC disabled lanes get 0 |
| bank_mask | 27:24 | wave32 write enable: 24 = lanes 0-3,16-19; 25 = 4-7,20-23; 26 = 8-11,24-27; 27 = 12-15,28-31 |
| src1_imod | 23:22 | 23 = ABS src1, 22 = NEG src1 (after ABS) |
| src0_imod | 21:20 | 21 = ABS src0, 20 = NEG src0 (after ABS) |
| BC | 19 | 0 = DPP_BOUND_OFF (no write if source invalid or out of range), 1 = DPP_BOUND_ZERO (use 0) |
| FI | 18 | 1 = fetch disabled source lanes anyway; out-of-range still resolved by BC |
| rsvd | 17 | reserved |
| dpp_ctrl | 16:8 | table below |
| src0 | 7:0 | real SRC0 VGPR |

VOP3 uses its own ABS/NEG, and VOP3P its NEG/NEG_HI; the DPP16 imod bits are then ignored. With DPP, OPSEL must take
low results from low inputs and high from high.

**dpp_ctrl (§4.6.9.1, p141; functions from Table 125, §11.3.10, p327)** (n = lane, k = ctrl[3:0])

| Name | Value | Function |
|---|---|---|
| DPP_QUAD_PERM{00:FF} | 0x000-0x0FF | lane n reads (n & 0x3C) + ctrl[2*(n%4)+1 : 2*(n%4)] |
| DPP_UNUSED | 0x100 | reserved |
| DPP_ROW_SL{1:15} | 0x101-0x10F | if (n&0xF) < 16-k read n+k, else bound_ctrl |
| DPP_ROW_SR{1:15} | 0x111-0x11F | if (n&0xF) >= k read n-k, else bound_ctrl |
| DPP_ROW_RR{1:15} | 0x121-0x12F | row rotate right by k |
| DPP_ROW_MIRROR | 0x140 | read 15-(n&0xF) (deprecated) |
| DPP_ROW_HALF_MIRROR | 0x141 | mirror within 8 lanes (deprecated) |
| DPP_ROW_SHARE{0:15} | 0x150-0x15F | all lanes of a row read lane (n & 0x30) + k; 64-bit data MI430 only |
| DPP_ROW_XMASK{0:15} | 0x160-0x16F | read (n & 0x30) + ((n & 0xF) ^ k) |

The guide gives ROW_MIRROR as R(n ^ 15), which equals ROW_XMASK{15}. HALF_MIRROR corresponds to ROW_XMASK{7} (derived).

**Table 57. BC and FI behavior (§4.6.9.1, p141)** ("out of range" means the offset leaves the 16-lane group)

| BC | FI | Source out of range | In range, disabled | In range, active |
|---|---|---|---|---|
| 0 | 0 | disable write | disable write | normal |
| 1 | 0 | Src0 = 0 | Src0 = 0 | normal |
| 0 | 1 | Src0 = 0 | normal | normal |
| 1 | 1 | normal | normal | normal |

With DPP on V_CMP/V_CMPX and BC=0, lanes with EXEC=0 write a 0 bit. FI=1 makes a lane supply data, but V_CMPX never
enables a lane that was off (p141).

**DPP8 DWORD (§4.6.9.2, p142; Table 126 p327-328)**: src0 VGPR in [7:0], then SEL0 [10:8] through SEL7 [31:29],
3 bits each. SELi is the lane 0-7 within the same 8-lane group that feeds lane i. DPP8 reads 0 from EXEC=0 lanes,
and DPP8FI fetches them. DPP8 acts like BC=1 and treats every source as in range.

**Pseudo-scalar transcendental (§4.6.10, p142)**: V_S_{EXP,LOG,RCP,RSQ,SQRT}_{F32,F16} (VOP3).
- The destination SGPR goes in VDST.
- F16 data sits in [15:0], and the upper half is written as 0.
- MODE denorm and round apply, and exceptions are raised as in the VALU.
- EXEC is ignored.
- OPSEL[3] must be 0.

**Table 58. VGPR indexing (§4.6.11, p142-143)** (indices unsigned)

| Instruction | Index | Function |
|---|---|---|
| V_MOVRELD_B32 | M0[31:0] | VGPR[dst + M0] = VGPR[src] |
| V_MOVRELS_B32 | M0[31:0] | VGPR[dst] = VGPR[src + M0] |
| V_MOVRELSD_B32 | M0[31:0] | VGPR[dst + M0] = VGPR[src + M0] |
| V_MOVRELSD_2_B32 | src M0[9:0], dst M0[25:16] | VGPR[dst + M0[25:16]] = VGPR[src + M0[9:0]] |
| V_SWAPREL_B32 | src M0[9:0], dst M0[25:16] | swap VGPR[src + M0[9:0]] and VGPR[dst + M0[25:16]] |

The full VALU opcode list (§4.6.3, p123-126) is in ch11b. VOPC covers F, LT, EQ, LE, GT, LG, GE and T on
{I,U}{16,32,64}. On F16/F32/F64 it adds O, U, NGE, NLG, NGT, NLE, NEQ and NLT, plus V_CMP[X]_CLASS.

## Code Examples
DPP8 operand form (§4.6.9, p137-138):
```
// V_ADD_F32 v24 = dpp(v4) + v7
V_ADD_F32  vdst=V24, src0="DPP8", vsrc1=V7
    DPP8 dword: vsrc0=V4, sel0=3, sel1=2, sel2=0, ... sel7=4  // sel0..7 pick the lane within each group of 8
```
Scalar-value counting (§4.6.2.2.2, p119-120):
```
V_MAD_I64_I32 V[0:1], VCC, v0, s0, s[0:1]                 // legal: s0 shares s[0:1] -> 1 value
V_MAD_I64_I32 V[0:1], VCC, src_literal, s1, s[0:1]        // illegal: s1 + s[0:1] = 2, + literal = 3
V_MAD_I64_I32 V[0:1], VCC, s0, src_literal, src_literal   // illegal: literal at 2 sizes = 2, + s0 = 3
```
Byte order of the FP8 to F16 pair convert and the int8 saturating pack (§4.6.6.2, p129):
```
V_CVT_PK_F16_FP8:  tmp[15:0]     = opsel[0] ? src0[31:16] : src0[15:0]
                   Result[31:16] = FP8_to_FP16(tmp[7:0])
                   Result[15:0]  = FP8_to_FP16(tmp[15:8])
V_ASHR_PK_U8_I32:  Result[15:8]  = SAT_UI8(src1 >>> src2[4:0])
                   Result[7:0]   = SAT_UI8(src0 >>> src2[4:0])
```

## Key Takeaways
- At most 2 unique scalar values per VALU instruction. Inline constants are free, an implicit VCC counts, and
  S[2n+1] with S[2n:2n+1] counts 2. One literal: 32-bit anywhere, 64-bit only as SRC0 of VOP1/VOP2/VOPC, never
  together with DPP.
- OPSEL works only on 16-bit operands of the Table 50 opcodes. VOP1/2/C reach only the v0-v127 halves, so use VOP3
  for halves of v128-v255.
- VOPD needs distinct banks (mod 4) per source port, opposite-parity destinations, at most 2 SGPRs (or SGPR +
  literal), no 64-bit literal and no DPP. VOPD3 drops the literal, frees destination banks, adds a 3rd source and
  adds F64 X-ops.
- Converts round RNE; SR ops add a random value and truncate. FP8/BF8 saturation comes from MODE.FP16_OVFL. On B0,
  CLAMP on the FP8 converts selects E5M3.
- Block-scale converts: narrow-to-wide picks 1 of 4 E8M0 bytes per lane via OPSEL (Tables 52/53, Block32 vs
  Block16, Block16 on B0 only). Wide-to-narrow uses one F32-exponent scale per lane.
- DPP is limited to VOP1/2/C/3 and VOP3P FMA_MIX, with no 64-bit DPP on MI450. Leave 1 extra cycle before a
  dependent consumer. Replace ROW_MIRROR with ROW_XMASK.

## Connects To
- ch04a-formats-flow-control-barriers.md: inline and literal constants, the 64-bit literal (§4.2).
- ch04b-dependencies-and-scheduling.md: S_DELAY_ALU, the DPP extra cycle, VALU-SGPR/EXEC hazards, S_SINGLEUSE_VDST exclusions (MOVREL, DPP, PERMLANE).
- ch03-wave-state.md: MODE (FP_ROUND, FP_DENORM, FP16_OVFL), VGPR alignment and out-of-range behavior, VGPR-MSB for v256-v1023.
- ch04e-wmma.md: WMMA operands, E5M3/E4M3 block scales, the E5M3 convert via CLAMP (§4.6.12, p155).
- ch04f-lds-and-buffer.md: DS_SWIZZLE, DS_PERMUTE/BPERMUTE.
- ch01-introduction.md: A0 vs B0 (block16 converts, E5M3), new-VALU-op list.
- ch11-microcode-formats.md / ch11b-opcode-index.md: VOP*/VOPD/DPP bit layouts and opcode numbers.

## Source notes
- **Rebuilt from page images**: VALU format diagrams (p114), VOPD/VOPD3 diagrams and opcodes (p135-136), Tables
  52/53 (p129-130), the FP16_OVFL table (p129), the narrow-float table (p127), Tables 55/56 (p138-139), the DPP16
  fields and dpp_ctrl (p140-141), Table 57 (p141), and the packed-scalar table (p133).
- **VOPD3 destinations**: §4.6.8.1 (p136) says destinations may be in any bank, and the p136 diagram shows an
  8-bit VDSTY. Table 121 (p325) says VDSTY excludes its LSB, which is ~VDSTX[0]. Opposite parity is the safe choice.
- **V_DUAL_LSHLREV_ADD_U64**: listed as new in Table 1 (p5) but absent from every VOPD/VOPD3 opcode table.
- **Table 53 (p130)**: the Block16 rows 000/001 and 010/011 are identical. Rows 001 and 010 were probably meant to
  be lanes 16-31 and lanes 0-15; the table is reproduced as printed.
- **Scale block size**: the text (p129) says the scale is "shared by each group of 16 values along K", but the
  tables offer Block32 and Block16. The front matter (PDF p2) says MI450-A0 lacks the block16 convert ops.
- **Example opcode**: V_CVT_SCALEF32_PK16_F32_FP6 (p130) does not exist. Its data flow (16 F32 VGPRs in, 3 VGPRs
  out) matches V_CVT_SCALEF32_PK16_FP6_F32.
- **V_CVT_PK_F16_{FP8,BF8} (p129)**: the low byte goes to Result[31:16], the reverse of the usual order. It is
  reproduced as printed; verify on hardware.
- **Narrow-float table (p127)**, derived corrections:
  - FP8 min normal and subnormal are 2^-6 and 2^-9 (printed "2.0E-06" and "2.0E-09").
  - BF8 values are 2^-14 and 2^-16.
  - BF6 min subnormal is S.000.01 = 0.0625 (printed "S.000.11 = 0.0675").
- **CLAMP on converts**: §4.6.6.2 (p129) says "do not support ... CLAMP", which conflicts with the B0 E5M3
  CLAMP behavior (§1.1.2 p7, §4.6.12 p155).
- **OMOD (p121)**: it "flushes output denorms when OMOD!=0", yet is "ignored if output denormals are enabled". It
  is also ignored when IEEE mode = 1.
- **Table 57 (p141)**: the out-of-range entries for FI=1 ("Src0 = 0" with BC=0, "normal" with BC=1) contradict
  the FI field text, which says BC decides out-of-range lanes.
- **Pseudo-scalar sources**: §4.6.10 (p142) marks "or constant" as changed text but keeps "does not support
  inline constants (in GFX12)".
- **VOP3SD**: the §4.6.1 field table gives SDST as 8 bits, but Table 112 (§11.3.5, p316) has SDST[14:8]. The
  §4.6.2.1 table (p118) lists a VOP3SD form of V_CMP*, but p115 says VOP3SD is not used for V_CMP*.
- **Table 55 FIXME (p138)**: marked "highly suspect (hand generated)". ROW_SHARE-only depends on
  ASIC_SP_DP_1BY32_RATE, which is OFF on MI430 and ON on MI450/Arcadia.
- **AMD-only notes**: the PERMLANE-after-CMPX rule (p123) is a bug workaround ("fixed in GFX13"). The Navi4x
  64-bit-integer DPP hang (p139) should return garbage rather than hang on MI400. V_NOP_POWER (p126) is internal.
