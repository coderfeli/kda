# Chapter 1: Introduction

## Core Idea
A CDNA3 (gfx942) device runs host-launched kernels on an array of independent compute-unit pipelines. It hides memory latency by keeping hundreds of work-items in flight and overlapping compute with memory access. The unit of execution is the 64-lane wavefront.

## Key Concepts
- **Data-parallel processor (DPP) array**: The set of independent compute-unit pipelines. Each one processes float/int streams and moves data to and from memory through the memory controller. Here "DPP" means the processor array, not the VALU DPP lane-swizzle modifier.
- **Command processor**: Reads the commands the host writes to memory-mapped CDNA registers. It raises a hardware interrupt to the host when a command completes.
- **Memory controller**: Has direct access to all device memory and to host-specified system memory. It acts as a DMA engine and computes address offsets from the data format.
- **Kernel**: A program that runs on the CDNA processor. A complete application is a host program plus one or more kernels.
- **Host commands**: Set base-address and config registers, specify the data domain, invalidate or flush accelerator caches, and start kernel execution.
- **Instruction fetch**: Hardware fetches instructions into on-chip caches automatically. Software does not manage it.
- **FP exceptions**: IEEE floating-point exceptions are detected in hardware and can be recorded for post-execution analysis or raise interrupts.
- **Latency hiding**: Many wavefronts in different stages of execution let compute overlap with memory traffic. Occupancy is the main lever.

## Mental Models
- Think of the GPU as **host-driven**. The driver on the host programs registers and dispatches the work, and the kernel only sees its slice of the grid.
- Think of **throughput as coming from concurrency, not from single-thread speed**. Memory latency is hidden only when enough wavefronts are resident to cover it.

## Reference Tables

**Basic terms (Table 1)**

| Term | Meaning |
|---|---|
| CDNA Processor | Scalar + vector ALU that runs programs for a wavefront |
| Dispatch | Launches a 1D/2D/3D grid of work onto the processor array |
| Workgroup | Wavefronts that can synchronize quickly and share data through LDS |
| Wavefront | **64 work-items** executing in parallel on one CDNA processor |
| Work-item | One element of the dispatch grid |
| Literal Constant | **32-bit** int or float constant embedded in the instruction stream |
| Scalar ALU (SALU) | One value per wavefront; handles **all control flow** |
| Vector ALU (VALU) | Per-work-item VGPRs; arithmetic is done per work-item |
| Microcode format | Bit encoding of an instruction; each instruction is **32 or 64 bits** |
| Instruction | Basic kernel unit: VALU, SALU, memory transfer, or control flow |
| Buffer Resource (V#) | Descriptor for a memory buffer: address, data format, stride, etc. |

## Key Takeaways
1. On gfx942 a wavefront is always 64 lanes. Size masks (64-bit EXEC/VCC), reductions, and lane math for 64.
2. Encodings are 32 or 64 bits. A 32-bit literal constant can be appended to the instruction stream (see ch13 for which formats allow it).
3. Instruction caching is automatic. Optimize code size and loop layout, but there is no prefetch API to manage.
4. The V# (buffer resource) is the central descriptor for buffer memory ops. Learn its fields (ch09).
5. Latency hiding depends on occupancy, so register and LDS usage directly limit performance.

## Connects To
- **ch02**: Expands the execution model (SALU/VALU split, EXEC mask, LDS, memory hierarchy).
- **ch03**: The wavefront state (EXEC, VCC, M0, SGPR/VGPR/AGPR) behind these terms.
- **ch09**: Buffer resource (V#) fields and buffer addressing.
- **ch13**: The 32/64-bit microcode formats and literal-constant encoding.
