# Chapter 11: Data Share Operations

## Core Idea
LDS is a 64 kB per-CU banked scratchpad (32 banks x 512 Dwords, 4 bytes wide) accessed with per-lane VGPR addresses through `DS_*` instructions. Bank conflicts serialize accesses, so a DS op takes anywhere from 2 to 64 cycles. Offsets, the READ2/WRITE2 scaling rules, and M0 clamping determine the final address.

## Key Concepts
- **LDS**: An on-chip, low-latency RAM scratchpad next to the ALUs, with about one order of magnitude more effective bandwidth than uncached global memory. It supports full gather/scatter and write-to-read reuse. One workgroup can allocate up to 64 kB.
- **Banking**: 32 banks of 32-bit width, with Dwords laid out serially across banks, so `bank = (byte_addr >> 2) & 31`. All 32 banks can serve a load or store at once. Reads for a wavefront are dispatched over **four cycles in waterfall**.
- **Bank conflict**: Two or more accesses to the same bank at the same time. For indexed and atomic ops the hardware serializes them, which cuts effective bandwidth.
- **Indexed ops**: Plain LDS loads/stores between VGPRs and LDS, with a per-lane address.
- **Atomic ops**: Read-modify-write in LDS hardware (latency is spent in LDS, not in the ALUs), optionally returning the pre-op value to VGPRs.
- **LDS_BASE**: Assigned at wavefront creation and pointing at the physical LDS region of this wave/workgroup. VGPR addresses are relative to it.
- **M0 clamp**: `M0[16:0]` holds the byte size of the LDS segment and clamps the final address. Initialize M0 before LDS ops. Use `0xFFFFFFFF` for no clamping.
- **Direct-to-LDS loads**: Buffer loads can write into LDS directly and bypass VGPRs (see ch09). Otherwise global-to-LDS staging goes through registers: global to VGPR, then VGPR to LDS.
- **DS_PERMUTE / DS_BPERMUTE**: Cross-lane shuffles executed by the LDS hardware that do not write LDS memory.

## Reference Tables

**LDS instruction fields (Table 56, reconstructed from a garbled extraction)**

| Field | Bits | Description |
|---|---|---|
| OP | 7 | LDS opcode |
| GDS | 1 | 0 = LDS, 1 = GWS |
| OFFSET0 | 8 | Immediate byte offset (low) |
| OFFSET1 | 8 | Immediate byte offset (high). Single-address ops use `{offset1, offset0}` as one 16-bit unsigned offset. Two-address ops (READ2 etc.) use them as two separate 8-bit unsigned offsets |
| VDST | 8 | VGPR that receives the load result or atomic return value |
| ADDR | 8 | VGPR that supplies the byte address offset |
| DATA0 | 8 | VGPR for the first data source |
| DATA1 | 8 | VGPR for the second data source |
| (M0) | 32 | Implied. `M0[16:0]` = LDS segment byte size, used to clamp |

**Indexed load/store opcodes (Table 57)**

| Opcode family | Behavior |
|---|---|
| `DS_READ_{B32,B64,B96,B128,U8,I8,U16,I16}` | One value per lane. Signed types sign-extend to a Dword |
| `DS_READ2_{B32,B64}` | Two values at two addresses |
| `DS_READ2ST64_{B32,B64}` | Two values, offsets scaled by an extra x64 |
| `DS_WRITE_{B32,B64,B96,B128,B8,B16}` | Write one value |
| `DS_WRITE2_{B32,B64}` | Write two values |
| `DS_WRITE2ST64_{B32,B64}` | Write two values, offset x64 |
| `DS_WRXCHG2_RTN_{B32,B64}` | Exchange GPR with LDS memory |
| `DS_WRXCHG2ST64_RTN_{B32,B64}` | Exchange, offset x64 |
| `DS_PERMUTE_B32` | Forward permute, no LDS write: `LDS[dst] = src0; returnVal = LDS[thread_id]` (thread_id 0..63) |
| `DS_BPERMUTE_B32` | Backward permute, no LDS write: `LDS[thread_id] = src0; returnVal = LDS[dst]` |

**Timing**: 2 cycles at best, up to 64 cycles under worst-case bank conflicts.

## Code Examples
Address formation (from the guide):
```
// Single-address ops (DS_READ/WRITE_*, atomics)
LDS_Addr  = LDS_BASE + VGPR[ADDR] + {InstrOffset1, InstrOffset0}

// Two-address ops (READ2*, WRITE2*, WRXCHG2* only)
LDS_Addr0 = LDS_BASE + VGPR[ADDR] + InstrOffset0 * ADJ
LDS_Addr1 = LDS_BASE + VGPR[ADDR] + InstrOffset1 * ADJ
// ADJ = 4 for 8/16/32-bit data, 8 for 64-bit data; ST64 variants scale offsets by a further 64
```
- **What it demonstrates**: READ2/WRITE2 offsets count **elements**, not bytes. The 8-bit fields reach 255 x 4 B (B32) or 255 x 8 B (B64), and ST64 multiplies that by 64 for strided rows.

Illustrative usage (LLVM AMDGPU syntax, not from the guide):
```asm
ds_read2_b32      v[2:3], v1 offset0:0 offset1:16   ; bytes +0 and +64
ds_read2st64_b64  v[4:7], v1 offset0:0 offset1:1    ; bytes +0 and +512
ds_write_b128     v1, v[8:11] offset:1024           ; 16-bit byte offset
s_waitcnt         lgkmcnt(0)
```

**LDS atomics**: `DS_<atomicOp> OP, GDS=0, OFFSET0, OFFSET1, VDST, ADDR, Data0, Data1`. The data size (byte, word, Dword, double) is encoded in the op. The address is `LDS_BASE + VGPR[ADDR] + {InstrOffset1,InstrOffset0}`. For doubles, Data0, Data1 and VDST are VGPR pairs. Data sources must be VGPRs or constants, **never SGPRs**. FP-atomic denormal handling follows `MODE.FP_DENORM`. Rounding is fixed at round-to-nearest-even.

## Anti-patterns
- **Lanes hitting the same bank at the same time**: The hardware serializes them, up to 64 cycles. Pad or swizzle so that lanes touching addresses `(byte_addr>>2) & 31` spread across banks.
- **Treating READ2/WRITE2 offsets as bytes**: They are scaled by the element size (4 or 8), and by 64 more for ST64.
- **Expecting a single access from READ2 with distinct offsets**: Set both offsets to the same value to get one access (only DATA0 is used).
- **Feeding SGPRs as LDS atomic data**: Not allowed. Move the value to a VGPR first.
- **Forgetting M0**: The guide requires M0 to be initialized before LDS use, because it clamps the address.
- **GWS ops without an immediate wait**: Every GWS instruction must be followed immediately by `s_waitcnt 0`, and the VGPRs it uses must be even-numbered.

## Key Takeaways
1. Compute the bank as `(byte_addr / 4) % 32` and design layouts (padding/XOR swizzle) so the lanes of each access phase hit distinct banks.
2. Single-address DS ops get a free 16-bit immediate byte offset. Fold constant offsets into it instead of spending VALU adds.
3. READ2/WRITE2 cover two addresses per instruction with element-scaled 8-bit offsets. Use the ST64 forms for row strides that are multiples of 64 elements.
4. `ds_bpermute_b32` / `ds_permute_b32` give arbitrary cross-lane shuffles without touching LDS contents.
5. LDS completion is tracked by LGKM_CNT, so wait with `s_waitcnt lgkmcnt(...)` before using loaded data or reusing written LDS across waves (together with `s_barrier`).
6. Global to LDS normally goes through VGPRs. Buffer loads with direct-to-LDS skip the VGPR round trip.

## Connects To
- **ch02**: LDS geometry (64 kB, 32 banks x 512 x 4 B, 32 atomic units) and GWS overview.
- **ch04**: `s_waitcnt lgkmcnt`, `s_barrier`, and the required software waits around DS ops.
- **ch03**: M0 and MODE (FP_DENORM) state.
- **ch08**: SMEM shares the LGKM counter.
- **ch09**: Buffer loads that write directly to LDS.
- **ch12 / ch13**: The full DS opcode list and the DS microcode format.
