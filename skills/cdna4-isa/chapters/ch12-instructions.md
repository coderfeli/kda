# Chapter 12: Instructions

## Core Idea
The per-opcode reference for every gfx950 (CDNA4) instruction, grouped by encoding: SOP*/SMEM, VOP2/VOP1/VOPC, VOP3P (packed, dot, MFMA/SMFMAC), VOP3A/B, DS, MUBUF/MTBUF and FLAT/Scratch/Global, plus 12.16 (DPP/SDWA exclusions). Each entry gives the opcode number, pseudocode and notes. Use it to settle operand roles, preserved bits and opcode numbers. It matters most for the CDNA4 additions: K-doubled and F8F6F4 MFMAs, SCALEF32 FP8/FP6/FP4 converts, BITOP3, PERMLANE swaps, PRNG, DS transpose reads, and 3/4-dword global-to-LDS loads.

## Frameworks Introduced
- **Suffix convention**: in `_<DST>_<SRC>`, the first type is the destination (`V_CVT_I32_F32` is f32 -> i32). B = untyped bits; `.u`/`.i` in pseudocode means reinterpret. Round and denormal modes apply unless the entry overrides them. Many converts force RNE and then restore the mode.
- **VOP3 re-encoding**: VOP3 adds ABS/NEG/OMOD/CLAMP and an SGPR carry or mask, but drops the literal.
  - VOP2 +0x100 (`V_DOT2C_F32_BF16` 22 -> 278). `V_FMAMK/FMAAK_F32` (23/24) and `V_MADMK/MADAK_F16` (36/37) have no VOP3 form.
  - VOPC +0.
  - VOP1: the text says +0x140, but 12.11 prints +0x180 (`V_MOV_B32` 385, `V_PERMLANE16_SWAP_B32` 473). Those printed numbers collide with VOP3-native ops: 450 = `V_FREXP_MANT_F16` and `V_MAD_I32_I24`; 468 = `V_CVT_F32_FP8` and `V_MAX3_I32`. +0x140 gives no collision (derived). Check with your assembler before hand-encoding.
- **VOP3B** (explicit SGPR-pair sdst) is used only by `V_ADD_CO/SUB_CO/SUBREV_CO/ADDC_CO/SUBB_CO/SUBBREV_CO_U32`, `V_DIV_SCALE_F32/F64` and `V_MAD_U64_U32/I64_I32`. Everything else is VOP3A.
- **VOPC opcode = base + compare offset**:
  - Float compares: F0 LT1 EQ2 LE3 GT4 LG5 GE6 O7 U8 NGE9 NLG10 NGT11 NLE12 NEQ13 NLT14 TRU15. Bases: F16 0x20 (CMPX 0x30), F32 0x40 (0x50), F64 0x60 (0x70).
  - Integer compares: F0 LT1 EQ2 LE3 GT4 NE5 GE6 T7. Bases: I16/U16 0xA0/0xA8 (CMPX 0xB0/0xB8), I32/U32 0xC0/0xC8 (0xD0/0xD8), I64/U64 0xE0/0xE8 (0xF0/0xF8).
  - CLASS (CMP/CMPX): F32 16/17, F64 18/19, F16 20/21. Mask S1 bits: [0] sNaN, [1] qNaN, [2] -inf, [3] -norm, [4] -denorm, [5] -0, [6] +0, [7] +denorm, [8] +norm, [9] +inf.
  - `V_CMPX_*` writes EXEC and VCC (an SGPR pair in VOP3A). In VOP3A, CLAMP=1 makes a NaN input signal an exception.
- **MFMA naming**: `V_MFMA_<CD>_<M>X<N>X<K>[_<n>B]_<AB>` computes D = A(MxK)*B(KxN) + C over 64 lanes.
  - `_nB` means n matrices back-to-back in every operand.
  - `V_SMFMAC_*` computes D = A(sparse: 2 of every 4 K-elements are zero, half the storage)*B + D. The indices come in the third source.
  - For `_F8F6F4`, CBSZ picks the A format and BLGP the B format: 0 FP8 E4M3, 1 FP8 E5M2, 2 FP6 E2M3, 3 FP6 E3M2, 4 FP4 E2M1.

## Key Concepts
- **MFMA modifiers**: NEG[1:0] and ABS[1:0] must be 0. NEG[2]/ABS[2] apply to C on dense ops. No CLAMP. RNE.
- **Passes**: the latency unit 12.10 prints for most MFMAs. Wherever both are printed, ch07 cycles = 4 x passes (derived).
- **SCALEF32 scale**: `scale = exponent(Sx.f32)`, the 8-bit biased exponent of an f32 register (an E8M0 value).
  - It is S2 when the op has a second value source or a seed (the f32-pair ops, `2XPK16`, all SR ops). Otherwise it is S1.
  - The `*_scale()` helpers are not defined in ch12.
- **Stochastic rounding**:
  - `V_CVT_SR_FP8_F32` adds S1[31:12] to the mantissa (BF8: S1[31:11]); overflow wraps.
  - The packed SCALEF32 SR ops take the seed from S1 and step it with `v_prng_b32` between elements.
  - `V_PRNG_B32` (VOP1 88): D = (S0<<1) ^ (S0[31] ? 197 : 0). The period is 2^32-1; a zero seed stays 0.
- **Partial writes**: FP8/BF8/FP4 packs, the SR converts and D16 loads preserve the rest of VDST, so VDST is also an input. `V_MAC_F16` (VOP2 35) instead zeroes the high half when OPSEL[3]=0.
- **SAVEEXEC vs WREXEC**:
  - `S_*_SAVEEXEC_B64` returns the old EXEC.
  - `S_ANDN1/ANDN2_WREXEC_B64` (SOP1 53/54) write the new EXEC to both EXEC and D; use them for waterfall loops.
  - Both set SCC = (EXEC != 0).
- **HW registers**: `S_GETREG/SETREG_B32` (SOPK 17/18) and `S_SETREG_IMM32_B32` (20) take SIMM16 = {size-1 [15:11], offset [10:6], hwRegId [5:0]}.
  - IDs (ch05 Table 19): MODE 1, STATUS 2, TRAPSTS 3, HW_ID 4, GPR_ALLOC 5, LDS_ALLOC 6, IB_STS 7, XCC_ID 20.
  - ch05: put an S_NOP between two consecutive S_SETREGs to the same register.
- **Atomic return**: buffer/global/flat atomics return the pre-op value only when SC0=1. DS `_RTN_` ops always return it.

## Mental Models
- **MFMA rate (derived)**: MACs/cycle = M*N*K*blocks / cycles (ch07 cycles, or 4 x passes).
  - F16/BF16: `16X16X16` 256, the new `16X16X32` and `32X32X16` 512.
  - I8: `16X16X32` 512, `16X16X64` 1024.
  - Legacy FP8 `16X16X32` 512. F8F6F4: 1024 with any FP8 operand, 2048 when both are FP6/FP4.
  - F32 32, F64 16.
  - F16/BF16/I8 `_nB`: only 128. F32 `_nB`: 32.
  - SMFMAC: 2x the dense rate.
  - Accumulator VGPRs per lane = M*N/64: 4 for 16x16, 16 for 32x32.
- **PERMLANE swaps are half-wave transposes** (VOP1 89/90, VALU, no LDS):
  - `V_PERMLANE32_SWAP` swaps VDST lanes 32-63 with SRC0 lanes 0-31.
  - `V_PERMLANE16_SWAP` swaps VDST rows 1/3 with SRC0 rows 0/2 (row = 16 lanes).
  - Both registers are written; ABS/NEG/OMOD must be 0.
  - Use them to regroup MFMA outputs instead of `ds_bpermute`.
- **BITOP3** (`V_BITOP3_B16/B32`, 563/564): D[i] = TTBL[{S0[i],S1[i],S2[i]}]. TTBL = {OMOD[1:0], ABS[2:0], NEG[2:0]}, so the op has no modifiers of its own.
  - To get TTBL, evaluate your expression on S0=0xF0, S1=0xCC, S2=0xAA (derived): XOR3 0x96, OR3 0xFE, (A&B)|C 0xEA.
  - The guide's two-input codes (AND 0x40, OR 0x54, XOR 0x14) assume S2=0.
- **DS lane exchange**: neither op touches LDS memory (works with 0 LDS allocated); wait on them with lgkmcnt.
  - `DS_BPERMUTE_B32` (63) pulls: src_lane = ((addr+offset)/4) % 64; a disabled source lane gives 0.
  - `DS_PERMUTE_B32` (62) pushes to the dst_lane computed the same way.
- **`DS_SWIZZLE_B32` (61) offset decode**:
  - offset >= 0xE000: FFT mode, mask [4:0].
  - 0xC000-0xDFFF: rotate by [9:5]; [10]=1 rotates right; mask [4:0].
  - [15]=1: quad mode, a 2-bit source per lane in [7:0].
  - Otherwise: 32-lane mode, j = ((i & and[4:0]) | or[9:5]) ^ xor[14:10].
  - Invalid lanes read 0.

## Anti-patterns
- **`s_barrier` as a fence**: it waits on no counters. Put an `s_waitcnt` in front of it.
- **SDWA byte-select on SCALEF32 converts**: they use OPSEL: source byte [1:0] or word [0], destination byte [3:2] or word [3]. Only the legacy VOP1 `V_CVT_F32_FP8/BF8` (84/85) and `V_CVT_PK_F32_FP8/BF8` (86/87) use SDWA SRC0_SEL (default BYTE0/WORD0).
- **Assuming a fixed scale slot**: `..._PK_FP8_F32` takes S0, S1 and scale S2. `..._PK_FP8_F16` takes packed S0 and scale S1.
- **SGPRs in wide FP6/FP4 converts**: operand slots wider than 32 bits must be VGPRs (ch06 6.7.1).
- **`V_LSHL_ADD_U64` (520) with a shift > 4**: unsupported; it is treated as a shift of 0.
- **Little-endian reading of `V_PERM_B32` (493)**: S0 supplies the high 4 bytes of {S0,S1}. Selectors 0-7 pick a byte, 8-11 replicate the sign of byte 1/3/5/7, 12 gives 0x00, >=13 gives 0xFF.
- **Two different SGPRs in `V_PK_MOV_B32`**: illegal; they must be the same SGPR. Operands are 64-bit aligned.
- **Lane IDs in (B)PERMUTE**: the address is lane*4.
- **XF32 MFMA or `V_MAC/MADMK/MADAK_F32`**: none of them has an opcode entry in CDNA4 ch12.
- **`S_ICACHE_INV` (19) alone**: follow it with 16 `S_NOP`s or a branch.
- **`DS_READ_*_TR_*` with partial EXEC**: ch11 11.4 requires EXEC all 1s and an LDS address aligned to the data size.

## Code Examples
```asm
v_mbcnt_lo_u32_b32 v0, -1, 0          // lane id (V_MBCNT_HI notes)
v_mbcnt_hi_u32_b32 v0, -1, v0
// waterfall over a per-lane index in v0 (S_ANDN2_WREXEC_B64 notes)
s_mov_b64 s2, exec
s_mov_b64 s4, exec
loop:
v_readfirstlane_b32 s0, v0
v_cmpx_eq s0, v0
<OP>
s_andn2_wrexec_b64 s4, s4      // replaces s_andn2_b64 s4,s4,exec + s_mov_b64 exec,s4
s_cbranch_scc1 loop
s_mov_b64 exec, s2
v_pk_mov_b32 v0, v2, v4 op_sel:[0,1]   // gather: v0 <- v2, v1 <- v5
// illustrative, not from the guide (derived from the pseudocode):
v_permlane32_swap_b32 v0, v1   // v0 = {v0[0:31], v1[0:31]}, v1 = {v0[32:63], v1[32:63]}
```
```c
// S_WAITCNT SIMM16 (derived from the 12.5 field list); max vm 63, exp 7, lgkm 15
simm16 = (vm & 0xF) | ((exp & 0x7) << 4) | ((lgkm & 0xF) << 8) | (((vm >> 4) & 0x3) << 14);
```

## Reference Tables
**SOPP / SMEM essentials**

| Instr (op) | Semantics |
|---|---|
| `S_NOP` (0) | SIMM16[3:0]+1 wait states (`s_nop 0xf` = 16) |
| `S_WAITCNT` (12) | vmcnt [3:0]+[15:14], expcnt [6:4], lgkmcnt [11:8] (SMEM/GDS/LDS) |
| `S_BARRIER` (10) | waits for the surviving waves of the group; drains no counters |
| `S_SLEEP` (14) / `S_WAKEUP` (3) | sleep 64*(SIMM16[6:0]-1)..64*SIMM16[6:0] clocks (~8000 max), 0 = none / wake the threadgroup early |
| `S_SETPRIO` (15) | SIMM16[1:0], 0-3; priority = {SPIPrio[1:0], UserPrio[1:0], WaveAge[3:0]} |
| `S_ENDPGM` (1) | implicit `S_WAITCNT 0` |
| `S_BRANCH` (2), `S_CBRANCH_*` (4-9) | PC = PC + SIMM16*4 + 4 |
| `S_TRAP` (18) | TrapID = SIMM16[7:0]; 0 is reserved for hardware |
| `S_CALL_B64` (SOPK 21), `S_GETPC_B64` (SOP1 28) | D = PC+4; must be 4-byte instructions; long calls use `S_SWAPPC_B64` (30) |
| `S_LOAD_DWORD{,X2,X4,X8,X16}` (0-4), `S_BUFFER_LOAD_*` (8-12) | SGPR offset = unsigned bytes (2 LSBs ignored); immediate = 21-bit signed. `S_MEMTIME`/`S_MEMREALTIME` = 36/37 |

**MFMA / SMFMAC (VOP3P op, passes from 12.10; `[Nc]` = ch07 cycles where 12.10 prints none)**

| A/B -> C/D | Dense | Block (`_nB`) | Sparse (SMFMAC) |
|---|---|---|---|
| F32 | 32X32X2 (68,16), 16X16X4 (69,8) | 32X32X1_2B (64,16), 16X16X1_4B (65,8), 4X4X1_16B (66,2) | - |
| F16 | 32X32X8 (76,8), 16X16X16 (77,4), 16X16X32 (84,4), 32X32X16 (85,8) | 32X32X4_2B (72,16), 16X16X4_4B (73,8), 4X4X4_16B (74,2) | 16X16X32 (98,4), 32X32X16 (100,8), 16X16X64 (90,4), 32X32X32 (91,8) |
| BF16 | 32X32X8 (96,8), 16X16X16 (97,4), 16X16X32 (53,[16c]), 32X32X16 (55,[32c]) | 32X32X4_2B (93,16), 16X16X4_4B (94,8), 4X4X4_16B (95,2) | 16X16X32 (102,4), 32X32X16 (104,8), 16X16X64 (57,[16c]), 32X32X32 (70,[32c]) |
| I8 -> I32 | 32X32X16 (86,8), 16X16X32 (87,4), 16X16X64 (54,[16c]), 32X32X32 (56,[32c]) | 32X32X4_2B (80,16), 16X16X4_4B (81,8), 4X4X4_16B (82,2) | 16X16X64 (106,4), 32X32X32 (108,8), 16X16X128 (58,[16c]), 32X32X64 (71,[32c]) |
| FP8/BF8 (`_BF8_BF8, _BF8_FP8, _FP8_BF8, _FP8_FP8`) | 16X16X32 (112-115,4), 32X32X16 (116-119,8) | - | 16X16X64 (120-123,4), 32X32X32 (124-127,8), 16X16X128 (59,60,61,67 [16c]), 32X32X64 (75,78,79,83 [32c]) |
| F8F6F4 | 16X16X128 (45,[16c; 32c if A or B is FP8]), 32X32X64 (46,[32c; 64c]) | - | - |
| F64 | 16X16X4 (110,16) | 4X4X4_4B (111,4; ch07: 32 cycles) | - |

- **Accumulator moves**: `V_ACCVGPR_READ` (VOP3P 88) copies Acc to Arch, `V_ACCVGPR_WRITE` (89) copies Arch to Acc, and `V_ACCVGPR_MOV_B32` (VOP1 82) copies Acc to Acc.
- **Scaled MFMA**: `V_MFMA_SCALE_*` is not listed here; see ch07 7.2.1.
- **F8F6F4 operand sizes**: 12.10 gives the A/B size only for 8-bit data (8 VGPRs). ch07 gives F6 = 6 and F4 = 4.

**CDNA4-new and kernel-relevant VALU ops**

| Instr (op) | Notes |
|---|---|
| `V_CVT_F32_BF16` (VOP1 91), `V_MOV_B64` (VOP1 56), `V_FMAC_F64` (VOP2 4) | bf16 -> f32 exact; the B64 move takes float neg/abs |
| Dots: `V_DOT2C_F32_BF16` (VOP2 22), `V_DOT2C_F32_F16`/`I32_I16`/`DOT4C_I32_I8`/`DOT8C_I32_I4` (55-58); `V_DOT2_F32_BF16` (VOP3P 26), `V_DOT2_F32_F16` (35), `V_DOT2/4/8_*` (38-43) | the C forms accumulate into D; the VOP3P forms add S2 (BF16: NEG/ABS don't touch S2) |
| `V_PK_FMA/MUL/ADD_F32`, `V_PK_MOV_B32` (VOP3P 48-51) | 64-bit operand pairs |
| `V_PK_MINIMUM3/MAXIMUM3_F16` (VOP3P 27/28), `V_MINIMUM3/MAXIMUM3_F32` (680/681) | IEEE min/max; sNaN propagates; IEEE bit forced to 1 |
| `V_MAD_MIX_F32/MIXLO_F16/MIXHI_F16` (VOP3P 32-34) | {OPSEL_HI,OPSEL}: 0/1 = f32, 2 = f16 lo, 3 = f16 hi; NEG_HI = abs |
| `V_ASHR_PK_I8_I32` / `_U8_I32` (613/614) | D[15:0] = {sat8(S1>>S2[4:0]), sat8(S0>>S2[4:0])} |
| `V_CVT_PK_F16_F32` / `V_CVT_PK_BF16_F32` (615/616); `V_CVT_PKRTZ_F16_F32` (662) | {S1,S0}, RNE forced / RTZ |
| `V_CVT_SR_F16_F32` / `_BF16_F32` (678/679) | S1 = seed; OPSEL[3] picks the half; the other half is preserved |
| `V_CVT_PK_FP8/BF8_F32` (674/675); `V_CVT_SR_FP8/BF8_F32` (676/677) | half = {f8(S1), f8(S0)} via OPSEL[3], RNE / byte via OPSEL[3:2]; ignore OMOD/clamp |
| `V_READLANE_B32` / `V_WRITELANE_B32` (649/650); `V_READFIRSTLANE_B32` (VOP1 2) | lane = S1[5:0], ignore EXEC / lowest active lane (lane 0 if EXEC=0) |
| `V_MBCNT_LO/HI` (652/653), `V_MAD_U64_U32` (488), `V_LSHL_ADD_U32`..`V_OR3_B32` (509-514) | index math; MAD_U64: {carry, D64} = S0*S1 + S2 |

**SCALEF32 converts (VOP3)**

| Ops | Sources -> dest |
|---|---|
| `PK_FP8/BF8_F32` (565/566), `PK_FP4_F32` (573) | S0, S1 values, S2 scale -> dst word OPSEL[3] (FP8) / byte OPSEL[3:2] (FP4) |
| `PK_FP8/BF8_F16` (576/577), `_BF16` (580/581), `PK_FP4_F16/BF16` (588/589) | packed S0, S1 scale -> same selects |
| `SR_FP8/BF8_F32` (567/568), `_F16` (578/579), `_BF16` (582/583) | S0, S1 seed, S2 scale -> byte OPSEL[3:2] |
| `SR_PK_FP4_F32` (574, 64-bit S0), `SR_PK_FP4_F16/BF16` (590/591) | S0 pair, S1 seed, S2 scale -> byte OPSEL[3:2] |
| `PK_F32_FP8/BF8` (569/570), `PK_F16_*` (584/585), `PK_BF16_*` (617/618) | S0 word OPSEL[0], S1 scale |
| `F32_FP8/BF8` (571/572), `F16_FP8/BF8` (586/587), `PK_{F32,F16,BF16}_FP4` (575/592/593) | S0 byte OPSEL[1:0], S1 scale |
| `2XPK16_FP6/BF6_F32` (594/595) | S0, S1 = 16 f32 each (interleaved), S2 scale -> 192 bits |
| `SR_PK32_FP6/BF6_F32` (596/597), `SR_PK32_*6_F16/BF16` (604-607) | 32-value S0, S1 seed, S2 scale -> 192 bits |
| `PK32_FP6/BF6_F16/BF16` (600-603) | 512-bit S0, S1 scale -> 192 bits |
| `PK32_F32_*6` (598/599), `PK32_F16/BF16_*6` (608-611) | 192-bit S0, S1 scale -> 1024 / 512 bits (32 / 16 VGPRs, derived) |

**Memory opcodes** (numbering shared by MUBUF / GLOBAL / FLAT / SCRATCH)

| Op | Meaning |
|---|---|
| 16-23 | LOAD_UBYTE/SBYTE/USHORT/SSHORT, LOAD_DWORD/X2/X3/X4 |
| 24-31 | STORE_BYTE/BYTE_D16_HI/SHORT/SHORT_D16_HI, STORE_DWORD/X2/X3/X4 |
| 32-37 | LOAD_{UBYTE,SBYTE,SHORT}_D16[_HI] |
| 38-42 | GLOBAL/SCRATCH_LOAD_LDS_{UBYTE,SBYTE,USHORT,SSHORT,DWORD} (in MUBUF, 38/39 are FORMAT_D16_HI_X) |
| 125 / 126 | `GLOBAL_LOAD_LDS_DWORDX4` / `DWORDX3` (global only; FLAT has no LDS loads) |
| 40 / 41 (MUBUF) | `BUFFER_WBL2` / `BUFFER_INV` (CU and/or L2 per sc0/sc1) |
| 77-82 | ATOMIC_ADD_F32, PK_ADD_F16, ADD_F64, MIN_F64, MAX_F64, PK_ADD_BF16 (buffer, global and flat); 64-76/96-108 = integer atomics and X2 |

- **MUBUF load-to-LDS (ch09 9.1.9)**: with LDS=1, ubyte/sbyte/ushort/sshort/dword/dwordx3/dwordx4/format_x load into LDS. M0[17:0] gives the LDS offset; X3/X4 use TID*16.
- **M0 hazard (ch04 4.5)**: an SALU write of M0 needs 1 wait state before an LDS=1 global/scratch op.

**DS opcodes**

| Op | Instr | Notes |
|---|---|---|
| 13/14/15, 54/55/56 | `DS_WRITE_B32`/`WRITE2`/`WRITE2ST64`, `DS_READ_B32`/`READ2`/`READ2ST64` | offsets x4 B; ST64 x256 B |
| 77/78/79, 118/119/120 | the same for B64 | x8 B; ST64_B64 pseudocode uses x512 |
| 222/223, 254/255 | `DS_WRITE_B96/B128`, `DS_READ_B96/B128` | single offset |
| 224/225/226/227 | `DS_READ_B64_TR_B4` / `B96_TR_B6` / `B64_TR_B8` / `B64_TR_B16` | layouts in ch11 11.4; B96_TR_B6 needs no even VGPR |
| 61/62/63 | `DS_SWIZZLE_B32` / `PERMUTE` / `BPERMUTE` | no LDS access |
| 21/53, 23/183, 24/184, 92/124 | `ADD_F32`, `PK_ADD_F16`, `PK_ADD_BF16`, `ADD_F64` (+ `_RTN`) | MIN/MAX_F32 18/19, _F64 82/83 |
| 29/182, 86-91 | `DS_WRITE/READ_ADDTID_B32`, `DS_READ_{U8,I8,U16}_D16[_HI]` | addr = {OFFSET1,OFFSET0} + M0[15:0] + lane*4; half writes |

**12.16 limitations**
- **No DPP**: `V_MADMK/MADAK_F32/F16`, `V_READFIRSTLANE_B32`, the F64 converts (`V_CVT_{I32,U32,F32}_F64`, `V_CVT_F64_{I32,U32,F32}`), `V_TRUNC/CEIL/RNDNE/FLOOR/FRACT_F64`, `V_RCP/RSQ/SQRT_F64`, `V_FREXP_*_F64`, `V_CLREXCP`, `V_SWAP_B32`, `V_CMP(X)_CLASS_F64`, and every `V_CMP(X)_*` on F64/I64/U64.
- **No SDWA**: `V_MAC_F32/F16`, `V_MADMK/MADAK_F32/F16`, `V_FMAC_F32`, `V_READFIRSTLANE_B32`, `V_CLREXCP`, `V_SWAP_B32`.

**Source errata** (page = physical)
- **12.9 Tables 59-63 (p.228-229)**: Docling attached each caption to the wrong table; reconstructed from the per-page text. In the source itself:
  - U is described as `!isNaN(S0) || !isNaN(S1)`; the `V_CMP_U_F32` pseudocode uses `isNAN || isNAN`.
  - The F64 rows are named `V_CMPS/CMPSX`.
  - The U16 rows say "signed".
  - Offsets 5/7 are called LG/TRU, while the mnemonics say NE/T.
- **12.8.1 (p.228) / 12.11**: the VOP1 offset conflict (see Frameworks). 12.9.1 (p.276) says "VOP2 + 0x000" where it means VOPC.
- **12.10 `V_MFMA_F64_4X4X4_4B_F64` (p.310)**: 4 passes vs 32 cycles in ch07. Integer MFMA notes (e.g. op 54) repeat float-only RNE/C-modifier text.
- **12.12 (p.482-498)**: ST64_B64 is "256 B" in the text but x512 in the pseudocode. On `DS_PERMUTE` collisions the text says "LDS arbitration"; the pseudocode says the highest lane wins.
- **`V_MBCNT_HI` (p.409)**: the note says the first VCC lane is position 1, but the pseudocode counts only lower lanes, which gives 0.
- **Other**: 12.16 (p.564) lists `V_MAC/MADMK/MADAK_F32`, which have no opcode. `V_CVT_SCALEF32_F16_FP8/BF8` say "OPSEL[3] controls dst hi/lo", but the pseudocode writes `D0 = tmp.b32`.

## Key Takeaways
1. Put `s_waitcnt` before `s_barrier`. vmcnt is 6 bits, split across SIMM16[3:0] and [15:14].
2. On gfx950, use the K-doubled MFMAs and F8F6F4. Each doubles the MACs per cycle of the older shape, and FP6/FP4 on both sides doubles it again (derived).
3. Converts and D16 loads write part of a register. Choose bytes with OPSEL on SCALEF32 ops and with SDWA on the legacy VOP1 FP8 converts. The scale is in S2 when there is a second value or a seed; otherwise S1.
4. Trust the VOP2 +0x100 and VOPC +0 offsets. Don't hand-encode VOP1-in-VOP3 from 12.11's numbers.
5. Cross-lane options:
   - DPP/SDWA
   - `V_PERMLANE16/32_SWAP` (VALU)
   - `DS_SWIZZLE` (fixed patterns)
   - `DS_(B)PERMUTE` (byte addresses, lgkmcnt)
   - `V_READLANE`/`V_WRITELANE` (one lane)
6. Global-to-LDS now moves up to 16 B per lane: `GLOBAL_LOAD_LDS_DWORDX3/X4` (126/125) and buffer X3/X4 with LDS=1. M0 gives the LDS offset.

## Connects To
- **ch04**: waitcnt semantics and wait states (4.5).
- **ch05 / ch06**: the hwRegId table, DPP/SDWA/OPSEL, and the packed-convert VGPR rule (6.7.1).
- **ch07**: MFMA layouts, cycles (Table 28), scaled MFMA (7.2.1), SMFMAC index rules and dependency/NOP tables.
- **ch09 / ch10**: buffer load-to-LDS (9.1.9), float-atomic rules (9.2), FLAT/global M0 use.
- **ch11**: transpose-load layouts (11.4).
- **ch13**: field layouts (OPSEL, CBSZ/ABID/BLGP, SC0/SC1/NT).
