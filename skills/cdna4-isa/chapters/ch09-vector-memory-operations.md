# Chapter 9: Vector Memory Operations

## Core Idea
Buffer instructions (MUBUF untyped, MTBUF typed) move per-lane data between VGPRs/AccVGPRs (or, for MUBUF loads, LDS) and memory. The address is `V#.base + SGPR offset + 12-bit inst_offset + VGPR offset + V#.stride * (VGPR index + lane ID)`, or a swizzled variant. The V# range check masks tails for free: out-of-range loads return 0, out-of-range stores and atomics are dropped, except that scratch-type buffers are never checked. SC1/SC0/NT on every vector memory op (buffer, flat, global, scratch) select the scope (wave/group/device/system) and temporal policy. Section 9.2 fixes the rounding, denormal and NaN rules of float atomics.

## Key Concepts
- **MUBUF**: Untyped load/store/atomic, 7-bit opcode. Format comes from the opcode (`BUFFER_LOAD_<size>`) or, for `BUFFER_*_FORMAT_*`, from the V#. Only MUBUF has the LDS bit.
- **MTBUF**: Typed `TBUFFER_LOAD/STORE_FORMAT_*` only, always converting; DFMT/NFMT in the instruction; 4-bit opcode.
- **V#**: 128-bit resource in 4 consecutive, 4-aligned SGPRs (SRSRC omits the 2 LSBs). All zeros = unbound, returns (0,0,0,0).
- **SOFFSET**: SGPR, M0 or inline constant supplying an unsigned 32-bit byte offset.
- **OFFSET (inst_offset)**: 12-bit unsigned byte literal (0-4095, derived), applied regardless of OFFEN.
- **OFFEN / IDXEN**: VADDR supplies offset, index, or both (index in VADDR, offset in VADDR+1).
- **Element size**: 1, 2, 4, 8 or 16 bytes per lane (DFMT for MTBUF, opcode for MUBUF).
- **ACC**: VDATA is an AccVGPR, so buffer data moves directly to/from AGPRs.
- **Data VGPRs**: N consecutive VGPRs from VDATA. Float/normalized formats return floats, integers keep their stored signedness; 32/64-bit data is not converted. Atomics (32-bit, `_X2` = 64-bit, globally coherent) read VDATA.. and return the pre-op value to the same VGPRs.
- **D16 / D16_HI**: 16 bits per lane through the low / high VGPR half. `*_FORMAT_D16_*` pack two 16-bit values per VGPR, LSBs first (`BUFFER_LOAD_FORMAT_D16_XYZW` writes 2 VGPRs); NFMT picks int vs float.

## Mental Models
- Think of a raw buffer (IDXEN=0, ADD_TID=0, no swizzle) as a bounds-checked pointer: num_records = valid bytes; lanes past the end read 0 with no EXEC branch.
- SOFFSET sits outside the checked term (derived: the raw check uses only `InstOffset + vgpr_offset`). Put offsets that must be checked in VADDR/inst_offset, or move a tile base into V#.base and shrink num_records.
- Use structured addressing (IDXEN=1, stride != 0) when the bound is a record count; only `index >= num_records` is checked, not the offset within a record (derived).
- Think of buffer-to-LDS as one LDS slot per lane: 4 bytes for loads of 1 Dword or less, 16 bytes for x3/x4 (derived from LDS_ADDR), starting at `M0 offset + inst_offset`.

## Anti-patterns
- **Unaligned Dword+ access**: The 2 address LSBs are ignored; a misaligned pointer silently reads the aligned Dword.
- **D16 / D16_HI pairing with ECC on**: 16-bit loads then write the full VGPR and zero the unused half.
- **V# DFMT = 0 (INVALID) with `BUFFER_LOAD_DWORD`-style ops**: INVALID means unbound and is not replaced by the opcode's implied format. Keep DFMT non-zero (e.g. 4 = 32).
- **Expecting partial `*_FORMAT_*` or atomic access at the bound**: all or nothing; only `DWORDx{2,3,4}` are checked per component.
- **Assuming ADD_TID (scratch) buffers are bounds-checked**: AddTID==1 && IdxEn==0 has no range check.
- **LDS-DMA lanes outside the wave's LDS allocation**: mask with EXEC; LDSbase and LDSsize are in units of 32 Dwords.
- **Swizzled buffer with sub-Dword or oversize fetches**: Dword alignment required, no fetch larger than element_size, stride a multiple of element_size.
- **SALU M0 write immediately before an LDS-DMA op**: 4.5's hazard table needs 1 wait state before "buffer_store_LDS_dword, scratch or global with LDS = 1". Buffer loads with LDS=1 are not named; adding `s_nop 0` anyway is a conservative choice (not from the guide).

## Code Examples
```text
// 9.1.1 / Figure 4: linear
ADDR = Base(V#) + baseOffset(SGPR) + Inst_offset + Voffset(VGPR) + Stride(V#) * (Vindex(VGPR) + TID)
//   Voffset ignored if OFFEN==0, Vindex if IDXEN==0, TID (0..63) if V#.ADD_TID_ENABLE==0
// 9.1.5.2: swizzled
Index  = (inst_idxen ? vgpr_index : 0) + (const_add_tid_enable ? thread_id[5:0] : 0)
Offset = (inst_offen ? vgpr_offset : 0) + inst_offset
index_msb  = index / const_index_stride ;  index_lsb  = index % const_index_stride
offset_msb = offset / const_element_size;  offset_lsb = offset % const_element_size
buffer_offset = (index_msb * const_stride + offset_msb * const_element_size) * const_index_stride
              + index_lsb * const_element_size + offset_lsb
Final Address = const_base + sgpr_offset + buffer_offset     // sgpr_offset is not in "Offset"
// 9.1.9: buffer load -> LDS (figure, printed p.84)
LDS_ADDR = LDSbase(hw alloc) + LDS_offset(M0) + inst_offset + TIDinWave * 4   // *16 for 3/4-Dword loads
MEM_ADDR = Base(V#) + mem_offset(SOFFSET) + inst_offset + off_vgpr + stride * (idx_vgpr + TIDinWave)
// TIDinWave enters MEM_ADDR only if ADD_TID_ENABLE=1, LDS_ADDR always. DWORDX3 writes 3 Dwords, skips the 4th.
```
- **What it demonstrates**: SOFFSET is a separate term outside the swizzle and range math; in LDS mode inst_offset is added to both addresses.

V# as four SGPR words (derived from Table 48 bit positions):
```text
word0 = base[31:0]
word1 = base[47:32] | stride[13:0] << 16 | cache_swizzle << 30 | swizzle_en << 31
word2 = num_records
word3 = dst_sel_x | dst_sel_y << 3 | dst_sel_z << 6 | dst_sel_w << 9 | nfmt << 12 | dfmt << 15
      | user_vm_en << 19 | user_vm_mode << 20 | index_stride << 21 | add_tid << 23 | nv << 27 | type << 30
// dfmt = 4 (32), rest 0  ->  word3 = 0x00020000
```

Illustrative (LLVM AMDGPU syntax, not from the guide):
```asm
buffer_load_dwordx4 v[4:7], v0, s[8:11], s12 offen offset:64   ; raw buffer, VGPR byte offset
buffer_load_dword   a0, v0, s[8:11], 0 offen sc1 nt            ; ACC=1, device scope, non-temporal
s_mov_b32           m0, s13                                    ; LDS byte offset
s_nop               0
buffer_load_dword   v1, s[8:11], 0 offen lds                   ; 4 B/lane at M0 + inst_offset + TID*4
s_waitcnt           vmcnt(0)
```

## Reference Tables
**MUBUF / MTBUF fields (Table 41; bit positions from Tables 97/99, section 13.5)**

| Field | MUBUF | MTBUF | Notes |
|---|---|---|---|
| OFFSET | [11:0] | [11:0] | inst_offset |
| OFFEN / IDXEN | [12] / [13] | [12] / [13] | |
| SC0 | [14] | [14] | scope bit 0; atomics: return pre-op |
| SC1 | [15] | [53] | scope bit 1 |
| LDS | [16] | - | 1 = load data to LDS |
| NT | [17] | [54] | non-temporal |
| OP | [24:18] | [18:15] | |
| DFMT / NFMT | - | [22:19] / [25:23] | |
| ENCODING | [31:26] = 111000 | [31:26] = 111010 | |
| VADDR / VDATA | [39:32] / [47:40] | same | |
| SRSRC | [52:48] | [52:48] | SGPR index / 4 |
| ACC | [55] | [55] | VDATA is an AccVGPR |
| SOFFSET | [63:56] | [63:56] | |

**V# layout (Table 48)**

| Bits | Field | Notes |
|---|---|---|
| 47:0 | Base address | bytes |
| 61:48 | Stride | 0-16,383 B; 18-bit `{V#.DFMT[3:0], stride[13:0]}` (0-262,143) when ADD_TID_ENABLE=1 on a MUBUF non-format op (scratch) |
| 62 / 63 | Cache swizzle / Swizzle enable | TC L1 bank swizzle / swizzled AOS, else linear |
| 95:64 | Num_records | bytes (raw) or records (structured); see Source issues |
| 98:96, 101:99, 104:102, 107:105 | Dst_sel_x/y/z/w | 0=0, 1=1, 4=R, 5=G, 6=B, 7=A |
| 110:108 / 114:111 | Num format / Data format | NFMT / DFMT (or Stride[17:14]) |
| 115 / 116 | User VM enable / mode | mode 0 = null (return 0 / drop write), 1 = error |
| 118:117 | Index stride | 8, 16, 32, 64 (swizzle) |
| 119 | Add tid enable | add lane ID to index |
| 123 | NV | non-volatile (0 = volatile) |
| 127:126 | Type | 0 = buffer |
| 122:120, 125:124 | RSVD | must be 0 |

Swizzle parameters (Table 45): element_size 2/4/8/16 B (>= largest element; stride a multiple of it), index_stride 8/16/32/64. Table 47's scratch recipe: VGPR offset (no index), add_tid, swizzle, stride = scratchSize, element_size 4 or 16, index_stride 64.

**Format sources (Table 43)**: `TBUFFER_*`: instruction, identity dst_sel. `BUFFER_LOAD/STORE_<type>`, `BUFFER_ATOMIC_*`: derived from opcode (`buffer_load_ubyte` = 8 / uint), identity. `BUFFER_*_FORMAT_*`: format and dst_sel from V#. Identity = X000 / XY00 / XYZ0 / XYZW.

**DFMT / legal NFMT (9.1.11; image-only table, reconstructed from the page image)**. NFMT: 0 UNORM, 1 SNORM, 2 USCALED, 3 SSCALED, 4 UINT, 5 SINT, 6 reserved, 7 FLOAT (9 SRGB in the table).

| DFMT | Format | Legal NFMT |
|---|---|---|
| 0 | INVALID | any |
| 1, 3, 10 | 8, 8_8, 8_8_8_8 | 0-5, 9 |
| 2, 5, 12 | 16, 16_16, 16_16_16_16 | 0-5, 7 |
| 4, 11, 13, 14 | 32, 32_32, 32_32_32, 32_32_32_32 | 4, 5, 7 |
| 6, 7 | 10_11_11, 11_11_10 | 7 |
| 8, 9 | 10_10_10_2, 2_10_10_10 | 0-5 |
| 15 | reserved | - |

**Range checking (9.1.5.1)**

| Buffer | Selected when | Out of range if |
|---|---|---|
| Private (scratch) | AddTID==1 && IdxEn==0 | never checked |
| Raw | AddTID==0 && SwizzleEn==0 && IdxEn==0 | `InstOffset + (OffEN ? vgpr_offset : 0) >= NumRecords` |
| Structured | AddTID==0 && Stride!=0 && IdxEn==1 | `Index(vgpr) >= NumRecords` |

OOB reads return 0 (1 for components with dst_sel = SEL_1); OOB writes and atomics do nothing. Format ops and atomics: all or nothing. `DWORDx{2,3,4}`: per component.

**Scope and temporal control (Tables 49/50)**: SC[1:0] = 0 wave, 1 group, 2 device, 3 system; NT=1 = no expected reuse. Entries are CU / L2 / last-level cache.

| Scope (SC1 SC0) | NT | Load | Store |
|---|---|---|---|
| Wave (0 0) | 0 | Hit LRU / Hit LRU / Hit LRU | Miss LRU / Hit LRU / Hit LRU |
| Group (0 1) | 0 | Hit LRU / Hit LRU / Hit Evict | Miss LRU / Hit LRU / Hit LRU |
| Wave, Group | 1 | Miss Evict / Hit Stream / Hit Evict | same |
| Device (1 0) | 0 | Miss Evict / (1 L2: Hit LRU; >1 L2: Coherent Cache Bypass) / Hit LRU | same |
| Device (1 0) | 1 | Miss Evict / (1 L2: Hit Stream; >1 L2: Coherent Cache Bypass) / Hit Evict | same |
| System (1 1) | 0 / 1 | Miss Evict / Coherent Cache Bypass / Hit LRU (NT=1: Hit Evict) | same |

TG_SPLIT: a load with SC=01, NT=0 becomes Miss LRU / Hit LRU / Hit LRU. Atomics: SC0=1 returns pre-op; SC1 0 = device scope, 1 = system scope; NT 0 = LLC allocate, 1 = no-allocate. Scalar GLC (9.1.10.1): see ch08.

| Op (SC1 SC0) | CU cache | L2 |
|---|---|---|
| BUFFER_WBL2 (0 x) | - | NOP |
| BUFFER_WBL2 (1 0) | - | 1 L2: NOP; >1 L2: write back dirty |
| BUFFER_WBL2 (1 1) | - | write back dirty |
| BUFFER_INV (0 0) | NOP | NOP |
| BUFFER_INV (0 1) | invalidate only if TG split | NOP |
| BUFFER_INV (1 0) | invalidate | 1 L2: NOP; >1 L2: invalidate non-coherently cached lines |
| BUFFER_INV (1 1) | invalidate | invalidate non-coherently cached lines |

**Float atomics (9.2)**: executed in LDS or L2; issued as DS, Buffer, Flat, Global or Scratch. Buffer opcodes (Table 100): `BUFFER_ATOMIC_ADD_F32` 77, `PK_ADD_F16` 78, `ADD_F64` 79, `MIN_F64` 80, `MAX_F64` 81, `PK_ADD_BF16` 82. All float ADDs round to nearest-even.

| Atomic | LDS denorms | L2 denorms |
|---|---|---|
| PK_ADD_F16 / BF16 | Mode | inputs not flushed |
| ADD_F32 | Mode | all input denorms flushed |
| MIN/MAX_F32, CMPST_F32, CMPST_F64 | Mode | N/A |
| MIN/MAX_F64 | Mode | inputs not flushed |
| ADD_F64 | not flushed | not flushed |

"Mode" = MODE.fp_denorm (denorm_single for F32, denorm_double for F64 and F16). F16/F32 adders use the input and output flush controls; the F64 adder never flushes. CMP/MIN/MAX flush only for the comparison and return the unmodified selected source; CMPSWAP flushes its result when input flushing happens.
NaN: an SNaN operand (src0 checked first) is returned quieted. MAX orders QNaN lowest, MIN orders it highest, so one QNaN input yields the other operand (derived). CMPSWAP: `doSwap = (src0 != NaN) && (src1 != NaN) && (src0 == src1)`, +0 == -0. ADD: -INF+INF = QNaN; INF+NaN = the NaN quieted; -0 + 0 = +0; INF + finite/0 keeps the INF sign; NaN+NaN = src0's NaN quieted.

## Source issues (CDNA4 guide)
- **num_records units (Table 45)**: "Bytes for raw, Stride for structured", then "(inst_idxen == 1) ? Bytes : Stride", which is inverted. The range checks (raw: IdxEn==0, byte offset; structured: IdxEn==1, index) confirm idxen==1 -> records, idxen==0 -> bytes.
- **LDS offset width (9.1.9)**: text says 18-bit M0[17:0], the figure M0[15:0]. Chapter 10's global-LDS formula uses `M0[17:2] * 4` and the 160 kB LDS needs 18 bits (derived): trust 18.
- **Table 48 has no element_size field** although swizzling uses const_element_size (122:120 are reserved).
- **Range-check gaps**: e.g. SwizzleEn==1 && IdxEn==0, Stride==0 && IdxEn==1, AddTID==1 && IdxEn==1 are not covered.
- **9.1.11**: NUM_FORMAT 9 (SRGB) does not fit the 3-bit NFMT field.
- **Table 41**: SRSRC "four or eight" SGPRs holding a "T#" vs 9.1.8's four-SGPR V#. 9.1.9's "MEM_ADDR M0 is in the VDATA field" is garbled.
- **Table 49**: Group/NT=0 loads get LLC "Hit Evict", stores "Hit LRU"; both text layers agree.
- Tables 41 and 45 were reconstructed from a garbled extraction (DFMT 13-15 and NFMT 7 in the wrong rows; the 18-bit stride pseudo-code in the num_records row).

## Key Takeaways
1. Keep the V# in 4 aligned SGPRs with a non-zero DFMT; size raw-buffer num_records in bytes for free tail masking.
2. SOFFSET is not range-checked on raw buffers; ADD_TID scratch buffers are not checked at all.
3. Dword+ accesses ignore the 2 address LSBs; format ops and atomics are all or nothing at the bound, DWORDx2-4 per component.
4. Data shared across CUs needs SC1=1 (device/system) or explicit BUFFER_WBL2 / BUFFER_INV.
5. Buffer-to-LDS supports ubyte/sbyte/ushort/sshort/dword/dwordx3/dwordx4/format_x (no dwordx2 listed); LDS offset = M0 + inst_offset, 4 or 16 B per lane.
6. ADD_F32 atomics in L2 always flush input denorms; PK_ADD_F16/BF16 and F64 do not.

## Connects To
- **ch03**: MODE.fp_denorm, M0, EXEC and LDS allocation.
- **ch04**: `s_waitcnt vmcnt` (vector memory returns in issue order) and the M0 wait-state hazard.
- **ch07**: MFMA operands in AGPRs, loadable directly with ACC=1.
- **ch08**: Scalar loads that fetch V#s; scalar GLC table.
- **ch10**: FLAT/global/scratch: same SC/NT controls, global/scratch LDS loads.
- **ch11**: LDS as LDS-DMA target; DS float atomics.
- **ch12 / ch13**: Per-opcode semantics; MUBUF/MTBUF encodings and opcode numbers.
