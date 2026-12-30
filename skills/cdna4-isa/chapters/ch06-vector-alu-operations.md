# Chapter 6: Vector ALU Operations

## Core Idea
A VALU instruction applies one operation to each of 64 lanes (EXEC-masked) and writes VGPRs, SGPRs or EXEC. Get right: which encoding an op has (Table 24; all V_CVT_SCALEF32_* MX converts are VOP3-only), the one-scalar-slot budget (no literal in VOP3), modifiers (ABS/NEG/OMOD/CLAMP, op_sel), MODE round/denorm, and the SDWA/OPSEL one-instruction hazard.

## Frameworks Introduced
- **Encoding choice (6.1)**: 32-bit VOP2 (2 inputs, carry-out implicitly to VCC), VOP1 (0-1 input), VOPC (compares); 64-bit VOP3 (3 inputs, ABS/NEG, OMOD/CLAMP). VOP3b (scalar dest) only for div_scale and integer add/sub; all else VOP3a. VOP3P = packed math; VOP3P-MAI = its MFMA variant.
  - When to use: predicting what the assembler emits, or why a literal/modifier/SGPR is rejected.
  - How: prefer the 32-bit form (the guide recommends it); promote to VOP3 for a 3rd source, modifiers, OP_SEL, carry-out to an arbitrary SGPR pair, or a VOP3-only op. **Only the 32-bit formats can carry a 32-bit literal.**
- **Operand budget (6.2.1)**:
  1. At most one SGPR read per instruction (its value may feed several operands).
  2. At most one literal, and only if no SGPR and no M0 is a source.
  3. ADDC/SUBB/CNDMASK read VCC implicitly, so no extra SGPR or literal.
  4. FP6/BF6/FP4 converts: any operand slot carrying more than 32 bits must be a VGPR (6.7.1).
- **Scaled (MX) conversion family (6.7.1)**: `V_CVT_SCALEF32_*` converts between F32/F16/BF16 and FP8/BF8/FP6/BF6/FP4 while applying an E8M0 exponent bias (bias 127) shared by a block of 32 values along K. The bias sits in a VGPR at bits [30:23] (float32 exponent position).
  - How: pick the op from the Reference Table below. The 3-input group (scale in S2) holds F32-pair packs and all stochastic-rounding (SR, seed in S1) ops; the 2-operand group (scale in S1) holds everything else (scale-operand placement per ch12 pseudocode, matched op-for-op). Per ch12, SR ops advance the S1 seed with v_prng_b32 for each element, and `2XPK16_*_F32` interleaves S0 and S1 elements in its 192-bit result.
- **VGPR indexing via M0 (6.6)**: `S_SET_GPR_IDX_ON` sets MODE.gpr_idx_en, M0[7:0]=index, M0[15:12]=enable mask; the unsigned index is added to each VGPR operand whose mask bit is set; `S_SET_GPR_IDX_OFF` ends it.

## Key Concepts
- **Outputs (6.2.2)**: a lane writes only if its EXEC bit is 1. V_CMPX writes the result to an SGPR pair (or VCC) and to EXEC. Carry-out goes to VCC in VOP2, to any SGPR pair in VOP3(b).
- **OMOD / CLAMP (6.2.2, 6.5)**: VOP3 float results only: OMOD x0.5/1.0/2.0/4.0. CLAMP: float -> [0.0, 1.0]; integer -> saturate to min/max representable; on V_CMP -> signal on floating-point exception.
- **Out-of-range GPRs (6.2.3)**: an out-of-range source VGPR reads VGPR0; an out-of-range destination executes but writes nothing.
- **64-bit literal expansion (6.2.1.1)**: f64 -> literal is the high dword, low 32 bits zero; u64 zero-extends; i64 sign-extends.
- **Packed math (VOP3P, 6.7)**: two 16-bit ops per dword (lo/hi halves); adds op_sel/op_sel_hi and neg/neg_hi per source, removes ABS and OMOD. Packed F32 (V_PK_{FMA,MUL,ADD}_F32, V_PK_MOV_B32): OPSEL/OPSEL_HI pick the first or second dword of each source.
- **V_MAD_MIX_F32 / V_MAD_MIX{LO,HI}_F16**: not packed; one FMA on mixed 16/32-bit inputs, listed under VOP3P only because of the encoding.

## Mental Models
- Think of every VALU op as having **one scalar slot**: one SGPR (reusable), or one literal (then no SGPR/M0). VOP3 has no literal slot at all, so every `V_CVT_SCALEF32_*` (all VOP3-only) needs its scale in a VGPR, an SGPR or an inline constant (derived from the two rules).
- Think of the VOP2/VOPC `VSRC1` field as VGPR-only and `SRC0` as the "anything" slot: the diagrams draw VSRC1 8 bits wide and SRC0 9 bits; in VOP3 all three SRCn are 9-bit (VGPR-only reading of an 8-bit field is derived).
- Think of OMOD as a free scale that **silently disappears**: ignored when output denormals are enabled or MODE.IEEE=1; when applied, denormals flush and -0 becomes +0.
- Use Table 24's column as the answer to "which encoding?": VOP1/VOP2 ops generally also have a VOP3 form (6.1 says "most"); ops in the two VOP3 columns have no 32-bit form.

## Anti-patterns
- **Consuming an SDWA- or OPSEL-produced result in the next VALU op**: insert one independent instruction or `v_nop`.
- **SDWA or OPSEL on DOT instructions**: not allowed.
- **A literal in VOP3, or a literal together with an SGPR/M0**: illegal.
- **An SGPR for a >32-bit source of an FP6/BF6/FP4 convert** (e.g. the 16xF32 inputs of `2XPK16`, 32xF16 inputs of `PK32`): must be VGPRs.
- **Assuming float V_DOT2 obeys MODE**: no round/denorm modes; input and output denorms flush.
- **Odd VGPR base or OMOD on V_PK_*_F32 / V_PK_MOV_B32**: not allowed.
- **Indexing past the VGPR range**: illegal. Indexing never applies to SGPRs or inline constants.
- **Counting on a fault for a bad VGPR number**: none; the read returns v0 and the write is dropped.
- **Using the 6.7.1 table names in asm**: `CVT_SCALE_PK_FP6_F32` etc. are shorthand; real mnemonics are `V_CVT_SCALEF32_2XPK16_FP6_F32`, `V_CVT_SCALEF32_PK32_*` ...
- **Telling VOP3P from VOP3P-MAI by bit 22**: see Source caveats; decode by opcode (ch13).

## Code Examples
```asm
; illustrative, not from the guide (LLVM AMDGPU syntax; semantics from 6.2.1, 6.6, ch12)
v_cvt_scalef32_pk_fp8_f32 v0, v1, v2, v3                   ; v0[15:0]={fp8(v2),fp8(v1)}, scale=exp(v3)
v_cvt_scalef32_pk_fp8_f32 v0, v4, v5, v3 op_sel:[0,0,0,1]  ; OPSEL[3]=1 -> v0[31:16]; v0[15:0] kept
v_nop                                                      ; OPSEL producer -> next VALU consumer
v_cvt_scalef32_pk_f32_fp8 v[6:7], v0, v3                   ; 2-operand form: scale in S1

s_set_gpr_idx_on s2, gpr_idx(SRC0)  ; gpr_idx_en=1, M0[7:0]=s2[7:0], M0[12]=1
v_mov_b32 v0, v8                    ; reads v[8 + M0[7:0]]
s_set_gpr_idx_off                   ; gpr_idx_en=0
```
- **What it demonstrates**: the 3-input vs 2-operand scale placement, dst-half select via OPSEL, the SDWA/OPSEL hazard, and M0-indexed sources.

## Reference Tables
**Encoding fields** (read from the 6.1 diagrams, printed p31-32; widths as drawn, MSB->LSB; bit positions in ch13).

| Enc | Fixed bits | Fields |
|---|---|---|
| VOP2 | [31]=0 | OP(6) VDST(8) VSRC1(8) SRC0(9) |
| VOP1 | [31:25]=0111111 | VDST(8) OP(8) SRC0(9) |
| VOPC | [31:25]=0111110 | OP(8) VSRC1(8) SRC0(9) |
| VOP3A | [31:26]=110100 | OP(10) clmp OP_SEL(4) ABS VDST(8) / NEG OMOD SRC2(9) SRC1(9) SRC0(9) |
| VOP3B | [31:26]=110100 | OP(10) clmp SDST(7) VDST(8) / NEG OMOD SRC2 SRC1 SRC0 |
| VOP3P | 110100111... | OP(7) clmp OP_SEL_HI[2] OP_SEL[2:0] NEG_HI VDST(8) / NEG OP_SEL_HI[1:0] SRC2 SRC1 SRC0 |
| VOP3P-MAI | 110100111... | OP(7) ACC_CD ABID(4) CBSZ(3) VDST(8) / BLGP(3) ACC(2) SRC2 SRC1 SRC0 |

SDWA (code 249) and DPP (code 250, "over 16 lanes") are signalled through SRC0 only; ch13 describes them as a second dword in place of the literal.

**Operand codes (Table 23).** 9-bit sources take every code; 8-bit scalar fields 0-255; 7-bit 0-127; 256-511 only as vector source/destination.

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-101 | SGPR0-101 | 129-192 / 193-208 | int 1..64 / -1..-16 |
| 102/103 | FLAT_SCRATCH_LO/HI | 235-238 | SHARED_BASE, SHARED_LIMIT, PRIVATE_BASE, PRIVATE_LIMIT |
| 104/105 | XNACK_MASK_LO/HI | 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 |
| 106/107 | VCC_LO/HI | 248 | 1/(2*PI): half 0x3118, single 0x3e22f983, double 0x3fc45f306dc9c882 |
| 108-123 | TTMP0-15 (privileged) | 249 / 250 | SDWA / DPP (src0 only) |
| 124 | M0 | 251/252/253 | VCCZ / EXECZ / SCC (zero-extended) |
| 126/127 | EXEC_LO/HI | 255 | 32-bit literal |
| 128 | 0 | 256-511 | VGPR0-255 |

Reserved: 125, 209-234, 239, 254.

**MODE round/denorm (Table 26)**, set with S_SETREG. Half precision shares the double-precision field.

| Field | Bits | Values |
|---|---|---|
| FP_ROUND | 3:0 | [1:0] single, [3:2] double/half. 0=nearest even, 1=+inf, 2=-inf, 3=toward zero |
| FP_DENORM | 7:4 | [5:4] single, [7:6] double/half. 0=flush in+out, 1=allow in/flush out, 2=flush in/allow out, 3=allow both |

**Compares (Table 25).** Integer I16/I32/I64/U16/U32/U64: F, LT, EQ, LE, GT, LG, GE, T. Float F16/F32/F64: those plus O, U, NGE, NLG, NGT, NLE, NEQ, NLT (O = total order, U = unordered, N = NaN or normal compare). V_CMP_CLASS/V_CMPX_CLASS (F16/F32/F64): sNaN, qNaN, +/- inf, normal, subnormal, zero. V_CMP writes VCC; V_CMPX writes VCC and EXEC.

**VGPR indexing (Table 27, none sets SCC).** S_SET_GPR_IDX_ON (SOPC): gpr_idx_en=1, M0[7:0]=S0.u[7:0], M0[15:12]=SIMM4. S_SET_GPR_IDX_IDX (SOP1): M0[7:0]=S0.u[7:0]. S_SET_GPR_IDX_MODE (SOPP): M0[15:12]=SIMM4. S_SET_GPR_IDX_OFF (SOPP): gpr_idx_en=0. Mask: [15] dst, [14] src2, [13] src1, [12] src0. Unusual operands (6.6.2): v_readlane/v_readfirstlane index only src0; v_writelane only dst; v_mac_* and v_cvt_pkaccum: dst bit covers dst and the implicit src2; v_madak: dst/src1/src0; v_madmk: the src2 bit governs encoded src1 (becomes src2); v_*sh*_rev: dst/src1/src0; SDWA dest-preserve reads dst as src2 for read-modify-write.

**Which encoding holds which op (Table 24, printed p34-36; column headers as printed).**
- **VOP3, 3-input group (96)**: V_ADD3_U32, V_ADD_LSHL_U32, V_LSHL_ADD_{U32,U64}, V_LSHL_OR_B32, V_AND_OR_B32, V_OR3_B32, V_XAD_U32, V_ALIGNBIT_B32, V_ALIGNBYTE_B32, **V_ASHR_PK_{I8,U8}_I32**, V_BFE_{I32,U32}, V_BFI_B32, **V_BITOP3_{B16,B32}** (8-bit truth table overloads OMOD/ABS/NEG, ch12), V_CUBE{ID,MA,SC,TC}_F32, V_CVT_PK_U8_F32, **20 `V_CVT_SCALEF32_*`** (below), V_DIV_FIXUP_{F16,F32,F64}, V_DIV_FIXUP_LEGACY_F16, V_DIV_FMAS_{F32,F64}, V_DIV_SCALE_{F32,F64}, V_FMA_{F16,F32,F64}, V_FMA_LEGACY_F16, V_LERP_U8, V_MAD_{F16,I16,U16}, V_MAD_LEGACY_{F16,I16,U16}, V_MAD_{I32_I16,U32_U16,I32_I24,U32_U24,I64_I32,U64_U32}, V_{MAX3,MIN3,MED3}_{F16,F32,I16,I32,U16,U32}, **V_MAXIMUM3_F32, V_MINIMUM3_F32**, V_PERM_B32, V_SAD_{U8,HI_U8,U16,U32}, V_MSAD_U8, V_QSAD_PK_U16_U8, V_MQSAD_PK_U16_U8, V_MQSAD_U32_U8.
- **VOP3, 2-operand group (70)**: V_{ADD,MUL,MAX,MIN}_F64, V_LDEXP_{F32,F64}, V_{ADD,SUB}_{I16,I32}, V_MUL_HI_{I32,U32}, V_MUL_LO_U32, V_MUL_LEGACY_F32, V_ASHRREV_I64, V_{LSHLREV,LSHRREV}_B64, V_BCNT_U32_B32, V_BFM_B32, V_MBCNT_{LO,HI}_U32_B32, V_READLANE_B32, V_WRITELANE_B32, V_PACK_B32_F16, V_TRIG_PREOP_F64, V_CVT_PKACCUM_U8_F32, V_CVT_PKNORM_{I16,U16}_{F16,F32}, V_CVT_PKRTZ_F16_F32, V_CVT_PK_{I16_I32,U16_U32}, **V_CVT_PK_F16_F32, V_CVT_PK_BF16_F32, V_CVT_PK_{FP8,BF8}_F32, V_CVT_SR_{FP8,BF8,F16,BF16}_F32, 29 `V_CVT_SCALEF32_*`**.
- **VOP2 (62)**: V_{ADD,SUB,SUBREV}_{F16,F32,U16,U32}, V_{ADD,SUB,SUBREV}_CO_U32, V_ADDC_CO_U32, V_SUBB_CO_U32, V_SUBBREV_CO_U32, V_MUL_{F16,F32}, V_MUL_LO_U16, V_MUL_{I32_I24,U32_U24}, V_MUL_HI_{I32_I24,U32_U24}, V_{MAX,MIN}_{F16,F32,I16,I32,U16,U32}, V_{AND,OR,XOR,XNOR}_B32, V_{LSHLREV,LSHRREV}_{B16,B32}, V_ASHRREV_{I16,I32}, V_CNDMASK_B32, V_LDEXP_F16, V_FMAC_{F32,F64}, V_FMAAK_F32, V_FMAMK_F32, V_MAC_F16, V_MADAK_F16, V_MADMK_F16, V_PK_FMAC_F16, **V_DOT2C_F32_BF16**, V_DOT2C_F32_F16, V_DOT2C_I32_I16, V_DOT4C_I32_I8, V_DOT8C_I32_I4.
- **VOP1 (85)**: V_MOV_B32, V_MOV_B64, V_NOP, V_SWAP_B32, V_READFIRSTLANE_B32, V_ACCVGPR_MOV_B32, **V_PERMLANE16_SWAP_B32, V_PERMLANE32_SWAP_B32, V_PRNG_B32**, V_NOT_B32, V_BFREV_B32, V_FFBH_{I32,U32}, V_FFBL_B32, V_CLREXCP, V_{EXP,LOG,SIN,COS}_{F16,F32}, V_{RCP,RSQ,SQRT}_{F16,F32,F64}, V_RCP_IFLAG_F32, V_{CEIL,FLOOR,FRACT,RNDNE,TRUNC}_{F16,F32,F64}, V_FREXP_EXP_{I16_F16,I32_F32,I32_F64}, V_FREXP_MANT_{F16,F32,F64}, V_CVT_F32_{F16,F64,I32,U32,UBYTE0..3,**BF16**,FP8,BF8}, V_CVT_PK_F32_{FP8,BF8}, V_CVT_F16_{F32,I16,U16}, V_CVT_F64_{F32,I32,U32}, V_CVT_{I32,U32}_{F32,F64}, V_CVT_{I16,U16}_F16, V_CVT_NORM_{I16,U16}_F16, V_CVT_FLR_I32_F32, V_CVT_RPI_I32_F32, V_CVT_OFF_F32_I4, V_SAT_PK_U8_I16.
- **VOP3P packed (6.7)**: V_PK_{MAD,ADD,SUB,MAX,MIN}_{I16,U16}, V_PK_MUL_LO_U16, V_PK_{LSHLREV,LSHRREV}_B16, V_PK_ASHRREV_I16, V_PK_{FMA,ADD,MUL,MIN,MAX}_F16, V_MAD_MIX_F32, V_MAD_MIX{LO,HI}_F16, V_PK_{FMA,MUL,ADD}_F32, V_PK_MOV_B32. (6.7 omits VOP3P V_DOT2/4/8_*, V_DOT2_F32_BF16, V_PK_{MINIMUM3,MAXIMUM3}_F16; see ch13 Table 90.)

**`V_CVT_SCALEF32_*` by encoding** (reconstructed from Table 24; 6.7.1 lists 47 of these 49 under shorthand names, omitting PK_BF16_{FP8,BF8}).

| Data | VOP3 3-input (scale = S2) | VOP3 2-operand (scale = S1) |
|---|---|---|
| FP8/BF8 | PK_{FP8,BF8}_F32; SR_{FP8,BF8}_{F32,F16,BF16} | PK_{FP8,BF8}_{F16,BF16}; PK_{F32,F16,BF16}_{FP8,BF8}; F32_{FP8,BF8}; F16_{FP8,BF8} |
| FP4 | PK_FP4_F32; SR_PK_FP4_{F32,F16,BF16} | PK_FP4_{F16,BF16}; PK_{F32,F16,BF16}_FP4 |
| FP6/BF6 | 2XPK16_{FP6,BF6}_F32; SR_PK32_{FP6,BF6}_{F32,F16,BF16} | PK32_{FP6,BF6}_{F16,BF16}; PK32_{F32,F16,BF16}_{FP6,BF6} |

6.7.1 example (FP32 -> FP6, 16x16x128 tile): source in VGPRs 0..31 per lane (K=0..31 for M=0..15 in lanes 0..15, next K block in lanes 16..31, and so on); result in VGPRs 0..5 (32 x 6 bits = 192 bits, derived).

**Source caveats.** (a) 6.6.2 table heads the s2 and s1 columns "M0[15]"; 6.6.1 assigns M0[14]/M0[13] (typo in the PDF). Its SDWA row puts "dst, s2" in the s2 column. (b) 6.7.1: shorthand names, typo `CVT_SCALE_PK_FP6_FB16`, example lane ranges "K=64..96 in lanes 32..48" overlap (pattern implies K=64..95 in lanes 32..47). (c) Table 25 says integer "LG" and "T"; the opcode tables use V_CMP_NE_{I,U}* and, for floats, V_CMP_TRU_F*. (d) The VOP3P/MAI diagrams draw 10 fixed bits (...1110 vs ...1111) over a 7-bit OP, yet ch13 Table 90 also places MFMA/SMFMAC ops below opcode 64 (45, 46, 53-61), so bit 22 does not separate the two. (e) Table 24 matched the per-page text row for row; the encoding diagrams exist only as images.

## Key Takeaways
1. One scalar slot per VALU op and no literal in VOP3, so VOP3-only converts take their scale from a register or inline constant.
2. All 49 `V_CVT_SCALEF32_*` are VOP3-only: 3-input ones (F32 pairs, SR) read the scale from S2, the rest from S1; the bias is E8M0 in bits [30:23], one per 32 K-values.
3. VOP3-only: V_CVT_PK_{BF16,F16}_F32, V_CVT_SR_*, V_BITOP3_*, V_ASHR_PK_*, V_{MAX,MIN}IMUM3_F32. VOP1: V_CVT_F32_BF16, V_PERMLANE{16,32}_SWAP_B32, V_PRNG_B32. VOP2: V_DOT2C_F32_BF16.
4. After an SDWA/OPSEL-producing VALU op, put one independent instruction or `v_nop` before the consumer; never use SDWA/OPSEL on DOT ops.
5. MODE[3:0] rounding and [7:4] denorms (single vs double/half); float V_DOT2 ignores both and flushes. OMOD vanishes with output denorms on or IEEE=1.

## Connects To
- **ch03**: MODE register (FP_ROUND/FP_DENORM, IEEE bit 9, GPR_IDX_EN bit 27), EXEC, VCC, M0.
- **ch04**: 4.5 wait-state table (OPSEL/SDWA, trans ops, V_PERMLANE* hazards).
- **ch05**: S_SETREG and the S_SET_GPR_IDX_* scalar instructions.
- **ch07**: VOP3P-MAI fields (ACC_CD, ABID, CBSZ, BLGP), V_ACCVGPR_MOV_B32, block-scaled V_MFMA_SCALE_* (7.2) and the FP8/BF8/FP6/FP4 formats and conversions (7.3) that the V_CVT_SCALEF32_* ops feed.
- **ch12**: per-op pseudocode, incl. OPSEL byte/word selects and SR seed for the SCALEF32 converts and the V_BITOP3 truth table.
- **ch13**: bit-exact VOP1/VOP2/VOPC/VOP3A/VOP3B/VOP3P/SDWA/SDWAB/DPP layouts and opcode numbers.
