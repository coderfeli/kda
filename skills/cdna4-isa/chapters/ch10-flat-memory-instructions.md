# Chapter 10: Flat Memory Instructions

## Core Idea
FLAT, GLOBAL and SCRATCH share one encoding (SEG selects the type) and address memory from a VGPR (plus optional SGPR and immediate offset) with no V#. FLAT resolves each lane through the aperture registers to global, LDS or scratch, so it counts on **both** VM_CNT and LGKM_CNT and must be waited to zero. GLOBAL and SCRATCH promise no lane touches LDS, count on VM_CNT only, and can load straight into LDS (LDS=1, M0 = LDS offset).

## Frameworks Introduced
- **Pick the segment (SEG: 0=FLAT, 1=SCRATCH, 2=GLOBAL, 3=reserved)**:
  - **FLAT**: only when the address space is unknown at compile time. Lanes may hit video/system memory, LDS or scratch; an address that maps to no real memory is a memory violation.
  - **GLOBAL**: ordinary device/system memory. A lane that hits LDS returns MEM_VIOL. No LDS bandwidth, VM_CNT only.
  - **SCRATCH**: per-thread private memory, swizzled per thread, no error or aperture check. Multi-dword and misaligned access allowed (misaligned is slower). VM_CNT only.
- **GLOBAL addressing (10.4)**: `Memory_addr = VGPR-address + inst_offset` (SADDR off), or `Memory_addr = SGPR-address + VGPR-offset + inst_offset` (VGPR-offset is 32 bits). Pointer width follows ADDRESS_MODE (32/64-bit); a 64-bit VGPR address is ADDR (LSBs) + ADDR+1 (MSBs).
- **SCRATCH addressing (10.5)**: `Memory_addr = flat_scratch.addr + swizzle(V/SGPR_offset + inst_offset, threadID)`; the offset is a 32-bit unsigned byte value from an SGPR or a VGPR. SADDR and SVE pick ST/SS/SV/SVS (table below).
- **Load to LDS (GLOBAL_/SCRATCH_LOAD_LDS_*)**: set LDS=1; M0 gives the LDS offset; each lane writes at a fixed stride (formulas below). Plain FLAT_* can return data only to VGPRs.

## Key Concepts
- **SADDR (7 bits)**: 0x7F = off. FLAT: unused. SCRATCH: SGPR supplies the address instead of a VGPR. GLOBAL: SGPR base + 32-bit VGPR offset. Derived: 0x7F = 127 = EXEC_HI in the operand table, hence "==EXEC_HI" in Table 56.
- **OFFSET (13 bits)**: GLOBAL/SCRATCH signed 13-bit bytes (derived range -4096..+4095); FLAT 12-bit unsigned, MSB ignored (derived 0..4095).
- **SC (2 bits)**: memory scope; for atomics SC[0]=1 returns the pre-op value to VDST. Encoded as SC0 = bit 16, SC1 = bit 25 (13.6.1).
- **ACC**: the data VGPRs are AccVGPRs, so AGPRs load/store directly.
- **M0 (implied)**: SCRATCH/GLOBAL with LDS=1 only; LDS address offset.
- **_D16 / _D16_HI**: write the low / high 16 bits of the VGPR and keep the other half (12.15).
- **PTR32**: mode bit, copied per wave, selecting 32- or 64-bit FLAT addressing.
- **FLAT_SCRATCH**: 64-bit byte address = base (initialized SGPR or constant buffer) + per-wave allocation offset (SGPR); sent with every FLAT request. Required if any lane can resolve to scratch.

## Mental Models
- Think of GLOBAL as FLAT with the LDS path removed: pure `vmcnt` tracking, plus an SGPR-base form that saves a VGPR per 64-bit pointer.
- Use GLOBAL_LOAD_LDS_DWORDX4 to stage tiles into LDS without VGPRs. Lanes land at a 16-byte stride (lane-contiguous), so put any bank swizzle on the read side.

## Anti-patterns
- **Partial `s_waitcnt vmcnt(N)`/`lgkmcnt(N)` after FLAT**: LDS and texture-cache latencies differ, so the counters race; the only sensible wait after FLAT is zero.
- **Two in-flight FLAT loads to one VGPR**: FLAT ops complete out of order (an LDS hit can overtake a cache hit); the result is unknown.
- **Float atomics with SC[0]=1**: must be SC[0]=0 (no return).
- **Expecting MODE to steer memory float atomics**: FP32 flushes denorms, FP64 and FP16 keep them, rounding fixed at round-to-nearest-even.
- **SCRATCH atomics**: none exist.
- **Missing wait states (4.5, Table 11)**: SALU writes M0 -> scratch/global with LDS=1: **1**. VALU writes SGPR -> VMEM reads it (e.g. SADDR): **5**, not checked by hardware. FLAT_STORE_X3/X4, FLAT_ATOMIC_{F}CMPSWAP_X2 (and global/scratch stores/atomics) -> write their write-data VGPRs: **1**; VALU writes them: **2**.

## Code Examples
```
// Scratch address formed by the texture unit (10.3)
Address = VGPR[addr] + TID_in_wave * Size - private aperture base (in SH_MEM_BASES) + offset (from flat_scratch)

// LDS destination for instructions that return data to LDS (10.3)
DWORDX1: LDS_ADDR = LDSbase(hw alloc) + LDSoffset(M0[17:2] * 4) + INST.OFFSET + ThreadID*4
DWORDX4: LDS_ADDR = LDSbase(hw alloc) + LDSoffset(M0[17:2] * 4) + INST.OFFSET + ThreadID*16
```
- **What it demonstrates**: the M0 offset is dword-granular and the per-lane stride equals the transfer size. No DWORDX3 formula is printed. Byte/short LDS loads extend to 32 bits (12.15), so presumably use the x4 stride (derived).

Illustrative, not from the guide (LLVM AMDGPU syntax):
```asm
global_load_dwordx4      v[0:3], v4, s[2:3] offset:-16  ; SGPR base + 32-bit VGPR offset
s_mov_b32                m0, s5                          ; LDS byte offset
s_nop                    0                               ; 1 wait state after SALU M0 write
global_load_lds_dwordx4  v4, s[2:3]                      ; 16 B per lane into LDS
s_waitcnt                vmcnt(0)                        ; GLOBAL: VM_CNT only
```

## Reference Tables
**Microcode fields (Table 54)**

| Field | Bits | Meaning |
|---|---|---|
| OP | 7 | Opcode (Flat, Scratch or Global) |
| ADDR | 8 | Address VGPR (64-bit: ADDR = LSBs, ADDR+1 = MSBs) |
| DATA | 8 | First data VGPR (0-4 dwords) |
| VDST | 8 | Return VGPR (loads; atomics with SC[0]=1) |
| SC / NT / ACC | 2 / 1 / 1 | Scope / non-temporal / DATA is AccVGPR |
| SEG | 2 | 0=FLAT, 1=SCRATCH, 2=GLOBAL, 3=reserved |
| SVE | 1 | Scratch VGPR Enable: a VGPR contributes to the scratch address |
| NV | 1 | Non-volatile memory |
| OFFSET | 13 | Scratch/Global signed; Flat unsigned 12-bit |
| SADDR | 7 | SGPR base/offset; 0x7F = off |
| M0 | 16 | Implied, LDS=1 only: LDS address offset |

Source inconsistency: Table 54 has no LDS field though its M0 row says "LDS=1"; the encoding (13.6.1, Table 101) has LDS at bit [13] but no SVE or NV bit.

**Scratch modes (Table 56 "SVE Bit")**

| SADDR | SVE | Mode |
|---|---|---|
| ==EXEC_HI (off) | 0 | ST: `flat_scratch + swizzle(inst.offset, threadID)` |
| !=EXEC_HI | 0 | SS: `flat_scratch + swizzle(sgpr_offset + inst.offset, threadID)` |
| ==EXEC_HI (off) | 1 | SV: `flat_scratch + swizzle(vgpr_offset + inst.offset, threadID)` |
| !=EXEC_HI | 1 | SVS: `flat_scratch + swizzle(sgpr_offset + vgpr_offset + inst.offset, threadID)` |

**Opcodes (Table 55, reconstructed from a garbled extraction).** Prefix `FLAT_`, `GLOBAL_` or `SCRATCH_`.

| Class | Suffixes | F | G | S |
|---|---|---|---|---|
| Loads | LOAD_{UBYTE,SBYTE}[_D16, _D16_HI], LOAD_{USHORT,SSHORT}, LOAD_SHORT_D16[_HI], LOAD_DWORD, LOAD_DWORDX2/X3/X4 | y | y | y |
| Stores | STORE_BYTE[_D16_HI], STORE_SHORT[_D16_HI], STORE_DWORD, STORE_DWORDX2/X3/X4 | y | y | y |
| Int atomics | ATOMIC_{SWAP, CMPSWAP, ADD, SUB, SMIN, UMIN, SMAX, UMAX, AND, OR, XOR, INC, DEC}, each also `_X2` (64-bit) | y | y | - |
| Float atomics | ATOMIC_{ADD_F32, PK_ADD_F16, PK_ADD_BF16, ADD_F64, MIN_F64, MAX_F64} | y | y | - |
| To LDS | LOAD_LDS_{UBYTE,SBYTE,USHORT,SSHORT,DWORD} (opcodes 38-42) | - | y | y |
| To LDS | LOAD_LDS_DWORDX4 (125), LOAD_LDS_DWORDX3 (126) | - | y | - |

Docling merged the LOAD_LDS rows and shifted SCRATCH_LOAD_LDS_DWORD into the X3 row; the page text (printed p. 91) and 13.6.2/13.6.3 give the split above.

## Key Takeaways
1. Prefer GLOBAL_* over FLAT_* when the pointer is known global: vmcnt-only, partial waits legal, no LDS bandwidth.
2. After any FLAT_* op, wait to zero on both counters.
3. Use SADDR (SGPR base + 32-bit VGPR offset) to avoid 64-bit VGPR pointers.
4. GLOBAL_LOAD_LDS_DWORDX3/X4 are GLOBAL-only; put 1 wait state between the SALU M0 write and the load.
5. Memory atomics run in the data fabric, so they are atomic with host accesses; float ones are no-return.

## Connects To
- **Ch 3**: M0 for memory-to-LDS is `{14'h0, lds_offset[17:0]}` in bytes (3.7); memory violations (3.11).
- **Ch 4**: counters (4.4) and wait states (4.5). 4.4 says LGKM_CNT counts "every FLAT instruction" while 10.4/10.5 say GLOBAL/SCRATCH use VM_CNT only; 4.4 most likely means SEG=FLAT.
- **Ch 5**: FLAT_SCRATCH_LO/HI = SGPR operand codes 102/103; SHARED_BASE/PRIVATE_BASE aperture constants.
- **Ch 9**: MUBUF (FLAT = Buffer minus FORMAT ops), MUBUF LDS=1 loads, float memory atomics.
- **Ch 11**: LDS banks and layout for data written by LOAD_LDS.
- **Ch 12 / 13**: per-opcode pseudocode (12.15); encodings and opcode numbers (13.6).
