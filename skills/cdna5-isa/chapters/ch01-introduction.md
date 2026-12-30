# Chapter 1: Introduction
*Guide sections 1.1-1.5.1.2, printed pp 1-22 (PDF pp 10-31).*

## Core Idea
MI400 (gfx1250: MI450 = XCD-ML, MI430 = XCD-HPC) is a **GFX12 (Navi4) core extended for HPC/ML**, not a CDNA3/4 successor. It has every Navi4 feature unless the guide lists a change (§1.1, p1). Porting from MI300/MI350 means:
- wave32 only;
- a WGP of 4 SIMD32s with a 384 KB unified LDS+L0 cache (WGP$);
- WMMA/SWMMAC instead of MFMA;
- up to 1024 VGPRs and no ACC VGPRs;
- `S_WAIT_*` counters (S_WAITCNT is removed);
- hard clauses only;
- async LDS transfers and the Tensor Data Mover instead of LDS-DMA;
- workgroup clusters.

The chapter lists these deltas, the A0 vs B0 differences, known bugs and the MI430 deltas. It also covers terminology and the issue and operand-read model, including GPR banking.

## Frameworks Introduced
- **Per-clock issue (§1.5, p19)**: each clock, each SQ (one per SIMD32) picks one wave per type and issues one instruction of each type. The types are SALU-or-SMEM, VALU, VMEM (TA and LDS), and one of branch, message or barrier. Instructions run in order within a type and out of order across types (§1.5.1, p20).
- **Operand gathering (§1.5.1, p20)**: an issued instruction reads SGPRs and VGPRs at the same time. Both read units have FIFOs and schedule RAM reads across all pending instructions. The oldest instruction executes once all of its operands are gathered.
- **VGPR banking (§1.5.1, p21)**: VGPRs are spread round-robin over 8 RAMs (V0 in RAM0, V1 in RAM1, ..., V8 back in RAM0). Each RAM reads one DWORD per lane per clock, so **bank = VGPR number mod 8 = register bits [2:0]** (derived).
  - Sources in the same bank serialize. `V_FMA_F32 V11 = V0 + V8 * V16` has all sources in RAM0 and takes 3 cycles to read operands.
  - The hardware gathers operands for a few queued instructions at once, so good scheduling helps but cannot always hide conflicts.
- **SGPR banking (§1.5.1, p21)**: 8 RAMs, each holding 2 consecutive SGPRs (S0,S1 in RAM0; S2,S3 in RAM1; ...; S16,S17 in RAM0). So **bank = (SGPR number >> 1) mod 8 = bits [3:1]** (derived). Conflicts matter less than for VGPRs.
- **VALU pipes and co-execution (§1.5.1.1, p21; §1.1.3.2, p9)**:
  - The SIMD32 has a main FMA pipe, a transcendental pipe and an XDL matrix unit.
  - A trans op issues in 1 cycle and executes in 4. One cycle later a non-trans op may issue and run alongside it.
  - VOPD/VOPD3 issue 2 ops from one wave.
  - WMMA, and DOT on data of 16 bits or less, run on XDL and co-execute with normal and trans ops.
  - New: **dual issue from 2 different waves (one DPMACC op plus one non-DPMACC op)**. Only non-DPMACC ops support VALU clauses.
  - Hardware **cannot detect all co-execution hazards**. Insert V_NOP or independent VALU ops (ch05 §5.3.5.2, p220).
- **WMMA scoreboard class (§1.1.3.2, p9)**: XDL WMMA ops are scoreboarded as **TRANS** and other WMMA ops as normal VALU. S_DELAY_ALU for an XDL-WMMA producer therefore uses the trans dependency class.
- **SCHED_MODE stall disable (§1.1.3.2, p9; bit[4] DISABLE_VALU_STALL, §4.3.7.4 p93)**: removes the stall on back-to-back multi-cycle VALU ops. A wave can issue up to 5 WMMAs and then independent work.
- **Forwarding (§1.5.1.2, pp21-22)**:
  - SALU to SALU: 2-cycle path (1 wait state); longer for a few slow SALU ops.
  - SALU to VALU: 1 wait state. Both bypass the SGPR file.
  - VALU: a source cache lets later instructions reuse operands, and the ALU output is forwarded to later inputs, typically in 4 cycles.
- **VMEM arbitration (§1.5, p20)**: a SIMD pair shares one bus to LDS and TA, carrying at most 1 wave32 LDS or TA instruction per clock. "VMEMarb" picks between the two SIMDs and between TA and LDS. LDS and TA can stall each other, but a full unit does not block the other. So FLAT runs at the GLOBAL rate.
- **Instruction supply (§1.5, p19)**: SQC I$ -> per-SQ Instruction Store (IS, 4 DW/cycle to each of 2 waves) -> per-wave IB. The IS prefetches 3 lines ahead of the PC, which is why shaders need end padding (ch02 §2.5). Branch targets can hit in the IS but not in the IB.

## Key Concepts
- **WGP**: 4 SIMD32 + 4 SQ + 1 SQC (I$ and scalar K$) + 1 combined LDS/WGP$ with one TDM per SIMD pair (§1.5, p18). MI300's "CU" corresponds to the WGP (§1.3, p12).
- **CU**: half a WGP: 2 SIMD32s sharing one path to memory (Table 6, p13). Wave-launch "CU mode" is removed (p1).
- **WGP$**: the unified LDS + L0 cache that handles all vector loads and stores (§1.4.2.1, p17).
- **DPMACC / non-DPMACC**: the two VALU op classes that can dual-issue from different waves (p9).
- **ASYNCcnt / TENSORcnt / XCNT**: new counters for async LDS<->memory, tensor DMA and address translation, waited on with S_WAIT_ASYNCCNT / S_WAIT_TENSORCNT / S_WAIT_XCNT (pp4, 9).
- **VGPR MSBs**: 4 MODE bits that act as VGPR address MSBs, written by S_SET_VGPR_MSB. VGPR_SIZE is 2 bits wider (p10).
- **Illegal / Invalid / Undefined (Table 9, p15)**: Illegal raises an ILLEGAL exception and the wave is recoverable. Invalid is not trapped; numerics are unspecified but other VMIDs are safe (e.g. NEG/ABS on integer ops). Undefined has had no analysis.

## Mental Models
- Treat MI400 as Navi4 plus HPC features, not MI300 minus features. GFX12 semantics are the default.
- Treat a VALU instruction as one RAM read per source per cycle. Keep a hot instruction's sources in distinct `n mod 8` banks.
- Treat XDL WMMA as a long-latency co-processor op: scoreboarded as TRANS, overlapping core and trans VALU, up to 5 in flight with DISABLE_VALU_STALL.
- Use GLOBAL_LOAD_ASYNC_TO_LDS_* or the TDM where MI300 code used buffer/global load-to-LDS (no buffer version exists, p8).
- Check the stepping before trusting a rate or opcode. B0 changes the WMMA rates and opcodes, and the guide's performance chapter describes B0 (p8).

## Anti-patterns
- Bank-colliding VALU sources (`v_fma_f32 v11, v0, v8, v16`) need 3 operand-read cycles instead of 1 (p21).
- Porting code that uses MFMA, SDWA, SMEM stores or atomics, soft clauses, S_SET_GPR_IDX, LDS-DMA, V_LEGACY_* or GDS/GWS. All are removed; see the MI300 table.
- Relying on hardware interlocks for trans, XDL or dual-issue hazards (p9).
- Using TF32/XF32 WMMA, TBUFFER or *FORMAT buffer ops, image ops, or float DOT2/DOT4: all removed.
- Reading SHADER_CYCLES with S_GETREG. It is now 64-bit and readable only with S_GET_SHADER_CYCLES (p3).
- Breaking the A0 scaled-WMMA clause rules, which causes silent data corruption (bug 1 below).

## Reference Tables

### Hardware numbers
| Item | Value | Ref |
|---|---|---|
| Wave size | wave32 only ("wave64" mentions in the guide do not apply) | p12, p18 |
| SIMD32 / SQ per WGP | 4 / 4 (32 lanes per cycle per SIMD) | §1.5 p18 |
| VGPRs per wave | up to 1024 (MSB bits); no ACC/ARCH split | p1, p10 |
| Register files per SIMD (Fig. 2) | SGPR 128 x 32-bit, VGPR 1024 x 32 lanes ("actual number may differ") | p17 |
| WGP$ | 384 KB total, up to 320 KB as LDS | p1 |
| LDS per wave or workgroup | up to 320 KB | p1, §2.2 p24 |
| LDS allocation granularity | 1 KB (p1) vs 2048 B by SPI (p3), conflicting | pp1, 3 |
| LDS banks | 32-bit wide; consecutive addresses in different banks | §1.4.2.1 p18 |
| Shader <-> WGP$/LDS bus | 2048 bits each direction (Navi4: 1024) | p2 |
| TDM | one per SIMD pair | p17, p18 |
| Named barriers | 16 per workgroup, from a pool of 64 | p1 |
| Clusters | up to 16 WGs within one SE; cluster barriers are enums -3, -4 | p1, p10, p24 |
| Virtual address | 57 bits (TTMP0/1 on trap entry, PC, TBA/TMA, V#) | p1, p10 |
| SQC I$ | 64 KB ("to match MI300"); 8 DW/clk to each SQ | p1, p19 |
| IS (L0 I$) | 4 KB per SQ; 16-DW lines; prefetches 3 lines ahead | p1, p19 |
| IB | 16-DW FIFO per wave | p19 |
| VGPR / SGPR RAMs | 8 / 8 (SGPR RAM = 2 SGPRs) | p20-21 |
| Trans op | 1 cycle issue, 4 cycles execute | p21 |
| Forwarding | SALU->SALU 2 cycles (1 wait state); SALU->VALU 1 wait state; VALU->VALU typically 4 cycles | p21 |
| FP64 (MI450) | full rate: 32 lanes/cycle/SIMD of V_FMA_F64 | p2 |
| Back-to-back WMMA | up to 5 (DISABLE_VALU_STALL) | p9 |
| CS user SGPRs | 32 (Navi4: 16) | p2 |
| Literals | 32- or 64-bit; 64-bit literal in 1-DWORD SALU and VALU ops | p2, p13 |
| SHADER_CYCLES | 64 bits (was 20) | p3 |
| XDL F8/F6/F4 adder | 24-bit precision (as MI350), plus a low-precision mode used only for F8/F6/F4 WMMA | p2 |
| VMID | 4 bits | p13 |
| L2 | multi-channel R/W cache with atomic units | §1.4.3 p18 |

### Navi4 -> MI400 feature changes (§1.1.1.1, pp1-3)
| Area | Before (Navi4 unless noted) | MI400 |
|---|---|---|
| VGPRs | ACCUM + ARCH VGPRs (MI300) | up to 1024 per wave via VGPR indexing (MSB bits) |
| Wave launch | CU mode | removed; one WGP, 4 SIMDs share one TCP (WGP$) |
| LDS / L0 | separate LDS and TCP | unified WGP$ 384 KB, LDS up to 320 KB |
| Virtual address | - | 57 bits |
| Tensor DMA | - | TDM: TENSOR_LOAD_TO_LDS, TENSOR_STORE_FROM_LDS, TENSOR_SAVE, TENSOR_STOP |
| Async memory | - | async load/store between memory and LDS |
| LDS barriers | - | async split barriers in LDS memory |
| Named barriers | - | 16 per workgroup (pool of 64) |
| Clusters | - | workgroup clusters with a shared barrier across one SE; multicast loads |
| ECC | - | always on (no off mode); affects shader programming as on MI300 |
| Instruction cache | smaller | 64 KB (matches MI300); 4 KB L0 I$ per SQ as on Navi4 |
| Monitor | - | Monitor/MWAIT synchronization through L2 |
| Context switch | - | under fault (xnack-replay); lower XNACK latency, new replay modes |
| Subvector / shared VGPRs | present | removed |
| TF32 (XF32) WMMA | present | removed |
| MXFP block size | 32 | adds 16 (SCALE16 opcodes) |
| Block-scale formats | - | E8M0, E5M3, UE4M3; FP32->E5M3 convert via the CLAMP bit on V_CVT |
| Dual issue | VOPD (one wave) | adds 2-wave dual issue (1 DPmacc + 1 non-DPmacc) and VOPD3 |
| FP64 | - | full rate (32 lanes/cycle/SIMD V_FMA_F64) |
| WMMA | - | faster; co-executes with core/side MACC; A/B matrix reuse hints (power) |
| Transcendentals | - | double rate (softmax) |
| 16-bit not/and/or/xor/xnor | 2x rate | 1x rate |
| DOT_I4, DOT_I8 | Navi4 rate | 1/4 of Navi4 rate (use WMMA) |
| Shader <-> WGP$/LDS bus | 1024 bits | 2048 bits each direction |
| LDS multi-DWORD alignment | larger than DWORD | DWORD alignment suffices |
| L0 invalidate | - | per-dispatch L0 (WGP$, LDS-K$) invalidate option before dispatch (not separate vol/NV) |
| Wave priority | - | S_SETPRIO_INC_WG rotates priority within a workgroup |
| S_GETREG/S_SETREG | wait-idle before and after | less wait-idle (faster) |
| S_SENDMSG DEALLOC_VGPRS | needed a NOP after; broken with SAVE_CONTEXT | fixed |
| CS user SGPRs | 16 | 32 |
| Literals | 32-bit | adds 64-bit literals in 1-DWORD SALU and VALU ops |
| Scratch | - | globally shared scratch (changes FLAT addressing and aperture checks) |
| DIDT | - | V_NOP_POWER |
| Fuses | - | more fuses that can cut FP64/FP32 and FP8/FP6/FP4 or smaller math rates |
| S_CLAUSE | - | relaxed: any non-flat memory types in one clause; any Flat types in one clause |
| SPI LDS allocation | 1024-byte blocks | 2048-byte blocks |
| SHADER_CYCLES | 20 bits, S_GETREG | 64 bits, S_GET_SHADER_CYCLES only |
| Microcode | - | format changes; NV bit in all SMEM and VMEM formats |
| Removed | present | LDS-direct, parameter load, VINTERP; image load/store/atomic, sample, gather; export instructions and bus; GDS, GWS; ray tracing (DS_BVH_STACK, IMAGE_BVH_*); TBUFFER_* and BUFFER_LOAD/STORE_FORMAT; graphics wave state; DWORD_STRICT and STRICT alignment modes; WGP takeover mode; dynamic VGPRs |

### Instruction semantics changes (§1.1.1.3, pp3-4; §1.1.3.6, p10)
- S_ADD_PC_I64 implements long branches.
- V_BITOP3 is an arbitrary 3-input boolean op (like LOP3).
- V_TANH_* are trans32 ops.
- V_PRNG_B32 produces pseudo-random numbers for rounding.
- VOPD: both halves may read the same VGPR. V_DUAL_CNDMASK_B32 (VOPD3) accepts any SGPR, not just VCC.
- SMEM and VMEM gain a SCALE_OFFSET bit that scales the offset GPR by the data size; SCRATCH SVS mode supports ScaleOffset.
- Global GVS-mode offset VGPR is now **signed** (it was unsigned by accident). FLAT gains GVS addressing.
- FLAT_/GLOBAL_PREFETCH_B8 prefetch into the WGP$; L1 vs L2 is selected by SCOPE.
- Transpose loads are wave32 only.
- S_BARRIER_SIGNAL and S_BARRIER_WAIT accept cluster barriers (-3, -4). S_SENDMSG_RTN CLUSTER_BARRIER_STATE reads cluster-barrier state for CWSR.

### Table 1. New VALU ops (p5): 140 opcodes, grouped with the guide's {a,b} notation
| Group | Opcodes |
|---|---|
| Integer / DPX | V_ADD_{MAX,MIN}_{I32,U32}, V_PK_ADD_{MAX,MIN}_{I16,U16}, V_PK_{MAX3,MIN3}_{I16,U16}, V_ASHR_PK_{I8,U8}_I32, V_SAT_PK4_I4_I8, V_SAT_PK4_U4_U8, V_MAD_U32, V_BITOP3_{B16,B32}, V_PRNG_B32 |
| 64-bit integer | V_ADD_NC_U64, V_SUB_NC_U64, V_MUL_U64, V_LSHL_ADD_U64, V_MAD_NC_I64_I32, V_MAD_NC_U64_U32, V_{MAX,MIN}_{I64,U64}, V_MOV_B64 |
| FP64 | V_FMAC_F64, V_FMAAK_F64, V_FMAMK_F64 |
| BF16 / trans | V_{EXP,LOG,RCP,RSQ,SQRT,SIN,COS}_BF16, V_TANH_{BF16,F16,F32}, V_FMA_MIX_F32_BF16, V_FMA_MIX{LO,HI}_BF16, V_PK_{ADD,MUL,FMA}_BF16, V_PK_{MAX,MIN}_NUM_BF16 |
| Packed F32 / F16 | V_PK_{ADD,MUL,FMA}_F32, V_PK_{MAX3,MIN3}_NUM_F16, V_PK_{MAXIMUM3,MINIMUM3}_F16 |
| Lane permute | V_PERMLANE16_SWAP_B32, V_PERMLANE_{BCAST,UP,DOWN,XOR,IDX_GEN}_B32, V_PERM_PK16_{B4,B6,B8}_U4 |
| Converts | V_CVT_F16_{BF8,FP8}, V_CVT_F32_BF16, V_CVT_PK_BF16_F32, V_CVT_PK_{BF8,FP8}_F16, V_CVT_PK_F16_{BF8,FP8,F32}, V_CVT_SR_{BF8,FP8}_F16, V_CVT_SR_PK_{BF16,F16}_F32 |
| Scaled converts | V_CVT_SCALEF32{,_SR}_PK8_{FP8,BF8,FP4}_{F32,F16,BF16}, V_CVT_SCALEF32{,_SR}_PK16_{FP6,BF6}_{F32,F16,BF16}, V_CVT_SCALE_PK8_{F32,F16,BF16}_{FP8,BF8,FP4}, V_CVT_SCALE_PK16_{F32,F16,BF16}_{FP6,BF6} |
| VOPD | V_DUAL_{ADD,FMA,MUL,MAX_NUM,MIN_NUM}_F64, V_DUAL_FMA_F32, V_DUAL_{MAX,MIN}_I32, V_DUAL_ASHRREV_I32, V_DUAL_LSHRREV_B32, V_DUAL_LSHLREV_ADD_U64, V_DUAL_BITOP2_B32, V_DUAL_SUB_NC_U32 |
| Power | V_NOP_POWER |

### Table 2. DOT/WMMA ops (pp5-6)
- **GFX12 DOT and WMMA ops**, not carried over unless they reappear below:
  - all V_DOT2_*;
  - V_DOT4_F32_{FP8,BF8}_{FP8,BF8};
  - V_DUAL_DOT2ACC_F32_{BF16,F16};
  - V_WMMA_*_16X16X16_* (BF16, F16, F32, I32 IU4/IU8 variants) and V_WMMA_I32_16X16X32_IU4;
  - V_SWMMAC_*_16X16X32_* (all variants) and V_SWMMAC_I32_16X16X64_IU4.
- **MI400 (A0 list)**:

| Kind | Opcodes |
|---|---|
| DOT | V_DOT4_I32_IU8, V_DOT4_U32_U8, V_DOT8_I32_IU4, V_DOT8_U32_U4 |
| WMMA 16-bit | V_WMMA_F32_16X16X4_F32, V_WMMA_{F32,F16}_16X16X32_F16, V_WMMA_{F32,BF16,BF16F32}_16X16X32_BF16 |
| WMMA 8-bit | V_WMMA_{F32,F16}_16X16X64_{FP8,BF8}_{FP8,BF8}, V_WMMA_I32_16X16X64_IU8 |
| WMMA F8F6F4 | V_WMMA_F32_16X16X128_F8F6F4, V_WMMA_SCALE{,16}_F32_16X16X128_F8F6F4, V_WMMA_SCALE{,16}_F32_32X16X128_F4 |
| SWMMAC | V_SWMMAC_{F32,F16}_16X16X64_F16, V_SWMMAC_{F32,BF16,BF16F32}_16X16X64_BF16, V_SWMMAC_{F32,F16}_16X16X128_{FP8,BF8}_{FP8,BF8}, V_SWMMAC_I32_16X16X128_IU8 |

### Table 3. New non-VALU ops (p6)
| Unit | Opcodes |
|---|---|
| F64 atomics | {BUFFER,FLAT,GLOBAL}_ATOMIC_{ADD_F64,MAX_NUM_F64,MIN_NUM_F64}, DS_ADD_F64, DS_ADD_RTN_F64 |
| LDS barrier | DS_ATOMIC_ASYNC_BARRIER_ARRIVE_B64, DS_ATOMIC_BARRIER_ARRIVE_RTN_B64 |
| Transpose | DS_LOAD_TR{4,8}_B64, DS_LOAD_TR6_B96, DS_LOAD_TR16_B128, GLOBAL_LOAD_TR4_B64, GLOBAL_LOAD_TR6_B96 (GLOBAL_LOAD_TR8_B64 and TR16_B128 are renames) |
| Async | GLOBAL_LOAD_ASYNC_TO_LDS_B{8,32,64,128}, GLOBAL_STORE_ASYNC_FROM_LDS_B{8,32,64,128} |
| Cluster multicast | CLUSTER_LOAD_B{32,64,128}, CLUSTER_LOAD_ASYNC_TO_LDS_B{8,32,64,128} |
| Monitor / prefetch | {GLOBAL,FLAT}_LOAD_MONITOR_B{32,64,128}, {GLOBAL,FLAT}_PREFETCH_B8, S_MONITOR_SLEEP |
| Tensor | TENSOR_LOAD_TO_LDS, TENSOR_STORE_FROM_LDS |
| Scalar | S_ADD_PC_I64, S_GET_SHADER_CYCLES_U64, S_SETPRIO_INC_WG, S_SET_VGPR_MSB, S_WAIT_ASYNCCNT, S_WAIT_TENSORCNT, S_WAIT_XCNT |

### Removed instructions (p7): every Navi4-deprecated instruction, plus
| VMEM | VALU | OTHER |
|---|---|---|
| TBUFFER_*, BUFFER_{LOAD,STORE}_*FORMAT*, IMAGE_{SAMPLE*,GATHER*,GET_LOD,MSAA_LOAD,LOAD*,ATOMIC*,BVH*,GET_RESINFO,STORE*}, DS_stack_bvh (all ray tracing), GLOBAL_ATOMIC_ORDERED_ADD_B64 | DOT2_{F32_F16,F32_BF16,F16_F16,BF16_BF16}, DOT4_F32_FP8_*, DOT4_F32_BF8_* (all DOT*_F32_*: "WMMA is much faster"), V_DUAL_DOT2ACC_F32_{F16,BF16}, V_INTERP*, V_DUAL_AND_B32 | S_MOV_FED, V_MOV_FED, **S_WAITCNT**, S_WAIT_EVENT, S_WAIT_{BVH,SAMPLE,EXP}CNT, S_SETKILL, DS_DIRECT_LOAD, DS_PARAM_LOAD, DS_{B,}PERMUTE_{FROM_GLOBAL,TO_GLOBAL,TO_SIMD}_B32 and DS_BPERMUTE_FI_{FROM_GLOBAL,TO_GLOBAL,TO_SIMD}_B32, S_MOV_{FROM,TO}_GLOBAL_{B32,B64}, S_SWAP_TO_GLOBAL_B32, V_MOV_{FROM,TO}_GLOBAL_B32 |

**Renamed (p7)**:
- S_{CALL,RFE}_B64 -> S_{CALL,RFE}_I64
- S_GETPC_B64 -> S_GET_PC_I64, S_SETPC_B64 -> S_SET_PC_I64, S_SWAPPC_B64 -> S_SWAP_PC_I64
- GLOBAL_LOAD_TR_B64 -> GLOBAL_LOAD_TR8_B64, GLOBAL_LOAD_TR_B128 -> GLOBAL_LOAD_TR16_B128

### MI450 A0 vs B0 (§1.1.2, pp7-8; Table 4)
B0 changes:
- F8 and F4 WMMA run at **2x** the rate. F8 WMMA loses some precision: the intermediate accumulator mantissa goes from 17 to 13 bits.
- A new WMMA..._F4 opcode is added.
- V_CVT_PK_FP8_F32, V_CVT_SR_FP8_F32 and V_CVT_F32_FP8 use CLAMP to select E5M3.
- B0 "hopefully" fixes critical stochastic perf-sampling bugs.
- The guide's performance chapter documents B0.
- **The VOP3P opcode field grows from 7 to 8 bits.**

| B0 | Opcode |
|---|---|
| REMOVE | V_WMMA_I32_16X16X128_IU4 |
| REMOVE | V_SWMMAC_I32_16X16X256_IU4 |
| faster | V_WMMA_F16_16X16X64_{BF8_BF8,BF8_FP8,FP8_BF8,FP8_FP8} |
| faster | V_WMMA_F32_16X16X64_{BF8_BF8,BF8_FP8,FP8_BF8,FP8_FP8} |
| new | V_WMMA_F16_16X16X128_{BF8_BF8,BF8_FP8,FP8_BF8,FP8_FP8} |
| new | V_WMMA_F32_16X16X128_{BF8_BF8,BF8_FP8,FP8_BF8,FP8_FP8} |
| faster | V_WMMA_SCALE_F32_16X16X128_F8F6F4, V_WMMA_SCALE16_F32_16X16X128_F8F6F4 |
| new | V_WMMA_F32_32x16x128_F4 ("has scales"), V_WMMA_SCALE16_F32_32x16x128_F4 |
| new | (empty row) |

### MI300 features removed in MI400 (§1.1.3, pp8-9)
| MI300 feature | MI400 alternative |
|---|---|
| MFMA, SMFMA | WMMA, SWMMAC |
| SDWA | 16-bit data access in VGPRs; no direct replacement for 8-bit access |
| SMEM writes, atomics, discard | none; use VMEM ops |
| Soft shader clause | hard clause only (S_CLAUSE) |
| LDS stores to memory | async LDS transfers |
| Buffer/global load to LDS | async LDS transfers (no buffer version exists) |
| VGPR indexing (S_SET_GPR_IDX, etc.) | removed; only V_MOVREL |
| V_CVT_PKACCUM_U8_F32 | non-accum version |
| S_SET_VSKIP | removed (not needed) |
| CBRANCH_FORK / JOIN | removed (never used) |
| Auto I$ prefetch (15 lines) | hardware prefetches 4 cachelines; also prefetch instructions and shader pre-load |
| V_LEGACY_* VALU ops | removed |
| DOT_I32_I16 (and _U*) | removed (also gone in Navi21) |
| GDS and GWS | removed |

Other MI300 comparisons stated in the guide:
- 1024 unified VGPRs replace ACC+ARCH (p1).
- The I$ is 64 KB "to match MI300" (p1).
- ECC is always on and, as on MI300, affects shader programming (p1).
- The XDL F8/F6/F4 adders are 24-bit "to match MI350" (p2).
- MI300's "CU" corresponds to the WGP (p12).

### Wave-state, resource, debug changes (§1.1.3.1-1.1.3.5, pp9-10)
| Kind | Change |
|---|---|
| Removed | graphics state: EXPcnt, Samplecnt, must_export, etc. |
| Added | ASYNCcnt; TENSORcnt; ClusterID and WG_in_Cluster (IB_STS2); clusterBarrierDone and clusterTrapBarrierDone (STATE_PRIV); TTMP6 initialized with workgroup/cluster info; FLAT_SCRATCH_IS_NV (Flat-to-scratch volatile or NV); XNACK_STATE_PRIV; XNACK_MASK (32-bit, first xnack-retry instruction); IB_STS2.MWAIT |
| Changed | VGPR_SIZE +2 bits; 4 MODE bits = VGPR address MSBs |
| V# | 57-bit address; ADD_TID removed (among others); no T# or S# |
| Debug | Navi4 debug features; new non-privileged SQ_CMD_USER, SQ_IND_INDEX_USER, SQ_IND_DATA_USER (same-VMID wave access) |
| Scheduling | existing Navi4 instructions unchanged; new: dual issue, SCHED_MODE stall disable, WMMA scoreboard class |

### Notable known bugs (§1.1.4, pp10-11)
Items 1-3 sit under "MI450-A0". The line "Might be fixed in MI450-B0" precedes item 4. Per-item status is quoted where the guide gives one.

| # | Bug | Workaround / status |
|---|---|---|
| 1 | VOP3X2 (WMMA_F8F6F4 with scale factors) in clauses (DEMI400-6683 / DEGFXMI400-11423) | The clause must be at least 3 instructions (ld_scale + wmma = 1). It must not end with ld_scale+wmma_f8f6f4. EXEC must not be 0 at clause start or become 0 during it (e.g. a pending V_CMPX); use expert mode or an instruction that waits for the EXEC update. Violations cause data corruption, not a chip reset. |
| 2 | SQ_PERF_SEL_INST_CYCLES_VALU_SIDE does not count VOPD/VOPD3 (counted as core-macc) | perf counter only |
| 3 | FLAT_SCRATCH_BASE cannot be a source of 64-bit VALU ops, only 32-bit (DEGFXMI400-11758) | use it only as a 32-bit source |
| 4 | ScaleOffset is not applied to block load/store (DEGFX13-11961, DEGFXARCD-17) | fix in gfx13 / Arcadia; none given (pre-scale the offset yourself) |
| 5 | DS_LOAD_ADDTID / DS_STORE_ADDTID use only 16 bits of M0 and cannot reach all of LDS | "<Fixed in MI450-B0>" (20 bits of M0) |
| 6 | Writes to EXEC, S102, S103 can be forwarded into scratch_base_lo/hi (DEGFXMI400-11878) | `S_WAIT_ALU 0` before reading scratch_base_lo/hi; "<Not fixed in MI450-B0.>" |
| 7 | s_signal_barrier_isfirst with user cluster barrier can return SCC at any time, cannot be tracked, can break the debugger | do not use; B0 should raise illegal instruction; Arcadia tracks it with KMcnt |
| 8 | S_GET_BARRIER_STATE on workgroup barriers does not return Named_barrier_count | returned only when reading a named barrier |
| 9 | Cluster barrier: user and trap completions can return out of order; user-cluster-barrier-done can be very late | may be needed on B0 too: read cluster-barrier state; if memberCnt==signalCnt, poll (sleeping) until memberCnt==0, then trap-cluster-barrier again and finish save-context |
| 10 | BUFFER_LOAD_B64 OOB detection not fully correct (DEGFXMI400-12138) | none given |
| 11 | **A0 and B0**: s_monitor_sleep "sleep forever" may not wake when MWAIT==0 (DEGFXMI400-12268) | none given |
| 12 | **A0 and B0**: S_BUFFER_LOAD num_records is in bytes, but hardware multiplies it by stride (DEGFXMI400-128860) | none given (account for the x stride) |
| 13 | VOP3PX2 uses the unused SRC2 bits of its first 2 DWORDs; values 0..127 look like an SGPR read and add cycles (DEGFXMI400-12891) | set the field to the VGPR0 code |

### MI430 vs MI450 (§1.2, pp11-12)
MI430 (XCD-HPC) has "double-full rate" FP64 and half- or quarter-rate XDL. It has fuses to reduce VALU rates; MI450 has none. MI430 adds 64-bit DPP for 1-cycle DPMACC ops, DPP_ROW_SHARE{0:15} only. This excludes v_fmaak_f64, v_fmamk_f64, v_trig_preop_f64 and v_mul_u64.

| Feature | MI450 | MI430 |
|---|---|---|
| FP16 WMMA (XDL) | 8192 | 4096 ops/clk/wgp |
| FP64 FMA | 8 ops/clk | 512 ops/clk/wgp |
| FP64 DGEMM | None | 512 ops/clk/wgp |
| Co-issue FP64 + core/side MACC | No | Yes |
| Int64 V_MUL_U64, V_LSHL_ADD_U64 | Supported | Supported, much slower |
| DPP on 64-bit data | No | Yes |

MI430-only opcodes (they will not exist in Arcadia):
- 2x DP: V_PK_{FMA,MUL,ADD,MAX_NUM,MIN_NUM}_F64, V_PK_{ADD_NC,SUB_NC,LSHL_ADD}_U64.
- DGEMM: V_WMMA_F64_16X16X4_F64.

### Type suffixes (Table 7, pp13-14)
| Suffix | Format |
|---|---|
| F16 / BF16 | s+e5+m10 / s+e8+m7 |
| F32 / F64 | IEEE single / double |
| F8 ("FP8") / BF8 | s+e4+m3 / s+e5+m2, both OCP |
| FP6 / BF6 | s+e2+m3 / s+e3+m2 |
| FP4 | s+e2+m1 |

AMD is moving to the OCP 8-bit floats (exponent biases 7 and 15) and away from NANOO "AMD FP8" (biases 8 and 16). With two suffixes, the first is the destination type and the second the source type (e.g. _I32_F32).

**Hardware block terms (Table 8, pp14-15)**: SQ sequencer; IB instruction buffer; IS instruction store; TA/TD VMEM address/data units; UTC TLB (Figure 2 shows a UTC-L0 at the WGP$); GL2 L2 cache; SED = 2 SEs + SE$; AID = CP, GE, RLC, IMU, SDMA serving 3 XCDs, MALL, GDDR; XCD (= XCC) compute die; SPX/TPX = 1/3 partitions.

## Code Examples
```
V_FMA_F32 V11 = V0 + V8 * V16      ; guide p21: all sources in RAM0 -> 3 cycles to read operands
v_fma_f32 v11, v0, v9, v18         ; (derived) sources in RAM0, RAM1, RAM2 -> no bank conflict
; SGPR banks (derived from p21 table): s[0:1]->RAM0, s[2:3]->RAM1 ... s[14:15]->RAM7, s[16:17]->RAM0
```

## Key Takeaways
1. An MI300 port is a GFX12 port: wave32, WMMA/SWMMAC, S_WAIT_* counters (S_WAITCNT removed), hard clauses, async LDS/TDM instead of LDS-DMA, no SDWA, no SMEM stores (pp7-9).
2. A WGP has 4 SIMD32 + 4 SQ and a 384 KB WGP$ (up to 320 KB LDS). A wave can use up to 1024 VGPRs, and the WGP$ bus is 2048 bits (pp1-2, p18).
3. VGPR bank = reg mod 8 and SGPR bank = (reg>>1) mod 8 (derived). One read per bank per clock, so same-bank sources serialize (p21).
4. XDL WMMA is scoreboarded as TRANS and co-executes with VALU and trans ops. Up to 5 can issue back-to-back with DISABLE_VALU_STALL. Not all co-execution hazards are interlocked (p9).
5. B0: 2x F8/F4 WMMA, new 16x16x128 FP8/BF8 and 32x16x128 F4 WMMA, IU4 x128/x256 removed, 8-bit VOP3P opcode field (pp7-8).
6. A0 errata to code around: scaled-WMMA clause rules, S_WAIT_ALU 0 before reading scratch_base, VGPR0 in the unused VOP3PX2 SRC2 field, S_BUFFER_LOAD num_records x stride (pp10-11).

## Connects To
- ch02-shader-concepts.md: workgroup/cluster limits, memory ordering, padding.
- ch03-wave-state.md: MODE VGPR MSBs, IB_STS2 cluster fields, counter widths.
- ch04a-formats-flow-control-barriers.md: NV, SCOPE, S_CLAUSE, named and cluster barriers.
- ch04b-dependencies-and-scheduling.md: S_WAIT_*, S_DELAY_ALU, SCHED_MODE.
- ch04d-valu.md: VOPD3, DPP, VGPR MSB indexing.
- ch04e-wmma.md: shapes, SCALE/SCALE16, B0 opcodes.
- ch04f-lds-and-buffer.md, ch04g-global-flat-async.md, ch04h-tdm-and-float-atomics.md: transpose, async, multicast, monitor, TDM, F64 atomics.
- ch05-shader-performance.md: co-execution hazards (§5.3.5.2), B0 rates.
- ch06-traps-and-exceptions.md: illegal/invalid, TTMPs, cluster-barrier CWSR.

## Source notes
- **Rebuilt or checked from page images**: Tables 1-4 (PDF pp14-17), removals and renames (p16), MI300 table (pp17-18), MI430 tables (pp20-21), Figure 2 register sizes (p26, zoomed), bank tables (p30).
- **LDS granularity conflict**: "allocated in blocks of 1KByte" (p1) vs "SPI ... blocks of 2048 bytes rather than 1024" (p3).
- **Transpose-load names**: the §1.1.1.3 bullets use names (DS_LOAD_B128_TR_B16, DS_LOAD_B128_TR_B6, GLOBAL_LOAD_B64_TR_B8, ...) that differ from Table 3 and the opcode tables (DS_LOAD_TR16_B128, DS_LOAD_TR6_B96, ...). B128 vs B96 also disagree for 6-bit. The rename note "GLOBAL_LOAD_<DSTsize>_TR_<SRCsize>" contradicts the TR8_B64 form. This file uses the opcode-table names.
- **F4 WMMA**: Table 2 lists V_WMMA_SCALE{,16}_F32_32X16X128_F4 as MI400 ops, but Table 4 calls "V_WMMA_F32_32x16x128_F4 (has scales)" and SCALE16 new in B0. The WMMA table (§4.6.12, p145) says the SCALE/SCALE16 32x16x128_F4 ops are B0-only.
- **Table defects**: Table 4 ends with an empty "new" row. Table 2's GFX12 column lists V_WMMA_I32_16X16X32_IU4 twice. §1.1.1.3 omits CLUSTER_LOAD_ASYNC_TO_LDS_B8, which Table 3 lists.
- **MI450 FP64 FMA**: given as "8 ops/clk" with no /wgp, which conflicts with "32 lanes per cycle per SIMD of V_FMA_F64" (p2). Treat it as unreliable.
- **Bugs list**: the scope of "Might be fixed in MI450-B0" (p11) is ambiguous. The ticket "DEGFXMI400-128860" has an extra digit. Item 1 says VOP3X2 while item 13 says VOP3PX2.
- **Garbled or placeholder text**: "Removed for subvector and shared VGPRs" (p1); "Initialized GPRs: xxx" (p10).
- **Two meanings of "VGPR indexing"**: §1.1.3 removes MI300 VGPR indexing (S_SET_GPR_IDX), while p1 reaches 1024 VGPRs "via vgpr-indexing", which means the MODE MSB bits.
- **WGP$ read/write**: §1.4.3 calls the per-WGP caches "read-only", but §1.4.2.1 says the WGP$ handles all loads and stores.
- **Figures**: Figure 2 pairs SIMD0+SIMD2 and SIMD1+SIMD3 per TDM/bus. The SQ diagram (p20) is a reused Navi figure (Export/GDS, wave0-15 buffers), so take no counts from it.
