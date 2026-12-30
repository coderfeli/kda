# Chapter 5: Scalar ALU Operations

## Core Idea
The SALU computes one value per wave: 32-bit integer arithmetic, 32/64-bit bitwise ops, PC and EXEC-mask manipulation, and hardware-register access. Most SALU ops overwrite **SCC**, the single bit that feeds `S_CSELECT`, `S_CMOV*` and `S_CBRANCH_SCC*`, so check the "Sets SCC?" column for every op between an SCC producer and its consumer.

## Frameworks Introduced
- **SCC semantics (sec 5.3)**: compare = 1 if true; unsigned add/sub = carry-out; signed add/sub = overflow (add: operands share a sign and the result sign differs; sub A-B: A and B differ in sign and the result sign differs from A); bit/logical = result != 0.
  - When to use: 64-bit carry chains, branch-free selects, loop exits.
  - How: producer -> only non-SCC-writing ops -> consumer (see Mental Models for the list).
- **EXEC-mask manipulation (Table 17)**: `S_<op>_SAVEEXEC_B64` saves EXEC then updates it; `S_ANDN{1,2}_WREXEC_B64` writes the same result to EXEC and D (sec 12.3: meant to accelerate waterfall loops).
  - When to use: divergent if/else entry (SAVEEXEC), per-unique-value loops (WREXEC).
  - How: both set SCC = (new EXEC != 0), so `S_CBRANCH_SCC*` / `EXECZ` can follow directly.
- **Hardware-register access (sec 5.8)**: `S_GETREG_B32` / `S_SETREG_B32` / `S_SETREG_IMM32_B32`, SIMM16 = `{size[4:0], offset[4:0], hwRegId[5:0]}`, offset 0..31, size 1..32.
  - How (sec 12.2 pseudo-code): hwRegId = SIMM16[5:0], offset = SIMM16[10:6], size = SIMM16[15:11] + 1; SETREG writes are masked by `HwRegWriteMask(hwRegId, PRIV)`.

## Key Concepts
- **Formats**: five - SOP2, SOPK, SOP1, SOPC, SOPP (encodings in sec 13.1). Fields: OP, SDST, SSRC0, SSRC1, SIMM16 (signed 16-bit). `S_AND_{B32,B64}` = `S_AND_B32` and `S_AND_B64`.
- **Operands**: SGPRs (incl. trap temps), MODE, STATUS (read-only), M0, TRAPSTS, EXEC, VCC, SCC, PC, inline constants (integers -16..64 plus some floats), VCCZ/EXECZ/SCC, hardware registers, 32-bit literal. **No VGPRs, no LDS.**
- **Literal**: source code 255; the next instruction dword is the value. Allowed in all SALU formats **except SOPP and SOPK** (`S_SETREG_IMM32_B32` is the SOPK* form that carries one, making it a 64-bit instruction).
- **Out-of-range SGPR**: a source reads SGPR0; a destination writes nothing, but SCC and EXEC (saveexec) are still written.
- **64-bit operands**: SGPR pair must be even-aligned (`s[2:3]`, `s[8:9]` legal; `s[11:12]` not).

## Reference Tables

**Scalar operand codes (Table 13)** - 0-127 usable as source or destination (7-bit SDST), 128-255 source only.

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-101 | SGPR0-SGPR101 | 128 | 0 |
| 102/103 | FLAT_SCRATCH_LO/HI | 129-192 | int 1..64 |
| 104/105 | XNACK_MASK_LO/HI | 193-208 | int -1..-16 |
| 106/107 | VCC_LO/HI | 235/236 | SHARED_BASE / SHARED_LIMIT (memory aperture) |
| 108-123 | TTMP0-TTMP15 (privileged) | 237/238 | PRIVATE_BASE / PRIVATE_LIMIT |
| 124 | M0 | 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 (single or double) |
| 126/127 | EXEC_LO/HI | 248 | 1.0/(2*PI) |
| | | 251/252/253 | VCCZ / EXECZ / SCC as `{zeros, bit}` |
| | | 255 | 32-bit literal |

Reserved: 125, 209-234, 239, 249-250, 254.

**Arithmetic, conditional, compare (Tables 14-16)**

| Instruction | Enc | SCC | Operation |
|---|---|---|---|
| `S_ADD_I32` / `S_SUB_I32` | SOP2 | y | D = S0 +/- S1; SCC = overflow |
| `S_ADD_U32` / `S_SUB_U32` | SOP2 | y | D = S0 +/- S1; SCC = carry-out |
| `S_ADDC_U32` / `S_SUBB_U32` | SOP2 | y | D = S0 + S1 + SCC / S0 - S1 - SCC; SCC = carry / borrow out (sec 12.1) |
| `S_ABSDIFF_I32` | SOP2 | y | D = abs(S0 - S1); SCC = D != 0 |
| `S_MIN_{I32,U32}` / `S_MAX_{I32,U32}` | SOP2 | y | D = min / max; SCC = 1 if S0 was selected |
| `S_MUL_I32` | SOP2 | n | D = low 32 bits of S0*S1 |
| `S_ADDK_I32` | SOPK | y | D = D + sext(simm16); SCC = overflow |
| `S_MULK_I32` | SOPK | n | D = low32(D * sext(simm16)) |
| `S_ABS_I32` | SOP1 | y | D = abs(S0); SCC = D != 0 |
| `S_SEXT_I32_I8` / `_I16` | SOP1 | n | sign-extend S0[7:0] / S0[15:0] |
| `S_CSELECT_{B32,B64}` | SOP2 | n | D = SCC ? S0 : S1 |
| `S_CMOVK_I32` / `S_CMOV_{B32,B64}` | SOPK / SOP1 | n | if (SCC) D = sext(simm16) / S0 |
| `S_CMP_{EQ,NE,GT,GE,LE,LT}_{I32,U32}` | SOPC | y | SCC = S0 <cond> S1 (NE is `LG` in ch12 mnemonics) |
| `S_CMP_EQ_U64`, `S_CMP_NE_U64` | SOPC | y | 64-bit compare; only EQ/NE exist |
| `S_CMPK_{EQ,NE,GT,GE,LE,LT}_{I32,U32}` | SOPK | y | SCC = D <cond> simm16 (zero-ext for U32, sign-ext for I32) |
| `S_BITCMP0_{B32,B64}` / `S_BITCMP1_*` | SOPC | y | SCC = !S0[S1] / S0[S1] |

**Bitwise (Table 17)**

| Instruction | Enc | SCC | Operation |
|---|---|---|---|
| `S_MOV_{B32,B64}` / `S_MOVK_I32` | SOP1 / SOPK | n | D = S0 / sext(simm16) |
| `{S_AND,S_OR,S_XOR,S_ANDN2,S_ORN2,S_NAND,S_NOR,S_XNOR}_{B32,B64}` | SOP2 | y | ANDN2 = S0 & ~S1, ORN2 = S0 \| ~S1 |
| `S_LSHL_{B32,B64}`, `S_LSHR_*`, `S_ASHR_{I32,I64}` | SOP2 | y | shift by S1[4:0] ([5:0] for 64-bit) |
| `S_BFM_{B32,B64}` | SOP2 | n | D = ((1 << S0[4:0]) - 1) << S1[4:0] (B64 uses [5:0], sec 12.1) |
| `S_BFE_{U32,I32,U64,I64}` | SOP2 | y | data S0, offset S1[5:0], width S1[22:16]; I* sign-extend |
| `S_NOT_{B32,B64}` | SOP1 | y | D = ~S0 |
| `S_WQM_{B32,B64}` | SOP1 | y | any set bit in a group of 4 sets all 4 |
| `S_QUADMASK_{B32,B64}` | SOP1 | y | D[0] = OR(S0[3:0]), D[1] = OR(S0[7:4]), ... |
| `S_BREV_{B32,B64}` | SOP1 | n | bit reverse |
| `S_BCNT0_I32_*` / `S_BCNT1_I32_*` | SOP1 | y | count 0 bits / 1 bits |
| `S_FF0_I32_*` / `S_FF1_I32_*` | SOP1 | n | first 0 / 1 from LSB; -1 if none |
| `S_FLBIT_I32_{B32,B64}` | SOP1 | n | zeros before the first 1 from the MSB; -1 if none |
| `S_FLBIT_I32`, `S_FLBIT_I32_I64` | SOP1 | n | leading bits equal to the sign bit; -1 if input is 0 or -1 (as `V_FFBH_I32`) |
| `S_BITSET0_*` / `S_BITSET1_*` | SOP1 | n | D[S0[4:0]] = 0 / 1 ([5:0] for B64) |
| `S_{AND,OR,XOR,ANDN2,ORN2,NAND,NOR,XNOR}_SAVEEXEC_B64` | SOP1 | y | D = EXEC; EXEC = S0 <op> EXEC; SCC = (EXEC != 0) |
| `S_ANDN1_WREXEC_B64` / `S_ANDN2_WREXEC_B64` | SOP1 | y | EXEC = D = ~S0 & EXEC / S0 & ~EXEC; SCC = result != 0 |
| `S_MOVRELS_{B32,B64}` / `S_MOVRELD_*` | SOP1 | n | D = SGPR[S0+M0] / SGPR[D+M0] = S0; M0 unsigned, even for 64-bit |

**Hardware registers (Tables 18-22).** `S_GETREG_B32` reads into the LSBs of D; `S_SETREG_B32` writes the LSBs of the SGPR in the D field; all are SOPK*, none set SCC.

| ID | Register | ID | Register |
|---|---|---|---|
| 1 | MODE (R/W) | 16/17 | TBA_LO [31:0] / TBA_HI [47:32] (trap base) |
| 2 | STATUS (RO) | 18/19 | TMA_LO [31:0] / TMA_HI [47:32] (trap memory) |
| 3 | TRAPSTS (R/W) | 20 | XCC_ID (XCC this wave runs on) |
| 4 | HW_ID (RO, debug) | 21/22 | PERF_SNAPSHOT_DATA / DATA1 |
| 5 | GPR_ALLOC (RO) | 23/24 | PERF_SNAPSHOT_PC_LO / PC_HI |
| 6 | LDS_ALLOC (RO) | 0, 8-15 | reserved |
| 7 | IB_STS (RO) | | |

| Register | Fields |
|---|---|
| IB_STS | VM_CNT [23:22],[3:0]; LGKM_CNT [11:8] (no EXP_CNT row; it is unused) |
| GPR_ALLOC | VGPR_BASE [5:0] (as [7:2]); VGPR_SIZE [11:6] (0 = 4 VGPRs, 1 = 8, ...); ACCV_OFF [17:12] (AccVGPR offset from VGPR_BASE, units of 4 VGPRs); SGPR_BASE [23:18] (as [8:3]); SGPR_SIZE [27:24] (0 = 16 SGPRs, 1 = 32, ...) |
| LDS_ALLOC | LDS_BASE [8:0], LDS_SIZE [21:12], both in units of 64 dwords |

**Source notes**
- Docling misplaced the tail of the `S_FLBIT_I32` pseudo-code ("else break", "same as V_FFBH_I32") into the `S_BITSET0` row and shifted the Table 13 continuation header (printed p. 26); checked against page text.
- Table 13 gives M0 (124) the FLAT_SCRATCH description ("low Dword of the flat-scratch memory descriptor"), a copy-paste error.
- Table 14 says `S_ADDC_U32` sets "SCC = overflow"; sec 12.1 computes the unsigned carry-out (tmp >= 0x100000000), and `S_SUBB_U32` the borrow (S1 + SCC > S0). Sec 5.3 prints the subtract as "(AB)" (minus sign lost).
- Table 16 repeats Table 15's title "Conditional Instructions". Ch12 spells NE as LG (`S_CMP_LG_U32`, `S_CMP_LG_U64`, `S_CMPK_LG_*`).
- Table 17 gives `S_BFE` offset S1[5:0]; sec 12.1 uses S1[4:0] for the 32-bit forms. The ANDN2/ORN2 row lists a stray "S0 XOR ~S1"; `S_{ANDN{1,2}_WREXEC_B64` has an unbalanced brace.
- Sec 5.8 says the register is chosen by the "DEST field"; the sec 12.2 pseudo-code reads it from SIMM16. Table 18 asks for "an S_NOP" between same-register SETREGs; Table 11 requires 2 wait states.

## Code Examples
```asm
; illustrative, not from the guide (LLVM syntax)
s_add_u32  s0, s0, s4                ; SCC = carry-out
s_addc_u32 s1, s1, s5                ; s[0:1] += s[4:5]
s_cmp_lt_u32  s2, s3
s_mov_b32     s8, 0                  ; S_MOV does not touch SCC
s_cselect_b32 s9, s10, s11           ; s9 = (s2 < s3) ? s10 : s11
s_getreg_b32  s12, hwreg(7, 8, 4)    ; IB_STS.LGKM_CNT; SIMM16 = 0x1A07 (derived)
; waterfall: run the body once per unique value of v0
s_mov_b64 s[14:15], exec             ; original mask
s_mov_b64 s[10:11], exec             ; lanes still to do
.Lloop:
v_readfirstlane_b32 s4, v0
s_nop 1                              ; ch04 Table 11: VALU->SGPR->VALU constant = 2
v_cmp_eq_u32 vcc, s4, v0
s_and_b64 exec, exec, vcc            ; lanes holding this value
;   ... body using uniform s4 ...
s_andn2_wrexec_b64 s[10:11], s[10:11]  ; EXEC = s[10:11] = s[10:11] & ~EXEC; SCC = (!= 0)
s_cbranch_scc1 .Lloop
s_mov_b64 exec, s[14:15]
```
- **What it demonstrates**: SCC carry chains, SCC surviving a non-writing op, the GETREG SIMM16 packing, and a WREXEC waterfall loop.

## Mental Models
- Think of SCC as one flags bit that almost every arithmetic/logic op overwrites. Ops that leave it alone: `S_MOV*`, `S_MOVK`, `S_CSELECT`, `S_CMOV*`, `S_MUL_I32`, `S_MULK`, `S_SEXT*`, `S_BFM`, `S_BREV`, `S_FF0/FF1`, `S_FLBIT*`, `S_BITSET*`, `S_MOVREL*`, GETREG/SETREG.
- Use `_B64` ops on EXEC/VCC (wave64 masks); SAVEEXEC for if/else entry, WREXEC for waterfall loops.
- Use the source-only aperture codes (SHARED_BASE/LIMIT, PRIVATE_BASE/LIMIT) when building or classifying flat addresses.

## Anti-patterns
- **Literal in SOPK/SOPP**: not encodable; use SOP1/SOP2 with source 255 or a `*K` op with simm16.
- **Odd-aligned 64-bit SGPR pair**: illegal.
- **Expecting a fault on a bad SGPR index**: a bad source silently reads SGPR0, a bad destination silently drops the write.
- **Trusting `abs` of INT_MIN**: `S_ABSDIFF_I32(0x80000000, 0)` returns 0x80000000, still negative (sec 12.1 example).
- **Ordered 64-bit scalar compare**: only `S_CMP_EQ/NE_U64` exist; compose ordered compares from 32-bit halves.

## Key Takeaways
1. 64-bit integer add/sub on the SALU is `S_ADD_U32`+`S_ADDC_U32` (`S_SUB_U32`+`S_SUBB_U32`); `S_MUL_I32` returns the low 32 bits and leaves SCC alone.
2. `S_BFE_*` packs width in S1[22:16] and offset in the low bits; `S_BFM` builds masks.
3. SAVEEXEC and WREXEC set SCC = (new EXEC != 0), so the empty-mask branch can follow immediately.
4. GETREG of XCC_ID (20), HW_ID (4), IB_STS (7) exposes placement and outstanding-counter state for debugging.
5. A SALU write to M0 needs 1 wait state before `S_MOVREL*` (ch04 Table 11).

## Connects To
- **ch03**: SGPR, VCC, EXEC, M0, MODE, STATUS, TRAPSTS, XCC_ID state behind these operand codes.
- **ch04**: SCC/VCCZ/EXECZ branches, S_SETREG and M0 wait states, S_WAITCNT counters mirrored in IB_STS.
- **ch06**: VALU compares that write VCC/EXEC; `v_readfirstlane` moves VGPR data to the SALU.
- **ch08**: SMEM loads that fill SGPRs.
- **ch12 / ch13**: per-opcode pseudo-code (sec 12.1-12.5) and SOP2/SOPK/SOP1/SOPC/SOPP encodings (sec 13.1).
