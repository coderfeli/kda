# Cheatsheet: MI400 Shader Programming Guide (gfx1250)

## Before consuming a result (ch04b)
| Producer -> consumer | Do |
|---|---|
| global/scratch/buffer load, GLOBAL_LOAD_TR, CLUSTER_LOAD | `s_wait_loadcnt N` (in order) |
| DS op, DS_LOAD_TR | `s_wait_dscnt N` |
| FLAT load / store | `s_wait_loadcnt_dscnt` / `s_wait_storecnt_dscnt` |
| SMEM, `s_sendmsg_rtn`, barrier SCC/state | `s_wait_kmcnt 0` |
| async to LDS (also cluster async) | `s_wait_asynccnt N`, then WG barrier |
| TDM | `s_wait_tensorcnt N` + barrier, or LDS barrier arrive |
| DS read -> async/VMEM write of that LDS | `s_wait_dscnt 0` |
| store -> other WG / host | SCOPE >= consumer, `s_wait_storecnt 0` |
| sleep forever | `s_wait_xcnt 0` first |

## Software padding: V_NOPs or independent VALU (ch04b, ch04e)
| After | Before | Count |
|---|---|---|
| WMMA F16/BF16/FP8; F8F6F4 no FP8 | VALU on D or A/B / XDL A/B = D | 4 / 5 |
| WMMA IU8; F8F6F4 with FP8 | same | 8 / 9 |
| SWMMAC 16-bit, FP8 / IU8 | same | 2 / 3, 4 / 5 |
| MI430 16-pass / 32-pass WMMA | same | 8 / 9, 16 / 17 |
| WMMA | next WMMA with C = its D | none listed (MI450) |
| TRANS | reuse of result or sources | 1 |
| V_CMPX | V_PERMLANE* | 1 V_NOP |
| S_MUL_U64 (5-cycle SALU) | VALU | 5 NOPs |

## s_delay_alu (Table 38, p94)
| Field | Bits | Codes |
|---|---|---|
| InstID0 / InstID1 | [3:0] / [10:7] | 1-4 VALU_DEP_1-4; 5-7 TRANS32_DEP_1-3 (incl. XDL WMMA); 9-11 SALU_CYCLE_1-3 |
| InstSkip | [6:4] | 0 same; 1 next; 2-5 skip 1-4 (LLVM SKIP_1 = 2) |

## Latencies (p238, p235, p231)
| Path | Wait states |
|---|---|
| VALU -> VALU / trans -> VALU / F64 -> F64 | 4 / 6 / 8 (+1 after DPP) |
| SALU -> SALU or VALU | 1 |
| SALU -> SGPR/M0/EXEC -> SMEM/VMEM; SCC -> branch | 8 |
| VALU -> SGPR/EXEC -> SALU/SMEM/VMEM | 16 |
| VALU -> VGPR -> VMEM | 16 |
| LDS <-> TEX switch | 7+ |
| global load hit / dependent DS load / S_LOAD | 68 / ~52-58 / ~29 cycles |
| WG / cluster barrier signal -> wait | ~11 / ~30-81 cycles |

## WMMA (MI450-B0; ch04e, ch05)
| Op | Cycles | MACs/clk/SIMD (derived) | A/B/C VGPRs |
|---|---|---|---|
| F32 16x16x4 | 16 | 64 | 2/2/8 |
| F16/BF16 16x16x32 | 8 | 1024 | 8/8/8 |
| FP8/BF8 16x16x64 | 4 | 4096 | 8/8/8 |
| FP8/BF8 16x16x128 (B0) | 8 | 4096 | 16/16/8 |
| IU8 16x16x64 | 16 | 1024 | 8/8/8 |
| F8F6F4 16x16x128, FP4 only | 4 | 8192 | 8/8/8 |
| F8F6F4, any FP6/FP8 | 8 | 4096 | 12 (FP6), 16 (FP8) |
| F4 32x16x128 (B0) | 8 | 8192 | 16/8/16 |
| SWMMAC 16-bit, FP8 / IU8 | 8 / 16 | - | A 8, B 16, D 8, index 1 |
- 16-bit C/D: 4 VGPRs. MI430: 16 cycles (F16, FP8, FP4-only), 32 (IU8, F8F6F4 with FP6/FP8, 32x16 F4). F64 WMMA: MI430 only.
- Co-exec slots: dense 8-cycle 4, 16-cycle 8; scaled 3 / 6; sparse 2; trans 1 (p234).

## WMMA lane layouts (derived from ch04e tables)
| Operand | Lane | VGPR, position |
|---|---|---|
| D 32-bit 16x16 | n + 16*(m>>3) | m&7 |
| D 16-bit | n + 16*(m>>3) | (m&7)>>1, half m&1 |
| A 16-bit 16x32 | m + 16*((k>>3)&1) | ((k>>1)&3) + 4*(k>>4), half k&1 |
| A 8-bit dense (FP8, IU8) | m + 16*((k>>3)&1) | ((k>>2)&1) + 2*((k>>4)&3) + 8*(k>>6), byte k&3 |
| A FP8 in F8F6F4 | m + 16*((k>>4)&1) | ((k>>2)&3) + 4*(k>>5), byte k&3 |
| A 4-bit | m + 16*((k>>5)&1) | ((k>>3)&3) + 4*(k>>6), nibble k&7 |
| A F32 16x4 | m + 16*(k>>1) | k&1 |
| B | as A with n for m | |

## Address formulas (ch04f, ch04g, ch04h)
- Buffer: base + ((SOFFSET + IOFFSET + voffset + stride*scale*index) & 45 bits); OOB if total + payload > num_records.
- V# s[n:n+3] (derived): base[31:0] | base[56:32], nrec[6:0]@[31:25] | nrec[38:7] | nrec[44:39]@[5:0], stride@[25:12], scale@[27:26], swizzle@28, oob_select@29.
- GLOBAL GVS: SGPR64 + VGPR32 * (SO ? size : 1) + IOFFSET.
- Async: LDS[VGPR[VDST] + IOFFSET] <- MEM[SGPR[SADDR] + VGPR[VADDR]*SF + IOFFSET].
- DS: LDS_BASE + VGPR + offset16; 2ADDR offsetN * 4 (x8 for 64-bit, x64 more STRIDE64). Bank = (addr>>2)&63 (derived).
- TDM: global_addr + size*(x + y*dim0_stride + z*dim1_stride + zz*dim2_stride); LDS dense, skip pad_amount+1 DW every 2^(pad_interval+1) DW.

## Limits
| Item | Value |
|---|---|
| wave / work-group | 32 lanes / <= 1024 items, <= 320 KB LDS |
| WGs per WGP / per cluster | 32 / 16 |
| VGPRs | blocks of 16, <= 1024 per wave; v256+ via MSB |
| occupancy (derived; 1024-VGPR file per SIMD, "may differ") | 256 VGPRs -> 4 waves, 512 -> 2 |
| SGPRs | s0-s105 + VCC + TTMP0-15; 32 user SGPRs |
| counter max | 63 (KMcnt 31) |
| offsets | DS 16u; 2ADDR 8u; SMEM/VBUFFER/FLAT 24s (VBUFFER >= 0) |
| TDM | 3 per wave, 6 per SIMD; 12 SGPRs (2D) to 20 (5D) |
| shader end padding | up to 316 B past S_ENDPGM |

## Encoding (ch11)
- Codes: 124 NULL, 125 M0, 128-208 ints 0..64/-1..-16, 233/234/250 DPP8/DPP8FI/DPP16, 254 lit64, 255 lit32, 256+ VGPR. VOP3 op = VOPC n, VOP2 256+n, VOP1 384+n.

## Tells & smells
- WMMA results wrong only under some schedules -> missing V_NOP padding.
- Wrong data above v255 -> stale S_SET_VGPR_MSB, or scale VGPR above v255.
- Async/TDM tile stale -> waited LOADcnt, not ASYNCcnt/TENSORcnt, or no barrier.
- FLAT result occasionally stale -> waited one counter only.
- Packed 16-bit halves lost -> ECC zeroes the other half of a D16 load.
- FP8 overflow gives NaN -> MODE.FP16_OVFL=0.
- Buffer tail zeros too early -> SOFFSET counts toward num_records.
- Scaled WMMA stalls -> load-scale SRC2 field in SGPR range (set 0x100).
- Cluster barrier does nothing -> no clusters in the dispatch (ClusterID 0).
- `s_wait_kmcnt N>0` flaky -> SMEM returns out of order.
