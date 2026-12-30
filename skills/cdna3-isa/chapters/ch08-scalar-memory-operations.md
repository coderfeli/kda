# Chapter 8: Scalar Memory Operations

## Core Idea
SMEM instructions move consecutive Dwords between memory and SGPRs through the scalar data cache, with no format conversion. Loads cover 1-16 Dwords and stores 1-4 Dwords. Results can return out of order, so the only safe wait is `s_waitcnt lgkmcnt(0)`. SDST/SBASE alignment and the XNACK-replay rule ("don't overwrite your own sources") are hard correctness requirements.

## Key Concepts
- **SMEM**: The scalar memory read/write/atomic encoding. It is meant for wave-uniform data such as kernel arguments, descriptors, and constants. No byte or short accesses and no data formatting.
- **IMM bit**: `IMM=1` means OFFSET is a 21-bit unsigned byte offset. `IMM=0` means `OFFSET[6:0]` names an SGPR or M0 that holds the offset. Stores and atomics may use only an immediate or M0, never an SGPR.
- **SOE (Scalar Offset Enable)**: Adds an SGPR/M0 soffset on top of the immediate (see the table below).
- **GLC**: Loads: `0=hit_lru`, `1=miss_evict` (L1 policy). Stores: `0=write-combine`, `1=write-thru`. Atomics: `1` returns the pre-op value into SDATA.
- **NV**: The non-volatile bit (1 bit in the encoding). It is also one of the four V# fields that SMEM buffer accesses use.
- **Scalar memory clause**: A run of memory instructions of the same type. Any non-memory instruction ends it.
- **XNACK replay hazard**: An SMEM may be replayed after an ATC XNACK, so it must not overwrite its own source SGPRs, and no instruction in a clause may overwrite another clause member's sources.
- **LGKM_CNT**: The counter that tracks outstanding SMEM. It increments by **+1 for a 1-Dword fetch** and **+2 for a fetch of 2+ Dwords**, and decrements by the same amount when the fetch completes.
- **Scalar buffer access**: An SMEM that uses a V# (4 SGPRs). Only `base_address`, `stride`, `num_records`, and `NV` are used. No swizzle. Stride is used only for bounds checking.

## Reference Tables

**SMEM encoding fields (Table 38)**

| Field | Bits | Notes |
|---|---|---|
| OP | 8 | Opcode |
| IMM | 1 | Offset interpretation (see above) |
| GLC | 1 | Cache policy / atomic return |
| SDATA | 7 | Destination or source SGPRs. Must be an SGPR or VCC, **not EXEC or M0** |
| SBASE | 6 | SGPR pair (implied LSB 0) holding the 64-bit address. For buffer ops, 4 SGPRs (4-aligned) holding the V# |
| OFFSET | 21 | Unsigned byte offset, or the SGPR holding it. Writes/atomics: M0 or immediate only |
| NV | 1 | Non-volatile |
| SOE | 1 | Scalar Offset Enable |

**Address formation (S_LOAD / S_STORE / S_DCACHE_DISCARD)**

| IMM | SOE | Address |
|---|---|---|
| 0 | 0 | `SGPR[base] + (SGPR[offset] or M0)` |
| 0 | 1 | `SGPR[base] + (SGPR[soffset] or M0)` |
| 1 | 0 | `SGPR[base] + inst_offset` |
| 1 | 1 | `SGPR[base] + inst_offset + (SGPR[soffset] or M0)` |

- `S_SCRATCH_LOAD / S_SCRATCH_STORE`: `ADDR = SGPR[base] + inst_offset + {M0 | SGPR[offset] | 0} * 64`.
- All address components are bytes, but the **2 LSBs are ignored** (Dword aligned). `S_DCACHE_DISCARD` ignores the **6 LSBs** (64-byte aligned).
- It is illegal/undefined for a negative `inst_offset` to make `inst_offset + (M0 or SGPR[offset])` negative.

**Alignment and bounds (Section 8.4)**

| Item | Rule | On violation |
|---|---|---|
| SDST, 2 Dwords (incl. S_MEMTIME) | Must be even | Invalid data |
| SDST, 4+ Dwords | Must be a multiple of 4 | Invalid data |
| SDST out of range | - | Instruction not executed |
| SBASE for S_BUFFER_LOAD | Even (the SGPR index is a multiple of 4) | Out-of-range SBASE uses SGPR0 |
| OFFSET | No alignment restriction | - |
| Memory address out of range (clamped) | - | Out-of-range Dwords are not accessed |

**Misc SMEM ops**

| Instruction | Effect |
|---|---|
| `S_DCACHE_INV` / `S_DCACHE_WB` | Invalidate / write back dirty data for the **entire** scalar data cache. Nothing is returned to SDST |
| `S_MEMTIME` | 64-bit shader clock counter into SDST, SDST+1 |
| `S_MEMREALTIME` | 64-bit real-time counter from a constant **100 MHz** clock (independent of power state and core clock) into SDST, SDST+1 |
| Scalar atomics | Same atomic set as vector memory, same addressing as SMEM loads/stores. GLC=1 returns the pre-op value |

## Code Examples
Buffer-constant SMEM address computation (the guide's pseudo-code, reformatted one statement per line):
```
offset        = IMM ? OFFSET : SGPR[OFFSET]
m_base        = { SGPR[SBASE * 2 + 1][15:0], SGPR[SBASE] }
m_stride      = SGPR[SBASE * 2 + 1][31:16]
m_num_records = SGPR[SBASE * 2 + 2]
m_size        = (m_stride == 0) ? 1 : m_num_records
m_addr        = (SGPR[SBASE * 2] + offset) & ~0x3
SGPR[SDST]    = read_Dword_from_dcache(m_base, offset, m_size)
// additional Dwords go to SDST+1, SDST+2, ...; offset += 4 per Dword
```
- **What it demonstrates**: SMEM buffer loads are bounds-checked against `num_records` (or a size of 1 when stride is 0). Any `index * stride` has to be added to the offset in shader code beforehand.

Illustrative usage (LLVM AMDGPU syntax, not from the guide):
```asm
s_load_dwordx4  s[8:11], s[0:1], 0x10   ; SDST 4-aligned, SBASE pair even
s_load_dwordx2  s[12:13], s[0:1], 0x0   ; SDST even
s_waitcnt       lgkmcnt(0)              ; out-of-order return: only 0 is safe
```

## Anti-patterns
- **Waiting for `lgkmcnt(N>0)` after several SMEMs**: SMEM returns out of order, and a fetch that crosses two cache lines can return in parts, so a partial count does not mean "the oldest load finished". Wait for 0.
- **Overwriting a source SGPR in the same instruction or clause**: An XNACK replay would then read the clobbered base or offset. The only exception is a lone single-Dword load in its own clause.
- **Batching scalar atomics in a clause**: Atomics must be in a single-instruction clause.
- **Misaligned SDST** (odd for x2, non-multiple of 4 for x4+): This silently returns invalid data.
- **Using SGPR offsets with S_STORE or atomics**: Only an immediate or M0 is allowed.
- **Expecting swizzled-buffer or stride-based addressing from S_BUFFER_LOAD**: Neither is supported.
- **Scalar access to private (scratch) space with raw addresses**: Either use a buffer constant or convert manually with `Addr = Addr - private_base + private_base_addr + scratch_baseOffset_for_this_wave`. The hidden private base is not readable by hardware, so it must be preloaded into an SGPR or provided through a constant buffer.

## Key Takeaways
1. Use SMEM only for wave-uniform data: Dword granularity, 1-16 Dwords per load, 1-4 per store.
2. Always follow SMEM with `s_waitcnt lgkmcnt(0)` before consuming the SGPRs.
3. Align SDST to 2 for x2 loads and to 4 for x4/x8/x16 loads. A V# in SBASE must be 4-SGPR aligned.
4. Never reuse an SMEM's source SGPRs as its destination inside a clause (XNACK replay).
5. Read `S_MEMREALTIME` (100 MHz) for wall-clock timing and `S_MEMTIME` for the shader clock. Both write an even SGPR pair.
6. Low address bits are dropped silently (2 bits normally, 6 bits for discard). Keep offsets Dword aligned.

## Connects To
- **ch04**: `s_waitcnt` and the LGKM counter, which LDS/GDS/message ops share with SMEM, so `lgkmcnt(0)` also waits for those.
- **ch09**: V# buffer-resource layout and the GLC/cache-policy ("Memory Scope and Temporal Control") semantics.
- **ch11**: LDS ops also drain through LGKM_CNT.
- **ch12**: The full S_LOAD/S_BUFFER_LOAD/S_STORE/S_ATOMIC opcode list.
- **ch13**: SMEM microcode bit layout.
