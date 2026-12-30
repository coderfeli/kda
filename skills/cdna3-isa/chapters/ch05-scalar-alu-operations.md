# Chapter 5: Scalar ALU Operations

## Core Idea
The SALU computes one value per wave. It handles 32-bit integer arithmetic, 32/64-bit bitwise operations, PC manipulation, EXEC-mask manipulation, and hardware-register access. Most SALU ops write **SCC**, and SCC drives `S_CSELECT`, `S_CMOV`, and `S_CBRANCH_SCC*`, so check the "Sets SCC?" column whenever ops sit between a producer and its consumer.

## Key Concepts
- **Formats**: SOP2, SOPK, SOP1, SOPC, SOPP. Fields: `OP`, `SDST`, `SSRC0`, `SSRC1`, `SIMM16` (signed 16-bit immediate). `S_AND_{B32,B64}` is shorthand for `S_AND_B32` and `S_AND_B64`.
- **Operands**: SGPRs (including trap temps), MODE, STATUS (read-only), M0, TRAPSTS, EXEC, VCC, SCC, PC, inline constants, VCCZ/EXECZ/SCC as sources, hardware registers, and a 32-bit literal. **The SALU cannot read VGPRs or LDS.**
- **Literal constant**: set the source field to 255, and the next instruction dword is the value. Allowed in every SALU format **except SOPP and SOPK**.
- **Out-of-range SGPRs**: an out-of-range source reads **SGPR0**. An out-of-range destination writes nothing, but SCC and EXEC (for saveexec) are still written. No fault is raised.
- **64-bit SGPR pairs**: must be even-aligned. `s[2:3]` and `s[8:9]` are legal; `s[11:12]` is not.
- **SCC meaning by op class**: compare = 1 if true. Unsigned add/sub = carry-out. Signed add/sub = overflow (add: both operands have the same sign and the result sign differs; sub A-B: A and B have opposite signs and the result sign differs from A). Bit/logical ops = 1 if the result is non-zero.

## Reference Tables

**Scalar operand codes (Table 13).** Codes 0-127 work as source or destination. Codes 128-255 are source only.

| Code | Operand | Code | Operand |
|---|---|---|---|
| 0-101 | SGPR0-SGPR101 | 128 | 0 |
| 102/103 | FLAT_SCRATCH_LO/HI | 129-192 | int 1..64 |
| 104/105 | XNACK_MASK_LO/HI | 193-208 | int -1..-16 |
| 106/107 | VCC_LO/HI | 235/236 | SHARED_BASE / SHARED_LIMIT (memory aperture) |
| 108-123 | TTMP0-15 (trap temps, privileged) | 237/238 | PRIVATE_BASE / PRIVATE_LIMIT |
| 124 | M0 | 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 (single or double floats) |
| 125 | reserved | 248 | 1.0/(2*PI) |
| 126/127 | EXEC_LO/HI | 251/252/253 | VCCZ / EXECZ / SCC (as `{zeros, bit}`) |
| | | 255 | 32-bit literal |

Codes 209-234, 239, 249-250, and 254 are reserved.

**Integer arithmetic (Table 14)**

| Instruction | Enc | SCC | Operation |
|---|---|---|---|
| `S_ADD_I32` / `S_SUB_I32` | SOP2 | y | D = S0 ± S1; SCC = overflow |
| `S_ADD_U32` / `S_SUB_U32` | SOP2 | y | D = S0 ± S1; SCC = carry-out |
| `S_ADDC_U32` / `S_SUBB_U32` | SOP2 | y | D = S0 + S1 + SCC / S0 - S1 - SCC (SCC as carry/borrow-in); SCC = carry-out |
| `S_ABSDIFF_I32` | SOP2 | y | D = abs(S0 - S1); SCC = result != 0 |
| `S_MIN_{I32,U32}` / `S_MAX_{I32,U32}` | SOP2 | y | D = min/max; SCC = 1 if S0 was chosen |
| `S_MUL_I32` | SOP2 | **n** | D = low 32 bits of S0*S1 |
| `S_ADDK_I32` | SOPK | y | D = D + sext(simm16); SCC = overflow |
| `S_MULK_I32` | SOPK | n | D = low32(D * sext(simm16)) |
| `S_ABS_I32` | SOP1 | y | D = abs(S0); SCC = result != 0 |
| `S_SEXT_I32_I8` / `_I16` | SOP1 | n | sign-extend S0[7:0] / S0[15:0] |

**Conditional and compare (Tables 15-16)**

| Instruction | Enc | SCC | Operation |
|---|---|---|---|
| `S_CSELECT_{B32,B64}` | SOP2 | n | D = SCC ? S0 : S1 |
| `S_CMOVK_I32` | SOPK | n | if (SCC) D = sext(simm16) |
| `S_CMOV_{B32,B64}` | SOP1 | n | if (SCC) D = S0 |
| `S_CMP_{EQ,NE,GT,GE,LE,LT}_{I32,U32}` | SOPC | y | SCC = S0 <cond> S1 |
| `S_CMP_EQ_U64`, `S_CMP_NE_U64` | SOPC | y | 64-bit compare; **only EQ/NE exist** |
| `S_CMPK_{EQ,NE,GT,GE,LE,LT}_{I32,U32}` | SOPK | y | SCC = D <cond> simm16 (zero-extended for U32, sign-extended for I32) |
| `S_BITCMP0_{B32,B64}` / `S_BITCMP1_*` | SOPC | y | SCC = !S0[S1] / S0[S1] |

**Bitwise (Table 17)**

| Instruction | Enc | SCC | Operation |
|---|---|---|---|
| `S_MOV_{B32,B64}` / `S_MOVK_I32` | SOP1/SOPK | n | D = S0 / sext(simm16) |
| `{S_AND,S_OR,S_XOR,S_ANDN2,S_ORN2,S_NAND,S_NOR,S_XNOR}_{B32,B64}` | SOP2 | y | ANDN2 = S0 & ~S1, ORN2 = S0 \| ~S1 |
| `S_LSHL_{B32,B64}` / `S_LSHR_*` / `S_ASHR_{I32,I64}` | SOP2 | y | shift amount S1[4:0] ([5:0] for 64-bit) |
| `S_BFM_{B32,B64}` | SOP2 | n | D = ((1 << S0[4:0]) - 1) << S1[4:0] |
| `S_BFE_{U32,I32,U64,I64}` | SOP2 | y | extract field from S0: offset = S1[5:0], width = S1[22:16]; I* variants sign-extend |
| `S_NOT_{B32,B64}` | SOP1 | y | D = ~S0 |
| `S_WQM_{B32,B64}` | SOP1 | y | if any bit of a group of 4 is set, set all 4 |
| `S_QUADMASK_{B32,B64}` | SOP1 | y | D[0] = OR(S0[3:0]), D[1] = OR(S0[7:4]), ... |
| `S_BREV_{B32,B64}` | SOP1 | n | bit reverse |
| `S_BCNT0_I32_*` / `S_BCNT1_I32_*` | SOP1 | y | count zero bits / count one bits |
| `S_FF0_I32_*` / `S_FF1_I32_*` | SOP1 | n | first 0/1 bit position from the LSB; -1 if none |
| `S_FLBIT_I32_{B32,B64}` | SOP1 | n | number of zeros before the first 1, counting from the MSB; -1 if none |
| `S_FLBIT_I32` / `S_FLBIT_I32_I64` | SOP1 | n | count of leading bits equal to the sign bit; -1 if input is 0 or -1 (same as `V_FFBH_I32`) |
| `S_BITSET0_*` / `S_BITSET1_*` | SOP1 | n | D[S0[4:0]] = 0 / 1 ([5:0] for B64) |
| `S_{AND,OR,XOR,ANDN2,ORN2,NAND,NOR,XNOR}_SAVEEXEC_B64` | SOP1 | y | D = EXEC; EXEC = S0 <op> EXEC; SCC = (EXEC != 0) |
| `S_ANDN1_WREXEC_B64` / `S_ANDN2_WREXEC_B64` | SOP1 | y | EXEC = D = ~S0 & EXEC / S0 & ~EXEC; SCC = (result != 0) |
| `S_MOVRELS_{B32,B64}` / `S_MOVRELD_*` | SOP1 | n | D = SGPR[S0+M0] / SGPR[D+M0] = S0. M0 is an unsigned index and must be even for 64-bit |

**Hardware register access (Tables 18-22)**

`S_GETREG_B32` reads a hardware register into the LSBs of D. `S_SETREG_B32` writes the LSBs of the SGPR in the D field into a hardware register. `S_SETREG_IMM32_B32` takes its data from a 32-bit literal (64-bit instruction). All three are SOPK*. Two consecutive `S_SETREG`s to the same register need 2 wait states (ch04).

```text
SIMM16 = {size[4:0], offset[4:0], hwRegId[5:0]}   ; offset 0..31, size 1..32
```

| ID | Register | ID | Register |
|---|---|---|---|
| 1 | MODE (R/W) | 16/17 | TBA_LO [31:0] / TBA_HI [47:32] |
| 2 | STATUS (RO) | 18/19 | TMA_LO / TMA_HI |
| 3 | TRAPSTS (R/W) | 20 | **XCC_ID**: XCC this wave runs on |
| 4 | HW_ID (RO, debug) | 21/22 | PERF_SNAPSHOT_DATA / DATA1 |
| 5 | GPR_ALLOC (RO) | 23/24 | PERF_SNAPSHOT_PC_LO / PC_HI |
| 6 | LDS_ALLOC (RO) | 0, 8-15 | reserved |
| 7 | IB_STS (RO) | | |

| Register | Field bits |
|---|---|
| IB_STS | VM_CNT = [23:22],[3:0] (6 bits); EXP_CNT = [6:4]; LGKM_CNT = [11:8] |
| GPR_ALLOC | VGPR_BASE [5:0] (as addr[7:2]); VGPR_SIZE [11:6] (0 = 4 VGPRs, 1 = 8, ...); ACCV_OFF [17:12] (AccVGPR offset from VGPR_BASE, in units of 4 VGPRs); SGPR_BASE [23:18] (as [8:3]); SGPR_SIZE [27:24] (0 = 16 SGPRs, 1 = 32, ...) |
| LDS_ALLOC | LDS_BASE [7:0], LDS_SIZE [20:12], both in units of 64 dwords |

## Code Examples
```asm
; 64-bit pointer add: carry flows through SCC
s_add_u32  s0, s0, s4          ; SCC = carry-out
s_addc_u32 s1, s1, s5          ; + SCC
; Divergent if: save EXEC, mask, skip if empty, restore
v_cmp_gt_u32       vcc, v0, v1
s_and_saveexec_b64 s[6:7], vcc ; s[6:7] = EXEC; EXEC &= VCC; SCC = EXEC != 0
s_cbranch_execz    .Lskip
  ; ... then-side VALU work ...
.Lskip:
s_or_b64 exec, exec, s[6:7]
; SCC survives non-SCC-writing ops between compare and consumer
s_cmp_lt_u32  s2, s3
s_mov_b32     s8, 0            ; S_MOV does not write SCC
s_cselect_b32 s9, s10, s11
s_getreg_b32  s12, hwreg(HW_REG_XCC_ID)   ; LLVM syntax; id 20
```
- **What it demonstrates**: SCC carry chains, the SAVEEXEC divergence idiom, and reading XCC_ID.

## Mental Models
- Think of SCC as a single flags bit that almost every arithmetic/logic SALU op overwrites. The safe filler ops between a compare and its consumer are those that do not write SCC: `S_MOV*`, `S_MOVK`, `S_CSELECT`, `S_CMOV*`, `S_MUL_I32`, `S_MULK`, `S_BFM`, `S_BREV`, `S_FF0/FF1`, `S_FLBIT*`, `S_BITSET*`, `S_SEXT*`, `S_MOVREL*`, and GETREG/SETREG.
- Use the `_B64` ops on EXEC/VCC (wave64 masks). SAVEEXEC handles if/else entry. `ANDN{1,2}_WREXEC` updates the loop mask with a single op.
- Use the source-only aperture codes (SHARED_BASE/LIMIT, PRIVATE_BASE/LIMIT) when building or classifying flat addresses.

## Anti-patterns
- **Literal in SOPK/SOPP**: not encodable. Use SOP1/SOP2 with source 255, or `S_MOVK`/`S_*K` with simm16.
- **Odd-aligned 64-bit SGPR pair**: illegal.
- **Expecting a fault on a bad SGPR index**: a bad source silently reads SGPR0 and a bad destination silently drops the write.
- **Confusing `S_FLBIT_I32_B32` (leading zeros) with `S_FLBIT_I32` (leading sign bits)**.
- **Ordered 64-bit scalar compare**: there is only `S_CMP_EQ/NE_U64`. Build ordered compares from 32-bit compares on the high/low halves.

## Key Takeaways
1. 64-bit integer math on the SALU is `S_ADD_U32` + `S_ADDC_U32` (or `S_SUB_U32` + `S_SUBB_U32`). `S_MUL_I32` returns the low 32 bits only and does not set SCC.
2. `S_BFE_*` packs offset in S1[5:0] and width in S1[22:16]. `S_BFM` builds masks.
3. The SAVEEXEC ops write SCC = (new EXEC != 0), so the empty-mask branch can follow immediately.
4. `S_GETREG` of XCC_ID (20), HW_ID (4), or IB_STS (7) exposes placement and outstanding-counter state for debugging. IB_STS shows VM_CNT is 6 bits, LGKM_CNT 4 bits, and EXP_CNT 3 bits.
5. M0 is the unsigned index for `S_MOVRELS/D`. A SALU write to M0 needs 1 wait state before `S_MOVREL` (ch04).

## Connects To
- **ch03**: SGPR, VCC, EXEC, M0, MODE, STATUS, TRAPSTS, and FLAT_SCRATCH state behind these operand codes.
- **ch04**: branches consume SCC, VCCZ, and EXECZ. SETREG/M0 wait states. S_WAITCNT counters, mirrored in IB_STS.
- **ch06**: VALU compares that write VCC/EXEC; `v_readfirstlane` is how VGPR data reaches the SALU.
- **ch08**: SMEM loads that fill SGPRs.
- **ch12 / ch13**: per-opcode pseudo-code and the SOP1/SOP2/SOPK/SOPC/SOPP encodings.
