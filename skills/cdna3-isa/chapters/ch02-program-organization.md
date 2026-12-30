# Chapter 2: Program Organization

## Core Idea
A kernel is written as if for one work-item but runs as a 64-lane wavefront. The scalar ALU owns all control flow and per-wave values. Vector instructions run on every lane that the EXEC mask enables. Lanes communicate through the 64 kB LDS per CU, and the device-memory system uses a relaxed consistency model.

## Key Concepts
- **Wavefront execution**: The hardware groups 64 work-items and runs the kernel on all 64 in one pass.
- **SALU**: Operates on one value per wavefront. Handles all control flow (if/else, branches, loops). SALU and scalar memory instructions use up to two SGPRs plus literal constants.
- **VALU**: Up to three operands, each a VGPR, SGPR, or literal constant. It runs on all lanes enabled by EXEC.
- **EXEC mask**: A per-wave bitmask of active lanes. Inactive lanes treat vector instructions as a NOP. SALU instructions can change it at any time, and it applies to vector memory ops too.
- **Lane masks from VALU**: Vector compares and add-with-carry-out write a bit-per-lane mask to SGPRs (for example VCC).
- **Vector memory**: Each lane supplies its own address and its own data. Subject to EXEC.
- **Scalar memory**: Moves data between SGPRs and memory through the scalar cache.
- **Compute dispatch**: Walks a 1D/2D/3D grid and generates wavefronts. Each work-item gets its unique grid index and computes its own addresses from it.
- **GWS (Global Wave Sync)**: A device-wide unit that synchronizes workgroups across the device. Instructions that use it are often called "GDS" instructions.

## Mental Models
- **Divergence is EXEC manipulation.** Think of `if` as "SALU saves EXEC, ANDs it with the compare mask, runs both sides masked, restores EXEC". Divergent lanes are masked, not skipped.
- Use **SGPRs for wave-uniform values** (pointers, loop counters, descriptors) and **VGPRs for per-lane values**. A uniform value held in a VGPR wastes 64 lanes of register space.
- Think of **LDS as a software-managed cache / exchange buffer**. Use it for predictable reuse, lane-to-lane exchange within a workgroup, or staging accesses so that off-chip memory is coalesced.
- **Memory ordering is relaxed.** Only acknowledgment-based fences (waits on outstanding stores/atomics) give serial ordering between work-items.

## Reference Tables

**Per-CU LDS geometry (Section 2.2.1)**

| Property | Value |
|---|---|
| Size per compute unit | 64 kB |
| Banks | 32 |
| Entries per bank | 512 x 4 bytes |
| Integer atomic units | 32 (fast, unordered atomics) |
| Scope | Work-items of a workgroup, or of one wavefront |

**Device memory path (Section 2.3)**

| Level | Role |
|---|---|
| L1 (per CU) | Fed by L2 on the primary read path |
| L2 (multiple channels) | Read/write cache shared by the device |
| Cache-less loads | Force a fetch from device memory inside a load clause. Overlapping loads in the same clause are coherent with each other |
| Output path level 1 | Write-combining cache that merges scatter/store operations into good access patterns |
| Output path level 2 | Read/write cache with atomic units. Unordered atomics that return the pre-op value |

## Key Takeaways
1. Control flow is always scalar. Divergence costs both paths' VALU time under EXEC masking.
2. A VALU op can take an SGPR or literal as an operand. Keep uniform values in SGPRs to save VGPRs.
3. Compares produce a 64-bit lane mask in SGPRs (VCC or an SGPR pair). That mask feeds EXEC and v_cndmask-style selects.
4. LDS is 64 kB per CU with 32 banks of 4-byte words. Bank conflicts follow `bank = (byte_addr / 4) % 32` (details in ch11).
5. Stores and atomics can return a write-confirmation acknowledgment. Fences depend on this: a fence completes only after all prior writes are posted.
6. Scatter writes from one PE to one memory channel stay in order. Across channels or work-items, ordering is relaxed.
7. To read an atomic's pre-op value through memory, do a cache-less load from the return address after the write acknowledgment.

## Connects To
- **ch03**: Kernel state (EXEC, VCC, SGPR/VGPR initialization, dispatch-provided indices).
- **ch04**: Branching, EXEC save/restore, s_waitcnt, and barriers that implement this model.
- **ch05 / ch06**: SALU and VALU instruction sets and operand rules.
- **ch08**: Scalar memory (SGPR loads through the scalar cache).
- **ch09 / ch10**: Vector and flat memory, cache policy bits, and memory scope.
- **ch11**: LDS addressing, bank conflicts, and GWS restrictions.
