# Chapter 4, part C: Scalar ALU and Scalar Memory (4.4-4.5)
*Guide sections 4.4-4.5.6, printed pp 98-113 (PDF 107-122).*

## Core Idea
The SALU does wave-uniform work: 32-bit integer and float arithmetic, 32/64-bit bitwise ops, compares into SCC,
EXEC manipulation, and PC arithmetic. Operand fields are 7-bit destinations (codes 0-127) and 8-bit sources
(0-255), and an instruction can carry one 32-bit or 64-bit literal. SMEM loads 1-16 DWORDs into SGPRs through
the constant cache ("Kcache"). Loads can return out of order, so the only sound wait is `S_WAIT_KMCNT 0`.
Scalar prefetch ops warm the I$ or Kcache without using KMcnt.

## Frameworks Introduced
- **SALU operand space (§4.4.2, p99)**: codes 0-127 work as source or destination; 128-255 are source only
  (inline constants, aperture constants, SCC, literals). A NULL destination (124) nullifies the SALU instruction.
  If the destination SGPR is out of range, nothing is written and SCC is not updated (p100).
- **Literal rule (§4.4.2, p99-100)**: one 32-bit (code 255) or 64-bit (code 254) literal follows the instruction.
  It is allowed in every SALU format except SOPP and SOPK. The exception is S_SETREG_IMM32_B32, which carries a literal.
  §4.2 (p58) adds two rules. In SALU the 64-bit literal may be in either source (VALU: SRC0 only). One SALU
  instruction must not mix a 32-bit and a 64-bit literal. A 64-bit literal feeding a <=32-bit operand uses its LSBs.
- **64-bit SGPR alignment (§4.4.2, p100)**: 64-bit SGPR operands must be even-aligned (s[2:3] or s[8:9], not s[11:12]).
  S_MOVREL*_B64 indices must also be even (p103).
- **SCC semantics (§4.4.3, p100)**: compares give 1 = true. Unsigned add/sub give carry/borrow out. Signed add/sub give
  overflow. Bitwise ops give result != 0. The guide says future ops should not set SCC unless the compiler needs it.
- **SALU latency classes (§4.4.4 p100-101, §4.4.8 p104)**: integer ops take 2 cycles and float ops take 4.
  S_ADD_U64 and S_SUB_U64 take 2 cycles, S_MUL_U64 takes 5. The SALU forwards and stalls to stay correct. Use
  S_DELAY_ALU between an SALU float op and its dependent SALU op to avoid the stall.
- **GETREG/SETREG immediate (§4.4.9, p105)**: `SIMM16 = { Size[4:0], Offset[4:0], hwRegId[5:0] }`, where
  Offset is 0..31 and Size is 1..32. Write whole fields only. MODE.FP_ROUND and FP_DENORM bits are the only bits
  you may set one at a time. Never partially write STATE_PRIV.NAMED_BARRIER_ID or XNACK_STATE_PRIV.FXPTR.
- **SMEM address (§4.5.1.1, p107-108)**: ADDR = base + IOFFSET + (M0 | SGPR | 0) * ScaleFactor. Every
  component is aligned to the data size. SCALE_OFFSET multiplies the offset register by the load size, on
  non-buffer S_LOAD only.
- **KMcnt accounting (§4.5.2, p109-110)**: +1 per single-DWORD fetch or cache invalidate, +2 per fetch of
  2 or more DWORDs, and the same amount is subtracted on completion. Returns can be out of order, and a load that
  crosses two cache lines can return its halves at different times. Use only `S_WAIT_KMCNT 0`.
- **Range-check model (§4.5.4.1, p110-111)**: an out-of-range address on S_BUFFER loads returns zero per DWORD.
  An out-of-range source SGPR reads as zero. An out-of-range destination writes nothing. A fatal error raises
  MEMVIOL and nullifies the load (§4.5.5, p111).
- **Prefetch (§4.5.6, p112-113)**: fire-and-forget into the I$ or constant cache. Units are 128B chunks (1-32
  chunks) and addresses are forced to 128B alignment. The op is skipped when MODE.SCALAR_PREFETCH_EN == 0.

## Key Concepts
- **SIMM16**: signed 16-bit immediate in SOPK/SOPP. S_MOVK/S_CMOVK/S_MULK sign-extend it (p101-102).
- **NULL (124)**: reads 0 and ignores writes. As an SALU destination it nullifies the op. As an SMEM destination
  it gives "prefetch data with acknowledge" (p107).
- **Aperture constants**: SHARED_BASE/SHARED_LIMIT/FLAT_SCRATCH_BASE_LO/HI (codes 235/236/230/231) are 64-bit
  values readable by SALU and VALU (§4.4.10, p105).
- **SBASE / SDATA / IOFFSET / SOFFSET**: the SMEM base SGPR pair (or V# quad), the destination SGPR, a signed
  24-bit immediate, and an SGPR/M0 unsigned offset (the length in prefetches) (Table 46, p106).
- **KMcnt**: the counter for SMEM loads and S_DCACHE_INV. Prefetches and ATC probes do not use it (p109-112).
- **Group**: consecutive SMEM instructions, ended by any non-SMEM op. Other waves may interleave (§4.5.3, p110).
- **MEMVIOL**: fatal SMEM error such as misalignment or a hole crossing. The op is nullified, TRAPSTS.MEMVIOL is
  set, and it traps if traps are enabled (p111).
- **MODE.SCALAR_PREFETCH_EN**: gates all scalar prefetches. With "prefetch on first wave" only the first wave per
  WGP has it set (p112).

## Mental Models
- Think of SCC as a 1-bit side result. Most integer and bitwise ops overwrite it, so set it immediately before
  the S_CSELECT or S_CBRANCH that consumes it.
- Think of SMEM as an unordered mailbox. Issue the loads back-to-back, then `S_WAIT_KMCNT 0` once before the first use.
- Use SCALE_OFFSET when the offset SGPR is an element index for a plain S_LOAD. It saves an S_LSHL, but it does
  not apply to S_BUFFER_LOAD or prefetches (p108).
- Use S_LOAD (not S_BUFFER_LOAD) when the combined offset can be negative. MI400 allows a negative
  (IOFFSET + offset) for S_LOAD; GFX12 did not (p107-108).
- Think of SALU float ops as VALU float ops without input or output modifiers. They round and handle denormals
  per MODE and raise the same exceptions (§4.4.8, p103-104).

## Anti-patterns
- `S_WAIT_KMCNT N` with N > 0 to wait for "all but the last load". Returns are out of order and multi-DWORD loads
  count 2, so this is unsound (p110).
- An odd SDATA for a 2-DWORD load, or a non-multiple-of-4 SDATA for 3+ DWORDs. This can return invalid data
  (§4.5.4, p110).
- Putting S_DCACHE_INV in a clause or with other SMEM ops. INV must be alone in its group and is not allowed in
  a clause (§4.5.3, p110).
- A negative IOFFSET on S_BUFFER_LOAD. It raises MEMVIOL ("illegal and undefined") (p106, p108).
- Reading FLAT_SCRATCH_BASE_HI as a 32-bit operand. The behavior is undefined; read the full 64-bit value via
  _LO in a 64-bit operand slot (p106).
- Partially writing a hardware register field with S_SETREG (p105).
- Expecting S_BUFFER_PREFETCH_DATA to bounds-check. It does not, and a negative IOFFSET silently drops the request (p113).
- Relying on prefetch being harmless on unmapped pages. Translation failures reach the host through UTC and may
  terminate the process (p112).

## Reference Tables

**SALU formats (§4.4.1, p98; bit fields from the format diagram)**

| Format | Encoding bits | Fields (MSB to LSB) | Use |
|---|---|---|---|
| SOP2 | [31:30]=10 | OP[29:23], SDST[22:16], SSRC1[15:8], SSRC0[7:0] | 2 inputs |
| SOPK | [31:28]=1011 | OP[27:23], SDST[22:16], SIMM16[15:0] | 1 signed 16-bit constant input |
| SOP1 | [31:23]=10_1111101 | SDST[22:16], OP[15:8], SSRC0[7:0] | 1 input |
| SOPC | [31:23]=10_1111110 | OP[22:16], SSRC1[15:8], SSRC0[7:0] | compare into SCC |
| SOPP | [31:23]=10_1111111 | OP[22:16], SIMM16[15:0] | program control |

**Table 40. Scalar Operands (§4.4.2, p99)** (SDST is 7 bits = codes 0-127; sources are 8 bits)

| Code | Operand | Notes |
|---|---|---|
| 0-105 | SGPR0..105 | one DWORD each |
| 106 / 107 | VCC_LO / VCC_HI | VCC[31:0] / VCC[63:32] |
| 108-123 | TTMP0..15 | trap temporaries (privileged) |
| 124 | NULL | reads 0, writes ignored; as SALU dest nullifies the instruction |
| 125 | M0 | |
| 126 / 127 | EXEC_LO / EXEC_HI | |
| 128 | 0 | integer inline |
| 129-192 | 1..64 | integer inline |
| 193-208 | -1..-16 | integer inline |
| 209-229 | reserved | |
| 230 / 231 | FLAT_SCRATCH_BASE_LO / _HI | aperture |
| 232-234 | reserved | (VALU uses 233/234 for DPP8/DPP8FI) |
| 235 / 236 | SHARED_BASE / SHARED_LIMIT | aperture |
| 237-239 | reserved | |
| 240-248 | 0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0, 1/(2*PI) | float inline; usable in F16/F32/F64 math; BF16 must use OPSEL to take the upper 16 bits; no support for floats <= 8 bits; in non-float ops the value is the float's hex pattern as an integer |
| 249-252 | reserved | |
| 253 | SCC | {31'b0, SCC} |
| 254 | Literal constant64 | 64-bit constant from the instruction stream |
| 255 | Literal constant32 | 32-bit constant from the instruction stream |

1/(2*PI) = 0.15915494: half 0x3118, single 0x3e22f983, double 0x3fc45f306dc9c882 (p99).

**SALU integer, conditional, compare and bitwise ops (Tables 41-44, §4.4.4-4.4.7, p100-103)** (D!=0 means SCC = result != 0)

| Instructions | Fmt | SCC | Operation |
|---|---|---|---|
| S_ADD_CO_I32, S_SUB_CO_I32 / S_ADD_CO_U32, S_SUB_CO_U32 | SOP2 | overflow / carry | D = S0 +/- S1 |
| S_ADD_CO_CI_U32, S_SUB_CO_CI_U32 | SOP2 | carry | D = S0 + S1 + SCC / S0 - S1 - SCC |
| S_ADD_U64, S_SUB_U64 / S_MUL_U64 | SOP2 | No | 64-bit; 2 cycles / 5 cycles |
| S_MUL_I32 / S_MUL_HI_{I32,U32} | SOP2 | No | low 32 bits (also for unsigned) / high 32 bits |
| S_ADDK_I32 / S_MULK_I32 | SOPK | overflow / No | D = D + SIMM16 / D = D * signext(SIMM16) |
| S_ADD_LSH{1,2,3,4}_U32 | SOP2 | D!=0 | D = S0 + (S1 << {1,2,3,4}) |
| S_ABSDIFF_I32, S_ABS_I32 | SOP2/SOP1 | D!=0 | abs(S0 - S1), abs(S0) |
| S_MIN_{I32,U32} / S_MAX_{I32,U32} | SOP2 | S0<S1 / S0>=S1 | min / max |
| S_SEXT_I32_{I8,I16} | SOP1 | No | sign-extend byte / half |
| S_PACK_{LL,LH,HL,HH}_B32_B16 | SOP2 | No | {S1 half, S0 half}: LL {S1[15:0],S0[15:0]}, LH {S1[31:16],S0[15:0]}, HL {S1[15:0],S0[31:16]}, HH {S1[31:16],S0[31:16]} |
| S_CSELECT_{B32,B64} / S_CMOV_{B32,B64} / S_CMOVK_I32 | SOP2/SOP1/SOPK | No | D = SCC ? S0 : S1 / if SCC D = S0 / if SCC D = signext(SIMM16) |
| S_CMP_{EQ,LG,GT,GE,LE,LT}_{I32,U32}; S_CMP_{EQ,LG}_U64 | SOPC | test | SCC = S0 cond S1 (64-bit: EQ/LG only) |
| S_BITCMP0 / S_BITCMP1_{B32,B64} | SOPC | test | SCC = !S0[S1] / S0[S1] |
| S_MOV_{B32,B64}, S_MOVK_I32 | SOP1/SOPK | No | D = S0 / signext(SIMM16) |
| S_{AND,OR,XOR,NAND,NOR,XNOR,AND_NOT1,OR_NOT1}_{B32,B64}, S_NOT | SOP2/SOP1 | D!=0 | bitwise (NOT1 inverts S1) |
| S_LSHL, S_LSHR_{B32,B64}, S_ASHR_{I32,I64} | SOP2 | D!=0 | shift by S1[4:0] ([5:0] for 64-bit) |
| S_BFM_{B32,B64} | SOP2 | No | D = ((1 << S0[4:0]) - 1) << S1[4:0] ([5:0] for B64) |
| S_BFE_{U32,I32,U64,I64} | SOP2 | D!=0 | S0 data; S1[22:16] width; S1[4:0] (32-bit) or S1[5:0] (64-bit) offset; I forms sign-extend |
| S_WQM / S_QUADMASK_{B32,B64} | SOP1 | D!=0 | quad nibble = 1111 if any bit set / D[n] = (S0[4n+3:4n] != 0) |
| S_BITREPLICATE_B64_B32 | SOP1 | No | doubles every bit; two of them expand a quad mask to a thread mask |
| S_BREV, S_BCNT0_I32, S_BCNT1_I32 (_B32/_B64) | SOP1 | No / D!=0 | bit reverse / count 0s / count 1s |
| S_CTZ_I32, S_CLZ_I32, S_CLS_I32 (_B32/_B64) | SOP1 | No | first 1 from LSB / zeros from MSB / leading sign bits; -1 if none (CLS = V_FFBH_I32) |
| S_BITSET0 / S_BITSET1_{B32,B64} | SOP1 | No | D[S0[4:0]] (or [5:0]) = 0 / 1 |
| S_{AND,OR,XOR,AND_NOT0,AND_NOT1,OR_NOT0,OR_NOT1,NAND,NOR,XNOR}_SAVEEXEC_{B32,B64} | SOP1 | EXEC!=0 | D = EXEC; EXEC = S0 op EXEC (NOT1 inverts EXEC, NOT0 inverts S0) |
| S_AND_NOT{0,1}_WREXEC_B{32,64} | SOP1 | D!=0 | EXEC = D = ~S0 & EXEC (NOT0) / S0 & ~EXEC (NOT1); D != EXEC |
| S_MOVRELS / S_MOVRELD_{B32,B64} | SOP1 | No | D = SGPR[S0+M0] / SGPR[D+M0] = S0; M0 unsigned; even for B64 |

**SALU floating point (§4.4.8, p103-104)**: no operand modifiers. Only the S_CMP ops set SCC. F16 ops use bits
[15:0] and zero the destination's [31:16].
- F32: S_{ADD,SUB,MIN_NUM,MAX_NUM,MINIMUM,MAXIMUM,MUL,FMAC,CEIL,FLOOR,TRUNC,RNDNE,FMAAK,FMAMK}_F32.
- F16: the same set except FMAAK/FMAMK.
- Compares: S_CMP_{LT,EQ,LE,GT,LG,GE,O,U,NGE,NLG,NGT,NLE,NEQ,NLT}_{F32,F16}.
- Converts: S_CVT_{F32_I32,F32_U32,I32_F32,U32_F32,F16_F32,PK_RTZ_F16_F32,F32_F16}, plus S_CVT_HI_F32_F16, which
  converts the upper half and has no VALU twin.

**Table 45. State access (§4.4.9, p104-105)**

| Instruction | Fmt | Operation |
|---|---|---|
| S_GETREG_B32 | SOPK | hardware register field -> LSBs of SDST |
| S_SETREG_B32 | SOPK | LSBs of SDST (used as source) -> hardware register field |
| S_SETREG_IMM32_B32 | SOPK + literal | as S_SETREG with 32-bit literal data (64-bit instruction) |
| S_GETREG_REGRD_B32 | SOPK | hardware use only |

**Address map (§4.4.10, p105)**

| Segment | Base | Limit |
|---|---|---|
| Seg1 | 0xFF00_0000_0000_0000 | 0xFFFF_FFFF_FFFF_FFFF |
| Hole | 0x0100_0000_0000_0000 | 0xFEFF_FFFF_FFFF_FFFF |
| Seg0 | 0x0000_0000_0000_0000 | 0x01FF_FFFF_FFFF_FFFF (as printed; see Source notes) |

**Table 46. SMEM fields (§4.5.1, p106-107; bit positions from Table 101, §11.2.1, p301)**

| Field | Bits | Description |
|---|---|---|
| SBASE | [5:0] | SGPR pair (LSB implied 0) base address, or 4-aligned SGPR quad holding the V#; buffer ops use only base, stride, num_records |
| SDATA | [12:6] | destination SGPR; 2 DWORDs: even; 3+ DWORDs: multiple of 4; SGPR, VCC or NULL; not EXEC or M0 |
| OP | [18:13] | Table 47 |
| NV | [20] | non-volatile access |
| SCOPE | [22:21] | memory scope |
| TH | [24:23] | temporal hint |
| ENCODING | [31:26] | 'b111101 |
| IOFFSET | [55:32] | signed 24-bit byte offset; negative only for S_LOAD |
| SCALE_OFFSET (SO) | [56] | scale the offset SGPR by data size; non-buffer loads only |
| SOFFSET | [63:57] | SGPR/M0 unsigned byte offset; NULL = 0 |

**Table 47. SMEM opcodes (§4.5.1, p107)**

| # | Name | # | Name |
|---|---|---|---|
| 0 | S_LOAD_B32 | 19 | S_BUFFER_LOAD_B256 |
| 1 | S_LOAD_B64 | 20 | S_BUFFER_LOAD_B512 |
| 2 | S_LOAD_B128 | 21 | S_BUFFER_LOAD_B96 |
| 3 | S_LOAD_B256 | 24 | S_BUFFER_LOAD_I8 |
| 4 | S_LOAD_B512 | 25 | S_BUFFER_LOAD_U8 |
| 5 | S_LOAD_B96 | 26 | S_BUFFER_LOAD_I16 |
| 8 | S_LOAD_I8 | 27 | S_BUFFER_LOAD_U16 |
| 9 | S_LOAD_U8 | 33 | S_DCACHE_INV |
| 10 | S_LOAD_I16 | 36 | S_PREFETCH_INST |
| 11 | S_LOAD_U16 | 37 | S_PREFETCH_INST_PC_REL |
| 16 | S_BUFFER_LOAD_B32 | 38 | S_PREFETCH_DATA |
| 17 | S_BUFFER_LOAD_B64 | 39 | S_BUFFER_PREFETCH_DATA |
| 18 | S_BUFFER_LOAD_B128 | 40 | S_PREFETCH_DATA_PC_REL |

The 8- and 16-bit loads zero-extend (U) or sign-extend (I) to 32 bits. 16-bit loads must be 16-bit aligned (§4.5.1.3, p109).

**Address checks (§4.5.4.1, p110-111)**

| Condition | Result |
|---|---|
| Buffer address out of range: offset >= ((stride==0 ? 1 : stride) * num_records), offset = IOFFSET + {M0 or SGPR} | out-of-range DWORDs return 0; in-range DWORDs of a partial request return data |
| Source SGPR partly or fully out of range | value 0 used |
| Destination SGPR partly or fully out of range | nothing written |
| SBASE out of range | SGPR0 used (§4.5.4, p110) |
| S_LOAD/S_BUFFER_LOAD: OFFSET or multi-DWORD crosses from ADDR[63:47] all-zeros to other | returns 0, MEMVIOL |
| Multi-DWORD crosses from ADDR[63:47] all-ones to other | returns 0, MEMVIOL |
| OFFSET crosses from ADDR[63:47] all-ones to other | fetches the wrapped address, no MEMVIOL (may page-fault / XNACK error) |
| S_BUFFER_PREFETCH: OFFSET makes ADDR[63:47] mixed | request dropped (prefetch never MEMVIOLs) |

Forced alignment: DWORD-or-larger loads align to 4 bytes, 16-bit loads to 2 bytes, byte loads not at all. The base is
always DWORD-aligned (p110). S_BUFFER ops do not detect a T# used in place of a V# (§4.5.4.2, p111).

**Scalar prefetch (§4.5.6, p112-113)**: length = SOFFSET (SGPR/M0, NULL = 0) + SDATA (immediate). The sum is taken
mod 32 (0-31) and means 1-32 chunks of 128B. The two LSBs of every address component are ignored.

| Instruction | Address | Notes |
|---|---|---|
| S_PREFETCH_DATA | (SBASE[63:0] + IOFFSET.i24) & ~0x7F | into constant cache; SCOPE/TH apply |
| S_BUFFER_PREFETCH_DATA | (SBASE[47:0] (V# base) + IOFFSET.i24) & ~0x7F | no bounds check; negative IOFFSET: request dropped, no MEMVIOL |
| S_PREFETCH_DATA_PC_REL | (PC + IOFFSET.i24) & ~0x7F | PC = next instruction |
| S_PREFETCH_INST | (SBASE[63:0] + IOFFSET.i24) & ~0x7F | into I$; SCOPE/TH do not apply |
| S_PREFETCH_INST_PC_REL | (PC + IOFFSET.i24) & ~0x7F | SBASE ignored; PC = next instruction |

## Code Examples
SMEM address formulas (§4.5.1.1-4.5.1.2, p107-108), as given:
```
def alignToSize(addr): return (dataSize == 8bit ? addr : dataSize == 16bit ? addr & ~1 : addr & ~3)

// S_LOAD (no resource)
ADDR = alignToSize(SGPR[base]) + alignToSize(IOFFSET)
     + alignToSize({ M0 or SGPR[offset] or zero } * ScaleFactor)
  where ScaleFactor = 1,2,4,8,12,16,32,64 (data size), or 1 if SCALE_OFFSET==0

// S_BUFFER_LOAD
resource      = { SGPR[SBASE*2+3], SGPR[SBASE*2+2], SGPR[SBASE*2+1], SGPR[SBASE*2] }
m_base        = alignToSize(resource[56:0], dataSize)
m_stride      = resource[121:108]
m_num_records = resource[101:57]
offset        = alignToSize(IOFFSET) + alignToSize(SOFFSET)
m_size        = alignToSize((m_stride == 0 ? 1 : m_stride) * m_num_records)
addr          = m_base + offset            // V#.stride_scale ignored; DWORD k -> SDST+k at offset+4k
```
Aperture constants (§4.4.10, p105-106):
```
SHARED_BASE  = {SMB.shared_base[15:0], 48'h000000000000}
SHARED_LIMIT = {SMB.shared_base[15:0], 48'h0000FFFFFFFF}
FLAT_SCRATCH_BASE = wave32 ? {SMB.PRIVATE_BASE[63:58], 1'b0, 5'b0, SCRATCH_BASE[56:7], 2'b0}
                           : {SMB.PRIVATE_BASE[63:58], 1'b1, 6'b0, SCRATCH_BASE[56:8], 2'b0}
// _LO in a 64-bit operand slot -> full {BASE_HI, BASE_LO}; _LO in a 32-bit slot -> BASE_LO; _HI in 32-bit slot: undefined
```
Load-then-wait pattern (illustrative, built from the §4.5.2 rule):
```
s_load_b128  s[4:7], s[0:1], 0x0      // SDATA 4-aligned for 3+ DWORDs
s_load_b64   s[8:9], s[0:1], 0x10     // SDATA even for 2 DWORDs
s_wait_kmcnt 0                         // only sound KMcnt wait (out-of-order returns)
```

## Key Takeaways
- SALU sources are 8-bit codes (0-255) and destinations 7-bit (0-127). There is one literal per instruction,
  32- or 64-bit, and never both kinds. No literal in SOPP/SOPK except S_SETREG_IMM32_B32.
- SALU float ops take 4 cycles versus 2 for integer (S_MUL_U64 5, S_ADD/SUB_U64 2). Cover the gap with independent
  work or S_DELAY_ALU.
- SMEM returns out of order: KMcnt counts +1 for single-DWORD loads and +2 for multi-DWORD loads. Always wait with `S_WAIT_KMCNT 0`.
- Align SDATA (even for 2 DWORDs, multiple of 4 for more). A negative offset is legal only on S_LOAD. SCALE_OFFSET
  works only on plain S_LOAD.
- On MI450-A0/B0 and MI430, the S_BUFFER_LOAD bounds check multiplies num_records by stride, although num_records
  is defined in bytes (DEGFXMI400-12886).
- Prefetches are free of KMcnt and MEMVIOL but not of translation faults. They are gated by MODE.SCALAR_PREFETCH_EN.

## Connects To
- ch04a-formats-flow-control-barriers.md: literal rules and 64-bit literal (§4.2), SCOPE/TH, S_CLAUSE, branching, S_SETREG MODE.
- ch04b-dependencies-and-scheduling.md: S_WAIT_KMCNT, S_DELAY_ALU for SALU-float latency, XCNT.
- ch03-wave-state.md: hardware register IDs for GETREG/SETREG, MODE (SCALAR_PREFETCH_EN, FP_ROUND/DENORM), TRAPSTS.MEMVIOL, SGPR ranges.
- ch04g-global-flat-async.md: FLAT apertures (SHARED_BASE, FLAT_SCRATCH_BASE), vector prefetch.
- ch04f-lds-and-buffer.md: V# fields (base, stride, num_records) shared with buffer instructions.
- ch06-traps-and-exceptions.md: MEMVIOL traps; SMEM XNACK replay group rules.
- ch11-microcode-formats.md / ch11b-opcode-index.md: SOP*/SMEM bit layouts and opcode numbers.

## Source notes
- Address-map table (p105): the Seg0 limit is printed as 0x01FF_FFFF_FFFF_FFFF, which overlaps the Hole base
  0x0100_0000_0000_0000. 0x00FF_FFFF_FFFF_FFFF is probably intended. Verified against the page image.
- Table 41 (p100): S_ADD_CO_CI_U32 is marked "Carryout" but its operation text says "SCC = overflow".
- Table 43 has the same caption as Table 42 ("Conditional Instructions") but lists compares.
- §4.5.1.2 (p108) BUG: MI450-A0, -B0 and MI430 compute the S_BUFFER size as stride*num_records, but num_records
  is actually in bytes (DEGFXMI400-12886). Practical consequence (derived): with stride == 0 the bound is
  num_records bytes.
- §4.5.1.1 (p108) has a design note: SQ may run SCALE_OFFSET loads at half rate to do the multiply. A stray line,
  "(unless its easier for hardware to support it for all instructions)", is left in the text.
- §4.5.1.5 ATC probe ops (S_ATC_PROBE, S_ATC_PROBE_BUFFER, p109) are described as "broken due to a bug (in
  GFX11, not sure about GFX12)" and are absent from the SMEM opcode tables (Table 47 p107, Table 102 p301).
  Treat them as unavailable.
- §4.5.6 (p112): the stated intent was that prefetches would not walk page tables, but hardware treats them as demand
  fetches for translation. Failures go to the host. The "SQC I$ 4 prefetch checks per cycle" line is a design note.
- §4.4.3 (p100) has a compiler note: future instructions should avoid writing SCC = (result != 0).
- SMEM field diagram (p106) shows NV, which Table 46 omits. Bit positions here come from Table 101 (p301).
- SALU format bit positions were rebuilt from the p98 diagram and checked against the §11.1 encodings.
