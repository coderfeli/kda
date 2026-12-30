# Chapter 4, part G: Global, Scratch and Flat Memory; Prefetch, Block, Multicast, Async, Transpose Loads, MWAIT
*Guide section 4.9 (4.9.1-4.9.11), printed pp 180-196 (PDF 189-205). §4.9.11 runs onto p196.*

## Core Idea
Global, scratch and flat are VMEM ops without a resource descriptor.
- **Global** requires every lane to address global memory. It uses only LOADcnt or STOREcnt and no LDS bandwidth, so
  prefer it.
- **Scratch** is per-lane private memory, swizzled by hardware from SCRATCH_BASE.
- **Flat** classifies each lane by aperture as global, scratch or LDS. It therefore counts on LOADcnt/STOREcnt *and*
  DScnt and needs both pipes.

MI400 adds the following on top of these encodings:
- a 24-bit signed IOFFSET and a SCALE_OFFSET bit
- global-shared scratch through flat pointers
- `*_PREFETCH_B8`
- 32-VGPR block load/store
- cluster multicast loads
- async global<->LDS copies (ASYNCcnt)
- transposing WMMA loads (`GLOBAL_LOAD_TR*`)
- memory monitor/wait

## Frameworks Introduced

**Pick the address space (§4.9, p180; §4.9.1, p183-185; §4.9.5, p189).** Use Global when you know every lane is
global. Use Scratch for the wave's own stack. It does no aperture check and no LDS access, and supports multi-DWORD and
misaligned access (misaligned is slower). Use Flat only for generic pointers. Flat issues to VMEM and LDS at the same
time, so both must be free. Flat loads issue at one per cycle in wave32, with 32- or 64-bit addresses; stores take
1 cycle plus 1 per DWORD written.

**Flat ordering (§4.9.1.1, p184).** Flat ops can complete out of order with each other: a WGP$ hit and an LDS hit have
different latencies. LOADcnt/STOREcnt decrement in order for the global lanes. DScnt decrements in order with other DS
ops but out of order with the VMEM path. VGPRs can be written in any order. After a flat op, wait on both counters.
Two in-flight flat loads to the same VGPR give a nondeterministic result.

**Addressing modes and ScaleFactor (§4.9.2, Table 77, p185-186).** The mode is chosen by SADDR (NULL or not), SVE
(scratch), and the opcode (GT, LDS).
`ScaleFactor = SCALE_OFFSET ? InstructionDataSize : 1`, where the size is 1, 2, 4, ... 16 bytes. Only the 32-bit VGPR
offset is scaled, and only in GVS (global and flat) and SV/SVS (scratch). Other modes ignore SO. IOFFSET is a 24-bit
*signed* byte offset everywhere except DS ops.
- How: keep an element index in the VGPR, set SO=1, and skip the VALU multiply.

**Flat aperture check (§4.9.2, p186-187).** It runs on the final 64-bit address, after IOFFSET is added (p183):
```
isLDS     = (ADDR[63:32] == {SH_MEM_BASES.SHARED_BASE[15:0], 16'b0000})
isScratch =  ADDR[63:58] ==  SH_MEM_BASES.PRIVATE_BASE[15:10]
isHole    =  ADDR[63:56] != (all zeros or all ones) && !isLDS && !isScratch
isGlobal  = !isLDS && !isScratch && !isHole
```
For an LDS lane, the address wraps silently. The only check is `LDS_ADDR.U32 = addr[31:0] < LDS_SIZE`, with the address
zero-extended. Many virtual addresses therefore alias the same LDS byte (p183).

**Global shared scratch (§4.9.1.1, p184; §4.9.2.1, p187-188).** A flat pointer in the scratch aperture can address
*any* wave's scratch, because the lane ID sits in address bits [56:52]. Scratch swizzles at 4-byte granularity, so only
DWORD pointers are supported. 4-byte flat atomics on scratch work; 8-byte ones return MEMVIOL and do not execute. The
signed VA range [-2^38, 2^38) must stay unmapped.
`FLAT_SCRATCH_BASE` (wave32) = `{PRIVATE_BASE[63:58], 1'b0, 5'b0, SCRATCH_BASE[56:7], 2'b0}`. It can be read as an ALU
operand; used as 64 bits, `FLAT_SCRATCH_BASE_LO` gives the whole value.
- Derived (wave32): `SWIZZLE(off, TID) = (off>>2)*128 + TID*4 + (off&3)`. Private DWORD *k* of all 32 lanes is one
  128-byte block at `SCRATCH_BASE + 128*k`.

**Memory errors (§4.9.3, p188).** Error sources: an invalid address (no aperture), a write to a read-only page,
misaligned data (scratch may be misaligned), and an LDS address outside [0, LDS_SIZE-1]. Faulting lanes drop stores and
read 0. The fault is reported as MEMVIOL, which sets the wave's MEMVIOL bit and traps.

**VMEM prefetch (§4.9.6, p189).** `FLAT_PREFETCH_B8` and `GLOBAL_PREFETCH_B8` prefetch the whole cache line around each
EXEC-enabled lane's byte address. Global supports GV or GVS, not GT.
- No data returns and LOADcnt is untouched. **XCNT** is incremented, and the op is XACKed (no xnack-retry). A failed
  translation is reported to the host.
- The flat form skips lanes that map to LDS. SCOPE selects the cache level (table below), and TH applies as for
  GLOBAL_LOAD.

**Block VGPR load/store (§4.9.7, p190).** `GLOBAL_LOAD_BLOCK`/`GLOBAL_STORE_BLOCK` support GV and GVS (not GT).
`SCRATCH_LOAD_BLOCK`/`SCRATCH_STORE_BLOCK` support SS, SV and SVS (not ST). They move up to 32 consecutive VGPRs per
lane to consecutive DWORDs, masked by M0. The whole block is **one** LOADcnt or STOREcnt event.
```
for (n = 0..31) { if (M0[n]) load/store using IOFFSET and VGPR[vdst/vdata + n];  IOFFSET += 4 bytes }   // M0==0: nothing
```
Out-of-range VGPRs are checked per DWORD: loads ignore them, and stores read VGPR0 instead. Out-of-range addresses
follow the global and scratch rules.

**Cluster multicast load (§4.9.8, p191-192).**
- Ops: `CLUSTER_LOAD_B{32,64,128}` (to VGPRs, LOADcnt) and `CLUSTER_LOAD_ASYNC_TO_LDS_B{32,64,128}` (to LDS, ASYNCcnt).
  Both are global GV/GVS loads plus a workgroup mask in M0 (table below).
- One wave per masked workgroup must issue the same request with the same M0. Data returns once all have requested or
  a configurable timeout fires; late requesters get a separate broadcast. If the M0 values differ, the loads may not be
  combined.
- The load force-misses the WGP$ regardless of SCOPE/TH. Only the requesting wave's counter decrements, so signal
  other waves with barriers or atomics.
- Ordering holds only against loads on the same counter. The GL1 merges at most 5 requests, so amplification is at most
  5x (p191).

**Async global<->LDS copy (§4.9.9, p192-193).** New in MI400. Ops: `GLOBAL_LOAD_ASYNC_TO_LDS_B{8,32,64,128}` and
`GLOBAL_STORE_ASYNC_FROM_LDS_B{8,32,64,128}` in the VGLOBAL encoding.
- No VGPR data is moved. VADDR (plus optional SADDR) gives the global address. The VGPR named by VDST (loads) or VSRC
  (stores) gives the per-lane LDS address.
- Modes are GV `INST_OFFSET + VADDR[63:0]` and GVS `INST_OFFSET + SADDR[63:0] + VADDR[31:0]*ScaleFactor`. As printed,
  INST_OFFSET is also added to the LDS address.
- **Ordering**: both directions count on **ASYNCcnt**; wait with `S_WAIT_ASYNCCNT`. They are ordered with each other
  for global-memory access. LDS writes can land out of order, even between two loads.
- "Done" is in order among loads and in order among stores, but loads and stores are not ordered against each other.
  `DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64` stays in order with async loads.
- **Direct-copy condition**: a 128-byte-aligned access can be "direct": it bypasses the WGP$ to the next cache level or
  to LDS without disturbing WGP$ contents (p193).

**WMMA transpose loads (§4.9.10, p193-195).** These load a tile stored in the opposite major order to what WMMA needs
and transpose it into the WMMA VGPR layout (ch04e).
- Wave32-only. Fields are identical to GLOBAL_LOAD_B64/B128, and the ops count on **LOADcnt**. Misaligned addresses are
  allowed but slower.
- EXEC must be all ones; EXEC==0 makes the op an S_NOP, and anything else is undefined. An XNACK replay replays all
  lanes and ignores the XNACK mask.
- Each lane addresses one contiguous run along M (A-matrix) or N (B-matrix) at a single K (lane maps below). Dense
  memory: A row-major MxK `addr = (col + row*K)*ElementSize`; B column-major KxN `addr = (col*N + row)*ElementSize`.

**Memory monitor and wait (§4.9.11, p195-196).**
- `GLOBAL_LOAD_MONITOR_{B32,B64,B128}` and `FLAT_LOAD_MONITOR_{B32,B64,B128}` are normal loads that also set the
  wave's MWAIT bit and tag the GL2 line with "M". A flat monitor that hits LDS clears MWAIT at once; one that hits the
  hole gets MEMVIOL.
- A write to, eviction of, or flush of *any* monitored line wakes *all* waiting waves and clears MWAIT. Wake-ups can be
  false, so re-load to confirm, or monitor and sleep again.
- `S_MONITOR_SLEEP` is S_SLEEP (limit 8000 clocks) that skips if MWAIT==0 and wakes when MWAIT reaches 0. Both sleep
  forms consume a "sleep credit" left by an earlier unconsumed wake event.
- Alignment follows the atomic rules: unaligned mode gives MEMVIOL, and DWORD mode forces payload alignment.
  FLAT_LOAD_MONITOR_B64/_B128 into the scratch aperture gives MEMVIOL.
- Set SCOPE so the load misses L0 and reaches GL2. MWAIT is readable in IB_STS2 and is not saved by CWSR.
- **BUG (MI450 A0 and B0)**: do not use the sleep-forever form; the wave may never wake (p196).

## Key Concepts
- **SADDR**: 7-bit field. NULL selects GV, a 64-bit VGPR address. Non-NULL selects GVS: a 64-bit SGPR base plus a
  32-bit VGPR offset. For scratch it supplies a signed 32-bit SGPR offset.
- **IOFFSET**: 24-bit signed byte immediate. In scratch ST mode it must be payload-aligned: 4 B for 1 DWORD, 16 B for
  4 DWORDs.
- **GT mode**: `SGPR_U64 + IOFFSET + TID*4`, used only by GLOBAL_LOAD_ADDTID_B32 and GLOBAL_STORE_ADDTID_B32.
- **SCRATCH_BASE**: 64-bit per-wave pointer to private scratch, 0 if none. Readable via S_GETREG_B32.
- **FLAT_SCRATCH_BASE_LO/HI**: ALU-readable flat address of this wave's scratch, used for private-to-flat casts.
- **Aperture**: SH_MEM_BASES SHARED_BASE / PRIVATE_BASE windows that classify each flat lane.
- **XCNT**: memory ops issued but not yet address-translated (ch04b). Prefetch increments it.
- **ASYNCcnt**: counter for async copies, async cluster loads and the async LDS barrier arrive.
- **WGinCluster**: a workgroup's index in its cluster. Bit n of the multicast M0 mask selects workgroup n.
- **MWAIT**: wave bit set by LOAD_MONITOR and cleared by a GL2 wake-up. Read it in IB_STS2.

## Mental Models
- Think of flat as "global + DS issued together". It pays both paths and both counters, so emit global_/scratch_
  whenever the address space is known.
- Think of a scratch-aperture address as `lane[56:52] | dword_address[51:2]`. A pointer names one lane's DWORD.
- Use async-to-LDS (or TDM) instead of global_load then ds_store. It frees VGPRs and VALU slots. Align each copy to
  128 B for the direct path.
- Use cluster multicast when the workgroups of a cluster load the same GEMM panel. Expect at most 5x fan-out.
- Use `GLOBAL_LOAD_TR*` / `DS_LOAD_TR*` when the tile is K-contiguous but WMMA wants M/N-contiguous, or the reverse.
  Otherwise use plain B64/B128 loads.

## Anti-patterns
- **Only LOADcnt after a flat load**: lanes that resolved to LDS complete on DScnt (p184).
- **8-byte flat atomics through scratch pointers**: MEMVIOL, and the atomic does not execute.
- **Partial EXEC on GLOBAL_LOAD_TR\***: undefined (p194). DS_LOAD_TR ignores EXEC instead.
- **Expecting prefetch to signal or fault the wave**: nothing returns and LOADcnt does not move.
- **Different M0 values across cooperating multicast waves**: the loads are not combined.
- **Reusing an async LDS buffer after waiting on LOADcnt**: async ops count on ASYNCcnt, and load-vs-store completion is
  unordered.
- **Block load destination overlapping its address VGPRs**: may defeat XNACK replay (p190; the wording is ambiguous).
- **S_MONITOR_SLEEP without a timeout**: can hang on MI450 A0 and B0.

## Reference Tables

**VFLAT / VGLOBAL / VSCRATCH fields (§4.9, p181)**

| Field | Size | Description |
|---|---|---|
| OP | 8 | Opcode |
| VADDR | 8 | Address or offset VGPR; a 64-bit address has LSBs in ADDR and MSBs in ADDR+1. Flat: address. Global, SADDR=NULL: address. Global, SADDR set: unsigned byte offset. Scratch: signed byte offset if SVE=1 |
| VSRC | 8 | First store-data VGPR (0-4 DWORDs) |
| VDST | 8 | Return VGPR (load data or atomic pre-op value) |
| SCOPE / TH | 2 / 3 | Scope / temporal hint; for atomics, TH selects return of the pre-op value |
| NV | 1 | Non-volatile |
| IOFFSET | 24 | Signed byte offset |
| SADDR | 7 | NULL = disabled. Flat: non-NULL = GVS. Scratch: signed 32-bit SGPR offset. Global: 64-bit unsigned base SGPR pair |
| SVE | 1 | Scratch VGPR enable |
| SCALE_OFFSET (SO) | 1 | Scale the offset GPR by the data size (new, red) |

**Instruction set (Table 76, p181-183; rows from PREFETCH down come from §4.9.6-4.9.11).** "-" means the op does not
exist.

| Class | Flat | Global | Scratch |
|---|---|---|---|
| Loads U8, I8, U16, I16, D16_{U8,I8,B16}, D16_HI_{U8,I8,B16}, B32, B64, B96, B128 | yes | yes | yes |
| Stores B8, D16_HI_B8, B16, D16_HI_B16, B32, B64, B96, B128 | yes | yes | yes |
| LOAD_ADDTID_B32, STORE_ADDTID_B32 | - | yes | - |
| Atomics: SWAP, CMPSWAP, ADD/SUB_U32/U64, ADD_F32, ADD_F64, PK_ADD_{F16,BF16}, MIN/MAX_{I32,U32,I64,U64}, MIN/MAX_NUM_{F32,F64}, AND/OR/XOR, INC/DEC (B32/B64 forms) | yes | yes | - |
| ATOMIC_COND_SUB_U32 (return pre-op only) | yes | yes | - |
| ATOMIC_SUB_CLAMP_U32, ATOMIC_ORDERED_ADD_B64 (return pre-op only) | - | yes | - |
| GLOBAL_INV, GLOBAL_WB, GLOBAL_WBINV | - | yes | - |
| PREFETCH_B8; LOAD_MONITOR_{B32,B64,B128} | yes | yes | - |
| LOAD_BLOCK, STORE_BLOCK | - | yes | yes |
| CLUSTER_LOAD_*, *_ASYNC_*LDS_*, LOAD_TR* (VGLOBAL) | - | yes | - |

GL2 supports COND_SUB and SUB_CLAMP only in their returning form (p183).

**Dependency counter by instruction class (§4.9.1-4.9.11; Table in §4.3.7, p87-88)**

| Instruction class | Counter(s) |
|---|---|
| FLAT load, atomic with return | LOADcnt + DScnt |
| FLAT store, atomic without return | STOREcnt + DScnt |
| GLOBAL/SCRATCH load, atomic with return, GLOBAL_INV | LOADcnt |
| GLOBAL/SCRATCH store, atomic without return, GLOBAL_WB, GLOBAL_WBINV | STOREcnt |
| FLAT/GLOBAL_PREFETCH_B8 | none (XCNT incremented) |
| *_LOAD_BLOCK / *_STORE_BLOCK | LOADcnt / STOREcnt, one count per block |
| CLUSTER_LOAD_B{32,64,128} | LOADcnt |
| CLUSTER_LOAD_ASYNC_TO_LDS_B*, GLOBAL_LOAD_ASYNC_TO_LDS_B*, GLOBAL_STORE_ASYNC_FROM_LDS_B* | ASYNCcnt |
| DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64 | ASYNCcnt |
| GLOBAL_LOAD_TR* | LOADcnt |
| DS_LOAD_TR* | DScnt (LDS op) |
| GLOBAL/FLAT_LOAD_MONITOR_* | regular load counters (not restated in §4.9.11) + MWAIT bit |

**Table 77 - Addressing modes and formulas (§4.9.2, p185-186)**

| Type | Mode | SVE | SADDR | Address |
|---|---|---|---|---|
| Scratch | SV | 1 | NULL | SCRATCH_BASE_U64 + SWIZZLE(VGPR_offset_I32*ScaleFactor + IOFFSET_I24, TID) |
| Scratch | SS | 0 | !NULL | SCRATCH_BASE_U64 + SWIZZLE(SGPR_offset_I32 + IOFFSET_I24, TID) |
| Scratch | ST | 0 | NULL | SCRATCH_BASE_U64 + SWIZZLE(IOFFSET_I24, TID) |
| Scratch | SVS | 1 | !NULL | SCRATCH_BASE_U64 + SWIZZLE(SGPR_offset_I32 + VGPR_offset_I32*ScaleFactor + IOFFSET_I24, TID) |
| Flat, Global | GVS | ignored | !NULL | SGPR_U64 + (VGPR_I32*ScaleFactor) + IOFFSET_I24 |
| Flat, Global | GV | ignored | NULL | VGPR_U64 + IOFFSET_I24 |
| Global only | GT | by opcode | | SGPR_U64 + IOFFSET_I24 + ThreadID*4 |
| LDS (DS ops) | LDS | by opcode | | VGPR_addr_U32 + IOFFSET_U16, relative to the wave's LDS allocation |

Scratch (p186):
- The offsets inside SWIZZLE add like V_ADD_U32: `PreSwizzle_U32 = (VgprI32*scaleFactor + SgprI32 + InstOffsetI32) &
  0xFFFFFFFF`.
- `FinalADDR = scratch_base_u64 + zeroExt(SWIZZLE(PreSwizzle_U32, TID))`.
- The combined offset must be non-negative; the SGPR and VGPR offsets are signed 32-bit.

**Flat per-aperture address (§4.9.2, p187)**

| Aperture | Address calculation |
|---|---|
| GLOBAL | mem_addr = addr |
| SCRATCH | addr[57]==0: mem_addr = {addr[51:2], addr[56:52], addr[1:0]} (wave32 space) |
| LDS | LDS_ADDR.U32 = addr[31:0]; wraps undetected; only check LDS_ADDR.U32 < LDS_SIZE (zero-extended) |
| Hole | Memory violation |

**Prefetch SCOPE (§4.9.6, p189)**

| SCOPE | Effect |
|---|---|
| 0 (WGP) | Fills all cache levels on a miss. A WGP$ hit stops it there, so higher levels may not get the line |
| 1 (SE), 2 (DEV), 3 (SYS) | Not into WGP$; brought into GL2 |

**Multicast M0 (§4.9.8, p191)**

| M0 bits | Meaning |
|---|---|
| [n], n in 15:0 | 1 = deliver to workgroup n of the cluster, 0 = workgroup n does not receive the data |
| [15:0] == 0 | Not multicast: return only to the requesting WGP |
| [16] | 1 = early timeout (return as soon as the cache supplies data, to whoever has requested); 0 = standard timeout |

**Async copy fields, VGLOBAL encoding (§4.9.9, p192-193)**

| Field | Size | Description |
|---|---|---|
| OP | 8 | GLOBAL_LOAD_ASYNC_TO_LDS_B{8,32,64,128}, GLOBAL_STORE_ASYNC_FROM_LDS_B{8,32,64,128} |
| VADDR | 8 | Global address (64-bit, SADDR NULL) or 32-bit unsigned byte offset (SADDR set) |
| VSRC / VDST | 8 / 8 | LDS address for stores / loads |
| SCOPE / TH | 2 / 3 | Scope / temporal hint |
| IOFFSET | 24 | Signed byte offset |
| SADDR | 7 | 64-bit unsigned base SGPR pair; NULL disables |
| SVE | 1 | Unused, set to 0 |

**Transpose-load instructions (§4.9.10.2, p195)**

| Instruction | Tile | Element | Dest VGPRs (bits/lane) | Use when |
|---|---|---|---|---|
| GLOBAL_LOAD_TR16_B128 | 16x16 | 16-bit | 4 (128) | memory column-major, VGPR row-major (row-major memory: GLOBAL_LOAD_B128) |
| GLOBAL_LOAD_TR8_B64 | 16x16 | 8-bit | 2 (64) | memory column-major, VGPR row-major (row-major memory: GLOBAL_LOAD_B64) |
| GLOBAL_LOAD_TR6_B96 | 16x32 | 6-bit | 3 (96) | memory column-major, VGPR row-major |
| GLOBAL_LOAD_TR4_B64 | 16x32 | 4-bit | 2 (64) | memory column-major, VGPR row-major |

For a column-major VGPR layout, swap Row and Column in the memory-order column (p195).

**Transpose-load lane maps, A-matrix M x K (figure p194, rebuilt from a 400-450 dpi render).** Each lane's address
points at one contiguous run along M at one K. The figure labels the 16x16 ops TR_B128 / TR_B64.

| Lanes | TR16_B128: K, M (8 x 16b) | TR8_B64: K, M (8 x 8b) | TR6_B96: K (M 0-15) | TR4_B64: K (M 0-15) |
|---|---|---|---|---|
| 0-3 | K 0-3, M 0-7 | K 0-3, M 0-7 | K 0-3 | K 0-3 |
| 4-7 | K 4-7, M 0-7 | K 0-3, M 8-15 | K 8-11 | K 4-7 |
| 8-11 | K 0-3, M 8-15 | K 4-7, M 0-7 | K 4-7 | K 16-19 |
| 12-15 | K 4-7, M 8-15 | K 4-7, M 8-15 | K 12-15 | K 20-23 |
| 16-19 | K 8-11, M 0-7 | K 8-11, M 0-7 | K 16-19 | K 8-11 |
| 20-23 | K 12-15, M 0-7 | K 8-11, M 8-15 | K 24-27 | K 12-15 |
| 24-27 | K 8-11, M 8-15 | K 12-15, M 0-7 | K 20-23 (inferred) | K 24-27 |
| 28-31 | K 12-15, M 8-15 | K 12-15, M 8-15 | K 28-31 | K 28-31 |

Derived lane formulas (lane L):
- TR16: `K = (L&7) + 8*((L>>4)&1)`, `Mstart = 8*((L>>3)&1)`.
- TR8: `K = 4*(L>>3) + (L&3)`, `Mstart = 8*((L>>2)&1)`.
- TR6: `K = 16*(L>>4) + 8*((L>>2)&1) + 4*((L>>3)&1) + (L&3)`.
- TR4: `K = (L&7) + 8*((L>>4)&1) + 16*((L>>3)&1)`.

B-matrix loads are the same with N in place of M (p194).

## Code Examples
Private-to-flat pointer cast, wave32, input in v0 (§4.9.2.1, p188). Only the shift amount depends on wave size.
```
// For wave32:     Addr = (TID[4:0] << 52) + FLAT_SCRATCH_BASE + privateAddr
v_mbcnt_lo_u32_b32 v1, -1, 0                                   // TID per lane
v_lshlrev_b32      v1, 20, v1                                  // TID into address bits [56:52]
v_add_co_u32       v2, vcc_lo, FLAT_SCRATCH_BASE_LO, v0
v_add_co_ci_u32    v3, vcc_lo, FLAT_SCRATCH_BASE_HI, v1, vcc_lo
flat_store_b32     v(data), v[2:3]
```
Prefetch syntax (p189) and async-load GVS semantics (p193):
```
GLOBAL_PREFETCH_B8 null, V0, #inst_offset, Scope, Temporal       // FLAT_PREFETCH_B8 identical
for lane in 0..31: for byte in 0..nbytes-1:                        // B8=1, B32=4, B64=8, B128=16
    LDS[VGPR[VDST][lane] + byte + INST_OFFSET] =
        GLOBAL_MEMORY[(VGPR[VADDR][lane]*ScaleFactor) + SGPR[SADDR] + INST_OFFSET + byte]
```

## Key Takeaways
- IOFFSET is 24-bit signed. SADDR selects GV vs GVS (global/flat) or the SGPR offset (scratch). SO scales the 32-bit
  VGPR offset in GVS, SV and SVS.
- Flat = LOADcnt/STOREcnt + DScnt and both pipes. Prefer global_/scratch_.
- Async copies and async cluster loads count on ASYNCcnt, and load/store completion is mutually unordered. 128-byte
  alignment enables the direct path that bypasses the WGP$.
- Multicast M0: [15:0] is the workgroup mask, [16] is early timeout. It always misses the WGP$, needs the same M0
  everywhere, and gives at most 5x fan-out.
- `GLOBAL_LOAD_TR16_B128/TR8_B64/TR6_B96/TR4_B64` are wave32-only, need all-ones EXEC and count on LOADcnt. Use the
  lane maps above.
- Prefetch does not touch LOADcnt (XCNT only). A block op moves up to 32 VGPRs for one counter tick.
- No sleep-forever `S_MONITOR_SLEEP` on MI450 A0/B0.

## Connects To
- ch04b-dependencies-and-scheduling.md: `s_wait_loadcnt/storecnt/dscnt/asynccnt/xcnt`, VM_VSRC, memory hazards.
- ch04a-formats-flow-control-barriers.md: SCOPE/TH, NV, S_SLEEP and sleep credits, cluster barriers.
- ch04e-wmma.md: VGPR operand layouts produced by GLOBAL_LOAD_TR*.
- ch04f-lds-and-buffer.md: DS_LOAD_TR*, LDS barrier atomics paired with async copies, buffer addressing and OOB.
- ch04h-tdm-and-float-atomics.md: TDM (built on async and cluster loads), float atomics.
- ch02-shader-concepts.md: clusters and WGinCluster, memory ordering.
- ch03-wave-state.md: SCRATCH_BASE, SH_MEM_BASES, IB_STS2.MWAIT, alignment modes.
- ch06-traps-and-exceptions.md: MEMVIOL and XNACK replay.
- ch11-microcode-formats.md: VFLAT/VGLOBAL/VSCRATCH bit layouts and opcode numbers.

## Source notes
- Rebuilt from page images: the lane-map figure (p194; TR6 lanes 24-29 are elided with "..." and inferred), Table 77,
  the field tables (p181, p192), the aperture table (p187), and the [-2^38, 2^38) range (superscripts lost in the text).
- The GVS VGPR offset's signedness is inconsistent. Table 77 writes VGPR_I32, and the VADDR row says "32 bit signed
  offset". The same row, the SADDR row and the async table (p192) say *unsigned*.
- The timing of the aperture check is inconsistent. §4.9.1.1 (p183; "after" marked changed) checks after IOFFSET is
  added. §4.9.3 (p188) checks the invalid address before offsets.
- The async-store pseudo-code (p193) takes the LDS address from VDST, while the field table says VSRC. It loops
  "thread 0..31 or 63" and "dword 0..3" but indexes by lane and byte.
- The opcode lists (p7, p337) include CLUSTER_LOAD_ASYNC_TO_LDS_B8, but §4.9.8 lists only B{32,64,128}.
- §4.9.10.2 says "These two instructions ... 8-bit or 16-bit 16x16" but lists four. The figure titles use the pre-rename
  names GLOBAL_LOAD_TR_B128/TR_B64 (renamed to TR16_B128/TR8_B64, p7).
- p190 says "Block loads must load data into their own source VGPRs. This can prevent successful instruction replay
  after an XNACK-retry". It probably means destinations that overlap the address VGPRs break replay; the text is
  unclear.
- AMD-internal (grey/orange) text: prefetch "no delay except VM_VSRC" (p189), GT/ST block modes "fall out" of the
  design (p190), the GL1 5x merge limit (p191), and the GL2 monitor behaviour notes (p196).
- §4.9.2.1 also gives a wave64 FLAT_SCRATCH_BASE; irrelevant on gfx1250. Global shared scratch is described for MI450.
  The sleep-forever bug affects MI450 A0 and B0. Nothing here is marked MI430-only.
