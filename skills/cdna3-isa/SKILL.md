---
name: cdna3-isa
description: "Knowledge base from the \"AMD Instinct MI300\" Instruction Set Architecture Reference Guide (CDNA3, gfx942) by AMD. Use when writing, debugging or reading ISA for gfx942 FlyDSL/HIP kernels: s_waitcnt counters and s_nop wait-state hazards, MFMA shapes, cycles, operand layouts and dependency rules, LDS/buffer/global/scalar memory instructions, and FP8/BF8 data formats and conversions; or when referencing the guide's instruction semantics and encodings."
---

<!-- argument-hint: [topic, instruction mnemonic, or chapter number] -->

# "AMD Instinct MI300" Instruction Set Architecture Reference Guide (CDNA3, gfx942)
**Author**: AMD (Advanced Micro Devices) | **Pages**: ~561 | **Chapters**: 13 | **Generated**: 2026-12-02 | **Edition**: 5-August-2025

## How to Use This Skill

- **Without arguments** — load core rules for reference
- **With a topic** — ask about `s_waitcnt`, `mfma hazards`, or another indexed topic; I find and read the relevant chapter
- **With chapter** — ask for `ch07`; I load that specific chapter
- **Browse** — ask "what chapters do you have?" to see the full index

When you ask about a topic not covered in Core Frameworks below, I will read
the relevant chapter file before answering.

---

## Core Frameworks & Mental Models

### Execution model (ch01-ch03, ch06)
- A wave is 64 lanes. The SALU runs control flow, and the VALU runs only on lanes set in EXEC. **MFMA ignores EXEC.**
- Uniform values (pointers, V#, counters) go in SGPRs, per-lane values in VGPRs.
- Limits: VGPRs in groups of 8, ≤256 arch + 256 AGPR. SGPRs ≤102 + VCC. LDS 64 kB/CU. ≤16 waves per workgroup.
- **One scalar slot per VALU op**: one SGPR (reusable) or one literal. VOP3 and MFMA take no literal, and MFMA takes no SGPR.
- Alignment: even pairs for 64-bit and MFMA operands; SMEM x4+ destinations 4-aligned.
- **Out-of-range GPRs don't fault**: an OOR source reads s0/v0; an OOR destination drops the write.

### s_waitcnt is the only memory interlock (ch04)
| Counter | Bits | Counts | Order |
|---|---|---|---|
| vmcnt | 6 ([3:0],[15:14]) | buffer/flat/global/scratch ops. A read retires when its data is in VGPRs, a write when it reaches L2 | in issue order |
| lgkmcnt | 4 ([11:8]) | LDS, GWS, SMEM (+1 for 1 dword, +2 for more), messages, FLAT | in order per type, **except SMEM** |
| expcnt | 3 ([6:4]) | GWS data read-out | — |
- `vmcnt(N)` = all but the newest N VMEM ops are done (software pipelining).
- SMEM in flight: only `lgkmcnt(0)` is legal. FLAT in flight: wait both to 0, so prefer GLOBAL_*.
- `s_barrier` drains no counters; put `s_waitcnt` before it.

### Software wait states, Table 11 (ch04)
Not checked by hardware. `s_nop N` = N+1 wait states (max 16); independent instructions also count.

| Producer | Consumer | Waits |
|---|---|---|
| VALU writes SGPR/VCC | VMEM uses it · lane select · VALU operand | 5 · 4 · 2 |
| VALU writes EXEC/VCC | EXECZ/VCCZ as data · DPP (EXEC) | 5 · 5 |
| v_cmpx | EXEC operand · readlane/writelane · V_MFMA | 2 · 4 · 4 |
| VALU writes VCC | v_div_fmas | 4 |
| VALU writes VGPR | DPP read · v_readlane src0 | 2 · 1 |
| SALU writes M0 | LDS add-TID, LDS-DMA, s_movrel, GDS, s_sendmsg | 1 |
| trans op (exp/log/rcp/rsq/sqrt/sin/cos), SDWA/OPSEL op | consumer | 1 |
| store X3/X4, CMPSWAP_X2 | overwrite data VGPRs (by VALU) | 1 (2) |
| S_SETREG | GETREG/SETREG of the same reg | 2 |

- Never mix the `vcc` and `s[106:107]` names: the dependency check misses the alias.

### MFMA (ch07, ch12, ch13)
- `V_MFMA_<CD>_<M>X<N>X<K>[_nB]_<AB>`: D = A·B + C per block. A pass is 4 cycles, and every wait depends on the first MFMA's pass count.
- Dense shapes (passes): F16/BF16 16x16x16 (4), 32x32x8 (8). FP8/BF8 and I8 16x16x32 (4), 32x32x16 (8). XF32 16x16x8 (4). F32/F64 16x16x4 (8). `_nB` variants are slower per MAC. SMFMAC (2:4-sparse A) runs at 2× rate.
- VGPRs per lane: A or B take K_L·bytes/4. C or D take M·N·B/64 (4 for 16x16, 16 for 32x32).
- Inputs: K_L = K/(64/(M·B)). A[b,i,k] maps to item k%K_L, lane i + M·(b + B·(k/K_L)). B maps the same way with j and N.
- Outputs (a lane's 4 consecutive registers hold 4 consecutive rows): 16x16 D[i,j] is reg i%4, lane j + 16·(i/4). 32x32 is reg 4·(i/8) + i%4, lane j + 32·((i/4)%2). F64 differs (ch07).
- **Waits after an XDL MFMA** (for a first op of 2/4/8/16 passes):

| Next op | Waits |
|---|---|
| Same op chained, SrcC exactly == vDst | 2/0/0/0 |
| SrcC partially overlaps vDst | 3/5/9/17 |
| Result read as SrcA/B, or by VALU/VMEM/LDS/FLAT | 5/7/11/19 |
| VALU overwrites a pending SrcC | 1/3/7/15 |

VALU write→MFMA read needs 2. After an F32 MFMA, waits are one lower (exact chaining: 0). Hide waits by interleaving independent MFMAs.
- Rounding is forced to RNE. MODE denorm applies to `_F32` inputs only. Clamp follows MODE.FP16_OVFL. CBSZ/ABID broadcast A, and BLGP permutes B (it is NEG on F64).

### Memory instructions (ch08-ch11)
- **SMEM**: uniform data, 1-16 dwords into SGPRs, then `lgkmcnt(0)`. Don't overwrite source SGPRs (XNACK replay).
- **Buffer**: the V# sits in 4 aligned SGPRs. Address = base + SOFFSET + VGPR index/offset + 12-bit offset. A raw buffer checks the offset against num_records (bytes): OOB loads return 0 and OOB stores are dropped. SOFFSET is unchecked. LDS=1 loads into LDS at M0 (≤1 dword). ACC=1 targets AGPRs.
- **GLOBAL**: SADDR SGPR base + 32-bit VGPR offset + signed 13-bit offset. Counts on vmcnt only. GLOBAL_LOAD_LDS_* writes to LDS.
- **LDS**: 32 banks × 4 B, bank = (addr>>2)&31. Conflicts serialize (2-64 cycles). Single-address offsets are 16-bit bytes. READ2/WRITE2 offsets are 8-bit × element size (×64 for ST64).
- **Scope**: SC1:SC0 = wave/group/device/system, NT = streaming. Cross-CU data needs device/system scope or BUFFER_WBL2/INV. Atomics return the old value only with SC0=1. FLAT/GLOBAL float atomics are no-return and RNE.

### Data formats and conversions (ch03, ch06, ch07)
- FP8 = E4M3 (bias 8, max 240). BF8 = E5M2 (bias 16, max 57344). For both, 0x80 is NaN and there is no -0. Requires SH_MEM_CONFIG[8]=1. Overflow saturates only with MODE.FP16_OVFL=1.
- `v_cvt_pk_fp8_f32` (RNE) writes one 16-bit half, and `v_cvt_sr_fp8_f32` (stochastic) writes one byte. Both are VOP3 and keep the rest of the destination. Separate two writes to the same VGPR with another instruction. To unpack, use VOP1 `v_cvt_f32_fp8` or `v_cvt_pk_f32_fp8` with an SDWA select.
- MODE: FP_ROUND [3:0] and FP_DENORM [7:4], each with separate F32 and F64/F16 halves. `v_cvt_pkrtz_f16_f32` always rounds toward zero.

---

## Chapter Index

| # | Title | Key Frameworks |
|---|---|---|
| [ch01](chapters/ch01-introduction.md) | Introduction | wave64 terms, V# |
| [ch02](chapters/ch02-program-organization.md) | Program Organization | EXEC divergence, memory ordering |
| [ch03](chapters/ch03-kernel-state.md) | Kernel State | MODE bits, OOR rules, launch init |
| [ch04](chapters/ch04-program-flow-control.md) | Program Flow Control | s_waitcnt, Table 11 waits, branches |
| [ch05](chapters/ch05-scalar-alu-operations.md) | Scalar ALU Operations | SCC, SAVEEXEC, GETREG ids |
| [ch06](chapters/ch06-vector-alu-operations.md) | Vector ALU Operations | encodings, operand budget, packed math |
| [ch07](chapters/ch07-matrix-arithmetic-instructions.md) | Matrix Arithmetic Instructions | MFMA shapes, layouts, Table 37 waits, FP8 |
| [ch08](chapters/ch08-scalar-memory-operations.md) | Scalar Memory Operations | SMEM addressing, lgkmcnt(0), XNACK |
| [ch09](chapters/ch09-vector-memory-operations.md) | Vector Memory Operations | V#, range check, buffer→LDS, scope |
| [ch10](chapters/ch10-flat-memory-instructions.md) | Flat Memory Instructions | FLAT/GLOBAL/SCRATCH, SADDR |
| [ch11](chapters/ch11-data-share-operations.md) | Data Share Operations | banks, DS offsets, permute |
| [ch12](chapters/ch12-instructions.md) | Instructions | per-opcode semantics, DPP/SDWA limits |
| [ch13](chapters/ch13-microcode-formats.md) | Microcode Formats | format bits, operand codes, MAI fields |

## Topic Index

- **ACC / ACC_CD bits** → ch07, ch09, ch10, ch13
- **AccVGPR / AGPR, V_ACCVGPR_READ/WRITE** → ch03, ch07, ch12
- **Alignment** → ch03, ch05, ch08, ch09
- **Apertures** → ch05, ch10
- **Atomics** → ch09, ch10, ch12
- **Atomics, float** → ch09, ch10, ch11
- **Atomics, LDS / scalar** → ch11, ch08
- **Bank conflicts** → ch11
- **BF8 / FP8** → ch07
- **Branches, S_CALL, S_SETPC** → ch04, ch12
- **Buffer addressing** → ch09, ch13
- **Buffer load to LDS** → ch09, ch12
- **BUFFER_WBL2 / BUFFER_INV** → ch09
- **Cache policy (SC0/SC1/NT, GLC)** → ch08, ch09, ch10
- **CBSZ / ABID / BLGP** → ch07, ch13
- **Clamp, OMOD** → ch06, ch07
- **Compares, VOPC opcodes** → ch05, ch06, ch12, ch13
- **Conversions (V_CVT ops)** → ch07, ch12
- **D16 / D16_HI** → ch09, ch10, ch12
- **Denorm / round mode** → ch03, ch06, ch07
- **DFMT / NFMT, MTBUF** → ch09, ch13
- **Divergence, SAVEEXEC** → ch02, ch05
- **DOT ops** → ch06, ch12
- **DPP** → ch06, ch12, ch13
- **DS_PERMUTE / BPERMUTE / SWIZZLE** → ch11, ch12
- **DS_READ2 / WRITE2 / ST64** → ch11, ch12
- **Encodings, opcode numbers** → ch13
- **EXEC / VCC / EXECZ / VCCZ** → ch03, ch04
- **FLAT vs GLOBAL vs SCRATCH** → ch10
- **Fork / join** → ch04
- **GPR indexing, S_MOVREL** → ch05, ch06
- **GWS / GDS** → ch02, ch11
- **Hardware registers (HW_ID, XCC_ID, IB_STS)** → ch03, ch05
- **Hazards / wait states** → ch04, ch07
- **Inline constants, literals** → ch05, ch06, ch13
- **Lane id, readlane / writelane** → ch06, ch12
- **LDS allocation, M0 clamp** → ch03, ch11
- **M0** → ch03, ch09, ch10, ch11
- **Memory ordering, fences** → ch02, ch04, ch09
- **Memory violations, traps** → ch03, ch04
- **MFMA layouts** → ch07
- **MFMA opcodes, passes, throughput** → ch07, ch12, ch13
- **MODE register** → ch03, ch06
- **Opcode semantics (pseudocode)** → ch12
- **Operand codes** → ch05, ch06, ch13
- **Out-of-range GPRs** → ch03, ch05, ch06
- **Packed math (VOP3P, op_sel)** → ch06, ch12, ch13
- **Range checking (num_records)** → ch09
- **S_BARRIER, workgroups** → ch04, ch12
- **S_MEMTIME / S_MEMREALTIME** → ch08
- **S_NOP** → ch04, ch12
- **S_SETPRIO / S_SLEEP** → ch04, ch12
- **S_WAITCNT, SIMM16 packing** → ch04, ch12
- **SADDR** → ch10, ch13
- **SALU ops, SCC** → ch05
- **SDWA** → ch06, ch12, ch13
- **SGPR allocation** → ch03
- **SMEM** → ch08
- **SMFMAC** → ch07, ch12
- **Thread ids at launch** → ch03
- **Trans ops** → ch04
- **V# layout** → ch09
- **VALU encodings** → ch06, ch13
- **VSKIP** → ch03, ch04
- **Waterfall loop (WREXEC)** → ch05, ch12
- **XF32** → ch07
- **XNACK** → ch03, ch08

## Supporting Files

- [glossary.md](glossary.md) — all key terms with definitions
- [patterns.md](patterns.md) — all techniques and design patterns
- [cheatsheet.md](cheatsheet.md) — quick reference tables and decision guides
- Full text: the guide itself, `/root/isa-pdfs/amd-instinct-mi300-cdna3-instruction-set-architecture.pdf` (also in `~/.cache/kdev/isa/`; public at https://www.amd.com/content/dam/amd/en/documents/instinct-tech-docs/instruction-set-architectures/amd-instinct-mi300-cdna3-instruction-set-architecture.pdf; PDF page = printed page + 8). For a single instruction's details, or whether an instruction exists at all, the chapter files are thin: `kdev kb search "<question>" --arch gfx942` returns the guide's own text with page numbers.

---

## Scope & Limits

This skill covers the guide's content only (CDNA3/gfx942; gfx950/CDNA4 differs, so use its own guide). For hands-on implementation in your codebase, combine with project-specific tools such as the FlyDSL kernel-authoring and debugging skills. For topics beyond this guide, check related skills or ask the agent directly.

- **Images not extracted.** The PDF's encoding diagrams and figures were images and were not read; field layouts come from the tables.
- **Source inconsistencies.** Some source tables are garbled or self-contradictory, and the chapter files flag each case. Confirm encodings with `llvm-mc -mcpu=gfx942 --show-encoding`.
- **Derived numbers.** Values marked "derived" in these files (MACs/pass, VGPR counts) are computed from the guide's formulas, not printed in it.
