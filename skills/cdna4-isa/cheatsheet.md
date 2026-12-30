# Cheatsheet: CDNA4 (gfx950) ISA

## Before consuming a result
| Producer -> consumer | Do |
|---|---|
| buffer/global/scratch load | `vmcnt(N)`; in order, partial OK |
| any FLAT op | `vmcnt(0) lgkmcnt(0)` |
| SMEM | `lgkmcnt(0)` (out of order) |
| DS op | `lgkmcnt(N)` only if no SMEM/FLAT in flight |
| other waves' writes | waitcnt, then `s_barrier` (drains nothing) |
| store -> other CU / host | `vmcnt(0)` + SC1=1 or BUFFER_WBL2 |

## s_nop counts (s_nop N = N+1 waits)
| Producer | Consumer | Waits |
|---|---|---|
| VALU writes SGPR/VCC | VMEM / lane select / VALU constant | 5 / 4 / 2 |
| VALU writes EXEC/VCC | EXECZ/VCCZ as data / DPP (EXEC) | 5 / 5 |
| v_cmpx | readlane, writelane, V_PERMLANE*, MFMA / EXEC constant | 4 / 2 |
| VALU writes VGPR | DPP / V_PERMLANE* vdst / readlane src0 / MFMA | 2 / 2 / 1 / 2 |
| SALU writes M0 | LDS-DMA, add-TID, s_movrel, s_sendmsg | 1 |
| trans op, OPSEL/SDWA op | consumer | 1 |
| store X3/X4, CMPSWAP_X2 | data VGPR overwrite (by VALU) | 1 (2) |
| S_SETREG | same-reg GETREG/SETREG; vskip -> vector op | 2 |

## MFMA waits, first op 2/4/8/16 passes (mapping inferred, ch07)
| Then | XDL/SMFMAC first | SGEMM first |
|---|---|---|
| same op, SrcC == vDst exactly | 2/0/0/0 | 2/0/0/0 |
| SrcC overlaps vDst (same kind) | 4/6/10/18 | 2/4/8/16 |
| SrcA/B, VALU RAW/WAW, VMEM/LDS read | 5/8/12/20 | 4/6/10/18 |
| VALU overwrites pending SrcC | 1/3/7/15 | - |

F64 16x16x4: chain 0, SrcA/B or VALU 19, memory read 18.

## Choosing an MFMA
- MACs/cycle (derived): F8F6F4 FP6/FP4 only 2048, any FP8 1024; I8 16x16x64 1024; F16/BF16 16x16x32 512 vs 16x16x16 256; F32 32; F64 16; `_nB` 128 or less; SMFMAC 2x dense.
- 32x32 vs 16x16: 2x cycles (longer waits), 16 vs 4 C/D VGPRs.
- MX data -> V_MFMA_SCALE_* (ABID[0]=1). MFMA ignores EXEC: mask on store.
- Sources: no SGPR or literal; only SrcC and scale operands may be inline constants.

## Converts
- F32 -> FP8/BF8: V_CVT_PK_FP8_F32 (RNE, half by OPSEL[3]) or V_CVT_SR_FP8_F32 (byte by OPSEL[3:2]).
- FP8/BF8 -> F32: VOP1 V_CVT_[PK_]F32_FP8 with an SDWA select.
- With E8M0 scale: V_CVT_SCALEF32_*; scale in S2 if there is a 2nd value or seed, else S1.
- Two partial writes into one VGPR need an instruction between them.

## Encoding and memory path
- Literal -> e32 only. 3rd source, modifiers, OPSEL, SGPR compare dst -> VOP3. One SGPR or one literal per VALU op.
- VOP1 as e64: llvm-mc 320+op; guide prints 384+op (source conflict, ch12/ch13).
- Uniform -> SMEM. Bounds mask or LDS-DMA -> buffer. Per-lane pointer -> GLOBAL + SADDR. Unknown space -> FLAT. Private -> SCRATCH.
- 16/8/6/4-bit M/N-contiguous MFMA operand in LDS -> DS_READ_*_TR_* pair.

## Limits
| Item | Value |
|---|---|
| wave / workgroup | 64 lanes / <=16 waves |
| VGPR + AGPR | 256 + 256, granule 8 |
| SGPR | 16-102, units of 16 |
| LDS | 160 kB/CU, 64 banks, 1280-B blocks |
| vmcnt / lgkmcnt | <=63 / <=15 |
| offsets MUBUF / FLAT / GLOBAL / DS / SMEM | 12u / 12u / 13s / 16u / 21 bits |
| FP8 / BF8 / FP6 / BF6 / FP4 max | 448 / 57344 / 7.5 / 28 / 6 |

## Tells & smells
- Garbage, no fault -> OOR GPR reads v0/s0.
- Wrong dword -> misaligned address (2 LSBs dropped) or odd register pair.
- Fails only in hand asm or after reordering -> missing Table 11/38 waits.
- Occasional stale data -> partial lgkmcnt with SMEM/FLAT in flight, or no waitcnt before barrier.
- All FP8 wrong -> SH_MEM_CONFIG[8]=0. FP8 overflow gives NaN -> FP16_OVFL=0.
- Scales ignored -> ABID[0]=0. TR read garbage -> partial EXEC or misaligned address.
- One fewer work-group than expected -> LDS rounds to 1280 B (32 KiB = 26 blocks, 4 fit).
