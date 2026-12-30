# Chapter 4, part H: Tensor Data Mover and Float Memory Atomics
*Guide sections 4.10-4.11, printed pp 196-209.*

## Core Idea
The Tensor Data Mover (TDM) is a DMA engine on the VMEM (TX) path. The p223 diagram shows one "DMA (TDM)" block per SIMD row.
One wave-level instruction moves a tile (a sub-box of an up-to-5D
tensor) between global memory and LDS. A descriptor (D#) built in SGPRs describes the tile. The instruction uses no VGPRs,
ignores EXEC, is tracked by its own counter (TENSORcnt) and runs in parallel with the shader. Optional features: LDS padding,
gather/scatter of rows, descriptor iteration, cluster multicast, and an LDS barrier-arrive atomic on completion (§4.10, p196-197).
Float memory atomics (LDS, buffer, flat/global/scratch): float atomic add always rounds to nearest even, all report no exceptions, and flush denormals
depending on where they execute (LDS, L2 or data fabric) (§4.11, p206-209).

## Frameworks Introduced
**Tensor instruction model (§4.10.1, p197-198)**: `TENSOR_LOAD_TO_LDS` (memory to LDS) and `TENSOR_STORE_FROM_LDS` (LDS to memory)
are encoded as VIMAGE (the text also says VGLOBAL). VADDR0-3 hold SGPR numbers, not VGPRs. The hardware applies the instruction
once per wave, not per lane: it issues even when EXEC==0, and which lanes are enabled makes no difference.
- Ordering: tensor ops from one wave complete in order with each other, loads and stores included. They are unordered with
  other waves and with every other kind of memory instruction. "Done" comes back once per instruction.
- Restriction: tensor instructions may not appear inside an `s_clause`.
- Per-lane DMA (CUDA memcpy_async style): the compiler must waterfall over lanes, one TDM op per unique request (p197).
- TENSOR_STOP and TENSOR_SAVE do not exist on MI450. Ignore references to them (p197).
- Behind the scenes the TDM issues GLOBAL_LOAD_ASYNC_TO_LDS, CLUSTER_LOAD_ASYNC or GLOBAL_STORE_ASYNC_FROM_LDS (p198).

**D# size selection (§4.10.1, p197)**: Groups 0 and 1 (4 + 8 SGPRs) describe tensors up to 2D. Add groups 2 and 3 (4 + 4 SGPRs)
for 3D-5D, iteration or gather. VADDR2 and VADDR3 must both be NULL (0x7C) or both non-NULL. So 12 SGPRs cover 2D and 20 SGPRs
cover 5D (derived).

**Addressing (§4.10.2, p198-199)**: element units are `data_size` bytes. `global_addr` points at the **tile start**, not the
tensor start. In the 2D case `tensor_dim0_stride` is the row pitch, in elements.
`addr = global_addr + data_size*(x + y*tensor_dim0_stride + z*tensor_dim1_stride + zz*tensor_dim2_stride)`.
In LDS the tile is stored densely: `lds_addr + (X + Y*tile_dim0)*data_size` (diagram, p199), plus any padding.

**Out-of-bounds (§4.10.2 p199, §4.10.7 p205)**: tile elements past `tensor_dimN` (the positive end) read as zero, and stores to
them are dropped. Use this to handle ragged edges without masking.

**LDS padding (§4.10.2, p199-200)**: applies only to memory-to-LDS copies; stores ignore it, because there is no de-padding.
After every `2^(pad_interval+1)` DWORDs written, the LDS address skips `pad_amount+1` DWORDs. Skipped locations are not zeroed.
Padding beyond the workgroup's LDS allocation is ignored. `pad_interval` and `pad_amount` must both be zero or both non-zero,
otherwise results are unpredictable. `tile_dim0` must be a multiple of 4 bytes for padding to work (p203).
Use padding to avoid LDS bank conflicts or to prepare a transpose layout. Guide example: a 16x8 tile, pad every 16 DWORDs with
4 DWORDs (p200). That is pad_interval=3, pad_amount=3 (derived).

**Completion barrier (§4.10.3, p200)**: with `atomic_barrier_enable=1`, the TDM sends `DS_ATOMIC_ASYNC_BARRIER_ARRIVE` on the
64-bit LDS word at `atomic_barrier_address` when the op completes. It is sent even when `tile_dim0==0` (the op is skipped). It
is not sent for `count==0` (NULL tensor) (p201, p204). Use it to signal consumer waves through an LDS async barrier instead of
having every wave poll TENSORcnt.

**Multicast (§4.10.3, p200; Table 80)**: when `workgroup_mask != 0` on `TENSOR_LOAD_TO_LDS`, the TDM uses CLUSTER_LOAD_ASYNC,
so one fetch fills the LDS of every masked workgroup in the cluster. Stores ignore the mask. `early_timeout` tells GL1 to return
data to the requesters it already has as soon as GL2 returns it.

**Descriptor iteration (§4.10.3.1, p200-201)**: for 2D and 3D tensors only. Set `iterate_enable=1`: group 2 then holds
`lds_addr_increment`, `global_addr_increment` (both in data_size units) and `iterate_count`, which runs the descriptor 1-256
times. Use it to gather every Nth row into consecutive compact LDS tiles with a single instruction. It is ignored when gather
mode is on.

**Gather/scatter (§4.10.3.2, p201)**: for 2D tiles only. Set group-0 bit 31 (Gather Mode). Groups 2 and 3 then hold row indices:
16 x 16-bit indices (bit 30 = 0) or 8 x 32-bit indices (bit 30 = 1). `tile_dim1` gives the number of valid indices (0..16). Each
row is 1 x `tile_dim0`. `tile_dim2` and `tensor_dim1_stride` are ignored. `tensor_dim1` still bounds-checks row indices. With
`TENSOR_STORE_FROM_LDS` the same indices scatter rows to global memory. For more rows, issue more instructions.

**Issue limits and counters (§4.10.8, p205-206)**: at most 3 tensor ops in flight per wave and 6 per SIMD, counted from issue
until XACK, not until done. TENSORcnt (6 bits) allows 63 issued-but-not-done ops. The descriptor slot frees at XACK, long before
done. The SQ will not issue a TDM op that would overflow a counter. TDM ops pass through the VMEM-ARB (TX) FIFO and can stall
behind other VMEM ops. Misaligned addresses are allowed, but larger alignment is likely faster.

**Error model (§4.10.7, p205)**: the TDM handles XNACK-retry internally, and tensor ops are never replayed. XNACK-error is
imprecise: the PC cannot be rewound, and a write to a read-only page is one cause. MEMVIOL is raised when the LDS address leaves
the wave's LDS allocation (only if LDS_CONFIG.ADDR_OUT_OF_RANGE_REPORTING==1) or when the global address leaves the global
aperture (scratch, LDS or hole). The TDM does not abort on MEMVIOL: it finishes the descriptor and reports once per operation.
ECC/FED is reported as for other memory ops.

## Key Concepts
- **TDM**: the Tensor Data Mover, the DMA engine that services tensor instructions from many waves. It can switch between
  waves and descriptors mid-transfer and has configurable fair arbitration (TDM_CONTROL) (p198, p206).
- **Tensor / tile**: the tensor is the full array in global memory, up to 5D. Its dimensions bound out-of-bounds checks. The tile
  is the sub-box that gets moved (p196-198).
- **D#**: the Tensor DMA descriptor, 4 groups in SGPRs (4 + 8 + 4 + 4 DWORDs) (§4.10.4, p201).
- **data_size**: 2-bit log2 element size, 1/2/4/8 bytes. Every dim, stride and increment is in these units (Table 80).
- **TENSORcnt**: a per-wave 6-bit counter. It increments at issue and decrements on done. Wait on it with `S_WAIT_TENSORCNT`
  (p197, p205).
- **TENSOR_WAVE_CNT / TENSOR_SIMD_CNT**: issue-to-XACK limiters, 2 bits per wave (limit 3) and 3 bits per SIMD (max 6) (p206).
- **XACK**: the TDM's acknowledgement that address translation is done. It frees the descriptor slot and decrements the limiters.
  Tensor ops do not touch XCNT (p198).
- **Gather mode**: groups 2 and 3 are reused as a row-index list; the same mechanism scatters on store (p201, p204).
- **Iteration**: the same D# is repeated up to 256 times with per-iteration LDS and global address increments (p200-201).
- **workgroup_mask**: a 16-bit mask of the cluster workgroups that receive a multicast load (Table 80).
- **GLOBAL_WAVE_KILL**: what the SQ sends to the VMEM/TDM path when a wave dies. Completion is tracked with STORE_CNT (p205).
- **Float atomic rounding**: float atomic add always rounds to nearest even, and MODE.round is ignored (§4.11.1, p206).
- **MINNUM/MAXNUM style**: memory float min/max return the non-NaN operand (IEEE-2019 minimumNumber/maximumNumber) (p209).

## Mental Models
- Think of a tensor op as one asynchronous memcpy per wave, not a per-lane load: build the D# in SGPRs (wave-uniform), issue it,
  keep computing, then `s_wait_tensorcnt` or wait on the LDS barrier word.
- Think of TENSORcnt as two budgets. The issue budget (3 per wave, 6 per SIMD, freed at XACK) limits how many descriptors you can
  queue. The completion budget (63) limits what you can leave outstanding. Software pipelining deeper than 3 stages per wave
  stalls at issue.
- Use multicast when several workgroups of a cluster need the same tile (for example a shared B-matrix panel). Use gather when
  the rows are indexed (for example sparse/MoE token rows): 16 rows per instruction with 16-bit indices.
- Use padding, not a software swizzle, when the TDM writes LDS and the bank-conflict fix is a regular row pad.
- Treat TDM errors as asynchronous and coarse: one MEMVIOL or XNACK-error per op, with no faulting PC.
- For float atomics, check where the op executes (DS vs FLAT-to-LDS vs L2 vs DF) before assuming MODE.denorm applies.

## Anti-patterns
- **Using VGPRs or EXEC to predicate a tensor op**: EXEC is ignored, so the op runs even with EXEC==0. Branch around it with
  scalar control flow, or use a NULL descriptor (`count=0`) or `tile_dim0=0` (p197, p201, p204).
- **Putting tensor ops in an `s_clause`**: not allowed (p197).
- **Expecting ordering with other memory ops**: a `global_load` or `ds_load` after a `tensor_load_to_lds` is not ordered with it.
  Wait on TENSORcnt (or the barrier atomic) before reading the LDS tile (p197).
- **Mismatched VADDR2/VADDR3**: one NULL and one non-NULL is illegal (p197).
- **Padding on stores, or one of pad_interval/pad_amount zero**: padding is ignored on stores, and a half-zero pair gives
  unpredictable results (p200).
- **Setting the context-restore fields**: `is_restore`, `is_store`, `nv`, `scope`, `th` and `User_null` in group 0 must be
  zero. The user supplies only lds_addr, global_addr and the two gather bits (p201-202).
- **Relying on CWSR to preserve TDM work**: MI450 does not support context save/restore for TDM (§4.10.5, p204).
- **Assuming FLAT float atomics that hit LDS follow MODE.denorm**: they never flush (p207).

## Reference Tables

### Table 78: VIMAGE encoding fields for tensor ops (§4.10.1, p197-198)
| Field | Size | Use |
|---|---|---|
| OP | 8 | TENSOR_LOAD_TO_LDS, TENSOR_STORE_FROM_LDS |
| VADDR0 | 8 | SGPR address of 4 SGPRs holding D# group 0 |
| VADDR1 | 8 | SGPR address of 8 SGPRs holding D# group 1 |
| VADDR2 | 8 | SGPR address of 4 SGPRs holding D# group 2; NULL to not use |
| VADDR3 | 8 | SGPR address of 4 SGPRs holding D# group 3; NULL to not use |
| VADDR4 | 8 | Unused, set to NULL (0x7C) |
| SCOPE | 2 | Memory scope |
| TH | 3 | Temporal hint |
| NV | 1 | Non-volatile |
| TFE, DIM(3), R128, D16, A16, DMASK(4), VDATA(8), RSRC(9) | - | Unused, set to zero |

### Instruction accounting (§4.10.1, p198)
| Inst | Inc at issue | inc tensor_wave_limit | inc tensor_simd_limit | Returned by TDM |
|---|---|---|---|---|
| tensor_load_to_lds, tensor_store_from_lds | TensorCnt (not XCNT) | yes | yes | done (dec TensorCnt), xack, xnack-error (not xnack-replay) |
| tensor_save (removed on MI450) | Storecnt | no | no | done (dec Storecnt), xnack-error |
| tensor_stop (removed on MI450) | Storecnt | no | no | done (dec Storecnt) |
| global_wave_kill | Storecnt | no | no | done (dec Storecnt) |

XACK and XNACK-error decrement the wave and SIMD limiters (except for tensor_save). None of these ops receives XNACK-replay.

### Table 79: D# group 0 (4 SGPRs, VADDR0) (§4.10.4, p201-202)
| Bits | Size | Name | Meaning |
|---|---|---|---|
| 1:0 | 2 | count | User: 0 = NULL tensor (no copy, no atomic_barrier sent), 1 = valid, 2-3 reserved for CWSR. Context-restore: 0 = terminating null, 1-3 = valid descriptors in restore region |
| 2 | 1 | is_restore | User: must be 0. 1 = descriptor from context-restore |
| 3 | 1 | is_store | User: must be 0. If is_restore=1, overrides the op: 0 load, 1 store |
| 4 | 1 | nv | User: must be 0. If is_restore=1 overrides the ISA bit |
| 6:5 | 2 | scope | as nv |
| 9:7 | 3 | th | as nv |
| 10 | 1 | User_null | Context-restore: 0 = original D# valid, 1 = original D# invalid |
| 29:11 | 21 (sic) | reserved | Set to zero |
| 30 | 1 | Gather index size | 0 = 16-bit row indices, 1 = 32-bit; unused outside gather mode |
| 31 | 1 | Gather Mode | 0 disabled, 1 enabled |
| 63:32 | 32 | lds_addr | LDS byte address of the tile |
| 120:64 | 57 | global_addr | Global byte address of the tile start |
| 125:121 | 5 | reserved | Set to zero |
| 127:126 | 2 | type | Set to 2 ("image"); the SQ forces 2 regardless (p204) |

### Table 80: D# group 1 (8 SGPRs, VADDR1) (§4.10.4, p202-203)
| Bits | Size | Name | Meaning |
|---|---|---|---|
| 15:0 | 16 | Workgroup_mask | Cluster workgroups that receive the data (multicast) |
| 17:16 | 2 | data_size | 0: 1 B, 1: 2 B, 2: 4 B, 3: 8 B |
| 18 | 1 | atomic_barrier_enable | 1 = send the atomic barrier op on completion |
| 19 | 1 | iterate_enable | 1 = iteration enabled (ignored if gather mode = 1) |
| 20 | 1 | pad_enable | 1 = pad the LDS destination (memory to LDS only) |
| 21 | 1 | early_timeout | Multicast flag to GL1: time out immediately and return data to the requesters already present |
| 24:22 | 3 | pad_interval | DWORDs stored before each pad = 2^(value+1): 0: 2, 1: 4, 2: 8, ... 7: 256 |
| 31:25 | 7 | pad_amount | Pad size in DWORDs = value+1: 0: 1, 1: 2, ... 127: 128 |
| 47:32 | 16 | atomic_barrier_address[18:3] | 64-bit-aligned LDS barrier location; 3 LSBs assumed zero |
| 79:48 | 32 | tensor_dim0 | Tensor length along dim 0 (elements); tile beyond it is OOB |
| 111:80 | 32 | tensor_dim1 | Tensor length along dim 1 |
| 127:112 | 16 | tile_dim0 | Tile dim 0 in elements; 0 = tensor op is a NOP |
| 143:128 | 16 | tile_dim1 | 1..Max; 0 = dim unused. Gather mode: number of valid indices (0..16) |
| 159:144 | 16 | tile_dim2 | 1..Max; 0 = unused. Ignored in gather mode |
| 207:160 | 48 | tensor_dim0_stride | Dim 0 stride in elements |
| 255:208 | 48 | tensor_dim1_stride | Dim 1 stride in elements (total stride across first two dims). Ignored in gather mode |

### Table 81: D# group 2 (4 SGPRs, VADDR2), non-gather (§4.10.4, p203)
| Bits | Size | iterate_enable=0 | iterate_enable=1 |
|---|---|---|---|
| 31:0 | 32 | tensor_dim2 | tensor_dim2 |
| 63:32 | 32 | tensor_dim3 | lds_addr_increment (elements per iteration) |
| 111:64 | 48 | tensor_dim2_stride (total stride across first three dims) | global_addr_increment (elements per iteration) |
| 127:112 | 16 | tile_dim3 (1..Max; 0 = unused) | iterate_count: 0 = 1 pass ... 255 = 256 passes; tile_dim3 treated as 0 |

### Table 82: D# group 3 (4 SGPRs, VADDR3), non-gather (§4.10.4, p203)
| Bits | Size | Name | Meaning |
|---|---|---|---|
| 47:0 | 48 | tensor_dim3_stride | Total stride across first four dims, elements |
| 79:48 | 32 | tensor_dim4 | Tensor length along dim 4 |
| 95:80 | 16 | tile_dim4 | 1..Max; 0 = unused |
| 127:96 | 32 | reserved | Set to zero |

### Tables 83-84: gather-mode groups 2 and 3 (§4.10.4, p204)
| Group/DWORD bits | 16-bit index mode | 32-bit index mode |
|---|---|---|
| G2 [31:0] | [15:0] row_index_0, [31:16] row_index_1 | row_index_0 |
| G2 [63:32] | [47:32] row_index_2, [63:48] row_index_3 | row_index_1 |
| G2 [95:64] | [79:64] row_index_4, [95:80] row_index_5 | row_index_2 |
| G2 [127:96] | row_index_6, row_index_7 (guide prints [79:64]/[95:80]; [111:96]/[127:112] by pattern) | row_index_3 |
| G3 [31:0] | [15:0] row_index_8, [31:16] row_index_9 | row_index_4 |
| G3 [63:32] | [47:32] row_index_10, [63:48] row_index_11 | row_index_5 |
| G3 [95:64] | [79:64] row_index_12, [95:80] row_index_13 | row_index_6 |
| G3 [127:96] | [111:96] row_index_14, [127:112] row_index_15 | row_index_7 |

### TDM counters (§4.10.8, p205-206)
| Counter | Scope | Bits | Increment when | Decrement when |
|---|---|---|---|---|
| TENSORcnt | per wave | 6 | wave issues a TDM instruction | Tensor_done && waveID == thisWaveID |
| TENSOR_WAVE_CNT (new) | per wave | 2 | wave issues a TDM instruction | XACK && is_tensor && waveID == thisWaveID |
| TENSOR_SIMD_CNT | per SIMD | 3 (max value 6) | a wave on the SIMD issues a TDM instruction | XACK && is_tensor |

Issue-time dependency check for `TENSOR_*` (Ch5 table, §5.3.1.3, p217): the same as VMEM but with no VGPRs and EXEC ignored:
SA_SDST==0, SA_EXEC==0, SA_M0==0. The row lists only the SA_* checks. Whether the VMEM row's VA_SDST/VA_VCC checks also apply
when the D# SGPRs come from VALU writes (v_readfirstlane) is not stated, so insert `s_wait_alu` for VA_SDST to be safe (inference).

### Float atomic denormal handling (§4.11.2, p207)
| Operation | LDS (DS) in / out | LDS (FLAT) in / out | L2 cache in / out | Data fabric in / out |
|---|---|---|---|---|
| ADD_F32 | Mode.I / Mode.O | NoFlush / NoFlush | NoFlush / NoFlush | Reg / Reg |
| PK_ADD_F16 / _BF16 | Mode.I / Mode.O | NoFlush / NoFlush | NoFlush / NoFlush | Reg / Reg |
| ADD_F64 | NoFlush / NoFlush | NoFlush / NoFlush | NoFlush / NoFlush | NoFlush / NoFlush |
| Min/Max_F32 | Mode.I / NoFlush | NoFlush / NoFlush | NoFlush / NoFlush | Reg / NoFlush |
| Min/Max_F64 | Mode.I / NoFlush | NoFlush / NoFlush | NoFlush / NoFlush | NoFlush / NoFlush |
| Compare-Store / Compare-Swap | Mode.I / Mode.I | NoFlush / NoFlush | NoFlush / NoFlush | NoFlush / NoFlush |

Mode.I and Mode.O are the MODE.denorm input and output controls. Reg means a config register, which should be set to "No flush".
In LDS, denorm_single governs F32 and denorm_double governs F64 and F16. The F16/F32 adder uses both the input and output
controls, the F64 adder never flushes, min/max use only the input control, and compare-swap flushes both input and result
under the input control (p206-207).

### NaN and Inf rules (§4.11.3, p208-209)
- FP32 quiet NaN: exponent 0xFF, mantissa MSB = 1. Signaling NaN: exponent 0xFF, mantissa MSB = 0 and some other mantissa bit = 1.
- LDS signals nothing for sNaN. DS_ADD_F32 propagates the NaN input (the first input if both are NaN) and quiets sNaN.
- Memory atomics use the MINNUM/MAXNUM style: if both operands are NaN, the result is QNaN(src0); if one is NaN, the result is
  the other operand. Ordering: -inf < -float < -denorm < -0 < +0 < +denorm < +float < +inf.
- Float add: (1) src0 NaN -> QNaN(src0), sign preserved; (2) src1 NaN -> QNaN(src1); (3) +INF + -INF -> -QNaN (FP32 0xFFC00000);
  (4) src0 INF -> src0; (5) src1 INF -> src1.
- Flushed denormals are flushed before the operation (before the comparison).
- Optional `inf_nan_clamp` (float add only, config register, e.g. GL2C_CTRL3.INF_NAN_CLAMP): +Inf/overflow -> +MAX_Float,
  -Inf/overflow -> -MAX_Float, NaN -> +0. When clamping is off, overflow gives Inf and NaN is unchanged (p207-209).

## Code Examples
Guide pseudo-code for the memory-to-LDS walk of a 3D tile with padding (§4.10.2, p199-200; reproduced as printed):
```
Laddr = D#.lds_addr    // LDS address
bytesStored = 0       // Number of LDS bytes written (for padding)
dataSize = (1 << D#.data_size) // Undo log2 storage of data size
for Z = 0..D#.tile_dim2
  for Y = 0..D#.tile_dim1
    Maddr = D#.global_addr + D#.data_size * (y * tensor_dim0_stride + z * tile_dim1_stride)
    for X = 0..D#.tile_dim0
        LDS[Laddr] = Memory[Maddr]   // for "data_size" sequential bytes
        Maddr += dataSize
        Laddr += dataSize
        bytesStored += dataSize
        if (D#.pad_enable && (bytesStored >> 3) >= (1 << D#.pad_interval))
            bytesStored = 0
            Laddr += D#.pad_amount
```
Global address formulas (§4.10.2, p199):
```
global_addr[2d] = D#.global_addr + D#.data_size * (x + y * D#.tensor_dim0_stride)
global_addr[3d] = D#.global_addr + D#.data_size * (x + y * D#.tensor_dim0_stride + z * D#.tensor_dim1_stride)
global_addr[4d] = D#.global_addr + D#.data_size * (x + y * D#.tensor_dim0_stride + z * D#.tensor_dim1_stride + zz * D#.tensor_dim2_stride)
```
CWSR handling outline (§4.10.5, p204): in the save handler, poll TENSOR_CNT for a while. If it is still non-zero, issue
GLOBAL_WAVE_KILL, then wait for STORE_CNT == TENSOR_CNT == 0 before saving.

## Key Takeaways
1. One TDM op moves a whole tile per wave. It ignores EXEC and uses only SGPRs: 12 SGPRs for 2D, 20 for up to 5D (derived).
2. Budget 3 in-flight tensor ops per wave and 6 per SIMD (until XACK); wait for completion with `s_wait_tensorcnt` (6-bit, 63 max).
3. Tensor ops are ordered only with each other in the same wave. Wait on TENSORcnt or the LDS barrier-arrive atomic before
   consuming the tile.
4. Out-of-bounds reads give zero and OOB stores are dropped, so ragged edges come for free. Padding works on loads only and
   needs both pad fields non-zero.
5. Gather/scatter (16 or 8 rows), iteration (up to 256 passes) and cluster multicast reuse the same descriptor groups. Check
   which fields each mode redefines.
6. No CWSR for TDM on MI450. Errors are imprecise and reported once per op.
7. Float atomic add is always RNE with no exceptions. Denormal flushing depends on the execution site, and memory min/max follow
   minimumNumber/maximumNumber.

## Connects To
- ch04g-global-flat-async.md: GLOBAL_LOAD_ASYNC_TO_LDS, CLUSTER_LOAD_ASYNC and GLOBAL_STORE_ASYNC_FROM_LDS (what the TDM issues
  internally), multicast and MWAIT.
- ch04b-dependencies-and-scheduling.md: TENSORcnt/XCNT semantics, `S_WAIT_TENSORCNT`, wait-counter widths.
- ch04f-lds-and-buffer.md: LDS bank conflicts (padding), DS_ATOMIC_ASYNC_BARRIER_ARRIVE and the LDS float atomics.
- ch02-shader-concepts.md: clusters and workgroup masks for multicast.
- ch03-wave-state.md: MODE.denorm/round bits, LDS_CONFIG, IB_STS fields that expose TENSORcnt.
- ch05-shader-performance.md: issue-time counter checks for TENSOR_* and the VMEM arbiter path.
- ch06-traps-and-exceptions.md: trap handler with TENSORcnt>0, TDM xnack-error handling, VMID kill.

## Source notes
- Page images used for Tables 78-84, the accounting table and the counter table (pp197-206); the text extraction flattens them.
  In Table 78 one merged "Unused - set to zero" cell covers TFE through RSRC.
- Table 79: `29:11` is labelled size 21, but the span is 19 bits. The text says the user supplies "gather_index_size and
  gather_index_enable"; the table calls them "Gather index size" and "Gather Mode".
- Table 83, last row (G2[127:96], 16-bit mode) prints `[79:64] row_index_6` and `[95:80] row_index_7`, copied from the row above.
  By pattern (and per Table 84) they should be [111:96] and [127:112].
- The 4.10.2 pseudo-code uses `tile_dim1_stride` where `tensor_dim1_stride` is meant, and multiplies by the encoded
  `D#.data_size` rather than `dataSize`. Its loops print inclusive bounds (`0..tile_dim`). It adds raw `pad_amount` to a byte
  address, while Table 80 defines pad_amount as (value+1) DWORDs.
- The 2D diagram (p199) says "Tensor_dim1_stride is in units of Tensor_dim0_stride". Table 80 says tensor_dim1_stride is in
  elements and is the "total stride across the first two dimensions". The table and formulas use elements.
- The gather text has the typo "tile_timd1_stride". The table says tensor_dim1_stride is ignored in gather mode.
- 4.10.1 says tensor instructions are encoded as "VIMAGE or VGLOBAL", but Table 78 and the opcode list give VIMAGE.
- The NOTE (p197, red) says TENSOR_STOP/TENSOR_SAVE no longer exist on MI450, but the accounting table and xnack notes still
  describe them. §4.10.5 (highlighted): "MI450 does not support context save and restore for TDM"; the group-0 restore fields
  are vestigial on MI450.
- Grey (hardware-internal) passages: memcpy_async waterfall note, TDM breakdown into async ops, the barrier-arrive ordering
  note, the GLOBAL_WAVE_KILL detail, and the xnack-scoreboard reset.
- §4.11.2.1 (AMD internal) says float atomic add is "hardwired to flush input denormals" and that ds min/max use only bit 0 of
  sp/dp_denorm. Both contradict the §4.11.2 table (L2 NoFlush; DS uses Mode.I and Mode.O). The gray SWDEV-286708 note asks
  that float atomics not flush denorms.
- The clamp-control table (p208) has only Navi3 and MI300 columns, with no MI400 column, and contains an editor placeholder
  "< Shyam Sekhar >". The GL2/DF NaN hardware note paragraph is printed twice (p209).
