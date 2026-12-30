# Chapter 3: Wave State
*Guide sections 3.1-3.5.6, printed pp 27-54 (PDF pp 36-63).*

## Core Idea
Each wave32 privately owns PC, EXEC, a fixed scalar file (106 SGPRs + VCC + 16 TTMPs), up to 1024 VGPRs, an LDS
allocation shared by its work-group (up to 320 kB), optional scratch, and hardware registers read/written with
S_GETREG_B32/S_SETREG_B32. Instructions encode 8-bit VGPR addresses; VGPRs 256-1023 need per-operand-slot MSBs in
MODE, set by S_SET_VGPR_MSB. Out-of-range GPR/LDS accesses never fault. A compute wave starts with user SGPRs from
s0, work-group IDs in TTMP9/TTMP7 and packed X/Y/Z thread IDs in v0.

## Frameworks Introduced
- **Scalar operand map (§3.3.1.1, p30; §3.3.1.3, pp31-32)**: 0-105 SGPR, 106/107 VCC_LO/HI, 108-123 TTMP0-15,
  124-127 {NULL, M0, EXEC_LO, EXEC_HI}. Regions [s0-s105 + VCC], [TTMP0-15], [all else]: a multi-DWORD operand or
  S_MOVREL index must stay in one region. Out-of-range source reads 0 (S_MOVREL: S0); out-of-range write is dropped
  (WREXEC/SAVEEXEC still write EXEC). Physical SGPR base = 128 * WaveID.
- **SGPR alignment (§3.3.1.2, p31)**: 64-bit data (PC moves, SMEM address pair, 64-bit SGPR source of a VALU op)
  needs an even SGPR; >64-bit operands and SMEM data >2 DWORDs need quad alignment; 32-bit SGPR sources to VALU are
  unrestricted. Misalignment gives unpredictable results.
- **VGPR allocation (§3.3.2.1, p32)**: blocks of 16 VGPRs (512 DWORDs), up to 1024, never zero. 64-bit VGPR operands
  must be even (VALU forces the LSB to 0; memory ops require it too). S_SENDMSG can release all VGPRs before the wave
  ends (it may then only terminate) so a new wave can start while stores drain.
- **1024-VGPR addressing (§3.3.2.3, pp34-35)**: logicalVgprAddr[9:0] = {MSBs[1:0], ISA[7:0]}, MSBs from
  MODE.{DST,SRC0,SRC1,SRC2}_VGPR_MSB for the operand slot. Set with `S_SET_VGPR_MSB imm8` (no extra delay) or
  S_SETREG_B32 MODE (extra delay); applies to all later instructions incl. V_MOVREL. Wide operands may cross 255/256;
  the 10-bit address is range-checked. Compute only (graphics and Dynamic-VGPR waves: 256). AMD-only (p35):
  S_DELAY_ALU skip counts include S_SET_VGPR_MSB.
- **VGPR out-of-range (§3.3.2.2, pp33-34)**: bad dest makes the op a NOP (VMEM/LDS issue with EXEC=0 so counters stay
  right; multi-dest ops such as V_ADD_CO, V_SWAP write nothing). Bad VALU source reads as if the field were VGPR0
  (V0, V1, ... for wide operands; VOPD uses VGPRaddr % 4); bad VMEM source uses VGPR0 per out-of-range VGPR.
- **EXEC==0 skipping (§3.2.2.1, pp29-30)**: VALU may be skipped, except ops writing SGPR/VCC and WMMA/SWMMAC
  (timing-dependent after V_CMPX). Never skipped: V_NOP, V_PIPEFLUSH, V_READLANE, V_READFIRSTLANE, V_WRITELANE,
  GLOBAL_INV/WB/WBINV, TDM ops (incl. TENSOR_STOP/TENSOR_SAVE). VMEM skipped only if LOADcnt/STOREcnt/ASYNCcnt/
  TENSORcnt==0 (FLAT also DScnt==0); LDS only if DScnt==0. Branch on EXECZ to skip more than a few instructions.
- **LDS allocation (§3.3.4, p36)**: 0-320 kB per wave/work-group, 2048-byte blocks; LDS + WGP$ share 384 kB in
  64 kB chunks (WGP$ >= 64 kB). MI400 is WGP-mode only (LDS shared by all 4 SIMDs).
- **Compute launch state (§3.5.5-3.5.6, pp52-54)**: SGPRs packed with no alignment gaps: up to 32 user SGPRs from
  s0, then tg_size if enabled; work-group IDs in TTMPs (user-readable); thread IDs in v0. Anything unlisted (LDS,
  other GPRs, M0, VCC) is uninitialized.

## Key Concepts
- **EXECZ / VCCZ**: STATUS[9] / STATUS[10]; wave32 looks only at bits 31:0.
- **SCC**: compare 1=true, arithmetic carry-out, logical result!=0, moves leave it; lives in STATE_PRIV[9].
- **NULL**: reads 0; as SALU dest data is discarded but SCC updates; not usable as S#/V#/T#.
- **TTMP0-15**: writable only with STATUS.PRIV=1 (else write and SCC update ignored), readable by user code.
- **SCRATCH_BASE**: 64-bit, 256-byte-aligned per-wave scratch address; trap-writable only; 0 without scratch.
- **GridYZvalid**: TTMP8 flag; 1 = TTMP7 holds grid Y and Z (Z=0 if only Y used).
- **XCNT**: count of memory ops awaiting address translation; in-order for VMEM, out-of-order for SMEM.
- **Null wave**: EXEC==0 wave (VMID_RESET, graphics) that acts as a lone S_ENDPGM.

## Mental Models
- Think of a VGPR operand as a 10-bit address whose top 2 bits are sticky per-slot wave state.
- Think of out-of-range GPR handling as "safe garbage": allocation bugs give wrong numbers, not faults.
- Think of TTMP9 (X) and TTMP7 ({Z,Y}) as the kernel's work-group-ID registers; with clusters they hold the cluster
  position and TTMP6 the work-group's position inside it.
- Treat LDS size as a 64 kB-step carve-out of a 384 kB pool: more LDS means less WGP$.

## Anti-patterns
- **Leaving VGPR-MSB set**: MSBs persist; later code silently hits v256+ unless reset with `S_SET_VGPR_MSB 0` (derived).
- **Mixing MSB bit orders**: imm8 is {dst, src2, src1, src0} (src0 in 1:0) but MODE has DST lowest at 13:12 (derived, p34/p40).
- **V_WMMA_LD_SCALE above v255**: ignores VGPR-MSB, acts as if zero (p35). VIMAGE VADDR3-4 and VBUFFER RSRC are never offset.
- **Odd 64-bit VGPR**: VALU silently uses the even pair (p32).
- **Cross-region SGPR operands**: a 256-bit T# from s104 or past TTMP15 is replaced by S0; when SMEM return data crosses the
  SGPR/TTMP boundary, the out-of-range dest SGPRs are not written (p32).
- **Wave32 mask ops into VCC_HI or EXEC_HI**: not allowed (§3.4.7, p42).
- **Counting on LDS faults**: OOR LDS loads return 0, stores drop; MEMVIOL only if SQ_DEBUG.ADDR_OUT_OF_RANGE_REPORTING==1 (p36).
- **Unaligned atomics**: MEMVIOL in every alignment mode (pp36-37).
- **Reading TTMP7 on a 1-D grid, TTMP6 without clusters, or M0/VCC at entry**: uninitialized (pp51-53).
- **S_GETREG_B32 on STATUS/STATE_PRIV/SCRATCH_BASE/EXCP_FLAG_* without wait-idle**: GETREG does not wait (§4.3.7.3, p90).
- **SCHED_MODE.DEP_MODE 1/2 without manual hazard handling**: hardware dependency checks are off (§3.4.9, p43).

## Reference Tables

**Counter widths (Table 10, §3.1, p28)**: LOADcnt 6 (VMEM loads, atomics with return), STOREcnt 6 (stores, atomics
without return), DScnt 6, KMcnt 5 (SMEM reads, messages), ASYNCcnt 6, TENSORcnt 6, XCNT 6. Other sizes: PC 57,
SCRATCH_BASE 57, TBA/TMA 57 (per-VMID, via S_SENDMSG_RTN), EXEC/VCC 64.

**Allocation limits**
| Resource | Granularity | Limit | Source |
|---|---|---|---|
| SGPR | fixed | 106 + VCC (s106/s107) + 16 TTMPs | §3.3.1.1, p30 |
| User SGPRs | - | 32 (Navi4: 16) | §3.5.5.1, p53 |
| VGPR (wave32) | 16 VGPRs | 1024 per wave; MI450 1024 per SIMD, 64-block pool (AMD-only) | §3.3.2.1, p32 |
| LDS | 2048 bytes (see Source notes) | 320 kB per work-group | §3.3.4, p36 |
| Scratch | 64 DWORDs | 0 to (16M-64) DWORDs per wave | §3.3.5, p37 |

**VGPR MSB addressing (§3.3.2.3, p34)**
| MSB's[1:0] | SRC[8] | SRC[7:0] | Meaning |
|---|---|---|---|
| ignored | 0 | 0..0xff | Scalar Operands |
| 00 | 1 | 0..0xff | VGPR0..255 |
| 01 | 1 | 0..0xff | VGPR256..511 |
| 10 | 1 | 0..0xff | VGPR512..767 |
| 11 | 1 | 0..0xff | VGPR768..1023 |

Non-standard slots (p34): FMAAK uses SRC0+SRC1 MSBs; FMAMK SRC0+SRC2; accumulating ops (V_FMAC) use DST for VDST and
SRC2; V_LSHLREV/V_SUBREV apply SRC0/SRC1 in ISA operand order. 16-bit addressing reaches
{ v0..v127.[lh], v256..v383.[lh] } (p35).

**Fields each MSB applies to (§3.3.2.3, p35)**
| Encoding | DST | SRC0 | SRC1 | SRC2 | Not offset: VGPRs 0-255 only | Notes |
|---|---|---|---|---|---|---|
| VOP1 | VDST | SRC0 | - | - | - | - |
| VOP2 | VDST | SRC0 | SRC1 | - | - | - |
| VOPC | - | SRC0 | SRC1 | - | - | - |
| VOP3, VOP3P | VDST | SRC0 | SRC1 | SRC2 | - | - |
| VOPD | VDSTX, VDSTY | SRC0X, SRC0Y | VSRC1X, VSRC1Y | - | - | - |
| VOPD3 | VDSTX, VDSTY | SRC0X, SRC0Y | VSRC1X, VSRC1Y | VSRC2X, VSRC2Y | - | - |
| VDS | VDST | ADDR | DATA0 | DATA1 | - | - |
| VFLAT, VGLOBAL, VSCRATCH | VDST | ADDR | VSRC | - | - | Also used for Async Load to/from LDS |
| VBUFFER | VDATA | VADDR | - | - | RSRC | - |
| VIMAGE | VDATA | VADDR0 | VADDR1 | VADDR2 | VADDR3-4 | Also used for Tensor DMA |

**VGPR out-of-range cases (§3.3.2.2, pp33-34)**: Vs = first, Ve = last VGPR DWORD of the operand.
| Case # | Rule | Comments |
|---|---|---|
| 1 | Vs >= VGPR_SIZE | Not actually checked by H/W. Rule #2 covers this. |
| 2 | Ve >= VGPR_SIZE | Hardware enforced |
| 3 | - | |
| 4 | V_Movrel: M0 > 1023 | Hardware enforced |
| 5 | V_movrel: (Vs+M0) >= VGPR_SIZE | Hardware enforced |
| 6 | V_movrel: (Ve+M0) >= VGPR_SIZE | Hardware enforced |
| 7 | VMEM sources: compare each V between [VS, VE] >= VGPR_SIZE | Hardware enforced |
| 8 | VMEM dest: Ve >= VGPR_SIZE | Hardware enforced |
V_MOVREL indexing into a different region is illegal and not checked (p34).

**Memory and LDS out-of-range (§3.3.3-3.3.4.1, pp35-37)**
| Case | Result |
|---|---|
| Load / atomic-with-return, any source VGPR or SGPR out of range | data undefined |
| Any returning dest VGPR out of range (VDST..VDST+n-1; image uses DMASK) | issued with EXEC=0 |
| Async load to LDS outside the wave/WG LDS allocation | LDS write dropped |
| LDS address < 0 or >= LDS_size (or >= physical LDS) | loads return 0 per DWORD; in-range store bytes written, rest dropped |
| LDS OOR check granularity | byte (UNALIGNED), DWORD (DWORD mode) |
| LDS source / dest VGPR out of range | VGPR0 used / issued with EXEC=0 |

SH_MEM_CONFIG.alignment_mode (p36, covers VMEM, LDS, flat/scratch/global): DWORD = auto-align to the smaller of
element size or DWORD (LDS: element size); UNALIGNED = none except atomics; DWORD_STRICT, STRICT = deprecated
(misaligned LDS reports MEMVIOL). LDS native alignment (p37): B8 1, B16/D16 2, B32 4, B64 8, B96/B128 16 bytes.

**HW register IDs for S_GETREG_B32 / S_SETREG_B32 (§3.4, pp37-38)**: SIMM16 = {Size[4:0], Offset[4:0],
hwRegId[5:0]}, Offset 0..31, Size 1..32 (§4.4.9, p105); IDs = GRBM SQ_IND address minus 0x100.
| Index | Writable? | Register | Description |
|---|---|---|---|
| 1 | Yes | MODE | Wave mode bits |
| 2 | No | STATUS | Wave status bits |
| 4 | PRIV | STATE_PRIV | wave state bits writable by the trap handler (PRIV=1) |
| 7 | No | IB_STS | DScnt, LOADcnt, STOREcnt |
| 10 | No | PERF_SNAPSHOT_DATA | Data captured during performance snapshot |
| 11 | No | PERF_SNAPSHOT_PC_LO | PC[31:0] of performance snapshot |
| 12 | No | PERF_SNAPSHOT_PC_HI | PC[39:32] of performance snapshot |
| 15 | No | PERF_SNAPSHOT_DATA1 | Data captured during performance snapshot |
| 16 | No | PERF_SNAPSHOT_DATA2 | Data captured during performance snapshot |
| 17 | PRIV | EXCP_FLAG_PRIV | Exception flags writable only by trap handler |
| 18 | Yes | EXCP_FLAG_USER | Exception flags writable by user |
| 19 | PRIV | TRAP_CTRL | Trap exception enables; writable only by trap handler |
| 20 | PRIV | SCRATCH_BASE_LO | user-read only; writable only by trap handler |
| 21 | PRIV | SCRATCH_BASE_HI | user-read only; writable only by trap handler |
| 23 | No | HW_ID1 | read only. debug only - not predictable values |
| 24 | No | HW_ID2 | read only. debug only - not predictable values |
| 33 | PRIV | XNACK_STATE_PRIV | State related to xnack-replay |
| 34 | PRIV | XNACK_MASK | work-item mask for first instruction to xnack-retry |
| 14 | Yes | FLUSH_IB | AMDONLY: data[0]=1 flushes instruction buffers; data=0 acts as "halt-resume" |
| 26 | Yes | SCHED_MODE | AMDONLY: Override hardware wave dependency checking |
| 28 | No | IB_STS2 | AMDONLY: Cluster State |
| 5 (derived) | No | GPR_ALLOC | not in table; SQ_IND 0x105 (p274) minus 0x100 |
| 6 (derived) | No | LDS_ALLOC | not in table; SQ_IND 0x106 (p274) minus 0x100 |

**MODE, id 1 (Table 13, §3.4.3, p40)**
| Field | Bit Pos | Description |
|---|---|---|
| FP_ROUND | 3:0 | [1:0] single precision; [3:2] double and half (FP16). 0=nearest even, 1=+infinity, 2=-infinity, 3=toward zero. VALU float ops only, not LDS or memory |
| FP_DENORM | 7:4 | [5:4] single; [7:6] double and FP16. 2 bits = {allow_output_denorms, allow_input_denorms}: 0 flush in+out, 1 allow in/flush out, 2 flush in/allow out, 3 allow in+out. VALU and LDS atomics (DS ops); flat and memory atomics never flush |
| DST_VGPR_MSB | 13:12 | Destination VGPR most-significant-bits |
| SRC0_VGPR_MSB | 15:14 | Source 0 VGPR most-significant-bits |
| SRC1_VGPR_MSB | 17:16 | Source 1 VGPR most-significant-bits |
| SRC2_VGPR_MSB | 19:18 | Source 2 VGPR most-significant-bits |
| FP16_OVFL | 23 | 1: overflowed FP16 VALU result clamps to +/-MAX_FP16 regardless of round mode; true INF kept |
| SCALAR_PREFETCH_EN | 24 | 1 = enable scalar prefetch (instruction and data); 0 = they act as S_NOP. 1 may break SMEM LEVEL perf counters |
| REPLAY_MODE | 25 | 0 = single-VMEM-group mode, 1 = multi-VMEM-group mode |
| FLAT_SCRATCH_IS_NV | 26 | 0 = ISA NV bit decides scratch non-volatility; 1 = force scratch-space threads non-volatile |
| DISABLE_PERF | 27 | 1 = temporarily disable performance counting for this wave |

**STATUS, id 2, read-only (Table 11, pp38-39)**: PRIV 5; TRAP_EN 6; EXECZ 9; VCCZ 10; IN_WG 11 (work-group > 1
wave); TRAP 14; TRAP_BARRIER_COMPLETE 15; VALID 16; CLUSTER_TRAP_BARRIER_COMPLETE 17; FATAL_HALT 23 (illegal
instruction, poison consumption, xnack error in trap handler; halts even with PRIV=1); NO_VGPRS 24; IDLE 28; WAVE64 29.

**STATE_PRIV, id 4, trap-writable (Table 12, p39)**: WG_RR_EN 0; SLEEP_WAKEUP 1; BARRIER_COMPLETE 2; SCC 9;
SYS_PRIO 11:10 (0 lowest, 3 highest); USER_PRIO 13:12 (S_SETPRIO); HALT 14; POISON_ERR 15;
CLUSTER_BARRIER_COMPLETE 16; SCRATCH_EN 18; PERF_EN 19; TTRACE_EN 20.

**M0 (Table 14, §3.4.4, pp40-41)**: SALU-written only.
| Operation | M0 Contents | Notes |
|---|---|---|
| S/V_MOVREL | GPR index | - |
| DS_LOAD_ADDTID_B32, DS_STORE_ADDTID_B32 | { 12'h0, lds_offset[19:0] } | bytes, must be 4-byte aligned |
| S_TTRACEDATA | data[7:0] or [23:0] | user thread-trace data |
| Interrupt | Data[23:0] | user interrupt payload |
| S_SENDMSG / _RTN | varies | sendmsg data |
| Multicast loads | WGP mask | - |
| Various | Temporary data[31:0] | general temporary |

**SCHED_MODE, id 26 (§3.4.9, p43)**: DEP_MODE 1:0 = 0 normal (full h/w dependency checking), 1 Expert (many
dependency counters disabled), 2 disable only VA_VDST and VM_VSRC, 3 reserved. DISABLE_XDL_ARB_STALL bit 4 = 1: no
SQ arbitration stall after each WMMA, allowing back-to-back WMMAs (up to around 5) but likely no co-execution.

**Internal registers (§3.4.10-3.4.11, pp43-47)**
| Register | Fields |
|---|---|
| IB_STS (7) | DScnt 8:3; LOADcnt 14:9; STOREcnt 29:24 |
| IB_STS2 (28) | KMCNT 4:0; CLUSTER_ID 9:6 (1..15, 0 = not in cluster); ASYNCcnt 17:12; TENSORcnt 19:18 (0, 1, 2, 3 = three or more); WG_IN_CLUSTER 24:21; MWAIT 25 (set by LOAD_MONITOR); INST_PREFETCH 29:28 (hardwired 3); FWD_PROGRESS 30; TTRACE_EN_SPI 31 |
| GPR_ALLOC | VGPR_BASE 7:0 (physical base / 4); VGPR_SIZE 19:12 (0=4 vgprs ... 255=1024) |
| LDS_ALLOC | LDS_BASE 9:0 (512-byte units, 1024-byte aligned); LDS_SIZE 22:12 (1024-byte units, [0-1024kB)) |
| HW_ID1 / HW_ID2 | debug only: WAVE_ID 4:0, SIMD_ID 9:8, WGP_ID 13:10, SA_ID 16 / QUEUE_ID 3:0, PIPE_ID 5:4, ME_ID 9:8, STATE_ID 14:12, WG_ID 20:16, VM_ID 27:24 |
| XNACK_STATE_PRIV / XNACK_MASK | FXPTR 6:0 (0 = no replay), RPTR 14:8, REPLAY_W64H 16, FIRST_REPLAY 18 / 31:0 lanes to replay |
PERF_SNAPSHOT_* (ids 10-16) are profiling registers (ch07). Trap/exception registers (§3.4.12, pp47-49; ch06):
TRAP_CTRL and EXCP_FLAG_USER bits 0-6 = alu_invalid, alu_input_denorm, alu_float_div0, alu_overflow, alu_underflow,
alu_inexact, alu_int_div0; TRAP_CTRL 7 addr_watch, 8 trap_on_wave_end, 9 trap_after_inst; EXCP_FLAG_USER 30
buffer_oob (no trap); EXCP_FLAG_PRIV memviol 4, illegal_inst 6, xnack_error 12, first_memviol_source 31:30. On a
trap, {TTMP1, TTMP0} = {TrapID[3:0], zeros, PC[56:0]}.

**Initialization (Table 17, §3.5.2, pp50-51)**: PC = program start; EXEC = work-item valid mask (bits 31-0);
STATUS VALID=1, IN_WG=1 if work-group >1 wave, PRIV/TRAP_EN from SPI/TBA_HI[31], rest 0; STATE_PRIV SCRATCH_EN=1 if
scratch, INST_PREFETCH=3, WG_RR_EN/SYS_PRIO from PGM_RSRC1, rest 0; MODE FP_DENORM/FP_ROUND from
SPI_SHADER_PGM_RSRC1.float_mode, DISABLE_PERF/FP16_OVFL from SPI_SHADER_PGM_RSRC1, FLAT_SCRATCH_IS_NV from
COMPUTE_PGM_RSRC1, SCALAR_PREFETCH_EN=1 only for the program's first wave on the WGP, *_VGPR_MSB and REPLAY_MODE=0;
TRAP_CTRL from SPI_SHADER_PGM_RSRC2.EXCP_EN and SPI_GDBG_PER_VMID_CNTL; EXCP_FLAG_*, IB_STS, XNACK_STATE_PRIV = 0;
IB_STS2 = 0 except cluster fields; GPR_ALLOC/LDS_ALLOC/HW_ID by SPI; SCRATCH_BASE = address or 0;
**M0, VCC: Not Initialized**.

**CS SGPR load (Table 18, §3.5.5.1, p53)**
| SGPR # | Description | Enable |
|---|---|---|
| First 0.. 32 of | User data registers | COMPUTE_PGM_RSRC2.user_sgpr |
| then | {14'h0, ordered_append_term[11:0], work_group_size_in_waves[5:0]} | COMPUTE_PGM_RSRC2.tg_size_en |
| TTMP6 | { flat_NWG[3:0], nwg_z[3:0], nwg_y[3:0], nwg_x[3:0], wg_z[3:0], wg_y[3:0], wg_x[3:0] } | flat_NWG: number of workgroups in the cluster [1..16]. NWG_X/Y/Z: workgroups in the cluster per dimension [1..16]. WG_X/Y/Z: workgroup ID within the cluster per dimension |
| TTMP7 | workgroup Grid {Z[15:0], Y[15:0]} | Loaded if GridYZvalid==1 |
| TTMP8 | {DebugMark[0], GridYZvalid[0], waveIDinGroup[4:0], dispatchIndex[24:0] } | All CS waves init this: DebugMark=0; GridYZvalid = GridY and GridZ both valid or neither; dispatchIndex from compute_dispatch_pkt_addr_lo[24:0] |
| TTMP9 | work_group Grid X[31:0] | All CS waves init this. |

Bit positions: TTMP7 Y [15:0], Z [31:16]; TTMP6 wg_x 3:0, wg_y 7:4, wg_z 11:8, nwg_x 15:12, nwg_y 19:16, nwg_z
23:20, flat_NWG 27:24, counts stored minus 1 (§2.3.1, p25). Derived from concatenation order: TTMP8 DebugMark[31],
GridYZvalid[30], waveIDinGroup[29:25], dispatchIndex[24:0]; tg_size SGPR waves [5:0], ordered_append_term [17:6].
TTMP6 is written only with clusters, TTMP7 only for 2-D/3-D grids (GridZ=0 if only Y used). With clusters
TTMP9/TTMP7 hold the cluster ID XYZ. dispatchIndex indexes the 64-byte AQL packet. Waves launch in typewriter order.

**Cluster flags (§3.5.5.1, pp53-54)**
| Cluster size | Workgroup Size | ClusterID | inWG | has Cluster Barriers | has Workgroup Barriers |
|---|---|---|---|---|---|
| not in cluster | 1 wave | 0 | 0 | N | N |
| not in cluster | 2+ waves | 0 | 1 | N | Y |
| 1 workgroup | 1 wave | >= 1 | 0 | Y | N |
| 1 workgroup | 2+ waves | >= 1 | 1 | Y | Y |
| 2+ workgroups | 1 wave | >= 1 | 0 | Y | N |
| 2+ workgroups | 2+ waves | >= 1 | 1 | Y | Y |

**CS VGPR initialization (§3.5.6, p54)**: VGPR0 = {2'b0, Z[9:0], Y[9:0], X[9:0]}, work-item position in the
work-group, work-item 0 at (0,0,0). Derived: X = v0[9:0], Y = v0[19:10], Z = v0[29:20].

## Code Examples
VGPR-MSB (§3.3.2.3, p34):
```
S_SET_VGPR_MSB    (SOPP)   immediate[7:0]
      {dst[1:0], src2[1:0], src1[1:0], src0[1:0]} = immediate[7:0]  // 4 sets of "MSBs"
logicalVgprAddr[9:0] = { MSBs[1:0], ISA[7:0] }.
```
Illustration (derived, not in the guide): after imm 0x41 (dst=01, src0=01), `v_add_f32 v44, v10, v2` computes
v300 = v266 + v2; `s_set_vgpr_msb 0` returns to v0-v255.

LDS auto-alignment (§3.3.4.1, p37):
```
if (sh_alignment_mode == unaligned)     align = 0xffff
else if (B32)                           align = 0xfffC
else if (B64)                           align = 0xfff8
else if (B96 or B128)                   align = 0xfff0
LDSaddr = (addr + offset) & align
```
SCRATCH_BASE at launch (§3.4.8, p42); SCRATCH_BASE[63:62] of 01 or 10 is illegal:
```
scratch_base = (STATE_PRIV.scratch_en==0) ? 0 : (scratch_base[63:0] + spi_scratch_offset[31:0])
```
Global thread id (§3.5.5.1, p53):
```
thread_id_x = work_group_grid_X * work_group_dim_x + thread_idx_in_workgroup_X (VGPR0)
```
Time (§3.4.13, p49): `S_GET_SHADER_CYCLES_U64` reads the shader-clock counter (SALU latency around 8 cycles; not
synchronized across SIMDs). REALTIME is a constant clock (typically 27 MHz discrete, 100 MHz APU):
```
S_SENDMSG_RTN_B64 S[2:3] REALTIME
S_WAIT_KMcnt == 0
```

## Key Takeaways
1. Wave32 limits: 106 SGPRs + VCC + 16 user-readable TTMPs; VGPRs in blocks of 16 up to 1024; LDS up to 320 kB per
   work-group; scratch in 64-DWORD units.
2. VGPRs 256-1023 need sticky per-slot MSBs from S_SET_VGPR_MSB; reset them and avoid fields that ignore them.
3. Out-of-range GPR and LDS accesses never fault: sources read VGPR0/S0/zero, dests are dropped, LDS loads read 0.
4. MODE (id 1): round 3:0, denorm 7:4, VGPR MSBs 19:12, FP16_OVFL 23; FP fields affect VALU (denorm also DS atomics).
5. Compute launch: user SGPRs from s0, then tg_size; grid X in TTMP9, {Z,Y} in TTMP7 when GridYZvalid; thread IDs
   packed 10 bits each in v0; M0, VCC, LDS uninitialized.

## Connects To
- ch02-shader-concepts.md: cluster state, TTMP6/7/9 layout (§2.3.1, p25).
- ch04a-formats-flow-control-barriers.md: S_SENDMSG (VGPR release, REALTIME), EXECZ/VCCZ branches, barrier bits.
- ch04b-dependencies-and-scheduling.md: wait counters, S_DELAY_ALU, GETREG wait-idle and SCHED_MODE (§4.3.7.3-4, p90).
- ch04c-salu-and-smem.md: S_GETREG/S_SETREG (§4.4.9, p105), S_MOVREL.
- ch04d-valu.md: V_MOVREL (§4.6.11), VOPD, 16-bit VGPRs. ch04e-wmma.md: V_WMMA_LD_SCALE.
- ch04f-lds-and-buffer.md, ch04g-global-flat-async.md: LDS/buffer/scratch addressing, async load to LDS.
- ch05-shader-performance.md: S_SET_VGPR_MSB co-issue (§5.3.3, p218), S_SETREG waits (§5.3.1.3, p217).
- ch06-traps-and-exceptions.md: trap registers, TTMP use in context save (§6.10.1.1, p267).
- ch07-debug-profiling-examples-ecc.md: SQ_IND indices (p274), PERF_SNAPSHOT. ch11-microcode-formats.md: operand encodings.

## Source notes
- Checked against page images: XNACK bug table (PDF 37), MSB/VGPR_OFF tables (43-44), HW register IDs (46-47),
  MODE (49), IB_STS2/GPR_ALLOC/LDS_ALLOC (53-54), Table 17 (59-60; Docling garbled it), Table 18 (62).
- BUG (p28): on MI450 XNACK_MASK is read/write for priv=0 GETREG/SETREG and both GRBM paths (spec: PRIV).
- LDS granularity conflict: 2048-byte blocks (§3.3.4, p36) vs LDS_SIZE "in units of 1024 bytes (LDS is allocated in
  blocks of 1024 bytes)" (p45); both marked as changed text.
- ID table: PERF_SNAPSHOT_PC_HI = PC[39:32]; field table: PC_HI 24:0 (PC is 57 bits).
- GPR_ALLOC/LDS_ALLOC lack ids in the ID table; 5/6 derived from SQ_IND 0x105/0x106 (p274).
- "S_SET_VGPR_MSB directly sets bits 9-10 of the VGPR address" (p35) vs {MSBs, ISA[7:0]} (bits 9:8); the 16-bit
  range list names only v0..v127 and v256..v383.
- AMD-only VGPR note (p32) says "8 wave32 vgprs" (wave64 meant) and covers 1536-VGPR chips.
- Gray editorial text: 256-VGPR graphics/Dynamic-VGPR limit, "replaces MI300's ACCUM_OFFSET and ACCUM VGPRs",
  S_SETREG MODE extra delay (p34).
- TTMP8 waveIDinGroup is 5 bits but text says "a 6 bit index" (p53). p51 says thread IDs use "one VGPR per
  dimension"; §3.5.6 packs them in VGPR0.
- Null waves "can be generated for all shader types" vs "not generated for CS" (p52).
- Table 17 lists INST_PREFETCH/NAMED_BARRIER_* under STATE_PRIV and PERF_EN under STATUS; Table 12 lacks them.
- SCRATCH_BASE: 57 bits (Table 10) vs 64-bit register (§3.4.8); "Address 0 is illegal" flagged unconfirmed (p42).
- AMD-only: illegal instructions are not skipped when EXEC==0, "what I'm told the design currently does" (p30).
