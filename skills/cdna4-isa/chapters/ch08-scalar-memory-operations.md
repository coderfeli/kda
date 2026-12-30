# Chapter 8: Scalar Memory Operations

## Core Idea
SMEM moves consecutive Dwords between memory and SGPRs through the scalar data cache, with no format conversion and no byte/short access: loads of 1-16 Dwords, stores of 1-4 Dwords, plus scalar atomics. Results can return out of order (even in pieces when a load spans two cache lines), so the only safe wait is `s_waitcnt lgkmcnt(0)`. SDST/SBASE alignment and the XNACK-replay "never overwrite your own sources" rule are correctness requirements.

## Key Concepts
- **SMEM**: Scalar load/store/atomic encoding for wave-uniform data (kernel args, V#s, ALU constants).
- **IMM / SOE**: `IMM=1`: OFFSET is a 21-bit immediate byte offset. `IMM=0`: `OFFSET[6:0]` names an SGPR or M0 holding an unsigned byte offset. `SOE=1` adds the SOFFSET SGPR (or M0). Stores and atomics may use only an immediate or M0, never an SGPR.
- **GLC**: Loads: L1 policy `0=hit_lru`, `1=miss_evict`. Stores: `0=write-combine`, `1=write-thru`. Atomics: `1` returns the pre-op value into SDATA.
- **Scalar memory clause**: A run of memory instructions of the same type; any non-memory instruction ends it.
- **XNACK replay hazard**: An SMEM may be replayed after an ATC XNACK, so it must not overwrite its own source SGPRs, and no clause member may overwrite another member's sources. Only exception: a lone single-Dword load in its own clause (it fully succeeds or fully fails).
- **Scalar atomics**: Same atomic set as vector memory, same addressing as SMEM loads/stores, naturally aligned, each in a single-instruction clause. A returning atomic may overwrite its own data source.
- **Scalar buffer access (`S_BUFFER_*`)**: V# in 4 aligned SGPRs, but only `base_address`, `stride`, `num_records`, `NV` are used. No swizzle; stride serves only the bounds check, so compute any `index*stride` in shader code and add it to the offset.
- **LGKM_CNT**: +1 per 1-Dword fetch, +2 per fetch of 2+ Dwords, decremented by the same amount on completion (see Source issues).

## Mental Models
- Think of SMEM as a uniform Dword pipe: align SDST to the load width (x2 even, x4/x8/x16 multiple of 4) and wait for lgkmcnt(0) before any consumer.
- Use `S_MEMREALTIME` for wall-clock timing (constant 100 MHz, unaffected by power modes or core clock changes) and `S_MEMTIME` for the 64-bit clock counter; both write an even pair SDST, SDST+1.
- Treat low address bits as silently discarded: 2 LSBs normally (also of V#.base), 6 LSBs for `S_DCACHE_DISCARD` (64-byte aligned).

## Anti-patterns
- **`s_waitcnt lgkmcnt(N>0)` after several SMEMs**: Out-of-order and partial returns make a non-zero count meaningless.
- **Destination overlapping a source SGPR in the same instruction or clause**: An XNACK replay reads the clobbered base/offset.
- **Misaligned SDST**: Silently invalid data. An out-of-range SDST skips the instruction; an out-of-range SBASE reads SGPR0.
- **Negative immediate making `inst_offset + (M0 or SGPR[offset])` negative**: Illegal and undefined.
- **Raw scalar access to private (scratch) space**: Use a buffer constant, or convert: `Addr = Addr - private_base + private_base_addr + scratch_baseOffset_for_this_wave`. The hidden private base is not readable through hardware; preload it into an SGPR or a constant buffer.

## Reference Tables

**SMEM fields (Table 39; bit positions from Table 75, section 13.2.1; ENCODING [31:26] = 110000)**

| Field | Bits | Notes |
|---|---|---|
| SBASE | [5:0] | SGPR pair (implied LSB 0) holding the address, or a 4-aligned quad holding a V# |
| SDATA | [12:6] | SGPR or VCC only, not EXEC or M0 |
| SOE | [14] | scalar offset enable |
| NV | [15] | non-volatile |
| GLC | [16] | cache policy / atomic return |
| IMM | [17] | immediate enable |
| OP | [25:18] | 8-bit opcode |
| OFFSET | [52:32] | 21-bit immediate, or SGPR address of the offset |
| SOFFSET | [63:57] | SGPR or M0, used only when SOE=1 |

**Address formation (section 8.2.1.1)**

| IMM | SOE | Address |
|---|---|---|
| 0 | 0 | `SGPR[base] + (SGPR[offset] or M0)` |
| 0 | 1 | `SGPR[base] + (SGPR[soffset] or M0)` |
| 1 | 0 | `SGPR[base] + inst_offset` |
| 1 | 1 | `SGPR[base] + inst_offset + (SGPR[soffset] or M0)` |

`S_SCRATCH_LOAD/STORE` scale the register term: `ADDR = SGPR[base] + inst_offset + {M0 | SGPR[offset] | 0} * 64`. All components are bytes with the 2 LSBs treated as zero.

**Alignment and bounds (section 8.4)**: SDST even for 2 Dwords (incl. S_MEMTIME), multiple of 4 for more, else invalid data. S_BUFFER_LOAD needs an even SBASE field (SGPR index multiple of 4). OFFSET has no alignment rule. Dwords whose address is out of range (clamped) are not accessed.

**Scalar GLC by operation (section 9.1.10.1)**

| Op | GLC=0 | GLC=1 |
|---|---|---|
| Read | may hit L1, persists across waves | misses L1 and L2, fetched from the data fabric |
| Write | misses L1, writes through to L2, persists in L1 | same, but no L1 persistence |
| Atomic | no pre-op return | returns pre-op value (neither persists in L1) |

**Opcodes (Table 76)**: `S_LOAD_DWORD{,X2,X4,X8,X16}`, `S_BUFFER_LOAD_DWORD{,X2,X4,X8,X16}`, `S_STORE_DWORD{,X2,X4}`, `S_BUFFER_STORE_DWORD{,X2,X4}`, `S_SCRATCH_LOAD/STORE_DWORD{,X2,X4}`, `S_DCACHE_INV{,_VOL}`, `S_DCACHE_WB{,_VOL}`, `S_DCACHE_DISCARD{,_X2}`, `S_MEMTIME`, `S_MEMREALTIME`, and `S_[BUFFER_]ATOMIC_<op>{,_X2}` for SWAP, CMPSWAP, ADD, SUB, SMIN, UMIN, SMAX, UMAX, AND, OR, XOR, INC, DEC. `S_DCACHE_INV/WB` act on the whole scalar cache and return nothing.

## Code Examples
Buffer-constant SMEM, the guide's pseudo-code one statement per line (section 8.2.1.1):
```
offset        = IMM ? OFFSET : SGPR[OFFSET]
m_base        = { SGPR[SBASE * 2 + 1][15:0], SGPR[SBASE] }
m_stride      = SGPR[SBASE * 2 + 1][31:16]
m_num_records = SGPR[SBASE * 2 + 2]
m_size        = (m_stride == 0) ? 1 : m_num_records
m_addr        = (SGPR[SBASE * 2] + offset) & ~0x3
SGPR[SDST]    = read_Dword_from_dcache(m_base, offset, m_size)
// extra Dwords go to SDST+1, SDST+2, ...; offset += 4 bytes per Dword
```
- **What it demonstrates**: The bound is num_records, or a single record when stride is 0.

Illustrative (LLVM AMDGPU syntax, not from the guide):
```asm
s_load_dwordx8  s[8:15], s[0:1], 0x20    ; SDST multiple of 4
s_load_dwordx2  s[16:17], s[0:1], 0x0    ; SDST even
s_waitcnt       lgkmcnt(0)               ; only 0 is safe for SMEM
```

## Source issues (CDNA4 guide)
- **Offset signedness**: Table 39 (8.1) says the IMM offset is *unsigned*; Table 75 (13.2.1) says *signed* ("signed offsets only work with S_LOAD/STORE"), and 8.2.1.1 discusses negative inst_offset. Assume signed for S_LOAD/S_STORE and never let the sum go negative.
- **GLC**: Table 39 describes only L1 policy; 9.1.10.1 and Table 75 say GLC=1 also bypasses L2, and they word stores differently.
- **Pseudo-code (8.2.1.1)**: mixes `SGPR[SBASE]` and `SGPR[SBASE*2]`, never uses `m_addr`, and reads stride as 16 bits word1[31:16], whereas Table 48 (9.1.8) has a 14-bit stride at 61:48 plus swizzle bits 62/63. Treat it as illustrative.
- Table 39 lists the buffer fields as base, stride, num_records; the text adds NV. 8.2.1 names a SOFFSET field that Table 39 omits.
- **LGKM accounting**: 8.3 decrements per completed instruction; 4.4 decrements by 1 per Dword returned and counts S_MEMTIME like `s_load_dwordx2`. Either way, only lgkmcnt(0) is meaningful.

## Key Takeaways
1. SMEM is Dword-only and wave-uniform: 1-16 Dwords per load, 1-4 per store.
2. Always `s_waitcnt lgkmcnt(0)` before consuming SMEM results.
3. Align SDST to 2 for x2 and to 4 for x4/x8/x16; keep a V# 4-SGPR aligned.
4. Never let an SMEM (or a clause neighbour) overwrite its base/offset SGPRs, except a lone 1-Dword load.
5. Stores and atomics take only an immediate or M0 offset; each atomic stands alone in its clause.

## Connects To
- **ch03**: M0, SGPR alignment and out-of-range GPR behaviour.
- **ch04**: `s_waitcnt`; LGKM_CNT is shared with LDS, FLAT and S_SENDMSG, so lgkmcnt(0) waits for those too.
- **ch09**: V# layout and cache-scope controls for vector memory.
- **ch12 / ch13**: Per-opcode semantics; SMEM encoding (13.2.1) and opcode numbers (Table 76).
