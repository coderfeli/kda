---
name: cdna4-isa
description: "Knowledge base from the \"CDNA4 Instruction Set Architecture Reference Guide\" (MI350, gfx950) by AMD. Use when writing, debugging or reading ISA for gfx950 FlyDSL/HIP kernels: s_waitcnt counters and s_nop wait-state hazards, MFMA and block-scaled MFMA shapes, cycles, operand layouts and dependency rules, LDS (incl. transpose reads), buffer and global memory instructions, and FP8/BF8/FP6/FP4 data formats and conversions; or when referencing the guide's instruction semantics and encodings."
---

<!-- argument-hint: [topic, instruction mnemonic, or chapter number] -->

# CDNA4 Instruction Set Architecture Reference Guide (MI350, gfx950)
**Author**: AMD (Advanced Micro Devices) | **Pages**: ~608 | **Chapters**: 13 | **Generated**: 2026-12-02 | **Edition**: 5-August-2025

## How to Use This Skill

- **Without arguments** — load core rules for reference
- **With a topic** — ask about `s_waitcnt`, `mfma scale`, or another indexed topic; I find and read the relevant chapter
- **With chapter** — ask for `ch07`; I load that specific chapter
- **Browse** — ask "what chapters do you have?" to see the full index

When you ask about a topic not covered in Core Frameworks below, I will read
the relevant chapter file before answering.

---

## Core Frameworks & Mental Models

### Execution model (ch02, ch03, ch06)
- A wave is 64 lanes. SALU runs control flow; VALU, VMEM and LDS run only on EXEC lanes. **MFMA forces EXEC to all 1s.**
- Budgets: VGPRs in groups of 8, 256 arch + 256 AGPR. SGPRs 16-102 in units of 16 (numbering conflicts, ch03). LDS 160 kB/CU. Work-group <= 16 waves.
- **One scalar slot per VALU op**: one SGPR (reusable) or one literal. VOP3 takes no literal. MFMA takes no SGPR or literal (SrcC may be an inline constant).
- 64-bit and MFMA operands even-aligned; SMEM 4+ dword destinations quad-aligned.
- **Out-of-range GPRs don't fault**: an OOR source reads register 0; an OOR destination drops the write.

### s_waitcnt is the only memory interlock (ch04)
| Counter | SIMM16 | Counts | Order |
|---|---|---|---|
| vmcnt (0-63) | [3:0], [15:14] | MUBUF/MTBUF/FLAT; reads done in VGPRs, writes at L2 | issue order, reads and writes mixed |
| lgkmcnt (0-15) | [11:8] | LDS, FLAT, SMEM (+1 or +2), s_sendmsg | per type, **except SMEM** |
| expcnt | [6:4] | unused on CDNA4 | - |
- `vmcnt(N)` = all but the newest N VMEM ops are done. SMEM in flight: only `lgkmcnt(0)`. FLAT: both at 0. GLOBAL/SCRATCH: vmcnt only. `s_barrier` drains no counter: `s_waitcnt` first.

### Software wait states, Table 11 (ch04)
Not checked by hardware. `s_nop N` = N+1 wait states (max 16); independent instructions count too.

| Producer | Consumer | Waits |
|---|---|---|
| VALU writes SGPR/VCC | VMEM reads it / lane select / VALU constant | 5 / 4 / 2 |
| VALU writes EXEC or VCC | EXECZ/VCCZ as data / DPP (EXEC) | 5 / 5 |
| v_cmpx | readlane, writelane, V_PERMLANE* / EXEC constant | 4 / 2 |
| VALU writes VGPR | DPP read / V_PERMLANE* vdst / v_readlane src0 | 2 / 2 / 1 |
| SALU writes M0 | LDS add-TID, LDS=1 global/scratch, S_MOVREL, S_SENDMSG | 1 |
| trans op (exp, rcp, sqrt...), OPSEL/SDWA op | consumer | 1 |
| store X3/X4, CMPSWAP_X2 | overwrite its data VGPRs (by VALU) | 1 (2) |
| S_SETREG | same-reg GETREG/SETREG; MODE.vskip -> vector op | 2 |
- Never mix `vcc` and its SGPR number: the checker misses the alias.

### MFMA (ch07, ch12, ch13)
- `V_MFMA_<CD>_<M>X<N>X<K>[_nB]_<AB>`: D = A*B + C per block. A pass is 4 cycles; waits key on the first op's passes.

| Type | 16x16 (cycles) | 32x32 (cycles) | A/B VGPRs |
|---|---|---|---|
| F16, BF16 | x16 (16); new x32 (16) | x8 (32); new x16 (32) | 2; 4 |
| I8 | x32 (16); new x64 (16) | x16 (32); new x32 (32) | 2; 4 |
| FP8/BF8 (any mix) | x32 (16) | x16 (32) | 2 |
| F8F6F4 (+SCALE) | x128 (16; 32 if any FP8) | x64 (32; 64) | F8 8, F6 6, F4 4 |
| F32 / F64 | x4 (32) / x4 (64) | x2 (64) / - | 1 / 2 |

C/D: 4 VGPRs (16x16), 16 (32x32). MACs/cycle (derived): F8F6F4 2048 (no FP8) or 1024; I8 x64 1024; new F16/BF16 512.
- Inputs: K_L = K/(64/(M*B)). A[b,i,k] -> item k%K_L, lane i + M*(b + B*(k/K_L)); B likewise with j, N. **8-VGPR operands (FP8 F8F6F4, newer SMFMAC B) use split-K tables (ch07) instead.**
- Outputs: 16x16 D[i,j] -> reg i%4, lane j + 16*(i/4) (derived); 32x32 -> reg 4*(i/8) + i%4, lane j + 32*((i/4)%2).
- **Waits after an MFMA** (first op 2/4/8/16 passes; the source table is unlabeled, so this mapping is **inferred**, ch07):

| Next op | XDL/SMFMAC first | SGEMM first |
|---|---|---|
| same op, SrcC exactly == vDst | 2/0/0/0 | 2/0/0/0 |
| SrcC overlaps vDst (same kind) | 4/6/10/18 | 2/4/8/16 |
| result as SrcA/B, VALU RAW/WAW, VMEM/LDS/FLAT read | 5/8/12/20 | 4/6/10/18 |
| VALU overwrites a pending SrcC | 1/3/7/15 | - |

VALU write -> MFMA read: 2. v_cmpx -> MFMA: 4. F64 differs (ch07). Example: 32x32x16 BF16 (8 passes) -> VALU read: 12.
- RNE forced; clamp = MODE.FP16_OVFL; sub-32-bit inputs and C/D keep denorms.
- **F8F6F4 + block scale**: CBSZ = A format, BLGP = B format (0 FP8, 1 BF8, 2 FP6, 3 BF6, 4 FP4; no broadcast). `V_MFMA_SCALE_F32_{16X16X128,32X32X64}_F8F6F4` = load-scale VOP3P (OP 44, derived; prefix 0xD3AC vs 0xCC35: source conflict, ch07/ch13; SRC0/SRC1 = A/B scales, byte by {OP_SEL_HI[i], OP_SEL[i]}) + MFMA with **ABID[0]=1** (0 forces scales to 1.0). One E8M0 scale per 32 K per row/column.

### Memory (ch08-ch11)
- **SMEM**: 1-16 dwords to SGPRs, then `lgkmcnt(0)`. Never overwrite its base/offset SGPRs in the clause (XNACK replay).
- **Buffer**: ADDR = V#.base + SOFFSET + inst_offset (12-bit) + VGPR offset + stride*(index + TID). Raw: OOB if inst_offset + VGPR offset >= num_records (bytes): loads 0, stores dropped; SOFFSET unchecked. Keep DFMT non-zero.
- **GLOBAL**: SADDR base + 32-bit VGPR offset + signed 13-bit offset (FLAT: 12-bit unsigned).
- **Load to LDS**: M0 = LDS byte offset (1 wait after SALU write). New `GLOBAL_LOAD_LDS_DWORDX3/X4`; buffer LDS=1 too. Lanes land at TID*16 (x3/x4) or TID*4.
- **LDS**: 64 banks x 4 B, bank = (addr/4)%64 (derived); conflicts 2-64 cycles. 1280-B blocks; M0 clamps (0xFFFFFFFF = off). Offsets: 16-bit bytes; READ2/WRITE2 8-bit x4/x8 B (x64 ST64).
- **Transpose reads (new)**: `DS_READ_B64_TR_B16/B8/B4`, `DS_READ_B96_TR_B6` load column-major A / row-major B for MFMA, two per matrix (half the K each). EXEC all 1s, size-aligned address, B64 forms even VGPRs.
- **Scope**: SC1:SC0 = wave/group/device/system; NT = streaming. Cross-CU: SC1=1 or BUFFER_WBL2/INV. Atomics return pre-op only if SC0=1; FLAT/GLOBAL float atomics need SC0=0.

### Data formats and conversions (ch06, ch07, ch12)
- FP8 E4M3: bias 7, max 448, NaN 0x7F/0xFF, no Inf. BF8 E5M2: bias 15, max 57344, Inf 0x7C/0xFC. FP6 E2M3 / BF6 E3M2 / FP4 E2M1: max 7.5 / 28 / 6, no Inf/NaN.
- FP8/BF8 need SH_MEM_CONFIG[8]=1. F32->FP8/BF8 overflow saturates only if FP16_OVFL=1.
- `v_cvt_pk_fp8_f32` (RNE, OPSEL[3] = half), `v_cvt_sr_fp8_f32` (S1 random, OPSEL[3:2] = byte) keep the rest of VDST. Unpack: VOP1 `v_cvt_[pk_]f32_fp8` + SDWA select.
- `V_CVT_SCALEF32_*` (VOP3 only): E8M0 scale (bias 127) = f32 exponent from S2 if the op has a 2nd value or seed (F32 pairs, 2XPK16, SR), else S1. >32-bit operands VGPR only; F4/F6 saturate.
- Two converts into one VGPR need an instruction between them. MODE: FP_ROUND [3:0], FP_DENORM [7:4] (F32 vs F64/F16).

---

## Chapter Index

| # | Title | Key Frameworks |
|---|---|---|
| [ch01](chapters/ch01-introduction.md) | Introduction | wave64 terms, V# |
| [ch02](chapters/ch02-program-organization.md) | Program Organization | EXEC divergence, LDS geometry, ordering |
| [ch03](chapters/ch03-kernel-state.md) | Kernel State | MODE, OOR rules, LDS blocks, launch state |
| [ch04](chapters/ch04-program-flow-control.md) | Program Flow Control | s_waitcnt, Table 11 waits, branches |
| [ch05](chapters/ch05-scalar-alu-operations.md) | Scalar ALU Operations | SCC, SAVEEXEC/WREXEC, GETREG ids |
| [ch06](chapters/ch06-vector-alu-operations.md) | Vector ALU Operations | encodings, operand budget, SCALEF32 list |
| [ch07](chapters/ch07-matrix-arithmetic-instructions.md) | Matrix Arithmetic Instructions | MFMA layouts, F8F6F4, scale, Table 38 |
| [ch08](chapters/ch08-scalar-memory-operations.md) | Scalar Memory Operations | SMEM addressing, lgkmcnt(0), XNACK |
| [ch09](chapters/ch09-vector-memory-operations.md) | Vector Memory Operations | V#, range check, buffer->LDS, scope |
| [ch10](chapters/ch10-flat-memory-instructions.md) | Flat Memory Instructions | FLAT/GLOBAL/SCRATCH, SADDR, LOAD_LDS |
| [ch11](chapters/ch11-data-share-operations.md) | Data Share Operations | 64 banks, DS offsets, transpose reads |
| [ch12](chapters/ch12-instructions.md) | Instructions | per-opcode semantics, MFMA passes |
| [ch13](chapters/ch13-microcode-formats.md) | Microcode Formats | format bits, operand codes, MAI fields |

## Topic Index

- **AccVGPR, ACC / ACC_CD bits, V_ACCVGPR_*** → ch03, ch07, ch09, ch10, ch12, ch13
- **Alignment** → ch03, ch05, ch07, ch08, ch11
- **Atomics, int and float** → ch09, ch10, ch11, ch12
- **Bank conflicts, LDS banks** → ch02, ch11
- **BITOP3** → ch06, ch12
- **Block scaling, E8M0, V_MFMA_SCALE_*** → ch06, ch07, ch13
- **Branches, fork/join, S_SETPRIO, S_SLEEP** → ch04, ch12
- **Buffer addressing, V#, range check** → ch09, ch13
- **Cache policy, scope (SC0/SC1/NT, GLC), WBL2/INV** → ch08, ch09, ch10
- **Compares, VOPC opcodes** → ch05, ch06, ch12, ch13
- **Converts, FP8/BF8 (V_CVT_PK/SR)** → ch07, ch12
- **Converts, scaled (V_CVT_SCALEF32_*)** → ch06, ch07, ch12, ch13
- **D16 / D16_HI** → ch09, ch10, ch12
- **Denorm / round mode** → ch03, ch06, ch07, ch09
- **DFMT / NFMT, MTBUF** → ch09, ch13
- **Divergence, SAVEEXEC, WREXEC waterfall** → ch02, ch05, ch12
- **DOT ops** → ch06, ch12
- **DPP** → ch06, ch12, ch13
- **DS_PERMUTE / BPERMUTE / SWIZZLE** → ch11, ch12
- **DS_READ2 / WRITE2 / ST64** → ch11, ch12
- **DS_READ_*_TR_* (transpose)** → ch11, ch12, ch13
- **Encodings, opcode numbers, pseudocode** → ch12, ch13
- **EXEC / VCC / EXECZ / VCCZ, VSKIP** → ch03, ch04
- **F8F6F4 MFMA** → ch07, ch12, ch13
- **FLAT vs GLOBAL vs SCRATCH, SADDR, apertures** → ch05, ch10, ch13
- **FP8/BF8/FP6/BF6/FP4 formats, FP16_OVFL** → ch03, ch07
- **GPR indexing, S_MOVREL** → ch05, ch06
- **HW registers (HW_ID, XCC_ID, IB_STS)** → ch03, ch05
- **Hazards / wait states (Tables 11, 38), S_NOP, trans ops** → ch04, ch07, ch12
- **Inline constants, literals** → ch05, ch06, ch13
- **Lane id, readlane, PERMLANE16/32_SWAP** → ch04, ch06, ch12
- **LDS allocation, M0 clamp** → ch03, ch11
- **Load to LDS (LDS=1, GLOBAL_LOAD_LDS_*)** → ch09, ch10, ch12
- **M0** → ch03, ch09, ch10, ch11
- **Memory violations, traps** → ch03, ch10
- **MFMA layouts, CBSZ/ABID/BLGP** → ch07, ch13
- **MFMA opcodes, passes, cycles** → ch07, ch12, ch13
- **MODE register, clamp, OMOD** → ch03, ch06, ch07
- **Out-of-range GPRs** → ch03, ch05, ch06
- **Packed math (VOP3P, op_sel)** → ch06, ch12, ch13
- **S_BARRIER, memory ordering** → ch02, ch04, ch12
- **S_MEMTIME / S_MEMREALTIME** → ch08
- **S_WAITCNT, SIMM16 packing** → ch04, ch12
- **SALU ops, SCC** → ch05
- **SDWA** → ch06, ch12, ch13
- **SGPR / VGPR allocation, launch state** → ch03
- **SMEM, XNACK replay** → ch03, ch08
- **SMFMAC** → ch07, ch12, ch13
- **Stochastic rounding, V_PRNG_B32** → ch06, ch07, ch12
- **VALU encodings, VOP3 opcode offsets** → ch06, ch12, ch13

## Supporting Files

- [glossary.md](glossary.md) — all key terms with definitions
- [patterns.md](patterns.md) — all techniques and design patterns
- [cheatsheet.md](cheatsheet.md) — quick reference tables and decision guides
- Full text: the guide itself, `/root/isa-pdfs/amd-instinct-cdna4-instruction-set-architecture.pdf` (also in `~/.cache/kdev/isa/`; public at https://www.amd.com/content/dam/amd/en/documents/instinct-tech-docs/instruction-set-architectures/amd-instinct-cdna4-instruction-set-architecture.pdf; PDF page = printed page + 8). For a single instruction's details, or whether an instruction exists at all, the chapter files are thin: `kdev kb search "<question>" --arch gfx950` returns the guide's own text with page numbers.

---

## Scope & Limits

This skill covers the guide's content only: CDNA4/gfx950 (for gfx942 use the cdna3-isa skill). For implementation, combine it with project tools such as the FlyDSL kernel skills.

- **Local use only.** Derived from a licensed AMD document; not for publication.
- **Images not read.** The PDF's figures and encoding diagrams were not read; field layouts come from tables.
- **Source inconsistencies.** Some source tables are garbled or unlabeled (e.g. the MFMA wait table's pass labels, the VOP1-in-VOP3 opcode offset, the scale-prefix encoding), and the chapter files flag each case. Confirm encodings with `llvm-mc -mcpu=gfx950 --show-encoding`.
- **Derived numbers.** Values marked "derived" or "inferred" (MACs/cycle, bank formula, MFMA pass mapping) are computed, not printed.
