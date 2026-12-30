# Chapter 2: Program Organization

## Core Idea
A kernel is written as if for one work-item but runs as a 64-lane wavefront in one pass. The scalar ALU owns all control flow and per-wave values, vector instructions run on the lanes the EXEC mask enables, and lanes cooperate through a 160 kB, 64-bank LDS per compute unit. Device memory follows a relaxed consistency model that is ordered only by write acknowledgments.

## Key Concepts
- **Wavefront execution**: the processor groups 64 work-items and executes the kernel on all 64 in one pass.
- **Five building blocks**: SALU (one value per wavefront), VALU (unique values per work-item), LDS (sharing within a workgroup), scalar memory (SGPRs <-> memory through a cache), and vector memory (VGPRs <-> memory).
- **SALU**: handles all kernel control flow (if/else, branches, loops). SALU and scalar memory instructions act on the whole wavefront and use up to two SGPRs plus literal constants.
- **VALU**: takes up to three operands, each from a VGPR, an SGPR or a literal constant. Runs on every lane EXEC enables.
- **EXEC mask**: per-wave mask of active lanes. Dormant lanes treat a vector instruction as a NOP. SALU instructions can change EXEC at any time. Vector memory instructions are subject to it too.
- **Lane masks from VALU**: vector compares and add-with-carry-out write one bit per work-item back to SGPRs (the "true" compare result or the carry-out).
- **Vector memory**: every lane supplies its own address and supplies or receives its own data.
- **Compute dispatch (2.1)**: runs the kernel over a 1D/2D/3D grid. The processor walks the grid, forms wavefronts, and initializes each work-item with its unique grid index. The work-item derives its data addresses from that index.

## Mental Models
- **Divergence is EXEC manipulation.** Think of an `if` as SALU code that saves EXEC, narrows it with a compare mask, runs each side under its mask, and restores EXEC. Masked lanes are not skipped; they still occupy the issue slot.
- Use **SGPRs for wave-uniform values** (base pointers, loop counters, descriptors) and **VGPRs for per-lane values**. A uniform value kept in a VGPR wastes 64 lanes of register space.
- Think of **LDS as a software-managed cache and exchange buffer**. The guide names three uses: predictable data reuse, data exchange between work-items of a workgroup, and staging so that off-chip accesses are efficient.
- **Memory ordering is relaxed.** Write order is kept only per PE per memory channel. Anything stronger needs an acknowledgment-based fence.

## Anti-patterns
- **Reusing an LDS pad/swizzle scheme designed for a different bank count**: CDNA4 LDS has 64 banks of 4-byte entries. With dwords placed serially across banks (section 11.1), the bank pattern repeats every 64 dwords = 256 bytes (derived). Recheck row padding and XOR swizzles against 64 banks.
- **Expecting a divergent branch to cost only the taken path**: both sides run under EXEC masking unless the SALU branches around a side whose mask is empty (ch04).
- **Assuming stores from different lanes or channels land in order**: only scatter writes from one PE to one memory channel keep order. Use a fence that waits for write acknowledgments.

## Reference Tables

**Per-CU LDS geometry (section 2.2.1)**

| Property | Value |
|---|---|
| Size per compute unit | 160 kB |
| Banks | 64 |
| Entries per bank | 640 x 4 bytes (64 x 640 x 4 = 163,840 B = 160 KiB, derived; consistent) |
| Integer atomic units | 32 (fast, unordered atomics) |
| Scope | Work-items of a work-group, or of one wavefront |
| Max per work-group | up to 160 kB (section 11.1) |
| Bank of a dword address | `bank = (byte_addr / 4) % 64` (derived from "dwords placed in banks serially", section 11.1) |

**Device memory path (section 2.3)**

| Level | Role |
|---|---|
| L1 (one per CU) | Fed by L2 on the primary read path |
| L2 (multiple channels) | Read/write cache |
| Cache-less loads | Force data to come from device memory during a load clause. Overlapping loads within the same clause are cached with respect to each other |
| Output path, level 1 | Write-combining cache: collects scatter and store operations into good memory access patterns |
| Output path, level 2 | Read/write cache with atomic units: unordered atomics that return the initial (pre-op) value |

**Atomic and acknowledgment protocol (section 2.3)**
- The PE supplies the destination address, the operand data, and a return address where the atomic unit stores the pre-op value.
- A store or atomic can be set up to return an acknowledgment to the PE once the write is confirmed in device memory.
- The acknowledgment serves two purposes. (1) The PE can recover the pre-op value by doing a cache-less load from the return address after the ack arrives. (2) It lets the system keep a relaxed consistency model: a PE implements a fence by making sure all earlier writes are posted before a later write completes.

## Key Takeaways
1. Control flow is always scalar. Divergence costs the VALU time of both paths under EXEC masking.
2. A VALU operand can be an SGPR or a literal. Keep uniform values in SGPRs to save VGPRs.
3. Compares and carry-out ops produce a per-lane mask in SGPRs. That mask feeds EXEC and select operations (ch03 VCC).
4. LDS is 160 kB per CU, organized as 64 banks x 640 dwords, with 32 integer atomic units. Design LDS layouts for 64 banks (conflict cost and transpose reads are in ch11).
5. Order between work-items exists only through write acknowledgments. A fence completes after all prior writes are posted.
6. To read an atomic's pre-op value through memory, do a cache-less load from the return address after the write acknowledgment.

## Connects To
- **ch03**: kernel state (EXEC, VCC, SGPR/VGPR/AccVGPR files, launch-time GPR initialization, LDS allocation in 1280-byte blocks and M0 clamping).
- **ch04**: branching, EXEC save/restore, s_waitcnt and the wait-state table that implement this model.
- **ch05 / ch06**: SALU and VALU instruction sets and operand rules.
- **ch08**: scalar memory (SGPR loads through the scalar cache).
- **ch09 / ch10**: vector and flat memory, buffer-to-LDS loads, memory scope and temporal control.
- **ch11**: LDS access, bank conflicts (2 to 64 cycles per op, section 11.3.1), and MFMA transpose loads from LDS (section 11.4).
