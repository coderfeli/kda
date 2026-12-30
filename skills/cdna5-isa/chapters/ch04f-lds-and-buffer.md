# Chapter 4, part F: LDS (Data Share) and Buffer Instructions
*Guide sections 4.7-4.8, printed pp 159-179 (PDF 168-188).*

## Core Idea
LDS and the WGP cache (WGP$) share one 384 KB array. The LDS part is 0-320 KB, split into 64 banks of 4 bytes.
DS instructions give each lane its own address, VGPR + instruction offset. They count on **DScnt** and complete in order
with other DS ops of the same wave. MI400 adds LDS-resident split barriers (`DS_ATOMIC_*BARRIER_ARRIVE*`) and
transposing LDS reads (`DS_LOAD_TR*`); async global<->LDS copies are covered in ch04g.
Buffer ops address memory through a 128-bit V# in 4 SGPRs: a 57-bit base, a 45-bit `num_records` in bytes, a 14-bit
stride with a 2-bit scale, and an OOB-select bit. The bounds check includes the SGPR offset. Formatted and typed buffer
ops (`TBUFFER_*`, `BUFFER_*FORMAT*`) are removed in MI400 (§1.1, p3/p7). Only untyped loads, stores and atomics remain.

## Frameworks Introduced

**LDS geometry and banks (§4.7.1, p159).** The 384 KB is split between LDS and WGP$ in 64 KB segments: 6 segments,
each of 64 SRAMs of 256x32. LDS is 0-320 KB, and at least one segment stays WGP$.
`ADDR[18:0] = {Segment[2:0], SRAM_address[7:0], Bank[5:0], ByteInBank[1:0]}`, so `bank = (addr>>2) & 63` and a bank row
is 256 B (derived). Indexed and atomic accesses that reach the same bank at the same time are serialized. The guide
gives no further conflict rules (broadcast, cost). LDS is allocated per work-group (or per wave) in 2048 B blocks
(§3.3.4, p36). Base and size live in registers the shader cannot write.
- How: make the 32 lanes of one DS op cover distinct `addr[7:2]` values by padding or XOR-swizzling the tile (derived).
  TDM can pad (ch04h).

**DS addressing (§4.7.2, p160-161).**
```
One address:   LDS_Addr  = LDS_BASE + VGPR[ADDR] + {OFFSET1,OFFSET0}       // 16-bit unsigned byte offset
Two addresses: LDS_Addr0 = LDS_BASE + VGPR[ADDR] + OFFSET0*ADJ
               LDS_Addr1 = LDS_BASE + VGPR[ADDR] + OFFSET1*ADJ              // ADJ = 4 (8/16/32-bit), 8 (64-bit)
               (*_STRIDE64_* forms: offset *= 64 as well)
ADDTID:        LDS_Addr  = LDS_BASE + {OFFSET1,OFFSET0} + TID*4 + M0        // no address VGPR; M0 DWORD-aligned
```
The two-address ops are LOAD_2ADDR*, STORE_2ADDR* and STOREXCHG_2ADDR*. M0 is read only by the ADDTID ops, as an
unsigned byte offset in M0[15:0].

**DS completion (§4.7.2, p160).** DScnt increments at issue and decrements at completion, in order. The exception is
`DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64`, which counts on **ASYNCcnt** and is scheduled as an async op (p163-164).

**LDS atomics (§4.7.2.1, p162-163).** Each lane does an atomic RMW. When lanes collide on one address their order is
unspecified. `_RTN` forms return the pre-op value to VDST. 64-bit ops use VGPR pairs for DATA0, DATA1 and VDST. Data
never comes from SGPRs. FP atomics take denorm flushing from MODE.
- DATA1 is used by MSKOR, STORE_2ADDR*, CMPSTORE and STOREXCHG_2ADDR.
- VDST and DATA1 are both used by MSKOR, CMPSTORE and STOREXCHG_2ADDR.
- `DS_APPEND` and `DS_CONSUME` touch a single location, add or subtract `countBits(EXEC)`, and return the pre-op value
  to all lanes.

**LDS split barrier (§4.7.2.2, p163-165).** A 64-bit barrier object (Table 63) lives at
`LDS_BASE + VGPR[ADDR] + {OFFSET1,OFFSET0}`. The primitives are `bar.arrive(id)`, `phase = bar.arrive(id)` and
`bar.wait(id, phase)`. An arrive subtracts `update_val`. On roll-under it changes the phase, reloads the pending count
from Init Count, and wakes the work-group's waves that sleep in `S_SLEEP`. `bar.wait` polls until the barrier's phase
differs from the wave's phase. Software must keep phases within 1 of each other.
- `DS_ATOMIC_BARRIER_ARRIVE_RTN_B64` is an ordinary LDS op. It counts on DScnt, takes `update_val` from DATA0, and
  returns the 64-bit pre-op value to the VDST pair.
- `DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64` has `update_val = 1` and returns nothing. It issues without waiting, but LDS
  executes it only after all earlier async loads (GLOBAL async and TDM). It counts on ASYNCcnt and, unlike other DS
  ops, must be replayed after XNACK.
- Initialize the count to the active threads in the work-group (or that number minus 1) and the phase to 0. You can
  add a transaction count, so that async or TDM completions arrive through the ASYNC form. A TDM D# can request "arrive
  when complete" (§4.7.2.2.1, p165).

**Lane permute (§4.7.2.3, p165-166).** These ops use the LDS crossbar but no storage, so waves without LDS can use
them. VDST is the destination, ADDR holds the index, DATA0 is the source. The index is a byte index (lane*4), and
OFFSET0 is added before use. In wave32 only index bits [6:2] are used, so indices wrap.
- `ds_permute_b32` (scatter): `Dst[index[i]] = src[i]`. The highest source lane wins a collision, and unwritten
  destinations get 0 (figure p166).
- `ds_bpermute_b32` (gather): `Dst[i] = src[index[i]]`.
- EXEC masks both the source read and the destination write, and reading a disabled lane returns 0.
  `DS_BPERMUTE_FI_B32` reads all lanes; EXEC masks only its writes.

**Buffer address (§4.8.4, p171-174).**
```
ADDRESS       = V#.base_address + (total_offset & 45'h1FFF_FFFF_FFFF)
total_offset  = sgpr_offset + buffer_offset                     // 45-bit add; compared with V#.num_records
buffer_offset = (ISA.IOFFSET + VGPR_A[offset]) + ((V#.stride * V#.stride_scale) * VGPR_A[index])
VGPR_A[offset] = 0 if OFFEN==0; VGPR_A[index] = 0 if IDXEN==0; stride_scale: 0=1x, 1=4x, 2=8x, 3=32x
Raw:        ADDR = Base(V#) + baseOff(SGPR) + Ioff(INST) + (OffEn ? Voff : 0)                // stride ignored
Structured: ADDR = Base(V#) + baseOff(SGPR) + Ioff(INST) + Stride(V#)*Vidx(VGPR) + (OffEn ? Voff : 0)
```
`num_records` is in bytes for both. The raw-buffer check is exact: it includes the payload and handles multi-DWORD and
unaligned accesses. Element size is the amount transferred: 1, 2, 4, 8, 12 or 16 bytes (p172).

**Range checking (§4.8.4.1, p173-175).** Out-of-range loads return 0. Out-of-range stores and atomics are dropped.
B64/B96/B128 are checked per DWORD, and in untyped buffers only the out-of-bounds DWORDs read 0. Atomics are in or out
as a whole. `sgpr_offset` is inside `total_offset`; it is not subtracted from NUM_RECORDS as in earlier generations.
`num_records==0` means unbound, `num_records==all 1s` disables the check, and `swizzle_enable=1` disables it as well.

**Swizzled buffer (§4.8.4.2, p175).** On MI400 swizzle exists only for ATM (attributes through memory):
`const_index_stride` is hard-wired to 32 and `const_element_size` to 16 B. One access must not exceed the element
size, and the stride must be a multiple of it.
```
index_msb = index / const_index_stride;        index_lsb = index % const_index_stride     // index = IDXEN ? vgpr_index : 0
total_offset = ((OFFEN ? vgpr_offset : 0) + IOFFSET + sgpr_offset) & 45'h1FFF_FFFF_FFFF
offset_msb = total_offset / const_element_size; offset_lsb = total_offset % const_element_size
buffer_offset = (index_msb*const_stride + offset_msb*const_element_size)*const_index_stride
                + index_lsb*const_element_size + offset_lsb
Final Address = const_base + buffer_offset
```

**Alignment (§4.8.5, p176-177).** Atomics must be aligned to their data size or they raise MEMVIOL.
`SH_MEM_CONFIG.alignment_mode` selects one of four modes:
- 0 DWORD: hardware aligns to min(element, DWORD) by ignoring LSBs. Atomics are forced to payload alignment.
- 1 DWORD_STRICT (deprecated).
- 2 STRICT (deprecated).
- 3 UNALIGNED: anything goes, except atomics.

`TA_CNTL_AUX.AUTO_ALIGN_FORMAT` controls format-converting ops: 0 = MEMVIOL and return 0, 1 = force the LSBs to 0. A
misaligned access in a mode that disallows it returns MEMVIOL (p167).

## Key Concepts
- **DScnt**: counter for DS indexed, atomic, permute and transpose ops. It decrements in order.
- **ASYNCcnt**: counter for async copies and `DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64` (p164, §4.9.9).
- **LDS_BASE**: base of the wave's or work-group's LDS allocation, set at wave creation. DS addresses are relative to it.
- **ADDTID**: address form `offset + TID*4 (+M0)` that needs no address VGPR.
- **D16 / D16_HI**: loads write only VGPR[15:0] or [31:16]; stores read only those bits. On ECC chips, loads write all
  32 bits (p170).
- **V#**: 128-bit buffer resource in 4 consecutive SGPRs. `RSRC` is a multiple of 4 in 0-120 (p168).
- **total_offset**: `index*stride + sgpr_offset + IOFFSET + vgpr_offset`, in bytes. The bounds check uses this value.
- **TH==RET**: TH encoding that makes an atomic return the pre-op value. Buffer atomics return it to the VDATA VGPRs.
- **Unbound resource**: `num_records==0` (V# table) or data format INVALID (p178). A buffer V# used with an image op,
  or the reverse, is ignored: loads return nothing and stores do not write (p179).

## Mental Models
- Think of the LDS as 64 four-byte columns selected by address bits [7:2]. Lanes of one instruction that use the same
  column in different rows serialize (derived from p159).
- Use the two-address forms when one VGPR plus two small constant offsets covers both rows. Each offset is only 8 bits
  (x4 or x8, and x64 more with STRIDE64).
- Think of buffer OOB as a free predicate. Set `num_records` to the tensor's byte size and let out-of-range lanes read 0
  instead of branching. Remember that soffset counts toward the bound.
- Use the ASYNC barrier-arrive when the guarded data arrives by async or TDM copy. Use the RTN arrive after the wave's
  own DS stores.
- Use `ds_bpermute_b32` for arbitrary cross-lane gathers when DPP patterns do not fit.

## Anti-patterns
- **soffset assumed outside the bound**: MI400 includes `sgpr_offset` in the OOB test, so code relying on the old
  NUM_RECORDS-minus-soffset behaviour changes results (p173).
- **OOB_SELECT=1 with stride 0 on a raw buffer**: `(offset+payload) > 0` holds for every access, so every access is
  out of bounds. Keep OOB_SELECT=0 for raw buffers (derived from Table 74).
- **Expecting swizzle to clamp**: `swizzle_enable=1` disables bounds checking (p173, p177).
- **Misaligned atomics**: MEMVIOL, or in DWORD mode a silently forced alignment (p176).
- **Waiting on DScnt for the async arrive**: it completes on ASYNCcnt, so use `s_wait_asynccnt`.
- **FORMAT or TBUFFER opcodes, or V# Format/DST_SEL**: removed or unused on MI400. The extra V# word is only SOFFSET
  (p178).
- **Relying on EXEC for DS_LOAD_TR**: EXEC is ignored and treated as all ones (p166).

## Reference Tables

**Table 61 - VDS instruction fields (§4.7.2, p160)**

| Field | Size | Description |
|---|---|---|
| OP | 8 | LDS opcode |
| OFFSET0, OFFSET1 | 8, 8 | One-address ops: {OFFSET1,OFFSET0} = 16-bit unsigned byte offset. Two-address ops: two 8-bit unsigned offsets, each x4 (8/16/32-bit data) or x8 (64-bit) |
| VDST | 8 | Result VGPR (load data or atomic return) |
| ADDR | 8 | VGPR supplying the byte address |
| DATA0 / DATA1 | 8 / 8 | First / second data VGPR |
| M0 | 16 | Unsigned byte offset[15:0], ADDTID ops only |

**Table 62 - LDS indexed load/store (§4.7.2, p161)**

| Instruction | Description |
|---|---|
| DS_LOAD_{B32,B64,B96,B128,U8,I8,U16,I16} | One value per lane; I* sign-extend, U* zero-extend |
| DS_LOAD_2ADDR_{B32,B64}, DS_LOAD_2ADDR_STRIDE64_{B32,B64} | Two values; STRIDE64: offset *= 64 |
| DS_STORE_{B8,B16,B32,B64,B96,B128} | Store one value |
| DS_STORE_2ADDR_{B32,B64}, DS_STORE_2ADDR_STRIDE64_{B32,B64} | Store two values |
| DS_STOREXCHG_RTN_{B32,B64}, DS_STOREXCHG_2ADDR[_STRIDE64]_RTN_{B32,B64} | Exchange VGPR with LDS |
| DS_STORE_{B8,B16}_D16_HI; DS_LOAD_{U8,I8,U16}_D16 / _D16_HI | 16-bit half-register forms |
| DS_LOAD_ADDTID_B32, DS_STORE_ADDTID_B32 | Thread-ID address |
| DS_PERMUTE_B32, DS_BPERMUTE_B32, DS_BPERMUTE_FI_B32, DS_SWIZZLE_B32 | Cross-lane ops; no LDS write |

**LDS atomics (§4.7.2.1, p162).** Instruction fields: op, offset0, offset1, vdst, addr, data0, data1.

| Op | 32-bit (no-rtn / rtn) | 64-bit (no-rtn / rtn) |
|---|---|---|
| add, sub, rsub, inc, dec | ds_X_u32 / ds_X_rtn_u32 | ds_X_u64 / ds_X_rtn_u64 |
| min, max | ds_X_{u32,i32} / ds_X_rtn_{u32,i32} | ds_X_{u64,i64} / ds_X_rtn_{u64,i64} |
| min_num, max_num | ds_X_f32 / ds_X_rtn_f32 | ds_X_f64 / ds_X_rtn_f64 |
| and, or, xor, mskor, cmpstore | ds_X_b32 / ds_X_rtn_b32 | ds_X_b64 / ds_X_rtn_b64 |
| add (float) | ds_add_f32 / ds_add_rtn_f32 | ds_add_f64 / ds_add_rtn_f64 (new, red) |
| pk_add | ds_pk_add_{f16,bf16} / ds_pk_add_rtn_{f16,bf16} | - |
| storexchg | - / ds_storexchg_rtn_b32, ds_storexchg_2addr_rtn_b32, ds_storexchg_2addr_stride64_rtn_b32 | - / same names in _b64 |
| condxchg32 | - / ds_condxchg32_rtn_b64 | - |
| clampsub, condsub | ds_X_u32 / ds_X_rtn_u32 (ch11 names: DS_SUB_CLAMP_*, DS_COND_SUB_*) | - |
| consume / append | Subtract / add countBits(EXEC) to memory, return pre-op | - |
| barrier | - | DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64 / DS_ATOMIC_BARRIER_ARRIVE_RTN_B64 |

**Table 63 - LDS barrier contents (§4.7.2.2, p163-164).** WIDTH is a chip-wide setting of 21, 28, 29 or 31. With
WIDTH==32 there is no phase field.

| Data bits | Meaning |
|---|---|
| [WIDTH-1 .. 0] | Pending Count |
| [31 .. WIDTH] | Phase |
| [47 .. 32] | Init Count |
| [63 .. 48] | zeros |

Barrier-arrive fields (p164): OFFSET0/OFFSET1 (8/8) form the LDS offset. ADDR (8) is the address VGPR. VDST (9) is the
return pair, RTN only. DATA0 (9) is `update_value`, RTN only; the ASYNC form uses 1. DATA1 (9) must be 0. M0 is
ignored.

**LDS-to-VGPR transpose loads (§4.7.2.4, p166).** New for MI400 and wave32-only. EXEC is ignored. The names come from
the ch11 opcode table (VDS, pp329-330). Lane layouts are in ch04g.

| Instruction (opcode) | Global equivalent | Element size |
|---|---|---|
| DS_LOAD_TR16_B128 (252) | GLOBAL_LOAD_TR16_B128 | 16-bit |
| DS_LOAD_TR8_B64 (253) | GLOBAL_LOAD_TR8_B64 | 8-bit |
| DS_LOAD_TR6_B96 (251) | GLOBAL_LOAD_TR6_B96 | 6-bit |
| DS_LOAD_TR4_B64 (250) | GLOBAL_LOAD_TR4_B64 | 4-bit |

**Table 65 - Buffer (VBUFFER) instruction fields (§4.8.1, p168)**

| Field | Bits | Description |
|---|---|---|
| OP | 8 | Opcode |
| SOFFSET | 7 | SGPR, M0 or NULL supplying an unsigned byte offset ("or inline constant" is struck out) |
| VADDR | 8 | First address VGPR; when both are enabled, index comes first, then offset |
| VDATA | 8 | First store / load / atomic data VGPR |
| IOFFSET | 24 | Signed 24-bit byte offset; must be non-negative |
| RSRC | 9 | First of 4 SGPRs holding the V#; multiple of 4, range 0-120 |
| OFFEN / IDXEN | 1 / 1 | Take offset / index from VGPR (else 0) |
| SCOPE / TH / NV | 2 / 3 / 1 | Scope; temporal hint (for atomics, selects return of the pre-op value); non-volatile |

**Table 67 - Address VGPRs (§4.8.2, p169-170).** All values are unsigned.

| IDXEN | OFFEN | VGPRn | VGPRn+1 |
|---|---|---|---|
| 0 | 0 | nothing | |
| 0 | 1 | offset | |
| 1 | 0 | index | |
| 1 | 1 | index | offset |

**Untyped buffer ops (Table 66, p168-169; VGPR formats from Table 68, p170).** Atomics return the pre-op value to VDATA
when TH==RET.

| Group | Opcodes / semantics |
|---|---|
| Loads | U8 / I8 / U16 / I16: V0[31:0] zero- or sign-extended. D16_{U8,I8,B16} -> V0[15:0], D16_HI_{U8,I8,B16} -> V0[31:16]; they write only 16 bits and extend bytes to 16 bits. B32, B64, B96, B128: 1-4 DWORDs |
| Stores | B8 from [7:0], D16_HI_B8 from [23:16], B16 from [15:0], D16_HI_B16 from [31:16], B32, B64, B96, B128 |
| Add/sub | ADD_U32, ADD_U64, ADD_F32, ADD_F64, PK_ADD_F16, PK_ADD_BF16 (per 16-bit half), SUB_U32, SUB_U64 |
| Min/max | {MIN,MAX}_{I32,I64,U32,U64}, {MIN,MAX}_NUM_{F32,F64} |
| Bitwise | AND/OR/XOR_{B32,B64} |
| Inc/dec | INC: `dst = (dst >= src) ? 0 : dst+1`. DEC: `dst = ((dst==0) or (dst > src)) ? src : dst-1` (U32, U64) |
| Swap | SWAP_{B32,B64}. CMPSWAP_{B32,B64}: `dst = (dst==cmp) ? src : dst`, with src from vdata and cmp from vdata+1 |
| Clamped sub | CSUB_U32 (ch11: SUB_CLAMP_U32): `dst = (src > dst) ? 0 : dst-src`; TH must be RET |
| Cond sub | CONDSUB_U32 (ch11: COND_SUB_U32): `dst = (src > dst) ? dst : dst-src`; returns pre-op |

On chips with ECC, every memory load writes all 32 bits of the VGPR (p170).

**Table 73 - Buffer out-of-bounds selection (§4.8.4.1, p173).** Payload is the bytes transferred per lane.
`offset = sgpr_offset + inst_offset + vgpr_offset`. `stride` is V#.stride after scaling.
`total_offset = index*stride + offset`.

| Swizzle_EN | OOB Select | Out of bounds if |
|---|---|---|
| 0 | 0 | (total_offset + payload) > numRecords |
| 0 | 1 | ((total_offset + payload) > numRecords) or ((offset + payload) > stride) |
| 1 | 0,1 | No bounds checking |

**Alignment vs partial-OOB behaviour (§4.8.5, p177)**

| Flat/Buffer | Format-converting load | Element (payload) size | Alignment required | Thread partially out of bounds |
|---|---|---|---|---|
| Buffer | YES | <= DWORD | element (payload) size | NA (cannot be partial since aligned) |
| Buffer | YES | > DWORD | DWORD | return 0 for whole thread |
| Buffer | NO (byte, uint16/int16, DWORD) | <= DWORD | element (payload) size | return 0 for whole thread |
| Buffer | NO (B32-B128) | > DWORD | DWORD | return 0 just for DWORDs partially or entirely out of bounds |
| Flat | NA | any | BYTE | NA (no range checking for flat) |

**Table 74 - Buffer resource descriptor V# (§4.8.6, p177-178)**

| Bits | Size | Name | Description |
|---|---|---|---|
| 56:0 | 57 | Base address | Byte address |
| 101:57 | 45 | Num_records | In bytes. All 1s: OOB checking disabled. 0: "unbound resource" |
| 107:102 | 6 | Reserved | Set to zero |
| 121:108 | 14 | Stride | Bytes, 0-16383 (scaled by Stride Scale) |
| 123:122 | 2 | Stride Scale | 0: x1. 1: x4 (max 65,532, 4-byte granularity). 2: x8 (max 131,064, 8-byte). 3: x32 (max 524,256, 32-byte) |
| 124 | 1 | swizzle Enable | 0: linear (stride*index + offset). 1: swizzle AOS with index_stride = 32, element_size = 16B |
| 125 | 1 | OOB Select | 0: oob = (total_offset + payload) > numRecords. 1: also oob if (offset + payload) > stride. Applies only when swizzle_enable = 0 |
| 127:126 | 2 | Type | 0 = buffer (upper two bits of the 4-bit TYPE field) |

SGPR view for `s[n:n+3]` (derived):

| SGPR | Contents |
|---|---|
| s[n] | base[31:0] |
| s[n+1] | [24:0] = base[56:32], [31:25] = num_records[6:0] |
| s[n+2] | num_records[38:7] |
| s[n+3] | [5:0] num_records[44:39], [11:6] reserved, [25:12] stride, [27:26] stride_scale, [28] swizzle_en, [29] oob_select, [31:30] type = 0 |

Extension word (p178, AMD-internal: "MI400 only uses SOFFSET, never DST_SEL/FORMAT"). For non-FORMAT ops the 32 bits
supplied through the SOFFSET field are just the scalar offset [31:0]. The Dst_sel_xyzw[11:0] / Format[17:12] layout is
only for the removed FORMAT ops. Table 75 (data formats 0-228, p179-180) likewise applies only to the removed FORMAT
ops and image ops.

## Code Examples
Barrier arrive (§4.7.2.2, p164-165), condensed from the guide's pseudo-code:
```
// ASYNC form only: first wait (inside LDS) for all previous GLOBAL_ASYNC loads
old_value = LDS[addr].B64
new_state = old_value.bar_state - update_val     // update_val = VGPR(DATA0) for RTN, 1 for ASYNC
if (pending_count rolled under) {                // pending_count initialised to COUNT-1
    wake sleeping waves of this work-group
    LDS[addr].B32 = {new_value.phase, old_value.init_count}
} else LDS[addr].B32 = new_state
if (op == DS_ATOMIC_BARRIER_ARRIVE_RTN_B64) return old_value      // 64-bit to VDST pair
```

## Key Takeaways
- The LDS has 64 banks of 4 B and holds 0-320 KB; bank = address bits [7:2] (derived). DS ops count on DScnt and stay
  in order; only the async barrier-arrive uses ASYNCcnt.
- DS offsets are 16 bits unsigned. Two-address forms use two 8-bit offsets scaled by 4 or 8, and x64 more for
  STRIDE64.
- `DS_LOAD_TR{16_B128,8_B64,6_B96,4_B64}` are new transposing LDS reads: wave32 only, EXEC ignored.
- V#: base[56:0], num_records[101:57] in bytes, stride[121:108], scale[123:122], swizzle[124], oob_select[125],
  type[127:126].
- Buffer OOB: loads give 0, stores and atomics are dropped, multi-DWORD accesses are checked per DWORD. soffset is
  included in the bound. 0 means unbound, all 1s or swizzle means no check.
- Only untyped buffer ops remain (with D16/D16_HI). FORMAT and TBUFFER ops are gone.

## Connects To
- ch04b-dependencies-and-scheduling.md: DScnt, LOADcnt, STOREcnt and ASYNCcnt waits and hazards.
- ch04g-global-flat-async.md: async global<->LDS copies, GLOBAL_LOAD_TR* lane layouts, flat accesses that land in LDS.
- ch04h-tdm-and-float-atomics.md: TDM padding, D# "arrive when complete", FP atomic rules.
- ch04e-wmma.md: operand layouts that the transpose loads produce.
- ch03-wave-state.md: LDS allocation and LDS alignment/out-of-range rules (§3.3.4), MODE denorm flags.
- ch04a-formats-flow-control-barriers.md: SCOPE/TH (TH==RET), hardware barriers vs LDS split barriers.
- ch05-shader-performance.md: bank conflicts and memory throughput.
- ch11-microcode-formats.md: VDS and VBUFFER bit layouts and opcode numbers.

## Source notes
- Rebuilt from page images: the LDS atomic table (p162), Table 61, the barrier field table (p164), Tables 73 and 74,
  and the alignment table (p177). Struck-out SOFFSET text was dropped.
- p162: the 64-bit with-return sub entry reads `ds_rsub_rtn_u64` (duplicates the next row). ch11 has DS_SUB_RTN_U64.
- p166: the DS transpose table has scrambled names and pairings: TR4_B64 labelled "8-bit", "DS_LOAD_TR6_B6_B96",
  "DS_LOAD_TR8_B4_B64", "GLOBAL_LOAD_TR_B6_B128". The table here is rebuilt from ch11 (VDS opcode table, pp329-330) and the rename note on p7.
- Barrier pseudo-code (p165) tests `WIDTH == 32 && pending_count[23]`. That contradicts WIDTH in {21,28,29,31} and
  "WIDTH 32 has no phase". The prose says "decrement the phase". The exact roll-under rule is unclear.
- Width conflicts: the barrier fields give VDST, DATA0 and DATA1 as 9 bits (Table 61: 8). Table 61 also names
  `ds_write_addtid_b32` (old name) and the ADDTID formula uses TID 0..63, although gfx1250 is wave32-only.
- The two-address formulas (p161) and the buffer ADDRESS formula (p173) end in a dangling "+".
- The figures on p167 and p172 still show TID/`const_add_tid_enable` and a 32-bit mask, but add_tid was removed (p177)
  and the text uses a 45-bit mask. Table 71 gives a 48-bit base and 32-bit num_records; Table 74 (57/45) governs.
  Table 71's index_stride "8/16/32/64" conflicts with "hardcoded to 32".
- Swizzle leftovers: "element size is either 16 bytes" and "not supported with const_swizzle_en==3". The p176 example
  uses index_stride 8 and element size 4.
- §4.8.3 (Table 69, D16_FORMAT example, typed DST_SEL) describes the removed FORMAT/typed ops. Table 68 writes S8/S16
  for I8/I16. The scratch-buffer text cites "OOB mode 2", which does not exist. DWORD_STRICT and STRICT are "deprecated"
  here but "removed" in §1.1.
- No A0/B0/MI430 differences in 4.7-4.8.
