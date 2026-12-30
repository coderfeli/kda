# Chapter 11: Microcode Formats
*Guide sections 11.1-11.7, printed pp 291-337. Every opcode number is in ch11b-opcode-index.md.*

## Core Idea
A gfx1250 instruction is 1-4 little-endian DWORDs. Fixed ENCODING bits at the top of DWORD0 identify the format,
and the format defines all other bits (§11, p291). SALU/VALU formats may be followed by one 32-bit literal (a
64-bit literal in SOP2/SOP1/SOPC/VOP1/VOP2/VOPC), or VALU formats by one DPP DWORD, never both (p291). Reserved
fields must be zero (p292). Every source field uses one operand code space (SGPRs, specials, inline constants,
literal/DPP markers, VGPRs at 256-511); 8-bit VGPR fields reach v256-v1023 only through the MODE VGPR-MSB bits set
by S_SET_VGPR_MSB (§3.3.2.3, p34).

## Frameworks Introduced
**Format identification (Table 90, pp291-292; ENCODING rows of Tables 91-133)**: [31]=0 is VALU: VOP2 unless
[31:25] is 0111111 (VOP1) or 0111110 (VOPC). [31:30]=10 is scalar: first test [31:23] =
101111101/101111110/101111111 (SOP1/SOPC/SOPP), then [31:28]=1011 (SOPK; SOP1/C/P also start 1011), else SOP2.
Top bits 11: see Table A. VOP3 and VOP3SD share
110101 and the opcode selects VOP3SD (Table 113). Use it to know how many DWORDs follow.

**Operand code space (Tables 91, 103, 110; §4.2, p59)**: SSRC (8-bit) and SRC (9-bit) fields use Table B; SDST (7-bit)
accepts only 0-127; VSRC/VDST/VADDR/VDATA (8-bit) hold a VGPR number. A 9-bit code with bit 8 set is a VGPR; the
full index is {MODE MSBs[1:0], field[7:0]}, set per operand by `S_SET_VGPR_MSB imm8 = {dst, src2, src1, src0}`
(§3.3.2.3, p34).

**VOP3 promotion map (derived from Tables 104/106/109/111/113, checked for every entry)**: VOPC n -> VOP3 n (0-255);
VOP2 n -> VOP3 256+n; VOP1 n -> VOP3 384+n; 512-885 are VOP3-native. VOP2 carry ops 32-34 -> VOP3SD 288-290. No VOP3
form: V_FMAMK/FMAAK_{F16,F32,F64}, V_PK_FMAC_F16, V_SWAP_B32/B16, V_SWAPREL_B32 (§4.6.1, p114), and V_NOP_POWER
(absent from Table 111). Use VOP3 when you need an SGPR/constant in src1, a third source, ABS/NEG/OMOD/clamp, OPSEL
or an arbitrary SGPR carry/compare destination (§4.6.1, p114); otherwise use the 32-bit encoding.

**Literal constants (§4.1, p57; §4.2, p58; §4.4.2, pp99-100; §4.6.1, p115; §4.6.2.2.2, p119)**:
- 32-bit literal (code 255): SOP2, SOP1, SOPC, VOP1, VOP2, VOPC, VOP3, VOP3SD, VOP3P, VOPD. Not VOPD3 or VOP3PX2.
  SOPK/SOPP use SIMM16, except S_SETREG_IMM32_B32 (SOPK) whose data is a trailing literal.
- 64-bit literal (code 254): only SOP2/SOP1/SOPC (either source) and VOP1/VOP2/VOPC (SRC0 only); Reserved in VOP3,
  VOP3SD, VOP3P, VOPD, VOPD3. V_FMAAK_F64/V_FMAMK_F64 always carry one. A <=32-bit operand takes its LSBs. An SALU
  instruction may not mix 32- and 64-bit literals.
- 32-bit literal into a 64-bit operand: sign-extended (signed int), zero-extended (unsigned/binary), high half with
  zero low half (F64); packed and <=32-bit ops use it as 32-bit data.
- One literal per instruction (reusable by several operands); it counts toward the 2-scalar-value limit, twice if
  used at two sizes; never with DPP. VOP3+literal is 96 bits, and delivery cannot sustain 3 DWORDs/instruction for
  one wave for long (pp58, 115).

**VOPC opcode composition (Table 107, p306; bases derived from Table 109)**: opcode = type base + compare offset;
V_CMPX (writes EXEC) = V_CMP + 128. Bases: F16 0, F32 16, F64 32, I16 48, U16 56, I32 64, U32 72, I64 80, U64 88;
V_CMP_CLASS_F16/F32/F64 = 125/126/127. Floats use COMPF offsets 1-14, integers COMPI 1-6 (LG is named NE). VOPC
writes VCC or EXEC; in VOP3 the VDST field names the SGPR, not M0 or EXEC (§4.6.1, p115).

## Key Concepts
- **OP**: opcode field; position/width vary (VOP3 10 bits, VOP3P 8 bits, 7 in MI450-A0, §1.1.2, p8).
- **SRC0/1/2 (9-bit) vs VSRC1 (8-bit)**: 9-bit fields take any operand code; VSRCn is VGPR-only.
- **Inline constant**: free codes 128-208 and 240-248; float constants are encoded for the operand size, and BF16
  ops must use OPSEL to pick the upper half (§4.2, p57).
- **DPP marker**: SRC0 = 233 (DPP8), 234 (DPP8FI) or 250 (DPP16); the real SRC0 VGPR is DPP DWORD bits [39:32].
- **OPSEL / OPSEL_HI / NEG_HI**: 16-bit/packed half selects; VOP3PX2 reuses them for matrix types, scale formats and
  reuse hints.
- **CM**: clamp; for V_CMP, signaling compare (§4.6.1, p115). **OMOD**: float only, 0 none, 1 x2, 2 x4, 3 x0.5.
- **SCALE_OFFSET**: scales the SGPR (SMEM) or VGPR (FLAT) offset by the data size.
- **IOFFSET**: 24-bit immediate byte offset (SMEM, VBUFFER, FLAT); signed, but must be non-negative in VBUFFER.
- **Instruction suffix** (p292): B binary, F float, BF bfloat16, U unsigned, I signed, IU either; the first type is
  the result, later ones are inputs (V_CVT_F32_I32 reads I32, writes F32).

## Mental Models
- Think of a 9-bit source as "bit 8 = VGPR": 256+n is vN (plus MSBs); below 256 is scalar/constant space.
- Think of VOP3PX2 as two back-to-back VOP3P pairs: a load-scale op (ENCODING 0xCC3 + SCLOP reads as VOP3P OP 0x35
  SCALE or 0x3A SCALE16, derived) then the WMMA (OP 0x33). Hardware never traps between them (§4.6.12.6.2, p158).
- Use VOPD when two independent wave32 ops can share one literal; use VOPD3 for 3 sources, NEG bits, F64 ops
  (X only) or V_DUAL_BITOP2_B32 (Y only), giving up the literal.
- Think of DPP16/DPP8 as the literal slot spent on a lane swizzle.

## Anti-patterns
- **Code 254 in VOP3/VOP3P/VOPD**: Reserved; use VOP1/VOP2/VOPC SRC0 or the 32-bit extension rules.
- **Literal+DPP, any literal in VOPD3, 64-bit literal in VOPD**: illegal (p291; §4.6.8, p134; §4.6.8.1, p136).
- **Zero in VOP3PX2 load-scale bits [58:50]**: must be 0x100 (VGPR0) or extra stalls occur (BUG MI450/MI430,
  DEGFXMI400-12891, §4.6.12.6.2, p158), despite Table 116's "set to zero".
- **VOP3 encodings of FMAMK/FMAAK/PK_FMAC/SWAP*/V_NOP_POWER**: no such opcode.
- **RSRC not 4-aligned**: VBUFFER/VIMAGE RSRC must be a multiple of 4 in 0-120 (Tables 129, 131).
- **VOPD destination parity**: VDSTY holds bits [7:1] and its LSB is ~VDSTX[0]; one dest even, one odd (§4.6.8, p134).

## Reference Tables

### Table A: formats, sizes, ENCODING, OP field (Table 90, p291, plus field tables)
| Format | Bits | ENCODING | OP field | May be followed by | Ref |
|---|---|---|---|---|---|
| SOP2 | 32 | [31:30]=10 | [29:23] | lit32/lit64 | T91-92, p293 |
| SOPK | 32 | [31:28]=1011 | [27:23] | lit32 for S_SETREG_IMM32_B32 only | T93-94, p295 |
| SOP1 | 32 | [31:23]=10_1111101 | [15:8] | lit32/lit64 | T95-96, p296 |
| SOPC | 32 | [31:23]=10_1111110 | [22:16] | lit32/lit64 | T97-98, p298 |
| SOPP | 32 | [31:23]=10_1111111 | [22:16] | - | T99-100, p299 |
| SMEM | 64 | [31:26]=111101 | [18:13] | - | T101, p301 |
| VOP2 | 32 | [31]=0 | [30:25] | lit32/lit64 or DPP | T103, p302 |
| VOP1 | 32 | [31:25]=0_111111 | [15:9] | lit32/lit64 or DPP | T105, p304 |
| VOPC | 32 | [31:25]=0_111110 | [24:17] | lit32/lit64 or DPP | T108, p307 |
| VOP3 | 64 | [31:26]=110101 | [25:16] | lit32 or DPP | T110, p309 |
| VOP3SD | 64 | [31:26]=110101 | [25:16] | lit32 or DPP | T112, p316 |
| VOP3P | 64 | [31:24]=11001100 | [23:16] | lit32 or DPP | T114, p318 |
| VOP3PX2 | 128 | [31:20]=11001100_0011; WMMA half [31:24]=11001100 | SCLOP [19:16]; WMMA OP=0x33 | - | T116-117, p321 |
| VOPD | 64 | [31:26]=110010 | OPX [25:22], OPY [21:17] | lit32 only | T118, p323 |
| VOPD3 | 96 | [31:24]=11001111 | OPX [23:18], OPY [17:12] | nothing | T121, p325 |
| DPP16 | +32 | SRC0=250 | - | (is the extra DWORD) | T124, p326 |
| DPP8 | +32 | SRC0=233/234 | - | (is the extra DWORD) | T126, p327 |
| VDS | 64 | [31:26]=110110 | [25:18] | - | T127, p329 |
| VBUFFER | 96 | [31:26]=110001 | [21:14] | - | T129, p331 |
| VIMAGE | 96 | [31:26]=110100 | [21:14] | - | T131, p333 |
| VFLAT/VSCRATCH/VGLOBAL | 96 | [31:24]=11101100 / 11101101 / 11101110 | [21:14] (table: [20:13]) | - | T133, p334 |

### Table B: operand codes for SSRC/SRC fields (Tables 91, 103, 110; §4.2, p59)
| Code | Operand | Notes |
|---|---|---|
| 0-105 | SGPR0-SGPR105 | |
| 106 / 107 | VCC_LO / VCC_HI | |
| 108-123 | TTMP0-TTMP15 | trap temporaries (privileged) |
| 124 | NULL | reads 0, writes ignored; as SALU dest nullifies the instruction |
| 125 | M0 | |
| 126 / 127 | EXEC_LO / EXEC_HI | |
| 128 | 0 | inline |
| 129-192 | integers 1..64 | inline; sign-extended for 64-bit sources |
| 193-208 | integers -1..-16 | inline |
| 209-229 | reserved | |
| 230 / 231 | FLAT_SCRATCH_BASE_LO / _HI | |
| 232 | reserved | SOP tables: 232-234 reserved |
| 233 / 234 | DPP8 / DPP8FI | VALU SRC0 only (FI = fetch inactive lanes) |
| 235 / 236 | SHARED_BASE / SHARED_LIMIT | memory aperture |
| 237-239 | reserved | |
| 240-247 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0 | inline float |
| 248 | 1/(2*PI) | half 0x3118, single 0x3e22f983, double 0x3fc45f306dc9c882 |
| 249 | reserved | |
| 250 | DPP16 | VALU SRC0 only |
| 251-252 | reserved | |
| 253 | SCC | {31'b0, SCC} |
| 254 | 64-bit literal | SOP2/1/C, VOP1/2/C only; Reserved in VOP3, VOP3SD, VOP3P, VOPD, VOPD3 |
| 255 | 32-bit literal | |
| 256-511 | VGPR0-VGPR255 | 9-bit fields only; plus MODE MSBs |

### Scalar layouts (Tables 91-99, pp293-299)
| Format | Fields, high to low |
|---|---|
| SOP2 | ENC[31:30] OP[29:23] SDST[22:16] SSRC1[15:8] SSRC0[7:0] |
| SOPK | ENC[31:28] OP[27:23] SDST[22:16] SIMM16[15:0]; SDST is also source 1 (S_ADDK_CO_I32 S0,1: S0=S0+1) |
| SOP1 | ENC[31:23] SDST[22:16] OP[15:8] SSRC0[7:0] |
| SOPC | ENC[31:23] OP[22:16] SSRC1[15:8] SSRC0[7:0]; result in SCC |
| SOPP | ENC[31:23] OP[22:16] SIMM16[15:0] |

### SMEM (Table 101, p301)
| Field | Bits | Meaning |
|---|---|---|
| SBASE | [5:0] | SGPR pair (address) or quad (V#); SGPR-number LSB omitted |
| SDATA | [12:6] | SGPR for return data |
| OP / NV | [18:13] / [20] | opcode / non-volatile |
| SCOPE / TH | [22:21] / [24:23] | cache scope / temporal hint |
| ENCODING | [31:26] | 111101 |
| IOFFSET | [55:32] | signed 24-bit byte offset; ignored for cache invalidates |
| SCALE_OFFSET | [56] | scale SOFFSET by data size (diagram: "SO" at bit 19, see notes) |
| SOFFSET | [63:57] | SGPR unsigned byte offset; NULL disables |

### VOP2 / VOP1 / VOPC (Tables 103, 105, 108, pp302-307)
| Format | Fields, high to low |
|---|---|
| VOP2 | ENC[31]=0 OP[30:25] VDST[24:17] VSRC1[16:9] SRC0[8:0]; also "accumulate" ops where src2 = VDST (V_FMAC_*) |
| VOP1 | ENC[31:25] VDST[24:17] (bit 16 reserved per diagram) OP[15:9] SRC0[8:0] |
| VOPC | ENC[31:25] OP[24:17] VSRC1[16:9] SRC0[8:0]; dest VCC or EXEC |

### VOP3 / VOP3SD (Tables 110, 112, pp309-317)
| Field | Bits | Meaning |
|---|---|---|
| VDST | [7:0] | dest VGPR (SGPR for V_CMP, V_READLANE) |
| ABS (VOP3) | [10:8] | [8] src0, [9] src1, [10] src2; float only, applied before NEG |
| OPSEL (VOP3) | [14:11] | 16-bit half: [11] src0, [12] src1, [13] src2, [14] dest; 1 = high |
| SDST (VOP3SD) | [14:8] | scalar dest; NULL allowed; not M0/EXEC |
| CM | [15] | clamp (V_CMP: signaling) |
| OP / ENCODING | [25:16] / [31:26]=110101 | |
| SRC0 / SRC1 / SRC2 | [40:32] / [49:41] / [58:50] | 254 reserved, 255 = 32-bit literal |
| OMOD | [60:59] | 0 none, 1 x2, 2 x4, 3 x0.5 |
| NEG | [63:61] | [61] src0, [62] src1, [63] src2 |

VOP3SD only: V_ADD/SUB/SUBREV_CO_CI_U32 (288-290), V_DIV_SCALE_F32/F64 (764/765), V_MAD_CO_U64_U32/I64_I32
(766/767), V_ADD/SUB/SUBREV_CO_U32 (768-770); never V_CMP (§4.6.1, p115).

### VOP3P (Table 114, pp318-319)
| Field | Bits | Meaning |
|---|---|---|
| VDST | [7:0] | dest VGPR (WMMA: base of a VGPR block) |
| NEG_HI | [10:8] | negate high 16 bits of src0/1/2 |
| OPSEL | [13:11] | half feeding the low result: [11] src0, [12] src1, [13] src2 |
| OPSEL_HI2 | [14] | OPSEL_HI[2] (src2) |
| CM | [15] | clamp |
| OP / ENCODING | [23:16] / [31:24]=11001100 | |
| SRC0/1/2 | [40:32] / [49:41] / [58:50] | 254 reserved |
| OPSEL_HI[1:0] | [60:59] | half feeding the high result: [59] src0, [60] src1 |
| NEG | [63:61] | negate low 16 bits of src0/1/2 |

### VOP3PX2 (Tables 116-117, pp321-322): V_WMMA_SCALE{,16}_F32_16X16X128_F8F6F4
| Half | Field | Bits | Meaning |
|---|---|---|---|
| load-scale [63:0] | SCL_NEG_HI | [10:8] | [9:8] B-scale format 0=E8M0, 1=E5M3, 2=E4M3; [10]=0 |
| | SCL_OPSEL | [13:11] | [13] reuse A, [12]=0, [11] A-scale select |
| | SCL_OPSEL_HI[2] / SCL_CM | [14] / [15] | reuse B / 0 |
| | SCLOP | [19:16] | 0101 SCALE (32 values per scale), 1010 SCALE16 (16 per scale) |
| | ENCODING | [31:20] | 11001100_0011 |
| | SCL_SRC0 / SCL_SRC1 | [40:32] / [49:41] | A / B scale: VGPR, SGPR or inline 0; VGPR-MSB ignored |
| | SCL_OPSEL_HI[1:0] | [60:59] | [59] B-scale select, [60]=0 |
| | SCL_NEG | [63:61] | [62:61] A-scale format (as above), [63]=0 |
| WMMA (bits relative to 64) | VDST / SRC0 / SRC1 / SRC2 | [7:0] / [40:32] / [49:41] / [58:50] | D / A / B / C |
| | NEG_HI | [10:8] | [10] abs(C); [9:8]=0 |
| | OPSEL | [13:11] | A-matrix data type |
| | OPSEL_HI2 / OPSEL_HI | [14] / [60:59] | B-matrix data type bit 2 / bits [1:0] |
| | CM / OP / ENCODING | [15]=0 / [23:16]=0x33 / [31:24]=11001100 | both ops use 0x33; SCLOP distinguishes |
| | NEG | [63:61] | [63] negate C; [62:61]=0 |

### VOPD (Table 118, p323) and VOPD3 (Table 121, pp324-325)
| VOPD field | Bits | VOPD3 field | Bits |
|---|---|---|---|
| SRCX0 | [8:0] | SRCX0 | [8:0] |
| VSRCX1 | [16:9] | reserved | [11:9] |
| OPY | [21:17] | OPY | [17:12] |
| OPX | [25:22] | OPX | [23:18] |
| ENCODING | [31:26]=110010 | ENCODING | [31:24]=11001111 |
| SRCY0 | [40:32] | SRCY0 | [40:32] |
| VSRCY1 | [48:41] | NEGX / NEGY | [43:41] / [46:44] (src0,1,2) |
| VDSTY | [55:49] (bits [7:1]; LSB = ~VDSTX[0]) | VSRCX1 / VSRCX2 | [55:48] / [63:56] |
| VDSTX | [63:56] | VDSTX / VSRCY1 / VSRCY2 / VDSTY | [71:64] / [79:72] / [87:80] / [95:88] |

### DPP16 (Table 124, pp326-327) and DPP8 (Table 126, pp327-328): DWORD after VOP1/VOP2/VOPC/VOP3/VOP3P
| DPP16 field | Bits | Meaning |
|---|---|---|
| SRC0 | [39:32] | real SRC0 VGPR |
| DPP_CTRL | [48:40] | next table |
| FI | [50] | 1 = read inactive lanes too; 0 = they read 0 |
| BC | [51] | bounds control: 1 = write even if source lane out of range |
| SRC0_NEG / SRC0_ABS / SRC1_NEG / SRC1_ABS | [52] / [53] / [54] / [55] | |
| BANK_MASK | [59:56] | write mask; bit k=0 disables lanes 4k..4k+3 of each 16-lane row |
| ROW_MASK | [63:60] | write mask; [60] lanes 0-15, [61] lanes 16-31, [63:62] wave64 only |

DPP8: SRC0 [39:32]; LANE_SELi = [42+3i:40+3i], i = 0..7 (LANE_SEL7 [63:61]): the lane of each 8-lane group that
output lane i reads.

### DPP_CTRL (Table 125, p327)
| Name | Hex | Function |
|---|---|---|
| DPP_QUAD_PERM | 000-0FF | lane n reads (n&0x3c) + ctrl[2(n%4)+1 : 2(n%4)] |
| DPP_UNUSED | 100 | reserved |
| DPP_ROW_SL / DPP_ROW_SR | 101-10F / 111-11F | row shift left / right by 1-15; out-of-row uses BC |
| DPP_ROW_RR | 121-12F | row rotate right by 1-15 |
| DPP_ROW_MIRROR / DPP_ROW_HALF_MIRROR | 140 / 141 | lane n reads 15-(n&0xf) / 7-(n&7) |
| DPP_ROW_SHARE | 150-15F | all lanes of a row read lane (n&0x30) + ctrl[3:0] |
| DPP_ROW_XMASK | 160-16F | lane n reads (n&0x30) + ((n&0xf) ^ ctrl[3:0]) |

### Compare offsets (Table 107, p306)
COMPF: F 0, LT 1, EQ 2, LE 3, GT 4, LG 5, GE 6, O 7, U 8, NGE 9, NLG 10, NGT 11, NLE 12, NEQ 13, NLT 14, TRU 15.
COMPI: F 0, LT 1, EQ 2, LE 3, GT 4, LG (mnemonic NE) 5, GE 6, TRU 7.

### VDS (Table 127, p329)
| Field | Bits | Meaning |
|---|---|---|
| OFFSET0 / OFFSET1 | [7:0] / [15:8] | first / second offset; some opcodes concatenate them into 16 bits |
| OP / ENCODING | [25:18] / [31:26]=110110 | |
| ADDR / DATA0 / DATA1 / VDST | [39:32] / [47:40] / [55:48] / [63:56] | address, data, return VGPRs |

### VBUFFER (Table 129, p331) and VIMAGE (Table 131, p333)
| Field | VBUFFER | VIMAGE | Meaning |
|---|---|---|---|
| SOFFSET | [6:0] | - | SGPR byte offset or NULL |
| DIM / R128 / D16 / A16 | - | [2:0] / [4] / [5] / [6] | T# type bits [3:1] / 1 = 128-bit T# / 16-bit data / 16-bit address |
| NV | [7] | [7] | non-volatile |
| OP | [21:14] | [21:14] | opcode |
| TFE | [22] | [55] | texture-fault enable |
| DMASK | - | [25:22] | component mask, 1-4 consecutive data VGPRs |
| ENCODING | [31:26]=110001 | [31:26]=110100 | |
| VDATA | [39:32] | [39:32] | first data VGPR |
| RSRC | [49:41] | [49:41] | V#/T# base: 4 or 8 SGPRs, multiple of 4, 0-120 |
| SCOPE / TH | [51:50] / [54:52] | [51:50] / [54:52] | |
| FORMAT | [61:55] | - | memory data format |
| OFFEN / IDXEN | [62] / [63] | - | use offset / index VGPR (index first if both) |
| VADDR | [71:64] | VADDR4 [63:56], VADDR0-3 [71:64]/[79:72]/[87:80]/[95:88] | address VGPRs |
| IOFFSET | [95:72] | - | 24-bit byte offset, non-negative |

VIMAGE carries only TENSOR_LOAD_TO_LDS (196) and TENSOR_STORE_FROM_LDS (197) (Table 132); see ch04h.

### VFLAT / VGLOBAL / VSCRATCH (Table 133, pp334-335)
| Field | Bits | Meaning |
|---|---|---|
| SADDR | [6:0] | NULL = unused. FLAT: non-NULL = GVS addressing. GLOBAL: SGPR base + VGPR 32-bit offset. SCRATCH: SGPR address instead of VGPR |
| NV | [7] | non-volatile |
| OP | [21:14] (diagram, llvm-mc; table: [20:13]) | opcode |
| ENCODING | [31:24] | FLAT 11101100, SCRATCH 11101101, GLOBAL 11101110 |
| VDST | [39:32] | return-data VGPR |
| SCALE_OFFSET / SVE | [48] / [49] | scale offset GPR by data size / scratch: VGPR supplies an offset |
| SCOPE / TH | [51:50] / [54:52] | |
| VSRC | [62:55] | store-data VGPR |
| VADDR | [71:64] | 64-bit address (ADDR=LSBs, ADDR+1=MSBs), or 32-bit signed offset for GLOBAL/SCRATCH with non-NULL SADDR |
| IOFFSET | [95:72] | signed 24-bit byte offset |

## Code Examples
Encodings from `llvm-mc --mcpu=gfx1250 --show-encoding` (LLVM 24.0.0git), not from the guide:
```
v_add_f32_e32 v0, v1, v2      ; [0x01,0x05,0x00,0x06]            VOP2 OP=3
v_add_f32_e64 v0, v1, v2      ; [0x00,0x00,0x03,0xd5,...]        VOP3 OP=259 (256+3)
v_mov_b64_e32 v[0:1], 0x123456789abc ; [0xfe,0x3a,0x00,0x7e,+8 bytes] SRC0=254 (lit64)
v_cmpx_lt_f32_e32 v1, v2      ; [0x01,0x05,0x22,0x7d]            VOPC OP=145 (17+128)
s_load_b32 s4, s[0:1], s2 offset:0x10 scale_offset ; [...,0x10,0x00,0x00,0x05] bit 56 set
global_load_b32 v0, v1, s[0:1] offset:16 ; [0x00,0x00,0x05,0xee,...] OP=20 at [21:14]
```

## Key Takeaways
- Identify the format from DWORD0's top bits (Table A); VOP3/VOP3SD share 110101; VOP3PX2 starts with VOP3P's 0xCC.
- Source codes: 255 lit32, 254 lit64 (32-bit SALU/VALU formats only), 233/234/250 DPP, 256+ VGPR (+MSBs).
- VOP3 opcode = VOPC n, VOP2 n+256, VOP1 n+384; native ops from 512.
- One literal or one DPP DWORD, never both; VOPD3 and VOP3PX2 take neither.
- Hand-encoding FLAT/SMEM: use OP [21:14] and SCALE_OFFSET [56] (diagrams and llvm-mc agree).

## Connects To
- ch11b-opcode-index.md (every opcode); ch04a (§4.1-4.2 literals/inline constants, SCOPE/TH/NV);
  ch04c (SOPK/SOPP, SMEM addressing); ch04d (VOP3/VOP3P modifiers, VOPD rules, DPP, operand limits);
  ch04e (WMMA types in OPSEL/NEG, VOP3PX2 scales); ch04f/ch04g/ch04h (VDS, VBUFFER, FLAT, TDM use);
  ch03 (MODE VGPR-MSB, 1024 VGPRs).

## Source notes
- SOPK Table 93 swaps SDST 124 = M0 / 125 = NULL; all other tables and §4.2 say 124 NULL, 125 M0, and llvm-mc
  encodes `s_movk_i32 m0` with SDST 125.
- SMEM diagram (p301) shows SO at bit 19 and bit 56 grey; Table 101 says SCALE_OFFSET [56]; llvm-mc sets bit 56.
- FLAT Table 133 says OP [20:13]; diagram and llvm-mc use [21:14]. It also says SADDR "NULL or 0x7f" disables:
  NULL is 0x7c (llvm-mc `off`), 0x7f is EXEC_HI.
- VBUFFER/VIMAGE OP text "(combined bits 53 with 18-16...)" is stale; OP is a contiguous [21:14]. VIMAGE VADDR4 is
  printed [56:63] (= [63:56]). §11.7 mentions a "SEG field" that does not exist; the ENCODING byte differs.
- VOPD3 Table 121 copies VOPD's "VDSTY excluding LSB" though the field is 8 bits and §4.6.8.1 lifts bank limits;
  llvm-mc encodes the full VGPR number.
- VOP3PX2: Table 116's "unlisted bits zero" conflicts with the [58:50] = 0x100 BUG (p158); llvm-mc 24 emits 0x080
  there. Table 116 names only the 16X16X128_F8F6F4 ops; §4.6.12 (p146) adds V_WMMA_SCALE{,16}_F32_32X16X128_F4
  (B0-only), which llvm-mc encodes with the same SCLOP values and WMMA OP 136.
- Table 107 lists F/TRU, but Table 109 has no V_CMP_F_*/V_CMP_T*_* opcodes.
- §4.6.1's no-VOP3 list omits V_NOP_POWER (also missing from Table 111).
- DPP16 mask text uses DWORD-relative bits (24-31) and wave64 lanes (gfx1250 is wave32-only); the asterisks on
  DPP_CTRL names have no footnote. SOP1's description says "two inputs"; the suffix list repeats "U".
- llvm-mc check: all 1,622 entries of the opcode tables (plus VOPD/VOPD3, DPP16/DPP8 and VOP3PX2 samples) were
  assembled or disassembled and match the guide's numbers. Not in llvm for gfx1250: the 9 MI430-only VOP3P ops,
  V_NOP_POWER, S_SINGLEUSE_VDST, and VOP3 V_READFIRSTLANE_B32 (386).
