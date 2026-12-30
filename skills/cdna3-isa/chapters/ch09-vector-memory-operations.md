# Chapter 9: Vector Memory Operations

## Core Idea
Buffer (MUBUF/MTBUF) instructions move per-lane data between VGPRs (or LDS) and memory. Each address is built from a 128-bit V# held in 4 aligned SGPRs, plus an SGPR offset, an optional VGPR index and offset, and a 12-bit instruction offset. The V# range check gives free bounds masking: out-of-range reads return 0 and out-of-range writes or atomics are dropped. SC1/SC0/NT set cache scope and temporal policy for every vector memory op (buffer, flat, global, scratch).

## Key Concepts
- **MUBUF**: An untyped buffer op. Supports load, store and atomics. The data format comes from the opcode (`BUFFER_LOAD_<size>`) or, for `BUFFER_*_FORMAT_*`, from the V#. Opcode field is 7 bits.
- **MTBUF**: A typed buffer op. Supports only load and store, both with format conversion. DFMT/NFMT come from the instruction. Opcode field is 4 bits.
- **V# (buffer resource constant)**: 128 bits in 4 consecutive SGPRs, aligned to a multiple of 4. SRSRC leaves out the 2 LSBs of the SGPR number. A V# of all zeros is an unbound buffer and returns (0,0,0,0).
- **SOFFSET**: An unsigned byte offset. It must be an SGPR, M0, or an inline constant.
- **inst_offset**: A 12-bit unsigned literal byte offset. It always applies, whether or not OFFEN is set.
- **Element size**: The bytes one instruction moves: 1, 2, 4, 8 or 16. It comes from DFMT for MTBUF and from the opcode for MUBUF.
- **ACC bit**: VDATA is an accumulation VGPR (AGPR), so loads and stores can target AGPRs directly.
- **LDS bit (MUBUF only)**: Read data goes to LDS instead of to VGPRs.
- **D16 / D16_HI**: Moves 16 bits per lane through the low (D16) or high (D16_HI) half of a VGPR. `*_FORMAT_D16_*` variants pack two 16-bit values per VGPR, LSBs first. For example, `BUFFER_LOAD_FORMAT_D16_XYZW` writes 2 VGPRs.
- **Read data format**: Float and normalized data come back as floats. Integer data comes back as signed or unsigned integers, matching the memory type. 32-bit and 64-bit data is not converted.
- **Atomics with return**: Source data is read from VDATA.., and the pre-op value is returned to the same VGPRs starting at VDATA.

## Mental Models
- Think of a raw buffer as a bounds-checked pointer. Set `num_records` to the tensor's size in bytes, and lanes past the end read 0 without an EXEC branch.
- Use structured addressing (IDXEN=1, stride≠0) when the bound is in records. The check is then `index >= num_records`.
- Use buffer-load-to-LDS (`LDS=1`) to stage global data into LDS without using VGPRs. M0[15:0] supplies the LDS byte offset.

## Anti-patterns
- **Unaligned Dword+ addresses**: For accesses of a Dword or larger, the 2 LSBs of the byte address are ignored. A misaligned pointer silently reads the aligned Dword.
- **Relying on the other half after a D16 load with ECC on**: With ECC enabled, 16-bit loads write the full 32-bit VGPR and zero the unused bits.
- **Expecting a partial `*_FORMAT_*` or atomic access at a bound**: These are range-checked all or nothing. Only `DWORDx{2,3,4}` loads and stores are checked per component.
- **V# data format = INVALID (0)**: This marks the resource as unbound, and the format implied by the opcode does not replace it.
- **LDS-DMA lanes writing outside the wave's LDS allocation**: Use EXEC to limit the lanes. LDSbase and LDSsize are in units of 32 Dwords.
- **Swizzled buffer with sub-Dword or oversize fetches**: Swizzled access must be Dword aligned. One fetch must not exceed `const_element_size`. Stride must be a multiple of element_size.

## Code Examples
```text
// Address (swizzled general form; linear: buffer_offset = stride*index + offset)
Index  = (inst_idxen ? vgpr_index : 0) + (const_add_tid_enable ? thread_id[5:0] : 0)
Offset = (inst_offen ? vgpr_offset : 0) + inst_offset
index_msb = index / const_index_stride ; index_lsb = index % const_index_stride
offset_msb = offset / const_element_size ; offset_lsb = offset % const_element_size
buffer_offset = (index_msb*const_stride + offset_msb*const_element_size)*const_index_stride
              + index_lsb*const_element_size + offset_lsb
Final Address = const_base + sgpr_offset + buffer_offset   // sgpr_offset is NOT part of "offset"
```
- **What it demonstrates**: How the hardware builds the address. SOFFSET is added outside the offset term, so it is not in the raw-buffer range check below.

```text
// Buffer load -> LDS (BUFFER_LOAD_{ubyte,sbyte,ushort,sshort,dword,format_x} only)
LDS_offset = M0[15:0]        (16-bit unsigned byte offset)
Mem_offset = SOFFSET SGPR    (32-bit unsigned)
idx_vgpr   = VADDR (0 if idxen=0); off_vgpr = VADDR or VADDR+1 (0 if offen=0)
// The memory address adds TIDinWave only if V#.ADD_TID_ENABLE=1; the LDS address always adds it.
```

## Reference Tables
**Address VGPRs**

| IDXEN | OFFEN | VGPRn | VGPRn+1 |
|---|---|---|---|
| 0 | 0 | — | |
| 0 | 1 | uint offset | |
| 1 | 0 | uint index | |
| 1 | 1 | uint index | uint offset |

**V# layout (128 bits)**

| Bits | Field | Notes |
|---|---|---|
| 47:0 | Base address | byte address |
| 61:48 | Stride | 0–16383 B. Becomes 18-bit `{DFMT[3:0], stride[13:0]}` when ADD_TID_EN=1 with a MUBUF non-format op (scratch) |
| 62 | Cache swizzle | swizzles TC L1 cache banks |
| 63 | Swizzle enable | else linear (stride*index + offset) |
| 95:64 | Num_records | bytes (raw, idxen=0) or strides (structured, idxen=1). The source's formula reads inverted; the range-check rules confirm bytes/strides |
| 98:96 / 101:99 / 104:102 / 107:105 | Dst_sel_x/y/z/w | 0=0, 1=1, 4=R, 5=G, 6=B, 7=A |
| 110:108 | Num format | NFMT |
| 114:111 | Data format | DFMT, or Stride[17:14] (see above) |
| 115 / 116 | User VM enable / mode | mode 0: null (return 0 / drop write); 1: error |
| 118:117 | Index stride | 8/16/32/64 (swizzle) |
| 119 | Add tid enable | adds lane ID to the index |
| 123 | NV | non-volatile (0=volatile) |
| 127:126 | Type | 0 = buffer |
| 122:120, 125:124 | RSVD | must be 0 |

Swizzle-only V# fields: element_size is 2/4/8/16 B and must be ≥ the largest element. index_stride is 8/16/32/64.

**Format sources**: `TBUFFER_*` take DFMT/NFMT from the instruction, with identity dst_sel. `BUFFER_LOAD/STORE_<type>` and `BUFFER_ATOMIC_*` derive them from the opcode (`buffer_load_ubyte` gives 8/uint), with identity dst_sel. `BUFFER_*_FORMAT_*` take format and dst_sel from the V#. Identity dst_sel is X000/XY00/XYZ0/XYZW.

**DFMT (4b)**: 0 invalid, 1 8, 2 16, 3 8_8, 4 32, 5 16_16, 6 10_11_11, 7 11_11_10, 8 10_10_10_2, 9 2_10_10_10, 10 8_8_8_8, 11 32_32, 12 16_16_16_16, 13 32_32_32, 14 32_32_32_32, 15 reserved.
**NFMT (3b)**: 0 unorm, 1 snorm, 2 uscaled, 3 sscaled, 4 uint, 5 sint, 6 reserved, 7 float.

**Range checking**

| Buffer type | Selected when | Out of range if |
|---|---|---|
| Private (scratch) | AddTID==1 && IdxEn==0 | never checked |
| Raw | AddTID==0 && SwizzleEn==0 && IdxEn==0 | `InstOffset + (OffEN ? vgpr_offset : 0) >= NumRecords` |
| Structured | AddTID==0 && Stride!=0 && IdxEn==1 | `Index(vgpr) >= NumRecords` |

Out-of-range reads return 0. A component whose dst_sel is SEL_1 returns 1 instead.

**Cache controls for vector memory loads and stores**: SC[1:0] is the scope (0=wave, 1=group, 2=device, 3=system). NT=1 means no expected temporal reuse.

| Scope | SC1 SC0 | NT | CU load | CU store | L2 | Last-level |
|---|---|---|---|---|---|---|
| Wave | 0 0 | 0 | Hit LRU | Miss LRU | Hit LRU | Hit LRU |
| | | 1 | Miss Evict | Miss Evict | Hit Stream | Hit Evict |
| Group | 0 1 | 0 | Hit LRU | Miss LRU | Hit LRU | load: Hit Evict; store: Hit LRU |
| | | 1 | Miss Evict | Miss Evict | Hit Stream | Hit Evict |
| Device | 1 0 | 0 | Miss Evict | Miss Evict | 1 L2: Hit LRU; >1 L2: Coherent Cache Bypass | Hit LRU |
| | | 1 | Miss Evict | Miss Evict | 1 L2: Hit Stream; >1 L2: Coherent Cache Bypass | Hit Evict |
| System | 1 1 | 0/1 | Miss Evict | Miss Evict | Coherent Cache Bypass | NT0: Hit LRU; NT1: Hit Evict |

In TG_SPLIT mode, a load with SC=01 and NT=0 behaves as Miss LRU / Hit LRU / Hit LRU.
**Atomics**: SC0=1 returns the pre-op value. SC1 selects scope (0 = device, 1 = system). NT selects the LLC policy (0 = allocate, 1 = no-allocate).
**Scalar memory (GLC only)**: For reads, GLC=1 misses L1 and L2 and fetches from the fabric. For writes, both settings write through to L2; GLC=0 keeps the L1 copy across waves. For atomics, GLC=1 returns the pre-op value.

| Op | SC1 SC0 | CU cache | L2 |
|---|---|---|---|
| BUFFER_WBL2 | 0 x | — | NOP |
| | 1 0 | — | 1 L2: NOP; >1 L2: write back dirty |
| | 1 1 | — | write back dirty |
| BUFFER_INV | 0 0 | NOP | NOP |
| | 0 1 | invalidate only if TG Split | NOP |
| | 1 0 | invalidate | 1 L2: NOP; >1 L2: invalidate non-coherent lines |
| | 1 1 | invalidate | invalidate non-coherent lines |

**Float atomics (LDS and L2; issued as DS/Buffer/Flat/Global/Scratch)**: All float ADDs round to nearest-even.

| Atomic | LDS denorm | L2 denorm |
|---|---|---|
| PK_ADD_F16 / BF16 | Mode | Do not flush |
| ADD_F32 | Mode | Flush |
| MIN/MAX_F32, CMPST_F32, CMPST_F64 | Mode | N/A |
| MIN/MAX_F64 | Mode | Do not flush |
| ADD_F64 | Do not flush | Do not flush |

`denorm_single` controls F32, and `denorm_double` controls F64 and F16. MIN, MAX and CMP flush inputs only for the comparison, and return the unmodified selected source. CMPSWAP flushes its result when input flushing happens.
NaN rules: an SNaN operand (src0 checked first) returns that operand as a QNaN. Otherwise MAX orders QNaN < -inf < … < -0 < +0 < … < +inf, and MIN orders -inf < … < +inf < QNaN. CMPSWAP swaps only if neither operand is NaN and src0 == src1, with +0 == -0. ADD rules: -INF+INF=QNaN, -0+0=+0, NaN+NaN gives src0's NaN as a QNaN, and INF+finite keeps the INF sign.

## Key Takeaways
1. A V# must sit in 4 aligned SGPRs. Use `num_records` plus the raw-buffer check to mask tails for free: OOB loads give 0, and OOB stores and atomics are dropped.
2. SOFFSET is not part of the raw-buffer range check. Put the offsets you need bounds-checked in VADDR or inst_offset.
3. Use the SC1/SC0/NT bits to choose the cache scope and policy. Data shared across CUs needs device or system scope (SC1=1), which always misses the CU cache and bypasses L2 coherently when there is more than one L2. The alternative is an explicit BUFFER_WBL2 / BUFFER_INV.
4. Buffer-to-LDS works only for ubyte/sbyte/ushort/sshort/dword/format_x. M0[15:0] is the LDS offset.

## Connects To
- **ch03**: The MODE denorm bits, M0, and EXEC used by buffer ops and float atomics.
- **ch04**: Using s_waitcnt vmcnt to consume buffer-load results.
- **ch07**: Loading MFMA operands into AGPRs with the ACC bit.
- **ch08**: The scalar loads that fetch V# constants, and the scalar GLC semantics.
- **ch10**: FLAT, global and scratch, which use the same SC/NT controls.
- **ch11**: LDS as the target of buffer-to-LDS loads, and DS float atomics.
- **ch13**: The MUBUF/MTBUF encodings (OFFEN, IDXEN, SC0, SC1, NT, ACC, LDS fields).
