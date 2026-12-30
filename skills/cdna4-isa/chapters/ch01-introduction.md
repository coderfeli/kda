# Chapter 1: Introduction

## Core Idea
A CDNA4 device (gfx950 in this skill) runs host-launched kernels on an array of independent compute-unit pipelines. It hides memory latency by tracking potentially hundreds of work-items in different stages of execution and overlapping compute with memory access. The execution unit is the 64-work-item wavefront, and every instruction encodes in 32 or 64 bits.

## Key Concepts
- **Data-parallel processor (DPP) array**: the set of compute-unit pipelines, each independent of the others, that process float/int streams and move data to and from memory through the memory controller. Both the computation and the memory writes can be made conditional (this becomes EXEC masking in ch02/ch03).
- **Command processor**: reads the commands the host writes into memory-mapped CDNA registers (in system-memory address space). It sends a hardware-generated interrupt to the host when a command completes.
- **Memory controller**: has direct access to all device memory and to host-specified areas of system memory. It acts as a DMA controller and computes memory-address offsets from the format of the requested data.
- **Application = host program + kernels**: the driver runs on the host, and the kernels run on the CDNA processor.
- **Host commands**: (1) set internal base-address and config registers, (2) specify the data domain to operate on, (3) invalidate and flush accelerator caches, (4) start program execution.
- **Instruction fetch**: hardware fetches instructions from memory into on-chip caches automatically. Software plays no role in it.
- **Data path**: kernels load data from off-chip memory into on-chip GPRs and caches.
- **FP exceptions**: IEEE floating-point exceptions are detected in hardware. They can be recorded for post-execution analysis and can raise interrupts (enables and sticky flags: ch03 MODE/TRAPSTS).

## Mental Models
- Think of the GPU as **host-driven**. The driver programs the registers and dispatches the grid. A kernel only sees its own slice of the grid plus the state the dispatch initialized (ch03, GPR Initialization).
- Think of **throughput as coming from concurrency, not single-thread speed**. Memory latency is hidden only when enough work-items are in flight, so GPR and LDS budgets (ch03) bound how much latency you can hide.

## Anti-patterns
- **Reading "DPP array" as the VALU DPP modifier**: in Chapter 1, DPP names the processor array. The lane-crossing DPP operand modifier is a different thing (sections 12.16.1 and 13.3.9).
- **Taking hardware constants from Chapter 1**: this chapter is generic CDNA text. The CDNA4-specific numbers (160 kB LDS, 64 banks, 1280-byte LDS granularity, SGPR/VGPR limits) are in ch02 and ch03.

## Reference Tables

**Basic terms (Table 1, section 1.1)**

| Term | Meaning |
|---|---|
| CDNA Processor | The shader processor: a scalar + vector ALU that runs programs on behalf of a wavefront |
| Dispatch | Launches a 1D, 2D, or 3D grid of work onto the processor array |
| Workgroup | Wavefronts that can synchronize with each other quickly and share data through the LDS |
| Wavefront | **64 work-items** executing in parallel on a single CDNA processor |
| Work-item | One element of the dispatch grid |
| Literal Constant | A **32-bit** integer or float constant placed in the instruction stream |
| Scalar ALU (SALU) | Operates on one value per wavefront; manages **all control flow** |
| Vector ALU (VALU) | Holds per-work-item VGPRs and does arithmetic per work-item |
| Microcode format | The bit pattern that encodes an instruction; each instruction is **32 or 64 bits** |
| Instruction | Basic unit of a kernel: VALU, SALU, memory transfer, or control flow |
| Buffer Resource (V#) | Descriptor of a buffer in memory: address, data format, stride, etc. |

## Key Takeaways
1. A wavefront is always 64 lanes. Size lane masks (EXEC and VCC are 64-bit, ch03), reductions and lane-index math for 64.
2. Instructions are 32 or 64 bits, and a literal constant is a 32-bit word in the instruction stream. Which formats may carry one is restricted (SALU: section 5.2; VALU: sections 6.1-6.2).
3. Instruction fetch and caching are automatic. The guide lists no instruction-prefetch instruction (only `S_ICACHE_INV`, ch12), so code size and loop layout are what you control.
4. The V# is the central descriptor for buffer memory operations. Learn its fields in ch09 (section 9.1.8).
5. Latency hiding comes from many resident work-items. Register and LDS consumption therefore matters for performance as well as for correctness.

## Connects To
- **ch02**: the execution model behind these terms (SALU/VALU split, EXEC mask, LDS geometry, memory hierarchy).
- **ch03**: per-wave state (EXEC, VCC, M0, SGPR/VGPR/AccVGPR files, MODE/TRAPSTS exception bits).
- **ch09**: buffer resource (V#) fields and buffer addressing.
- **ch13**: the 32/64-bit microcode formats and literal-constant encoding.
