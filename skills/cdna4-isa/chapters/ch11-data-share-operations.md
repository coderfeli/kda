# Chapter 11: Data Share Operations

## Core Idea
LDS on CDNA4 is a 160 kB per-CU banked scratchpad (64 banks x 640 Dwords, 32 bits wide; one work-group may use all 160 kB) accessed with per-lane VGPR addresses through `DS_*` instructions. Bank conflicts serialize accesses, so a DS op takes 2 to 64 cycles. New in CDNA4 (11.4): `DS_READ_B64_TR_B16/B8/B4` and `DS_READ_B96_TR_B6` transpose 16/8/6/4-bit MFMA operands on the way from LDS to VGPRs, two instructions per complete matrix.

## Frameworks Introduced
- **MFMA transpose load (11.4)**: use for column-major A or row-major B tiles (M or N contiguous in LDS) that must reach MFMA without a separate transpose. Issue two instructions with different LDS addresses and destination VGPRs; each loads half of the K values.
  - Preconditions: EXEC all 1s; LDS address aligned to the data size; even-aligned destination VGPRs for the B64 forms (any DS op moving 64 bits or more needs this), while DS_READ_B96_TR_B6 is exempt.
- **Address formation (11.3.1)**: single-address ops take a 16-bit unsigned byte offset `{OFFSET1, OFFSET0}`; two-address ops (READ2*, WRITE2*, WRXCHG2*) take two 8-bit offsets scaled by ADJ, x64 more for ST64 (formulas below).

## Key Concepts
- **Banking**: Dwords are placed in banks serially and all banks can work at once. Derived: bank = (byte_addr / 4) mod 64, and 64 x 640 x 4 B = 160 KiB. Reads for a wavefront are dispatched over four cycles in waterfall.
- **Bank conflict**: two accesses to one bank at the same time; indexed and atomic ops are serialized, from 2 cycles (no conflict) up to 64.
- **LDS_BASE**: set at wavefront creation to the LDS region of the wave or work-group; VGPR addresses are relative to it. LDS is allocated in 1280-byte blocks on 1280-byte alignment and never wraps (3.6.5).
- **M0 clamp**: M0[16:0] holds the LDS segment byte size used to clamp the final address; the smaller of that and the SPI allocation wins (3.6.5). Initialize M0 before LDS ops; 0xFFFFFFFF disables clamping.
- **Atomics**: run in the LDS hardware (no ALU use, but LDS latency); optionally return the pre-op value.
- **LGKM_CNT (4.4)**: +1 per LDS instruction; LDS reads and returning atomics decrement it when data reaches the VGPRs, LDS writes when data is written to LDS.
- **Direct-to-LDS loads**: a memory buffer can load straight into LDS, bypassing VGPRs (ch09 MUBUF LDS=1, ch10 LOAD_LDS); otherwise staging is global -> VGPR -> LDS.
- **DS_PERMUTE_B32 / DS_BPERMUTE_B32**: cross-lane shuffles through LDS hardware that write no LDS memory.

## Mental Models
- Think of `DS_READ_*_TR_*` as a gather plus transpose: each lane supplies an address for 64 (B6: 96) bits, and the hardware interprets the data as a matrix of 16/8/6/4-bit elements, transposes it and writes VGPRs (12.12). That the transpose crosses lanes is an interpretation, not stated.
- Use the 16-bit single-address offset for constant offsets up to 65535 B (derived). Higher offsets into the 160 kB LDS need the VGPR address.

## Anti-patterns
- **Lanes hitting the same bank**: serialized up to 64 cycles. Pad or swizzle across the 64 banks.
- **READ2/WRITE2 offsets read as bytes**: they are scaled by ADJ (and by 64 for ST64).
- **READ2 with distinct offsets when one access is wanted**: set both offsets equal; only one access occurs and only DATA0 is used.
- **SGPRs as DS data**: atomic data sources must be VGPRs or constants.
- **TR loads under a partial EXEC** (divergent branch, tail mask): EXEC must be all 1s. Misaligned TR addresses are also illegal.
- **Odd destination VGPR for 64-bit+ DS ops**: not allowed, except DS_READ_B96_TR_B6.
- **SALU writes M0, then an LDS "add-TID" op (DS_{READ,WRITE}_ADDTID_B32) with no gap**: needs 1 wait state (4.5, Table 11).

## Code Examples
Address formation (11.3.1):
```
// Single address (DS_READ/WRITE_*, atomics)
LDS_Addr  = LDS_BASE + VGPR[ADDR] + {InstrOffset1,InstrOffset0}
// Double address (READ2*, WRITE2*, WRXCHG2*)
LDS_Addr0 = LDS_BASE + VGPR[ADDR] + InstrOffset0*ADJ
LDS_Addr1 = LDS_BASE + VGPR[ADDR] + InstrOffset1*ADJ
// ADJ = 4 for 8, 16 and 32-bit data; ADJ = 8 for 64-bit
```
- **What it demonstrates**: two-address offsets count elements. Derived reach: 255 x 4 = 1020 B (B32), 255 x 8 = 2040 B (B64); if ST64's x64 applies on top of ADJ, 65280 B / 130560 B. The printed block ends the Addr0 line with a stray `+`; Docling then merged both lines into one formula. Read them as two separate equations.

Illustrative, not from the guide (LLVM AMDGPU syntax):
```asm
s_mov_b32           m0, -1                ; no LDS clamping (0xFFFFFFFF)
ds_read_b64_tr_b16  v[0:1], v8            ; 1st half: K=0..3, 8..11
ds_read_b64_tr_b16  v[2:3], v9            ; 2nd half: K=4..7, 12..15 (other address)
ds_read_b96_tr_b6   v[5:7], v10           ; B96 form may start on an odd VGPR
s_waitcnt           lgkmcnt(0)
```

## Reference Tables
**LDS instruction fields (Table 57, reconstructed: the printed table, p. 97, has its VDST..M0 rows shifted one column in the PDF itself)**

| Field | Bits | Description |
|---|---|---|
| OP | 7 | LDS opcode |
| GDS | 1 | 0 = LDS, 1 = Reserved |
| OFFSET0, OFFSET1 | 8, 8 | Byte offsets; one 16-bit `{offset1, offset0}` for single-address ops, two 8-bit offsets for two-address ops |
| VDST | 8 | Result VGPR (load data or atomic return) |
| ADDR | 8 | VGPR with the byte address offset |
| DATA0 / DATA1 | 8 / 8 | First / second data-source VGPR |
| (M0) | 32 | Implied; M0[16:0] = LDS segment byte size, used to clamp |

Source issue (derived): a 17-bit size field reaches only 131071 B, less than the 160 kB LDS.

**Indexed load/store (Table 58)**

| Op family | Behavior |
|---|---|
| `DS_READ_{B32,B64,B96,B128,U8,I8,U16,I16}` | One value per lane; signed types sign-extend to a Dword |
| `DS_READ2_{B32,B64}` / `DS_READ2ST64_{B32,B64}` | Two values at two addresses / offsets x64 |
| `DS_WRITE_{B32,B64,B96,B128,B8,B16}` | Write one value |
| `DS_WRITE2_{B32,B64}` / `DS_WRITE2ST64_{B32,B64}` | Write two values / offsets x64 |
| `DS_WRXCHG2_RTN_{B32,B64}` / `DS_WRXCHG2ST64_RTN_{B32,B64}` | Exchange GPR with LDS / offsets x64 |
| `DS_PERMUTE_B32` | Forward: `LDS[dst] = src0; returnVal = LDS[thread_id]`, thread_id 0..63 |
| `DS_BPERMUTE_B32` | Backward: `LDS[thread_id] = src0; returnVal = LDS[dst]` |

**LDS atomics**: `DS_<atomicOp> OP, OFFSET0, OFFSET1, VDST, ADDR, Data0, Data1`; size (byte, word, Dword, double) is in the op; address is the single-address form; for doubles Data0, Data1 and VDST are VGPR pairs. FP-atomic denormals follow MODE.FP_DENORM; rounding is fixed round-to-nearest-even.

**MFMA transpose loads (11.4; opcodes and bits per lane from 12.12/13.4; checked against page text, printed pp. 98-99)**

| Instruction | Op | Bits/lane | VGPRs | Elem | 1st instr loads K | Derived: elems/lane; 2nd instr K |
|---|---|---|---|---|---|---|
| DS_READ_B64_TR_B16 | 227 | 64 | 2 | 16b | 0..3, 8..11 | 4; K=4..7, 12..15 (stated) |
| DS_READ_B64_TR_B8 | 226 | 64 | 2 | 8b | 0..7, 16..23, 32..39, 48..55 | 8; "the other K values" (8..15, 24..31, 40..47, 56..63 if K=0..63) |
| DS_READ_B64_TR_B4 | 224 | 64 | 2 | 4b | 0..15, 32..47 | 16; "the other K values" (16..31, 48..63 if K=0..63) |
| DS_READ_B96_TR_B6 | 225 | 96 | 3 | 6b | 0..15, 32..47 | 16; "the other K values" (16..31, 48..63 if K=0..63) |

Source ambiguity: for B16 the guide says "Each lane (one VGPR) holds 4 consecutive M or N values", but 4 x 16 bits fill two VGPRs; it most likely describes the 64-bit M/N-contiguous chunk each lane reads. The guide does not say which MFMA shape "a complete matrix" means; verify the lane layout against ch07 or a lane dump before relying on it.

## Key Takeaways
1. Compute banks as (byte_addr / 4) mod 64 (derived) and swizzle so each access phase spreads across them.
2. Fold constant offsets into the 16-bit immediate; READ2/WRITE2 offsets are element-scaled 8-bit values.
3. For 16/8/6/4-bit MFMA operands stored M/N-contiguous, issue TR loads in pairs with EXEC all 1s and size-aligned addresses; B64 TR destinations even-aligned, B96_TR_B6 anywhere.
4. Wait with `s_waitcnt lgkmcnt` before using DS results.

## Connects To
- **Ch 2**: LDS geometry (2.2.1: 64 banks x 640 x 4 B, 32 integer atomic units).
- **Ch 3**: LDS allocation and clamping (3.6.5), M0 (3.7), LDS alignment errors as memory violations (3.11).
- **Ch 4**: LGKM_CNT (4.4) and wait states (4.5).
- **Ch 7**: MFMA operand layouts that the TR loads feed.
- **Ch 9 / Ch 10**: memory-to-LDS loads (MUBUF LDS=1, GLOBAL/SCRATCH_LOAD_LDS); 9.2 DS float-atomic NaN/denorm rules.
- **Ch 12 / Ch 13**: DS opcode semantics (12.12) and the DS encoding (13.4.1).

Source notes: 11.1 says "64 banks" but also that "32 write or read instructions" run concurrently, unreconciled. The atomics paragraph calls ADDR "a Dword address"; 11.3.1 says ADDR and offsets are byte addresses. The double-address note spells WRXCHG2 as "WREXCHG2".
