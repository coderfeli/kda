---
name: cdna5-isa
description: "Knowledge base from AMD's internal \"MI400 Shader Programming Guide\" (MI450/MI430, gfx1250). Also covers MI450 IOD-aware FP4 GEMM and FlyDSL MoE weight placement, AID dispatch, and local HBM validation. Use when writing, debugging or reading ISA for gfx1250 FlyDSL/HIP kernels: s_wait_* counters (LOADcnt, STOREcnt, DScnt, KMcnt, ASYNCcnt, TENSORcnt, XCNT), s_delay_alu and V_NOP hazards, WMMA/SWMMAC/scaled WMMA shapes, operand layouts, cycles and VALU co-execution, LDS, buffer/global/async/TDM loads and transpose loads, cache scope and temporal hints, barriers and clusters, FP8/BF8/FP6/FP4 conversions and block scales, VGPR MSB addressing of 1024 VGPRs, and opcodes and encodings."
---

<!-- argument-hint: [topic, instruction mnemonic, or chapter file] -->

# MI400 Shader Programming Guide (MI450/MI430, gfx1250)
**Author**: AMD (Brian Emberling, editor) | **Pages**: 346 (337 printed) | **Chapters**: 11 (16 files) | **Generated**: 2026-12-08 | **Edition**: 25-Nov-2025 render (sha256 8ccdeae7f66be5abd87cb5c9c6fb92d407a3c9fb414313b99082c454ad4e4657)

**AMD Internal Use Only.** Never publish this skill or copy its content into a public repository, PR, issue or public skill.

## How to Use This Skill

- **Without arguments**: load the core rules below for reference
- **With a topic**: ask about `s_wait_asynccnt`, `wmma scale` or another indexed topic; I find and read the relevant chapter
- **IOD-aware MI450 kernels**: read [iod-aware.md](iod-aware.md) for HBM placement, XCC-to-AID dispatch, TDM address remapping, and locality checks.
- **With a chapter**: ask for `ch04e`; I load that chapter file
- **Browse**: ask "what chapters do you have?" to see the index
- **Page citations** (`p94`) are printed pages; PDF page = printed page + 9.
- **"Does instruction X exist / what is its opcode?"**: grep `chapters/ch11b-opcode-index.md` (`grep -iw '<mnemonic>'`); no match means the guide does not list it for MI400.

When you ask about a topic not covered in Core Frameworks below, I will read the relevant chapter file before answering.

---

## Core Frameworks & Mental Models

### Execution model (ch01, ch02, ch03)
- gfx1250 is a GFX12 (Navi4) core extended for HPC/ML, not a CDNA successor: **wave32 only**, WMMA/SWMMAC instead of MFMA, **no AGPRs**, no SDWA, no SMEM stores, no LDS-DMA, `S_WAIT_*` instead of `S_WAITCNT` (pp1-9).
- WGP = 4 SIMD32 + one 384 KB LDS/WGP$ array: LDS 0-320 KB in 64 KB segments, the rest (>= 64 KB) is the WGP$ serving all vector loads/stores (p1, p36, p159).
- Limits: VGPRs in blocks of 16, up to 1024 per wave; SGPRs s0-s105 + VCC (106/107) + TTMP0-15; NULL 124, M0 125, EXEC 126/127. Work-group <= 1024 items (32 waves), <= 320 KB LDS; <= 32 WGs per WGP; cluster <= 16 WGs, one per WGP, one SE (p24, pp30-32).
- **VGPR MSB**: VGPR fields are 8 bits; v256-v1023 need `s_set_vgpr_msb imm8`, imm8 = {dst[7:6], src2[5:4], src1[3:2], src0[1:0]}. Sticky until `s_set_vgpr_msb 0`. WMMA scale sources, VBUFFER RSRC and VIMAGE VADDR3-4 ignore it (pp34-35).
- 64-bit VGPR operands even (VALU silently uses the even pair); 64-bit SGPRs even, wider quad. Out-of-range GPRs never fault: sources read v0/s0/0, destinations drop (pp31-34).
- CS launch: user SGPRs from s0 (<= 32); WG ID X in TTMP9, {Z,Y} in TTMP7; v0 = {Z[29:20], Y[19:10], X[9:0]}; M0, VCC, LDS uninitialized (pp53-54).

### Wait counters: memory is never interlocked (ch04b; Table 35 p85, pp86-88)
| Counter | Bits | Counts | Decrements |
|---|---|---|---|
| LOADcnt | 6 | VMEM loads, returning atomics, GLOBAL_INV, CLUSTER_LOAD_B*, GLOBAL_LOAD_TR* | in order |
| STOREcnt | 6 | stores, non-returning atomics, GLOBAL_WB/WBINV | at the SCOPE level's ack |
| DScnt | 6 | DS ops (incl. DS_LOAD_TR*), LDS half of every FLAT op | in order |
| KMcnt | 5 | SMEM (+1, or +2 if > 32 bit), S_SENDMSG +1, _RTN +2, barrier returns | SMEM out of order: wait 0 |
| ASYNCcnt | 6 | async to/from LDS, CLUSTER_LOAD_ASYNC_TO_LDS, DS_ATOMIC_ASYNC_BARRIER_ARRIVE | loads in order, stores in order |
| TENSORcnt | 6 | TENSOR_LOAD_TO_LDS, TENSOR_STORE_FROM_LDS | in order per wave |
| XCNT | 6 | memory ops not yet address-translated (not TDM) | VMEM in order |
- `s_wait_<cnt> N`: counter <= N, so the N newest ops stay in flight. **Every memory-counter wait also waits XCNT <= N.** `s_wait_loadcnt_dscnt` / `s_wait_storecnt_dscnt` pack [15:8] and [7:0]. `S_WAITCNT` is deprecated (= S_WAIT_IDLE).
- **FLAT counts on LOADcnt/STOREcnt and DScnt**; prefer GLOBAL_*. LOADcnt does not cover async or TDM data. Types order only within themselves: a store then an async/TDM read of the same bytes needs `s_wait_storecnt` (p25).
- Table 36 (p88): LDS read, then a VMEM op writing that LDS: `s_wait_dscnt 0`. Overwriting a store's source VGPRs is hardware-safe.

### ALU scheduling and software hazards (ch04b, ch04e, ch05)
- Same-wave VALU/SALU RAW is interlocked; **`s_delay_alu` is a zero-cost hint, never needed for correctness**. SIMM16 = {InstID1[10:7], InstSkip[6:4], InstID0[3:0]}: 1-4 = VALU 1-4 back, 5-7 = TRANS 1-3 back (**XDL WMMA counts as TRANS**), 9-11 = SALU 1-3 cycles; InstSkip k = InstID1 covers the k-th instruction after InstID0's. LLVM: `s_delay_alu instid0(VALU_DEP_3) | instskip(SKIP_1) | instid1(VALU_DEP_1)` (Table 38, p94).
- Wait states (p238): VALU->VALU 4, trans 6, F64 8, DPP +1; SALU->SALU 1; SALU->SGPR->SMEM/VMEM 8; VALU->SGPR->SALU/SMEM/VMEM 16; VALU->VGPR->VMEM 16; LDS<->TEX switch 7+.
- **Not interlocked on MI400**: a co-executing multicycle op vs later VALU ops of the same wave. Pad with V_NOPs or independent VALU ops (MI450, pp148-149):

| First op | XDL reads its D as A/B/Index | VALU RAW/WAW on D, WAR on A/B/Index |
|---|---|---|
| WMMA F16/BF16, FP8/BF8; F8F6F4/F4 without FP8 | 5 | 4 |
| WMMA IU8; F8F6F4/F4 with an FP8 operand | 9 | 8 |
| SWMMAC F16/BF16/FP8/BF8 | 3 | 2 |
| SWMMAC IU8 | 5 | 4 |

  WMMA->WMMA with C = previous D: no MI450 rule (chain freely). MI430: 9/8 (16-pass), 17/16 (32-pass). TRANS: 1 op before reusing its result or sources (p90). V_PERMLANE* after V_CMPX: 1 V_NOP. S_MUL_U64 -> VALU: 5 NOPs (p95).
- SCHED_MODE (hwreg 26): DEP_MODE 1/2 switch hardware checks off (then `s_wait_alu`); bit 4 lets one wave issue ~5 WMMAs back to back, at the cost of co-execution (p43, p93).

### WMMA (ch04e, ch05)
- D = A*B + C across 32 lanes (VOP3P). **EXEC must be all 1s**; SRC0/SRC1/VDST even VGPR blocks; WMMA C may be inline 0; SWMMAC (4:2 sparse A) uses VDST as C/D and SRC2 as index. No DPP, RNE, denorms kept, FP16_OVFL=1 clamps (pp143-147).

| Op (VOP3P#) | VGPRs A/B/C/D (16-bit C/D: 4) | MI450-B0 cyc | MI430 |
|---|---|---|---|
| F32_16X16X4_F32 (93) | 2/2/8/8 | 16, no co-exec | 16 |
| *_16X16X32_{F16,BF16} (96-100) | 8/8/8/8 | 8 | 16 |
| {F32,F16}_16X16X64_{FP8,BF8}_* (106-113) | 8/8/8/8 | 4 | 16 |
| {F32,F16}_16X16X128_{FP8,BF8}_* (128-135, B0) | 16/16/8/8 | 8 | 16 |
| I32_16X16X64_IU8 (114) | 8/8/8/8 | 16 | 32 |
| F32_16X16X128_F8F6F4 (51) | A/B 16 FP8, 12 FP6, 8 FP4; C/D 8 | 4 if FP4 only, else 8 | 16 / 32 |
| F32_32X16X128_F4 (136, B0) | 16/8/16/16 | 8 | 32 |
| SWMMAC 16-bit x64, 8-bit x128 (101-105, 115-123) | A 8, B 16, VDST 8, index 1 | 8; IU8 16 | - |
| F64_16X16X4_F64 (91) | 4/4/16/16 | MI430 only | 16 |
- Layouts (pp150-156): 32-bit D[m][n] in VGPR m&7, lane n + 16*(m>>3). A keeps row m in lane m (+16 for the upper K half), K striped over VGPRs; B is A with n for m. 16-bit A: lane m + 16*((k>>3)&1), VGPR ((k>>1)&3) + 4*(k>>4), half k&1. **8-bit layouts differ between dense FP8/IU8, F8F6F4 and sparse B** (ch04e).
- NEG/NEG_HI = negate/abs per matrix (IU8: signedness); OPSEL/OPSEL_HI = reuse hints, or F8F6F4 A/B type (0 FP8, 1 BF8, 2 FP6, 3 BF6, 4 FP4).
- **Scaled WMMA** `V_WMMA_SCALE[16]_F32_16X16X128_F8F6F4` (+ `_32X16X128_F4`, B0): 128-bit VOP3PX2 = load-scale half (SCLOP 0101 block 32, 1010 block 16) + WMMA half (OP 0x33). Scale per 32 (16) K of an A row / B column: E8M0, or E5M3/E4M3 with FP4. 1 scale VGPR per matrix (2 for SCALE16), lane = row; inline 0 = 1.0 (pp153-158).
- Co-execution (MI450-B0, p221, p234): VALU ops fill a WMMA's free cycles: 4 slots in an 8-cycle dense WMMA, 8 in a 16-cycle one, 3/6 scaled, 2 sparse. At most 2 ops co-execute; SGEMM/DGEMM never.

### Memory (ch04a, ch04f, ch04g, ch04h)
- **Buffer V#**: base[56:0], num_records[101:57] in **bytes**, stride[121:108] x scale[123:122] (1/4/8/32), swizzle[124], oob_select[125]. ADDR = base + SOFFSET + IOFFSET + voffset + stride*index. **OOB includes SOFFSET**: (total_offset + payload) > num_records -> load 0, store dropped, per DWORD (Tables 73-74, pp173-178).
- **GLOBAL** GVS = SGPR64 + VGPR32 * (SCALE_OFFSET ? size : 1) + IOFFSET (24-bit signed); GV = VGPR64 + IOFFSET (Table 77, p185).
- **Async** `global_load_async_to_lds_b{8,32,64,128}`: GV/GVS address, the VDST VGPR holds each lane's LDS address, ASYNCcnt; 128-B alignment takes the direct path; LDS writes land out of order (pp192-193).
- **TDM** `tensor_load_to_lds` / `tensor_store_from_lds`: D# in SGPRs (4+8 for <= 2D, +4+4 for 3D-5D/iterate/gather), one tile per wave, EXEC ignored, TENSORcnt, <= 3 in flight per wave and 6 per SIMD, not in clauses, OOB reads 0 (pp196-206).
- **Multicast** `cluster_load_*`: M0[15:0] = receiving WGs, M0[16] = early timeout; every masked WG issues the same load with the same M0; <= 5x fan-out (p191).
- **Transpose** `DS_LOAD_TR{16_B128,8_B64,6_B96,4_B64}` (DScnt, EXEC ignored), `GLOBAL_LOAD_TR*` (LOADcnt, EXEC all 1s) (p166, pp193-195).
- **LDS**: 64 banks x 4 B, bank = (addr>>2)&63 (derived); DS offset 16-bit; dependent DS load ~52-58 cycles (p159, p235).
- **SCOPE** 0 WGP, 1 SE, 2 DEV, 3 SYS: an op completes where its scope is covered; release = GLOBAL_WB, acquire = GLOBAL_INV at that scope. **TH** loads 0 RT, 1 NT, 2 HT, 3 LU; stores 3 WB; atomics TH[0] = return pre-op (pp60-63).
- **Barriers**: `s_barrier_signal` then `s_barrier_wait` (inline ID): -1 WG, -3 cluster, 1-16 named. They check no memory counter: wait on the producer first (pp73-84, p216).

### Data formats (ch04d, ch04e, ch07)
- OCP only: FP8 E4M3 (bias 7, max 448, NaN 0x7F/0xFF, no Inf), BF8 E5M2 (bias 15, max 57344), FP6 max 7.5, BF6 max 28, FP4 max 6; scales E8M0 (bias 127), E5M3, E4M3 (p127, p154).
- `v_cvt_pk_fp8_f32` (RNE, OPSEL[3] = half) and `v_cvt_sr_fp8_f32` (OPSEL[3:2] = byte) keep the rest of VDST. Overflow saturates only with MODE.FP16_OVFL=1. B0: CLAMP=1 gives E5M3. `V_CVT_SCALEF32_*` (to narrow, F32-exponent scale) and `V_CVT_SCALE_*` (to wide, E8M0 byte by OPSEL) (pp127-130).
- **ECC always on**: sub-dword loads (D16/D16_HI too) zero the rest of the VGPR; VALU writes of <= 16 bits run at half rate (pp289-290).
- VALU: <= 2 unique scalar values; one literal (64-bit only in VOP1/2/C SRC0), never with DPP; no 64-bit DPP on MI450. VOPD: per-port VGPR banks (n % 4) differ, one even and one odd destination (pp119, 134, 139).

---

## Chapter Index

| File | Title | Key Frameworks |
|---|---|---|
| [ch01](chapters/ch01-introduction.md) | Introduction | MI300/Navi4 deltas, A0 vs B0, MI430, errata |
| [ch02](chapters/ch02-shader-concepts.md) | Shader Concepts | clusters, VMEM ordering per type, padding |
| [ch03](chapters/ch03-wave-state.md) | Wave State | GPR limits, VGPR MSB, MODE, launch state |
| [ch04a](chapters/ch04a-formats-flow-control-barriers.md) | Formats, Flow Control, Barriers | SCOPE/TH/NV, clauses, barriers |
| [ch04b](chapters/ch04b-dependencies-and-scheduling.md) | Dependencies, Scheduling | S_WAIT_*, S_DELAY_ALU, S_WAIT_ALU |
| [ch04c](chapters/ch04c-salu-and-smem.md) | SALU and SMEM | SCC, SMEM addressing, KMcnt, prefetch |
| [ch04d](chapters/ch04d-valu.md) | Vector ALU | operand budget, converts, VOPD, DPP |
| [ch04e](chapters/ch04e-wmma.md) | WMMA | shapes, layouts, V_NOPs, scaled, sparse |
| [ch04f](chapters/ch04f-lds-and-buffer.md) | LDS and Buffer | banks, LDS barriers, V#, OOB |
| [ch04g](chapters/ch04g-global-flat-async.md) | Global, Flat, Async | GVS, multicast, async, TR lane maps |
| [ch04h](chapters/ch04h-tdm-and-float-atomics.md) | TDM, Float Atomics | D#, padding, gather, limits |
| [ch05](chapters/ch05-shader-performance.md) | Shader Performance | co-exec tables, rates, latencies |
| [ch06](chapters/ch06-traps-and-exceptions.md) | Traps and Exceptions | MEMVIOL, XNACK groups, XCNT |
| [ch07](chapters/ch07-debug-profiling-examples-ecc.md) | Debug, Examples, ECC | illegal vs S_NOP, waterfall, ECC |
| [ch11](chapters/ch11-microcode-formats.md) | Microcode Formats | format bits, operand codes, VOP3PX2 |
| [ch11b](chapters/ch11b-opcode-index.md) | Opcode Index | every mnemonic and opcode |

## Topic Index

- **A0 vs B0 vs MI430** -> ch01, ch04e, ch05, ch11b
- **Alignment rules** -> ch03, ch04c, ch04f
- **Apertures, FLAT** -> ch04c, ch04g
- **Async loads/stores, ASYNCcnt** -> ch02, ch04b, ch04g
- **Atomics, float** -> ch04f, ch04h
- **Atomics, integer, TH return** -> ch04a, ch04f, ch04g
- **Bank conflicts, LDS** -> ch04f, ch04h, ch05
- **Banking, VGPR/SGPR, source cache** -> ch01, ch04d, ch05
- **Barriers, cluster** -> ch02, ch04a, ch05
- **Barriers, LDS split** -> ch04f, ch04h
- **Barriers, work-group, named** -> ch04a, ch05
- **Block load/store** -> ch04g
- **Block scales (E8M0/E5M3/E4M3)** -> ch04d, ch04e, ch11
- **Branches** -> ch04a, ch05
- **Buffer V#, OOB** -> ch04f
- **Clauses** -> ch04a, ch07
- **Clusters, TTMP6/7/9** -> ch02, ch03, ch07
- **Co-execution, dual issue** -> ch01, ch04e, ch05
- **Converts, FP8/BF8** -> ch04d, ch04e
- **Converts, scaled** -> ch04d, ch05
- **D16 and ECC** -> ch04f, ch04g, ch07
- **DPP** -> ch04d, ch11
- **Encodings, operand codes** -> ch04a, ch11
- **EXEC==0 skipping** -> ch03, ch04d
- **Expert mode, S_WAIT_ALU** -> ch03, ch04b, ch05
- **FLAT double counting** -> ch04b, ch04g
- **GLOBAL addressing, SADDR** -> ch04g, ch11
- **Hazards, V_NOP tables** -> ch04b, ch04e, ch05
- **HW registers, GETREG/SETREG** -> ch03, ch04c
- **Illegal instructions** -> ch06, ch07
- **Inline constants, literals** -> ch04a, ch04d, ch11
- **Latency, repeat rates** -> ch05
- **LDS allocation, addressing** -> ch01, ch03, ch04f
- **M0 uses** -> ch03, ch04f, ch04g
- **Memory ordering** -> ch02, ch04b
- **MI300/MI350 port** -> ch01
- **Monitor loads, MWAIT** -> ch04a, ch04g
- **Multicast** -> ch04g, ch04h
- **Narrow float formats** -> ch04d, ch04e
- **Opcode numbers** -> ch11b
- **Out-of-range GPRs** -> ch03, ch04d
- **Packed math, OPSEL** -> ch04d, ch11
- **Prefetch** -> ch04c, ch04g, ch05
- **Priority, S_SETPRIO** -> ch04a, ch05
- **Scalar-value budget** -> ch04d
- **SCOPE, TH, NV, WB/INV** -> ch04a, ch04c, ch04g
- **Scratch** -> ch03, ch04g
- **S_DELAY_ALU** -> ch04b, ch05
- **S_SENDMSG** -> ch03, ch04a
- **Shader padding** -> ch02
- **SALU, SCC, SMEM, KMcnt** -> ch04b, ch04c
- **SWMMAC sparse index** -> ch04e
- **TDM, D#, TENSORcnt** -> ch04b, ch04h
- **Transpose loads** -> ch04f, ch04g
- **Traps, MEMVIOL** -> ch06, ch07
- **VGPR MSB, 1024 VGPRs** -> ch03, ch05, ch11
- **V_MOVREL** -> ch04d
- **VOPD / VOPD3** -> ch04d, ch11
- **Wait counters** -> ch03, ch04b
- **Waterfall loop** -> ch07
- **WMMA layouts** -> ch04e
- **WMMA shapes, cycles** -> ch04e, ch05, ch11b
- **XNACK replay, XCNT** -> ch04b, ch06

## Supporting Files

- [glossary.md](glossary.md): key terms with definitions
- [patterns.md](patterns.md): techniques (async/TDM pipelines, WMMA chains, co-execution, barriers)
- [cheatsheet.md](cheatsheet.md): waits, hazard counts, WMMA table, address formulas, limits
- [chapters/ch11b-opcode-index.md](chapters/ch11b-opcode-index.md): every mnemonic with its opcode, by format
- Full text: the guide itself, `~/.cache/kdev/isa/MI400_Shader_Programming.pdf` (AMD internal; not downloadable by `kdev kb sync`; PDF page = printed page + 9). The knowledge base's gfx1250 guide (`kdev kb search --arch gfx1250`) is AMD's public CDNA5 ISA guide, a different document: its page numbers do not match these, and it has the per-instruction pseudocode this guide lacks.

---

## Scope & Limits

The ISA guidance covers gfx1250 (MI450 = XCD-ML, MI430 = XCD-HPC). For gfx942 use cdna3-isa, for gfx950 cdna4-isa; their MFMA, s_waitcnt and s_nop numbers do not apply. For implementation, combine it with the FlyDSL kernel skills.

- **AMD Internal Use Only.** Never publish it; never copy it, or text derived from it, into a public repository, PR, issue or public skill.
- **Work in progress.** This is the 25-Nov-2025 render; a newer 10-Jul-2026 render exists. Some sections carry FIXMEs, "to be verified" notes and AMD-internal comments (kept in each chapter's Source notes).
- **Versions.** MI450-A0, B0 and MI430 differences are marked. B0: 8-bit VOP3P OP field, 2x F8/F4 WMMA rate, 16x16x128 FP8 and 32x16x128 F4 WMMAs, E5M3 via CLAMP, no IU4 WMMA. MI430 only: F64 WMMA, 64-bit DPP, full-rate FP64, rate fuses.
- **Images** were read only where a chapter file's Source notes say so.
- **Source inconsistencies that change code** (see each chapter's Source notes):
  - SOPK Table 93 swaps NULL/M0; elsewhere and in llvm-mc 124 = NULL, 125 = M0 (ch11).
  - FLAT/GLOBAL/SCRATCH OP is [21:14] (diagram, llvm-mc), not [20:13]; NULL SADDR is 0x7C, not 0x7F (ch11).
  - S_WAIT_ALU HC: the guide says 1 = wait; LLVM's `depctr_hold_cnt` defaults to 1 = no wait (ch04b).
  - STOREcnt: p86 says stores to different addresses are unordered, p89 says ordered; use `s_wait_storecnt 0` when order matters (ch04b).
  - LDS allocation granularity: 1 KB (p1, p45) vs 2 KB (p3, p36) (ch01, ch03).
  - TDM D# tables: wrong reserved-field size, copied bit ranges, pseudo-code with tile_dim1_stride and raw pad_amount (ch04h).
  - 8-bit WMMA A table prints K=3 at [31:16]; it is [31:24] (ch04e).
  - Dense FP8/IU8, F8F6F4 and sparse-B 8-bit layouts differ; the sparse 16-bit index pseudocode conflicts with the dense A table. Verify with a lane dump (ch04e).
  - WMMA V_NOP counts match co-exec slots for F16/IU8/SWMMAC, not FP8/F8F6F4: follow the hazard table (ch04e, ch05).
  - TRANS: p90 pads 1 op, p221 says hardware detects trans -> core. Pad (ch04b, ch05).
  - VOP3PX2 load-scale SRC2 [58:50]: bug workaround 0x100 (VGPR0) vs Table 116 zero; llvm-mc 24 emits 0x080 (ch04e, ch11).
  - MI450 FP64: "full rate" (p2) vs repeat 32 (p232) (ch01, ch05).

  Confirm encodings with `llvm-mc -mcpu=gfx1250 --show-encoding`.
- **Derived numbers.** Values marked "(derived)" (bank formulas, MACs/cycle, occupancy, lane formulas) are computed, not printed.
