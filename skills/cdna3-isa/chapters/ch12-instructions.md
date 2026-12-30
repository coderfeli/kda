# Chapter 12: Instructions

## Core Idea
The per-opcode reference for every gfx942 (CDNA3) instruction, grouped by encoding: SOP2/SOPK/SOP1/SOPC/SOPP, SMEM, VOP2/VOP1/VOPC, VOP3P (packed math, dot, MFMA), VOP3A/B, DS (LDS/GWS), MUBUF/MTBUF, FLAT/Scratch/Global. Each entry gives the opcode number, pseudocode and edge-case notes. Use it to settle exact semantics when an ISA dump or a numerical result surprises you.

## Frameworks Introduced
- **Suffix convention**: `_<DST>_<SRC>`. When a mnemonic has two type suffixes, the first is the destination type (`V_CVT_I32_F32` = f32 to i32). B = untyped bitfield, F = IEEE float, BF16, I/U = signed/unsigned. `.u`/`.i` in pseudocode means reinterpret.
- **VOP3 re-encoding**: VOP2 becomes VOP3 at opcode +0x100 (`V_ADD_F32` 1 -> 257). VOPC becomes VOP3A at +0x000. For VOP1, the opcodes the guide actually lists are VOP1 +0x180 (`V_MOV_B32` 1 -> 385, `V_CVT_F32_FP8` 84 -> 468), even though its text says +0x140. VOP3 gives you ABS/NEG/OMOD/CLAMP and an SGPR carry or mask, but loses the 32-bit literal.
- **VOP3B vs VOP3A**: VOP3B (with an explicit SGPR-pair second destination) is used only for `V_ADD_CO/SUB_CO/SUBREV_CO/ADDC_CO/SUBB_CO/SUBBREV_CO_U32`, `V_DIV_SCALE_F32/F64` and `V_MAD_U64_U32/V_MAD_I64_I32`. Every other VALU op is VOP3A.
- **VOPC opcode arithmetic**: opcode = type base + compare offset.
  - Float compares, 16 ops: F0 LT1 EQ2 LE3 GT4 LG5 GE6 O7 U8 NGE9 NLG10 NGT11 NLE12 NEQ13 NLT14 TRU15. Bases: F16 0x20, CMPX_F16 0x30, F32 0x40, CMPX_F32 0x50, F64 0x60, CMPX_F64 0x70.
  - Integer compares, 8 ops: F0 LT1 EQ2 LE3 GT4 NE5 GE6 T7. Bases: I16 0xA0, U16 0xA8, CMPX 0xB0/0xB8; I32 0xC0, U32 0xC8, CMPX 0xD0/0xD8; I64 0xE0, U64 0xE8, CMPX 0xF0/0xF8.
  - `V_CMPX_*` writes both EXEC and VCC (or an SGPR pair). In VOP3A, CLAMP=1 makes a NaN input signal an exception.
- **MFMA naming**: `V_MFMA_<CDtype>_<M>X<N>X<K>[_<n>B]_<ABtype>` computes D = A(MxK)·B(KxN) + C(MxN), with elements spread across all 64 lanes. `_nB` means n independent matrices packed back-to-back in every operand. `V_SMFMAC_*` computes D = A(sparse MxK)·B + D. A is 2:4 sparse along K (2 of every 4 elements are zero) and takes half the storage. The sparse indices come in the third source, and D is both the accumulator and the output.

## Key Concepts
- **Passes**: the MFMA issue/latency unit stated for each opcode (2/4/8/16). Hazard and NOP rules that use passes live in ch07.
- **XF32**: FP32 inputs and outputs, but the multiply truncates the mantissa to 10 bits. Results accumulate into FP32 (23-bit mantissa).
- **SAVEEXEC vs WREXEC**: `S_*_SAVEEXEC_B64` writes the old EXEC to the destination. `S_ANDN1/ANDN2_WREXEC_B64` write the new EXEC to both EXEC and the destination; they exist for waterfall loops. Both set SCC = (EXEC != 0).
- **Bitfield operand packing**: `S_BFE_*` takes the offset in S1[4:0] and the width in S1[22:16], and sets SCC = (result != 0). `V_BFE_U32/I32` takes the offset in S1 and the width in S2.
- **HW register access**: `S_GETREG_B32`/`S_SETREG_B32`/`S_SETREG_IMM32_B32` take SIMM16[5:0] = hwRegId, [10:6] = offset, [15:11] = size-1.
- **GPR indexing**: `S_SET_GPR_IDX_ON` sets M0[7:0] = index and M0[15:12] = enable bits {VSRC0_REL, VSRC1_REL, VSRC2_REL, VDST_REL}. `S_SET_GPR_IDX_OFF` clears GPR_IDX_EN. `S_MOVRELS`/`S_MOVRELD` address SGPR[base + M0]; the B64 forms need an even index.
- **D16 / D16_HI loads**: write the low or high 16 bits of the VGPR and preserve the other half.
- **Atomic return**: memory atomics return the pre-op value only when SC0 is set. DS `*_RTN_*` ops always return it.
- **LDS-direct loads**: `GLOBAL_LOAD_LDS_*` and `SCRATCH_LOAD_LDS_*` (op 38-42) write into LDS instead of VGPRs. FLAT has no LDS variant. MUBUF/MTBUF use their `LDS` bit instead.
- **ADDTID**: for `DS_READ/WRITE_ADDTID_B32`, addr = {OFFSET1,OFFSET0} + M0[15:0] + laneID*4.

## Mental Models
- **MFMA throughput (derived)**: MACs per pass = M·N·K·blocks/passes.
  - F32 and F64: 128. XF32: 512.
  - F16/BF16: 1024 for `16X16X16` and `32X32X8`, but only 512 for the `_2B/_4B/_16B` variants.
  - I8 and FP8/BF8: 2048. SMFMAC: 2x the dense rate of its type.
  - Prefer the non-block shapes.
  - Choosing 32x32 over 16x16: same rate, twice the passes, and 16 accumulator VGPRs per lane instead of 4 (M·N/64).
- **Lane exchange**: DS_BPERMUTE pulls (lane i reads src_lane = (addr+off)/4 % 64). DS_PERMUTE pushes (writes go to dst_lane; if lanes collide, the highest-numbered source wins). Neither touches LDS memory, so both work with zero LDS allocated. Both are DS ops, so wait on them with lgkmcnt.
- **DS_SWIZZLE_B32 offset decode**:
  - offset >= 0xE000: FFT mode, mask = [4:0].
  - 0xC000 <= offset < 0xE000: rotate by [9:5], direction [10] (1 = right), mask [4:0].
  - offset[15]=1: quad mode, 2-bit source select per lane in [7:0].
  - Otherwise: 32-lane mode, xor = [14:10], or = [9:5], and = [4:0], j = ((i&and)|or)^xor.
  - Invalid source lanes read 0.

## Anti-patterns
- **`s_barrier` used as a memory fence**: it waits on no counters. Issue `s_waitcnt` before it.
- **Adding modifiers to `V_FMAMK_F32`/`V_FMAAK_F32`**: these have no VOP3 encoding and no input/output modifiers. Conversely, a VOP3 form can't take a literal.
- **`V_LSHL_ADD_U64` with shift > 4**: unsupported; hardware treats it as a shift of 0.
- **Assuming little-endian source order in `V_PERM_B32`**: S0 supplies the high 4 bytes of {S0,S1}. Selectors 0-7 pick a byte, 8-11 replicate the sign of byte 1/3/5/7, 12 gives 0x00, >=13 gives 0xFF.
- **Treating FP8 packs as full writes**: `V_CVT_PK_FP8/BF8_F32` writes 16 bits (OPSEL[3] picks the half) and `V_CVT_SR_*` writes 8 bits (OPSEL[3:2] picks the byte). The rest of the destination is preserved, so the destination is also a source.
- **Byte select on `V_CVT_F32_FP8` without SDWA**: without SDWA only BYTE0 is converted. Other bytes need SDWA SRC0_SEL BYTE1-3; the PK forms use WORD selects.
- **Passing lane IDs to (B)PERMUTE**: the address is lane*4 (a byte address).
- **Two different SGPRs in `V_PK_MOV_B32`**: illegal; with two SGPR operands they must be the same SGPR. Operands are 64-bit aligned.
- **Looking for BF16 packed atomic-add on buffers**: it exists as `GLOBAL/FLAT_ATOMIC_PK_ADD_BF16` (op 82) and `DS_PK_ADD_BF16`, but MUBUF has only `BUFFER_ATOMIC_PK_ADD_F16`.
- **`S_ICACHE_INV` with no flush**: it needs 16 `S_NOP`s or a branch afterwards.

## Code Examples
```asm
// lane id 0..63 (from V_MBCNT notes)
v_mbcnt_lo_u32_b32 v0, -1, 0
v_mbcnt_hi_u32_b32 v0, -1, v0

// waterfall over a per-lane index in v0 (S_ANDN2_WREXEC_B64 notes)
s_mov_b64 s2, exec            // save exec for restore at the end
s_mov_b64 s4, exec            // lanes not yet processed
loop:
v_readfirstlane_b32 s0, v0    // index of first active lane
v_cmpx_eq s0, v0              // all lanes with the same index
<OP>
s_andn2_wrexec_b64 s4, s4     // replaces s_andn2_b64 s4,s4,exec + s_mov_b64 exec,s4
s_cbranch_scc1 loop
s_mov_b64 exec, s2

// V_PK_MOV_B32 gather / 64-bit SGPR move
v_pk_mov_b32 v0, v2, v4 op_sel:[0,1]   // v0 <- v2, v1 <- v5
v_pk_mov_b32 v0, s6, s6 op_sel:[0,1]   // 64-bit move from s[6:7]
```
- **What it demonstrates**: the lane-id idiom, an EXEC-mask loop with WREXEC, and an odd/even VGPR gather.

```c
// S_WAITCNT SIMM16 packing (derived from the field table below)
simm16 = (vmcnt & 0xF) | ((expcnt & 0x7) << 4) | ((lgkmcnt & 0xF) << 8) | ((vmcnt >> 4) << 14);
```

## Reference Tables
**SOPP / SMEM essentials**

| Instr (op) | Semantics |
|---|---|
| `S_NOP` (0) | SIMM16[3:0]+1 wait states: `s_nop 0` = 1, `s_nop 0xf` = 16 |
| `S_WAITCNT` (12) | vmcnt [3:0] plus [15:14] (6 bits), expcnt [6:4], lgkmcnt [11:8] (SMEM/GDS/LDS) |
| `S_BARRIER` (10) | workgroup sync; waits only for surviving waves; drains no counters |
| `S_SLEEP` (14) | 64*(SIMM16[6:0]-1)..64*SIMM16[6:0] clocks (~8000 max); 0 = no sleep |
| `S_SETPRIO` (15) | user priority 0-3; overall priority = {SPIPrio[1:0], UserPrio[1:0], WaveAge[3:0]} |
| `S_ENDPGM` (1) | implicit `S_WAITCNT 0` |
| `S_BRANCH` (2), `S_CBRANCH_*` (4-9) | PC = PC + SIMM16*4 + 4 |
| `S_CALL_B64` (SOPK 21) | D = PC+4; must be 4 bytes; long calls use `S_SWAPPC_B64` |
| `S_TRAP` (18) | TrapID 0 reserved for hardware |
| `S_LOAD_DWORD{,X2,X4,X8,X16}` (0-4) | SGPR offset = unsigned bytes (2 LSBs ignored); immediate = 21-bit signed bytes |
| `S_BUFFER_LOAD_*` (8-12) | same, buffer descriptor addressing |
| `S_DCACHE_INV`/`WB` (32/33), `S_MEMTIME` (36), `S_MEMREALTIME` (37) | scalar L0 invalidate/write-back; 64-bit timestamp / RTC |
| `S_DCACHE_DISCARD(_X2)` (40/41) | drop 1 or 2 dirty 64 B lines; lgkm +1/+2 |

**MFMA / SMFMAC (VOP3P opcode, passes)**

| A/B -> C/D | Dense shapes | Block variants | Sparse (SMFMAC) |
|---|---|---|---|
| F32 | 32X32X2 (68,16), 16X16X4 (69,8) | 32X32X1_2B (64,16), 16X16X1_4B (65,8), 4X4X1_16B (66,2) | - |
| XF32 | 16X16X8 (62,4), 32X32X4 (63,8) | - | - |
| F16 | 32X32X8 (76,8), 16X16X16 (77,4) | 32X32X4_2B (72,16), 16X16X4_4B (73,8), 4X4X4_16B (74,2) | 16X16X32 (98,4), 32X32X16 (100,8) |
| BF16 | 32X32X8 (96,8), 16X16X16 (97,4) | 32X32X4_2B (93,16), 16X16X4_4B (94,8), 4X4X4_16B (95,2) | 16X16X32 (102,4), 32X32X16 (104,8) |
| I8 -> I32 | 32X32X16 (86,8), 16X16X32 (87,4) | 32X32X4_2B (80,16), 16X16X4_4B (81,8), 4X4X4_16B (82,2) | 16X16X64 (106,4), 32X32X32 (108,8) |
| FP8/BF8 mix (`_BF8_BF8, _BF8_FP8, _FP8_BF8, _FP8_FP8`) | 16X16X32 (112-115,4), 32X32X16 (116-119,8) | - | 16X16X64 (120-123,4), 32X32X32 (124-127,8) |
| F64 | 16X16X4 (110,8) | 4X4X4_4B (111,4) | - |

Moves between accumulator and architectural VGPRs: `V_ACCVGPR_READ` (VOP3P 88) copies Acc to Arch, `V_ACCVGPR_WRITE` (89) copies Arch to Acc, and `V_ACCVGPR_MOV_B32` (VOP1 82) copies Acc to Acc.

**Conversions and packing**

| Instr (op) | Notes |
|---|---|
| `V_CVT_F32_FP8/BF8` (VOP1 84/85) | 1 byte -> f32; SDWA BYTE select |
| `V_CVT_PK_F32_FP8/BF8` (86/87) | 2 bytes of the selected word -> 2xf32 (64-bit dst); SDWA WORD select |
| `V_CVT_PK_FP8_F32/BF8_F32` (VOP3 674/675) | D.half = {f8(S1), f8(S0)}, round to nearest even; ignores OMOD/clamp |
| `V_CVT_SR_FP8_F32/BF8_F32` (676/677) | stochastic: adds S1[31:12] (FP8) or S1[31:11] (BF8) to the mantissa |
| `V_CVT_PKRTZ_F16_F32` (662) | 2xf32 -> packed f16, always round toward zero |
| `V_CVT_F16_F32` (VOP1 10) / `V_CVT_F32_F16` (11) | 0.5 ULP, follows the round mode / exact |
| `V_PACK_B32_F16` (672) | D = {S1.f16, S0.f16} |
| `V_MAD_MIX_F32/MIXLO_F16/MIXHI_F16` (VOP3P 32-34) | {OPSEL_HI,OPSEL} per source: 0/1 = f32, 2 = f16 lo, 3 = f16 hi; NEG_HI = abs |
| `V_EXP_F32` (32) / `V_LOG_F32` (33) / `V_RCP_F32` (34) | 2^x / log2 / 1/x; 1 ULP, denormals flushed. RCP reaches <0.5 ULP after Newton-Raphson with 2 FMAs |

**Useful VALU ops**: `V_DOT2C_F32_F16`/`DOT4C_I32_I8`/`DOT8C_I32_I4` (VOP2 55/57/58) accumulate into the destination. `V_DOT2_F32_F16`/`DOT4_I32_I8`/`DOT8_I32_I4` (VOP3P 35/40/42) add S2. `V_PK_FMA/MUL/ADD/MOV_F32/B32` (VOP3P 48-51) operate on 64-bit pairs. `V_READLANE_B32`/`V_WRITELANE_B32` (649/650) use lane = S1[5:0] and ignore EXEC. `V_READFIRSTLANE_B32` reads the lowest active lane, or lane 0 if EXEC = 0. `V_MAD_U64_U32` (488) gives {carry, D64} = S0*S1 + S2. Fused integer ops: `V_ADD3_U32`, `V_LSHL_ADD_U32`, `V_ADD_LSHL_U32`, `V_LSHL_OR_B32`, `V_AND_OR_B32`, `V_OR3_B32` (509-514).

**Memory opcodes** (shared numbering for MUBUF / GLOBAL / FLAT / SCRATCH)

| Op | Meaning |
|---|---|
| 16-19 | LOAD_UBYTE/SBYTE/USHORT/SSHORT |
| 20-23 | LOAD_DWORD/X2/X3/X4 |
| 24-27 | STORE_BYTE/BYTE_D16_HI/SHORT/SHORT_D16_HI |
| 28-31 | STORE_DWORD/X2/X3/X4 |
| 32-37 | LOAD_{UBYTE,SBYTE,SHORT}_D16[_HI] |
| 38-42 | GLOBAL/SCRATCH_LOAD_LDS_{UBYTE,SBYTE,USHORT,SSHORT,DWORD} (in MUBUF, 38/39 are FORMAT_D16_HI_X) |
| 40/41 (MUBUF) | `BUFFER_WBL2` (write back L2), `BUFFER_INV` (invalidate CU and/or L2 per sc0/sc1) |
| 64+ | atomics; ADD_F32 77, PK_ADD_F16 78; GLOBAL/FLAT PK_ADD_BF16 82 |

**DS opcodes**

| Op | Instr | Notes |
|---|---|---|
| 13/14/15 | `DS_WRITE_B32` / `DS_WRITE2_B32` / `DS_WRITE2ST64_B32` | WRITE2 offsets are x4 B, ST64 offsets x256 B |
| 54/55/56 | `DS_READ_B32` / `DS_READ2_B32` / `DS_READ2ST64_B32` | same offset scaling |
| 77/78, 118/119/120 | `DS_WRITE_B64`/`DS_WRITE2_B64`, `DS_READ_B64`/`DS_READ2_B64`/`DS_READ2ST64_B64` | B64 2-address offsets are x8 B; ST64_B64 is x512 B in the pseudocode (the text says 256) |
| 222/223, 254/255 | `DS_WRITE_B96`/`DS_WRITE_B128`, `DS_READ_B96`/`DS_READ_B128` | single offset |
| 61/62/63 | `DS_SWIZZLE_B32` / `DS_PERMUTE_B32` / `DS_BPERMUTE_B32` | no LDS memory access |
| 21/23/24 | `DS_ADD_F32` / `DS_PK_ADD_F16` / `DS_PK_ADD_BF16` | handle NaN/INF/denorm |
| 86-91 | `DS_READ_{U8,I8,U16}_D16[_HI]` | 16-bit half writes |

**No DPP**: `V_MADMK/MADAK_*`, `V_READFIRSTLANE_B32`, all F64 converts, rounding and transcendentals, `V_CLREXCP`, `V_SWAP_B32`, and all F64/I64/U64 compares including CLASS_F64.

**No SDWA**: `V_MAC_F32/F16`, `V_MADMK/MADAK_F32/F16`, `V_FMAC_F32`, `V_READFIRSTLANE_B32`, `V_CLREXCP`, `V_SWAP_B32`.

## Key Takeaways
1. Put `s_waitcnt` before `s_barrier`; vmcnt is 6 bits split across SIMM16[3:0] and [15:14].
2. Use the dense MFMA shapes. The `_nB` variants run at half rate, and SMFMAC doubles the effective rate.
3. Choosing VOP3 trades the literal for modifiers. Opcode offsets: VOP2 +0x100, VOP1 +0x180 in practice, VOPC +0.
4. FP8 converts and D16 loads write part of a register, so the destination is also an input.
5. Cross-lane options: DPP/SDWA, `DS_SWIZZLE` (fixed patterns), `DS_(B)PERMUTE` (arbitrary, byte addresses), `V_READLANE`/`V_WRITELANE` (one lane).

## Connects To
- **ch04**: `s_waitcnt` counter semantics, branching, and the wait-state/hazard rules that decide how many `s_nop`s to insert.
- **ch05 / ch06**: SALU and VALU behaviour behind these opcodes (SCC/VCC/EXEC, DPP/SDWA, OPSEL, denormal and round modes).
- **ch07**: MFMA operand/register layouts, pass-based dependency rules, and the FP8/BF8 encodings that the CVT ops target.
- **ch08 / ch09 / ch10**: SMEM, buffer (descriptor, OFFEN/IDXEN, LDS bit) and flat/global/scratch address calculation (`CalcBufferAddr`, `CalcGlobalAddr`).
- **ch11**: LDS banking and GWS context for the DS ops.
- **ch13**: the field layouts (SC0/SC1/NT, OPSEL, OFFSET0/1) referenced in the pseudocode.
