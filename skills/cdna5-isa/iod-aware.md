# MI450 IOD-aware FP4 GEMM and FlyDSL MoE

AMD internal use only. Source material is the ASM Kernel Team presentation
*IOD Aware — MI450 FP4 GEMM & FlyDSL MoE Practice*, December 16, 2026.
Slide numbers below refer to that presentation.

## Match data placement to dispatch

On the measured MI450 SPX/NPS1 configuration, XCCs 0–3 belong to AID 0
and XCCs 4–7 belong to AID 1. Each AID has local HBM. Place each cluster
tile's weight B and quantization scales in HBM on the AID that executes it.
Use the same invariant on both sides: `home = u & 1 = AID`, where cluster
tile `u` covers 2048 columns of N. Pack B and scales once at weight load.
Activation A is shared across clusters and produced on every invocation.
(Slides 3–6)

## Allocate and pack

- Use one physically contiguous view per operand, at least 128 MiB, with
  a 128 MiB-aligned physical base. The demonstrated GEMM requires
  `N % 2048 == 0` and power-of-two K.
- For this topology, the home of a 16 KiB granule is
  `PA[14] ^ PA[17] ^ PA[20] ^ PA[23] ^ PA[26]`. Alignment makes those
  bits equal to the corresponding offset bits. Each aligned 32 KiB pair
  contains one granule of each home. Pack even/odd cluster tiles into
  their respective homes.
- An allocation that succeeds with `hipDeviceMallocContiguous` can still
  be fragmented. The GEMM path checks the phase and page layout at allocation.
  The fused FlyDSL MoE path computes the home without a per-page probe or
  phase table and relies on the allocation premise.
- Use the same address mapping in the packer and the reader. The fused
  MoE pack combines pre-shuffle and placement in one GPU pass.
  (Slides 4, 6–7, 11–12, 14)

## Remap the cluster before checking bounds

At kernel entry, use PIPE and QUEUE read from `HW_ID2`. For flat cluster ID `c`:

```text
phi = (-PIPE - 4 * QUEUE) & 7
xcc = (c + phi) & 7
aid = xcc >> 2
u = (c & ~7) | ((xcc & 3) << 1) | aid
```

This mapping permutes each group of eight and puts the AID in bit 0 of
`u`. Launch a complete final group of eight candidate IDs and check
`u < cluster_count` after remapping so every valid tile runs once. A tile-loop
stride of 64 preserves locality. For an odd cluster count, reserve the extra
partner span in the packed view and leave it unread. (Slides 5, 8–9)

## Compute the placed TDM address

For B, decode the logical byte offset from the operand base into
`(nt, n_half, k)` using the original layout's 16 KiB units. Here `nt` is
the 512-column tile index, `u = nt // 4`, and `KT = K // 128`.

```text
lu = (nt // 8) * 4 + nt % 4
q = lu * 2 * KT + 4 * (k // 2) + 2 * n_half + k % 2
side = ((nt // 4) & 1) ^ bit(q, 2) ^ bit(q, 5) ^ bit(q, 8) ^ bit(q, 11)
address = base + (2 * q + side) * 16 KiB
```

Use 64-bit byte offsets before issuing `tensor_load_to_lds`. For K=8192,
`n_half=0` and `k=1`, `nt=0` and `nt=4` land at 32 and 48 KiB.
For scales, use the corresponding 1 KiB packing scheme and verify the
result against the packer and the physical 16 KiB home hash. (Slides 7, 10)

## Verify correctness and locality

- Check bounds and compare outputs bitwise against the original kernel.
  Cover incomplete groups of eight and odd cluster counts, including
  5 and 6 clusters. Compare the MoE packed weights, scales and outputs
  against LOC1 when changing the packer.
- Confirm actual XCC placement per threadgroup with `s_sendmsg_rtn 0x87`.
  Measure cross-AID traffic as remote / (local + remote) with DF CS
  `UMC_REQ` event 0x07, using local and remote NodeId filters.
- Use slide 13 as a benchmark reference. At 2 GiB B the measured cross-AID
  fraction went from 50.003% to 0.186%. In the separate 8 GiB B timing,
  median kernel time fell from 513.47 to 463.06 us. For FlyDSL MoE, report
  weight preparation and forward timing separately and state whether AOT
  load is included. (Slides 5, 9, 12–16)
