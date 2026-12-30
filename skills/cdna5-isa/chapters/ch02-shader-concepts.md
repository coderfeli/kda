# Chapter 2: Shader Concepts
*Guide sections 2-2.5, printed pp 23-26 (PDF pp 32-35).*

## Core Idea
A kernel is written per work-item, but hardware runs it as **wave32**: 32 work-items in one pass (§2, p23).
- The SALU runs one value per wave and owns all control flow.
- The VALU runs per lane under the EXEC mask.
- LDS is shared within a workgroup.
- SMEM loads SGPRs through a cache. VMEM moves data between VGPRs (or LDS) and memory with per-lane addresses, also under EXEC.

MI400 adds **workgroup clusters** between grid and workgroup: up to 16 workgroups, each on its own WGP within one shader engine. A cluster shares a split barrier and multicast loads. VMEM operations are ordered **within a type but not across types**, so every type has its own wait counter. Every shader must be padded past its end because the instruction prefetcher runs ahead.

## Frameworks Introduced
- **Wave execution model (§2, p23)**:
  - SALU and SMEM instructions act on the whole wave with up to two SGPRs plus literal constants.
  - If/else, branches and loops are SALU work.
  - VALU instructions take up to three operands from VGPRs, SGPRs or literals, and run only on lanes enabled in EXEC. Disabled lanes treat the instruction as a NOP.
  - SALU instructions and VALU compares can write EXEC at any time.
  - Vector compares and add-with-carry-out return a bit-per-lane mask to SGPRs.
- **Compute dispatch (§2.1.1, p23)**: a dispatch walks a 1D, 2D or 3D grid and generates waves. Each work-item starts with its own index in the grid and derives its data addresses from it.
- **Workgroup limits (§2.2, pp23-24)**:
  - All waves of a workgroup run on one WGP, spread over its 4 SIMD32s. They share LDS and the WGP-cache and synchronize with barriers.
  - **A WGP holds up to 32 workgroups.** A workgroup has **at most 1024 work-items** (= 32 waves, derived) and may share **up to 320 KB of LDS**.
  - A single-wave workgroup does not count toward the 32, allocates no barrier resource, and its barrier ops act as S_NOP.
- **Cluster rules (§2.3, p24)**:
  - A cluster's workgroups are scheduled on the same SE. A cluster is 1D, 2D or 3D and holds up to **16 workgroups, each on a separate WGP**.
  - A WGP may host several workgroups at once, but each must come from a different cluster.
  - All workgroups in a cluster have the same size, and all clusters in a dispatch have the same size.
  - Hierarchy: Grid -> Cluster -> Workgroup -> Wave -> Work-item.
  - Sync uses one cluster-wide split barrier ("signal + arrive"). A second cluster-wide barrier is reserved for trap synchronization.
  - One-wave workgroups and one-workgroup clusters are both legal.
  - `ClusterID == 0` means the wave is not in a cluster; then the cluster-barrier instructions and message become NOPs. `ClusterID >= 1` means it is in a cluster.
- **Grid position with clusters (figure, §2.3, p24)**, per dimension (X shown; Y and Z are the same):
  - `ThreadPosnInGrid_X = threadID_X + workgroupID_X * nThreadID_X + clusterID_X * nThreadID_X * nworkgroupID_X`
  - threadID_X comes from VGPR0, workgroupID_X from a TTMP, and nThreadID_X from a user SGPR.
  - Without clusters: ClusterSizeInWGs = (1,1,1), WGposnInCluster = (0,0,0), and ClusterPosnInGrid = the workgroup position in the grid. The formula then reduces to `threadID_X + workgroupID_X * nThreadID_X`.
- **VMEM ordering (§2.4, pp25-26)**:
  - A wave may have many VMEM ops of different types outstanding. They are **processed in order within a type and completely out of order between types**.
  - Within a wave, loads and stores execute in issue order, but return data and done-decrements may come back out of order. Use the type's counter (e.g. LOADcnt) to know an op is complete.
  - Different waves have no ordering at all.
  - There are no ordering modes; the SPI_PGM_RSRC*.MEM_ORDERED field is gone.
- **FLAT split (§2.4, p25)**: a FLAT instruction issues as LDS + global together. The LDS half stays in order with LDS/FLAT, and the global half stays in order with global/FLAT. The two halves of **one** FLAT instruction may complete out of order with each other.
- **Load return rule (§2.4, p26)**: loads may write VGPRs out of order relative to each other, but LOADcnt decrements ("read-done") in order. Two outstanding loads to the **same VGPR** are unsafe unless their EXEC masks do not overlap.
- **Shader padding (§2.5, p26)**: pad every shader with **64 extra DWORDs (256 bytes)** after its end, preferably S_CODE_END words. Padding keeps prefetch out of uninitialized or unmapped memory.
  - The SQ IS cache uses 16-DW lines and fetches the line at the PC plus the next 3.
  - The SQC I$ uses 32-DW (0x80-byte) lines.
  - Exact requirement: `NPadBytes = 192 + (EADDR%128 >= 64 ? 64 : 0) + (60 - (EADDR%64))`, where EADDR is the byte address of S_ENDPGM. The result ranges from 192 to 316 bytes past S_ENDPGM, depending on alignment.

## Key Concepts
- **Wave32**: the only wave size; one pass over 32 work-items (p23).
- **EXEC**: per-wave mask of active lanes. It gates VALU and VMEM; inactive lanes do nothing (p23).
- **Work-group**: waves on one WGP that share LDS and barriers; at most 1024 work-items (p24).
- **Workgroup cluster**: up to 16 same-size workgroups on one SE, one per WGP, sharing a cluster barrier and multicast loads (p24).
- **WG_in_Cluster**: logical workgroup index inside the cluster (IB_STS2). It persists across context switch (p25).
- **Cluster_ID**: physical cluster ID in IB_STS2. 0 means no cluster; 1-15 are cluster IDs. It is not CWSR-invariant (p25).
- **VMEM type**: an ordering class (LDS, load, store, tensor DMA, async load, async store, multicast). Ordering holds only within a class (p25).
- **S_CODE_END**: the recommended padding word. It is treated as an illegal instruction (§4.3.2, p68), so a runaway PC traps.

## Mental Models
- Think of each VMEM type as its own FIFO with its own counter. To order across types, wait on the earlier type's counter explicitly.
- Think of FLAT as two instructions, LDS and global. Waiting on only one counter does not complete it (see the counter table: Flat load = LOADcnt & DScnt).
- Use WG_in_Cluster, not Cluster_ID, for addressing and logic. Cluster_ID is a physical slot (1-15) and changes across CWSR.
- Use clusters when several workgroups on one SE read the same tiles. Multicast loads fetch once for all of them, and the cluster barrier synchronizes them.

## Anti-patterns
- **Assuming a store is visible to a later load of a different type** (e.g. a global store, then an async load or TDM read of the same data) without waiting on the first op's counter. Types are completely unordered (p25).
- **Two in-flight loads to the same VGPR with overlapping EXEC**: the later-issued load can be overwritten by the earlier one returning late (p26).
- **Expecting cluster barriers to work for a non-cluster dispatch**: with ClusterID==0 they silently become NOPs (p24).
- **Ending the code object right at S_ENDPGM**: prefetch can run up to 316 bytes past it into unmapped pages (p26).
- **Relying on SPI_PGM_RSRC*.MEM_ORDERED or any ordering mode**: these are not supported (p25).

## Reference Tables

### Cluster state (§2.3.1, p25)
| State | Location | Meaning |
|---|---|---|
| WG_in_Cluster[3:0] | wave state (IB_STS2) | logical workgroup ID: 0..(workgroups in cluster - 1); persists across context switch |
| Cluster_ID[3:0] | wave state (IB_STS2) | physical cluster ID: 0 = not in cluster; 1-15 = clusterID 1-15 (not CWSR invariant) |
| Cluster ID Z[15:0] | TTMP7[31:16] | cluster position in grid, Z, in units of workgroup-size-Z |
| Cluster ID Y[15:0] | TTMP7[15:0] | cluster position in grid, Y, in units of workgroup-size-Y |
| Cluster ID X[31:0] | TTMP9[31:0] | cluster position in grid, X, in units of workgroup-size-X |
| flat_NWG[3:0] | TTMP6[27:24] | flat number of workgroups in the cluster, minus 1 |
| nwg_z[3:0] | TTMP6[23:20] | workgroups in the cluster in Z, minus 1 |
| nwg_y[3:0] | TTMP6[19:16] | workgroups in the cluster in Y, minus 1 |
| nwg_x[3:0] | TTMP6[15:12] | workgroups in the cluster in X, minus 1 |
| wg_z[3:0] | TTMP6[11:8] | workgroup position in cluster, Z, in units of workgroup-size-Z |
| wg_y[3:0] | TTMP6[7:4] | workgroup position in cluster, Y, in units of workgroup-size-y |
| wg_x[3:0] | TTMP6[3:0] | workgroup position in cluster, X, in units of workgroup-size-x |

IB_STS2.clusterID and IB_STS2.wg_in_cluster are readable. Both are zero for a non-cluster wave, or hold the cluster status when the wave starts.

### Limits (§2.2-2.3, p24)
| Limit | Value |
|---|---|
| Wave size | 32 |
| Workgroups per WGP | 32 (single-wave WGs not counted) |
| Work-items per workgroup | 1024 |
| LDS per workgroup | 320 KB |
| Workgroups per cluster | 16, each on a separate WGP, same SE |
| Cluster dimensionality | 1D, 2D or 3D |
| Physical cluster IDs | 1-15 (0 = none), 4-bit field |
| Workgroups per cluster per dimension | nwg_{x,y,z} are 4-bit fields (value minus 1) |

### VMEM ordering classes (§2.4, pp25-26) with wait counters (§4.3.7, p88)
| VMEM type | Instructions | In order with | Counter |
|---|---|---|---|
| LDS | DS_*, LDS half of FLAT | other LDS and FLAT-LDS | DScnt |
| Load | global, scratch, flat, buffer loads | other loads; data may return out of order, LOADcnt decrements in order | LOADcnt (FLAT load: LOADcnt & DScnt) |
| Store | global, scratch, flat, buffer stores | other stores | STOREcnt (FLAT store: STOREcnt & DScnt) |
| Tensor DMA | TENSOR_LOAD_TO_LDS, TENSOR_STORE_FROM_LDS | other DMA ops of the same wave (loads and stores kept in order together) | TENSORcnt |
| Async load | GLOBAL_LOAD_ASYNC_TO_LDS_* | other async ops | ASYNCcnt |
| Async store | GLOBAL_STORE_ASYNC_FROM_LDS_* | other async ops | ASYNCcnt |
| Multicast cluster load | CLUSTER_LOAD_B*, CLUSTER_LOAD_ASYNC_TO_LDS_B* | other ops on the same counter | LOADcnt (to VGPRs) / ASYNCcnt (to LDS) |

### Padding examples (derived from the §2.5 formula, p26)
| S_ENDPGM byte address | EADDR%128 | EADDR%64 | NPadBytes |
|---|---|---|---|
| 0x40 | 64 | 0 | 192 + 64 + 60 = 316 (guide's worst case) |
| 0x3C | 60 | 60 | 192 + 0 + 0 = 192 (minimum) |
| 0x00 | 0 | 0 | 192 + 0 + 60 = 252 |

## Code Examples
Padding computation (§2.5, p26):
```
; EADDR = byte address of S_ENDPGM
NPadBytes = 192 + (EADDR%128 >= 64 ? 64 : 0) + (60-(EADDR%64))
; worst case: S_ENDPGM at 0x40 -> IS fetches 16-DW lines from 0x40 on (line at PC + 3 more);
;             SQC-I$ (32-DW = 0x80-byte lines) reads 0x00-0x17F -> 316 bytes past S_ENDPGM
s_endpgm
s_code_end          ; repeat as padding (guide: at least 64 DWORDs)
```
Grid position (figure, §2.3, p24):
```
ThreadPosnInGrid_X = threadID_X + workgroupID_X * nThreadID_X + clusterID_X * nThreadID_X * nworkgroupID_X
;                    (VGPR0)      (TTMP)          (user SGPR)
```

## Key Takeaways
1. Wave32 only. EXEC gates every VALU and VMEM lane, and SALU owns control flow (p23).
2. A WGP holds up to 32 workgroups. A workgroup has at most 1024 work-items and 320 KB of LDS; single-wave workgroups are free and their barriers are NOPs (p24).
3. A cluster has up to 16 equal workgroups on one SE, one per WGP. Use WG_in_Cluster (persistent) rather than Cluster_ID (physical, 1-15) (pp24-25).
4. VMEM is in order within a type only: LDS, load, store, tensor, async load, async store, multicast. Wait on the right counter, and on both LOADcnt/STOREcnt and DScnt for FLAT (pp25-26).
5. Pad shaders with S_CODE_END. 256 bytes is the stated minimum, and the exact formula can require up to 316 bytes, so the formula is the safe bound (p26).

## Connects To
- ch01-introduction.md: WGP structure, IS prefetch, cluster and async additions.
- ch03-wave-state.md: IB_STS2, TTMP6/7/9 initialization, counter widths.
- ch04a-formats-flow-control-barriers.md: workgroup, named and cluster barriers (S_BARRIER_SIGNAL/WAIT -3, -4), S_CODE_END.
- ch04b-dependencies-and-scheduling.md: S_WAIT_LOADCNT/STORECNT/DSCNT/ASYNCCNT/TENSORCNT per-instruction counter table.
- ch04g-global-flat-async.md: FLAT split, multicast (CLUSTER_LOAD), async load/store.
- ch04h-tdm-and-float-atomics.md: TDM ordering.
- ch06-traps-and-exceptions.md: cluster trap barrier, CWSR of cluster state.

## Source notes
- **Padding contradiction (p26)**: the rule says 256 bytes (64 DWORDs), but the exact formula and the worked example give up to 316 bytes past S_ENDPGM. The formula counts bytes after the 4-byte S_ENDPGM: 0x180 - 0x44 = 316 (derived). Treat 256 as insufficient in the worst case.
- **Wrong IS line list (p26)**: the example gives the IS 16-DW lines as "0x40, 80, 100, and 140". 16-DW lines are 0x40 bytes apart, so the sequence should be 0x40, 0x80, 0xC0, 0x100 (derived). The SQC range 0x00-0x17F is the same either way.
- **Stale reference (p25)**: §2.4 says "Navi4 no longer supports ordering modes". The text was carried over from Navi4 and applies to MI400.
- **Async ordering (p25 vs p26)**: the type list separates "Async load" and "Async store", but p26 says async loads and stores are "in-order with other Async ops".
- **Cluster ID units (p25)**: the TTMP7/TTMP9 cluster position is described "in units of workgroup-size", but the figure formula multiplies clusterID by nThreadID * nworkgroupID, i.e. cluster size.
- **Barrier wording (p24)**: the cluster split barrier is described as "signal + arrive" (elsewhere barriers are signal + wait).
- The cluster-grid figure (p24) was read from the page image; the formula and register labels were verified on a zoomed render.
- The S_CODE_END semantics ("treated as an illegal instruction ... used to pad past the end of shaders") are from §4.3.2 (p68), not from this chapter.
