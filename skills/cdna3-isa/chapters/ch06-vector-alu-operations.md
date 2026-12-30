# Chapter 6: Vector ALU Operations

## Core Idea
A VALU instruction runs one operation on each of the 64 lanes and writes VGPRs, SGPRs or EXEC, with lanes masked by EXEC. To get it right you need four things: the operand-source budget (one SGPR, one literal, no literal in VOP3), the choice of encoding (use 32-bit where possible), the float modifier rules (ABS/NEG/OMOD/CLAMP, MODE round/denorm), and the SDWA/OPSEL back-to-back hazard.

## Frameworks Introduced
- **Encoding choice (6.1)**: VOP1 (0-1 inputs), VOP2 (2 inputs; carry-out goes implicitly to VCC), VOPC (compares) are 32-bit encodings. VOP3 is 64-bit with every feature: 3 inputs, ABS/NEG, OMOD/CLAMP. VOP3P is packed math. VOP3P-MAI is the MFMA variant.
  - When to use: predicting what the assembler or compiler emits, or why a modifier or literal is rejected.
  - How: use the 32-bit form whenever possible (the guide recommends it). Promote to VOP3 for a 3rd source, input or output modifiers, a carry-out into an arbitrary SGPR pair, or a VOP3-only opcode. **A 32-bit literal is legal only in the 32-bit formats, never in VOP3.**
  - VOP3a is the common form. VOP3b has a scalar-destination field and is used only for `div_scale` and integer add/sub with carry.
- **Operand budget per instruction (6.2.1)**:
  1. Read at most one SGPR. You can use its value in several operands.
  2. Use at most one literal constant, and only when no SGPR and no M0 is a source.
  3. V_ADDC*/V_SUBB* and V_CNDMASK read VCC implicitly, so they cannot take another SGPR or a literal.
- **VGPR indexing through M0 (6.6)**:
  - When to use: indexing the register file at runtime, for example selecting an array element held in VGPRs.
  - How: `S_SET_GPR_IDX_ON` sets the enable bit, the index and the mask. Run the VALU ops, then `S_SET_GPR_IDX_OFF`. With indexing on, `M0[7:0]` (unsigned) is added to each VGPR operand whose bit is set in `M0[15:12]`.

## Key Concepts
- **EXEC masking**: a lane writes its result only if its EXEC bit is 1.
- **V_CMPX**: writes the per-lane compare result to an SGPR pair (or VCC) **and** to EXEC.
- **Carry-out**: integer add/sub write the carry to VCC in the VOP2 form and to any SGPR pair in the VOP3 form.
- **ABS/NEG**: VOP3 input modifiers. They apply to floating-point inputs only.
- **OMOD/CLAMP**: VOP3 output modifiers for float results. OMOD multiplies by 0.5, 1.0, 2.0 or 4.0; CLAMP clamps to [0.0, 1.0]. Integer and bit results ignore them.
- **Clamp bit (6.5)**: on V_CMP it means "signal on a floating-point exception". On integer ops it saturates to the representable min/max. On float ops it clamps to [0.0, 1.0].
- **Out-of-range GPRs**: an out-of-range source VGPR reads VGPR0. An out-of-range destination executes but writes nothing.
- **Literal expansion to 64 bits**: for f64 the literal becomes the high dword and the low 32 bits are zero. For u64 it is zero-extended; for i64 it is sign-extended.
- **Packed math (VOP3P)**: two 16-bit operations per dword (lo and hi halves). VOP3P adds `op_sel` and `neg` for the lo and hi halves, and removes ABS and OMOD.
- **Packed F32 (V_PK_{FMA,MUL,ADD}_F32, V_PK_MOV_B32)**: operate on 2 dwords at a time. OPSEL/OPSEL_HI choose the first or second dword of each source.
- **V_MAD_MIX_F32 / V_MAD_MIXLO_F16 / V_MAD_MIXHI_F16**: not packed. Each does a single FMA on a mix of 16-bit and 32-bit inputs. They use the VOP3P encoding.

## Mental Models
- Think of a VALU instruction as having **one scalar slot**: one SGPR (reusable across operands), or one literal (and then no SGPR/M0). The VCC-implicit ops have already used that slot.
- Think of OMOD as a free ×0.5/×2/×4 on a float result that **silently turns off**: it is ignored when output denormals are enabled or when IEEE mode = 1. When it does apply, it flushes denormals and turns -0 into +0.
- With indexing on, the dst bit (`M0[15]`) of an accumulate-into-dst op (v_mac_*, v_cvt_pkaccum) also indexes the implicit src2, because dst is read as src2.

## Anti-patterns
- **Reading an SDWA/OPSEL result in the very next VALU instruction**: put at least one independent instruction or a V_NOP in between.
- **SDWA or OPSEL on DOT instructions**: not allowed.
- **A literal in a VOP3 instruction, or a literal together with an SGPR or M0**: illegal encoding.
- **Expecting V_DOT2 float ops to follow MODE**: they always flush input and output denorms and do not support the round or denorm modes.
- **Indexing with M0 so that the target lands outside the VGPR range**: illegal. Indexing never applies to inline constants or SGPRs.
- **Odd-aligned VGPRs, or OMOD, on V_PK_*_F32 / V_PK_MOV_B32**: not allowed.
- **Counting on an out-of-range VGPR to fault**: it does not. The read silently returns v0 and the write is dropped, so check for this when debugging silent wrong results.

## Code Examples
```asm
; SDWA/OPSEL producer -> VALU consumer (6.2.1 rule; schematic)
v_add_f16   v1, v2, v3        ; encoded with SDWA or OPSEL
v_nop                         ; or >=1 independent instruction
v_mul_f16   v4, v1, v5        ; now safe to consume v1

; VGPR indexing (6.6): M0[7:0]=idx, M0[12]=src0_enable, mode.gpr_idx_en=1
; S_SET_GPR_IDX_ON:  mode.gpr_idx_en=1; M0[7:0]=S0.u[7:0]; M0[15:12]=SIMM4
v_mov_b32   v0, v8            ; actually reads v[8 + M0[7:0]]
; S_SET_GPR_IDX_OFF: mode.gpr_idx_en=0
```
- **What it demonstrates**: the one VALU hazard this chapter defines, and how the M0 index is applied to a VGPR operand.

## Reference Tables
**Operand codes (Table 23).** A 9-bit source can encode every code below. An 8-bit scalar source encodes 0-255; a 7-bit one encodes 0-127. Codes 256-511 are legal only as a VGPR source or destination.

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-101 | SGPR0..101 | 129-192 | int 1..64 |
| 102/103 | FLAT_SCRATCH_LO/HI | 193-208 | int -1..-16 |
| 104/105 | XNACK_MASK_LO/HI | 235-238 | SHARED_BASE, SHARED_LIMIT, PRIVATE_BASE, PRIVATE_LIMIT |
| 106/107 | VCC_LO/HI | 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 |
| 108-123 | TTMP0-15 (privileged) | 248 | 1/(2*PI)=0.15915494 (half 0x3118, single 0x3e22f983, double 0x3fc45f306dc9c882) |
| 124 | M0 | 249 / 250 | SDWA / DPP (only valid as src0) |
| 126/127 | EXEC_LO/HI | 251/252/253 | VCCZ / EXECZ / SCC (zero-extended) |
| 128 | 0 | 255 | 32-bit literal |
| 125, 209-234, 239, 254 | reserved | 256-511 | VGPR0..255 |

**MODE register: round and denorm (Table 26).** Set it with S_SETREG.

| Field | Bits | Meaning |
|---|---|---|
| FP_ROUND | 3:0 | [1:0] single, [3:2] double/half. 0=nearest even, 1=+inf, 2=-inf, 3=toward zero |
| FP_DENORM | 7:4 | [5:4] single, [7:6] double/half. 0=flush in+out, 1=allow in/flush out, 2=flush in/allow out, 3=allow in+out |

**Compares (Table 25).**

| Op | Types | Functions | Writes |
|---|---|---|---|
| V_CMP / V_CMPX | I16, I32, I64, U16, U32, U64 | F, LT, EQ, LE, GT, LG, GE, T | VCC / VCC+EXEC |
| V_CMP / V_CMPX | F16, F32, F64 | above + O, U, NGE, NLG, NGT, NLE, NEQ, NLT (O = ordered/total order, U = unordered, N = NaN or normal compare) | VCC / VCC+EXEC |
| V_CMP_CLASS / V_CMPX_CLASS | F16, F32, F64 | test for sNaN, qNaN, ±inf, ±normal, ±subnormal, ±zero | VCC / VCC+EXEC |

**VGPR indexing instructions (Table 27).** None of them sets SCC.

| Instruction | Enc | Effect |
|---|---|---|
| S_SET_GPR_IDX_ON | SOPC | gpr_idx_en=1; M0[7:0]=S0.u[7:0]; M0[15:12]=SIMM4 |
| S_SET_GPR_IDX_IDX | SOP1 | M0[7:0]=S0.u[7:0] |
| S_SET_GPR_IDX_MODE | SOPP | M0[15:12]=SIMM4 |
| S_SET_GPR_IDX_OFF | SOPP | gpr_idx_en=0 |

M0 mask bits: [15]=dst, [14]=src2, [13]=src1, [12]=src0. How indexing applies to instructions with unusual operands (the source table's header is garbled; this is the repaired reading):

| Instr | Semantics | dst bit [15] | src2 [14] | src1 [13] | src0 [12] |
|---|---|---|---|---|---|
| v_readlane | sdst = src0, SS1 | - | - | - | src0 |
| v_readfirstlane | sdst = func(src0) | - | - | - | src0 |
| v_writelane | dst = func(ss0, ss1) | dst | - | - | - |
| v_mac_* | dst = src0*src1 + dst | dst, s2 | - | src1 | src0 |
| v_madak | dst = src0*src1 + imm | dst | - | src1 | src0 |
| v_madmk | dst = S0*imm + src1 | dst | src2 (= encoded src1) | - | src0 |
| v_*sh*_rev | dst = S1 << S0 | dst | - | src1 | src0 |
| v_cvt_pkaccum | dst also used as src2 | dst, s2 | - | src1 | src0 |

**Which encoding holds which ops (Table 24, condensed).**
- **VOP3 only (3-src)**: V_ADD3_U32, V_ADD_LSHL_U32, V_LSHL_ADD_U32, V_LSHL_ADD_U64, V_LSHL_OR_B32, V_AND_OR_B32, V_OR3_B32, V_XAD_U32, V_PERM_B32, V_ALIGNBIT_B32, V_ALIGNBYTE_B32, V_BFE_{I32,U32}, V_BFI_B32, V_FMA_{F16,F32,F64}, V_FMA_LEGACY_F16, V_MAD_{F16,I16,U16}, V_MAD_LEGACY_{F16,I16,U16}, V_MAD_I32_I16, V_MAD_U32_U16, V_MAD_{I32_I24,U32_U24}, V_MAD_{I64_I32,U64_U32}, V_{MAX3,MIN3,MED3}_{F16,F32,I16,I32,U16,U32}, V_DIV_FIXUP_{F16,F32,F64}, V_DIV_FIXUP_LEGACY_F16, V_DIV_FMAS_{F32,F64}, V_DIV_SCALE_{F32,F64}, V_CUBE{ID,MA,SC,TC}_F32, V_CVT_PK_U8_F32, V_LERP_U8, V_SAD_{U8,HI_U8,U16,U32}, V_MSAD_U8, V_QSAD_PK_U16_U8, V_MQSAD_PK_U16_U8, V_MQSAD_U32_U8.
- **VOP3 only (2-src)**: V_{ADD,MUL,MAX,MIN}_F64, V_LDEXP_{F32,F64}, V_{ADD,SUB}_{I16,I32}, V_MUL_HI_{I32,U32}, V_MUL_LO_U32, V_MUL_LEGACY_F32, V_ASHRREV_I64, V_{LSHLREV,LSHRREV}_B64, V_BCNT_U32_B32, V_BFM_B32, V_MBCNT_{LO,HI}_U32_B32, V_READLANE_B32, V_WRITELANE_B32, V_PACK_B32_F16, V_TRIG_PREOP_F64, V_CVT_PKACCUM_U8_F32, V_CVT_PKNORM_{I16,U16}_{F16,F32}, V_CVT_PKRTZ_F16_F32, V_CVT_PK_I16_I32, V_CVT_PK_U16_U32, **V_CVT_PK_{FP8,BF8}_F32, V_CVT_SR_{FP8,BF8}_F32**.
- **VOP2**: V_{ADD,SUB,SUBREV}_{F16,F32,U16,U32}, V_{ADD,SUB,SUBREV}_CO_U32, V_ADDC_CO_U32, V_SUBB_CO_U32, V_SUBBREV_CO_U32, V_MUL_{F16,F32}, V_MUL_LO_U16, V_MUL_{I32_I24,U32_U24}, V_MUL_HI_{I32_I24,U32_U24}, V_{MAX,MIN}_{F16,F32,I16,I32,U16,U32}, V_{AND,OR,XOR,XNOR}_B32, V_{LSHLREV,LSHRREV}_{B16,B32}, V_ASHRREV_{I16,I32}, V_CNDMASK_B32, V_FMAC_{F32,F64}, V_PK_FMAC_F16, V_MAC_F16, V_FMAAK_F32, V_FMAMK_F32, V_MADAK_F16, V_MADMK_F16, V_LDEXP_F16, **V_DOT2C_F32_F16, V_DOT2C_I32_I16, V_DOT4C_I32_I8, V_DOT8C_I32_I4**.
- **VOP1**: V_MOV_B32, V_MOV_B64, V_NOP, V_SWAP_B32, V_READFIRSTLANE_B32, **V_ACCVGPR_MOV_B32**, V_NOT_B32, V_BFREV_B32, V_FFBH_{I32,U32}, V_FFBL_B32, V_CLREXCP; V_{EXP,LOG,SIN,COS}_{F16,F32}, V_{RCP,RSQ,SQRT}_{F16,F32,F64}, V_RCP_IFLAG_F32; V_{CEIL,FLOOR,FRACT,RNDNE,TRUNC}_{F16,F32,F64}; V_FREXP_EXP_{I16_F16,I32_F32,I32_F64}, V_FREXP_MANT_{F16,F32,F64}; V_CVT_F32_{F16,F64,I32,U32,UBYTE0..3,FP8,BF8}, **V_CVT_PK_F32_{FP8,BF8}**, V_CVT_F16_{F32,I16,U16}, V_CVT_F64_{F32,I32,U32}, V_CVT_{I32,U32}_{F32,F64}, V_CVT_{I16,U16}_F16, V_CVT_NORM_{I16,U16}_F16, V_CVT_FLR_I32_F32, V_CVT_RPI_I32_F32, V_CVT_OFF_F32_I4, V_SAT_PK_U8_I16.
- **VOP3P packed**: V_PK_{MAD,ADD,SUB,MAX,MIN}_{I16,U16}, V_PK_MUL_LO_U16, V_PK_{LSHLREV,LSHRREV}_B16, V_PK_ASHRREV_I16, V_PK_{FMA,ADD,MUL,MIN,MAX}_F16, V_MAD_MIX_F32, V_MAD_MIX{LO,HI}_F16, V_PK_{FMA,MUL,ADD}_F32, V_PK_MOV_B32.

## Key Takeaways
1. Every VALU instruction gets one scalar slot: one SGPR (reusable), or one literal with no SGPR/M0. VOP3 cannot take a literal at all, and VCC-implicit ops (ADDC/SUBB/CNDMASK) have already used the slot.
2. After any SDWA- or OPSEL-encoded VALU, put one independent instruction or a `v_nop` before the next VALU reads its result. DOT ops cannot use SDWA or OPSEL at all.
3. MODE bits [3:0] set rounding and bits [7:4] set denorm handling, separately for single and for double/half. Float V_DOT2 ignores MODE and flushes denorms.
4. OMOD and CLAMP are free on float VOP3 results. OMOD vanishes when output denorms are enabled or IEEE=1.
5. V_PK_*_F32 needs even-aligned VGPR pairs and no OMOD. Use OPSEL/OPSEL_HI to choose the dword.
6. The FP8/BF8 converts (V_CVT_PK_{FP8,BF8}_F32, V_CVT_SR_*) are VOP3-only. The unpack ops (V_CVT_F32_{FP8,BF8}, V_CVT_PK_F32_*) are VOP1.

## Connects To
- **ch03**: the MODE register (round/denorm, gpr_idx_en, IEEE), EXEC, VCC/VCCZ and M0 used here.
- **ch04**: required wait states and s_nop rules for VALU→VALU, VALU→SGPR, VALU→EXEC and readlane/writelane hazards.
- **ch05**: SALU counterpart. S_SETREG for MODE and the S_SET_GPR_IDX_* instructions.
- **ch07**: VOP3P-MAI encoding, V_ACCVGPR_MOV_B32 and AccVGPRs, FP8/BF8 formats behind the V_CVT_*FP8/BF8 ops.
- **ch12**: per-opcode semantics for VOP1/VOP2/VOPC/VOP3P/VOP3A&B, and the DPP/SDWA limitations (12.16).
- **ch13**: bit layouts of VOP1/VOP2/VOPC/VOP3a/VOP3b/VOP3P/SDWA/DPP (the encoding diagrams here are images and were not extracted).
