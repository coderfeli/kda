# Cheatsheet: CDNA3 (gfx942) ISA

## Before consuming a result
| Producer → consumer | Do |
|---|---|
| buffer/global/scratch load → use | `vmcnt(N)`; in order, partial OK |
| any FLAT op → use | `vmcnt(0) lgkmcnt(0)` |
| SMEM → use | `lgkmcnt(0)` (out of order) |
| DS op → use | `lgkmcnt(N)` only if no SMEM/FLAT in flight |
| other waves' writes → read | waitcnt, then `s_barrier` (drains nothing) |
| store → other CU / host | `vmcnt(0)` + SC1=1 scope |

## s_nop counts (s_nop N = N+1 waits)
| Producer | Consumer | Waits |
|---|---|---|
| VALU writes SGPR/VCC | VMEM use · lane select · VALU operand | 5 · 4 · 2 |
| VALU writes EXEC/VCC | DPP (EXEC) · EXECZ/VCCZ as data | 5 · 5 |
| v_cmpx | MFMA · readlane/writelane · EXEC operand | 4 · 4 · 2 |
| VALU writes VGPR | DPP read · readlane src0 | 2 · 1 |
| SALU writes M0 | LDS-DMA, add-TID, s_movrel, GDS | 1 |
| trans op · SDWA/OPSEL op | consumer | 1 |
| store X3/X4/CMPSWAP_X2 | overwrite data VGPR (by VALU) | 1 (2) |
| S_SETREG | GETREG/SETREG, same reg | 2 |

## MFMA waits, by first-op passes 2/4/8/16
| Then | XDL/SMFMAC first | F32 first |
|---|---|---|
| same op, SrcC == vDst exactly | 2/0/0/0 | 0 |
| SrcC overlaps vDst | 3/5/9/17 | 2/4/8/16 |
| SrcA/B, VALU RAW/WAW, VMEM/LDS read | 5/7/11/19 | 4/6/10/18 |
| VALU overwrites pending SrcC | 1/3/7/15 | — |

VALU write → MFMA read: 2. F64 16x16x4: chain 0, SrcA/B or VALU 11, memory 18.

## Choosing an MFMA
- MACs/pass (derived): FP8/BF8, I8 2048 · F16/BF16 1024 · XF32 512 · F32, F64 128. `_nB`: F16/BF16 ½ rate, I8 ¼. SMFMAC ×2.
- 32x32 vs 16x16: same rate, 2× passes (longer waits), 16 vs 4 acc VGPRs, half the A/B bytes per MAC (derived).
- MFMA ignores EXEC: mask on store, not with EXEC.
- Arch VGPRs tight? Accumulate in AGPRs (ACC_CD=1); the 512 is shared.

## Encoding choice
- Need a literal → e32 (VOP1/VOP2/VOPC). VOP3 and MFMA reject literals.
- Need a 3rd source, ABS/NEG/OMOD/CLAMP/OPSEL, or a compare into a non-VCC SGPR pair → VOP3 (e64).
- One scalar slot per VALU op: one SGPR (reusable) or one literal. ADDC/SUBB/CNDMASK already spend it on VCC.
- MFMA sources: VGPR/AGPR or inline constant only.

## Memory path
- Wave-uniform → SMEM `s_load` (≤16 dwords)
- Per lane + bounds mask, LDS-DMA or format → buffer
- Per-lane pointer → GLOBAL (SADDR saves VGPRs)
- Address space unknown → FLAT (waits must be 0)
- Thread-private → SCRATCH

## Limits
| Item | Value |
|---|---|
| wave / workgroup | 64 lanes / ≤16 waves |
| VGPR + AGPR | 256 + 256, granule 8 |
| SGPR | ≤102 + VCC |
| LDS | 64 kB/CU, 32 banks |
| vmcnt / lgkmcnt / expcnt | ≤63 / 15 / 7 |
| offsets MUBUF · FLAT · GLOBAL · DS · SMEM | 12u · 12u · 13s · 16u · 21 bits |
| FP8 / BF8 max | 240 / 57344 |

## Tells & smells
- Lanes read garbage, no fault → OOR GPR index reads v0/s0.
- Wrong dword → misaligned address (2 LSBs dropped) or odd register pair.
- Breaks only in hand asm or after reordering → missing Table 11/37 waits.
- Stale data now and then → partial lgkmcnt with SMEM/FLAT in flight, or barrier without waitcnt.
- All FP8 wrong → SH_MEM_CONFIG[8]=0. FP8 overflow gives NaN → FP16_OVFL=0.
- Denorm/rounding mismatch → MODE; MFMA forces RNE; float V_DOT2 and F32 L2 atomics flush denorms.
