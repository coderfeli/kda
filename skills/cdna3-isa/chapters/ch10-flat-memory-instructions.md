# Chapter 10: Flat Memory Instructions

## Core Idea
FLAT, GLOBAL and SCRATCH instructions address memory from a VGPR address (plus optional SGPR and immediate offset) with no V# resource. FLAT resolves through aperture registers to global, LDS or scratch, so it bumps **both** VM_CNT and LGKM_CNT and needs `s_waitcnt 0`. GLOBAL and SCRATCH promise no LDS access, use only VM_CNT, and can move data directly between memory and LDS.

## Frameworks Introduced
- **Pick the segment (SEG field: 0=FLAT, 1=SCRATCH, 2=GLOBAL, 3=reserved)**:
  - **FLAT**: use only when the address space is unknown at compile time. Any lane may hit LDS, scratch or global, and the aperture base/size registers decide which. An unmapped region raises a memory violation.
  - **GLOBAL**: use for ordinary device/system memory. The programmer guarantees no lane touches LDS (if one does, the result is MEM_VIOL). It costs no LDS bandwidth and counts on VM_CNT only.
  - **SCRATCH**: use for per-thread private memory. The address is swizzled per thread, there is no LDS access, and no error or aperture check is done. It counts on VM_CNT only and supports multi-dword and misaligned access (misaligned is slower).
- **GLOBAL addressing (10.4)**: there are two modes.
  1. `Memory_addr = VGPR-address + inst_offset` (SADDR = 0x7F, i.e. off).
  2. `Memory_addr = SGPR-address + VGPR-offset + inst_offset`. The SGPR pair holds the base and the VGPR holds a 32-bit offset.
  - The address width follows ADDRESS_MODE (32- or 64-bit pointers). A 64-bit VGPR address uses ADDR (LSBs) and ADDR+1 (MSBs).
- **SCRATCH addressing (SVE + SADDR, Table 55)**: `Memory_addr = flat_scratch.addr + swizzle(V/SGPR_offset + inst_offset, threadID)`. The offset is a 32-bit unsigned byte value from either an SGPR or a VGPR.

## Key Concepts
- **SC (2 bits)**: memory scope. For atomics, SC[0]=1 returns the pre-op value into VDST.
- **NT**: non-temporal hint. **NV**: the access targets non-volatile memory.
- **ACC**: DATA is an Accumulation VGPR (AGPR). Use it to store or load AGPRs directly, for example MFMA accumulators.
- **OFFSET (13 bits)**: a signed 13-bit byte offset for GLOBAL and SCRATCH. For FLAT it is a 12-bit unsigned offset and the MSB is ignored.
- **SADDR (7 bits)**: 0x7F disables it (0x7F = 127 = EXEC_HI in the operand table, which is why Table 55 writes "==EXEC_HI"). FLAT does not use it. For SCRATCH it supplies the address from an SGPR instead of a VGPR. For GLOBAL it is the SGPR base, with the VGPR as a 32-bit offset.
- **M0 (implied)**: used only by SCRATCH/GLOBAL with LDS=1, where it supplies the LDS address offset.
- **DATA / VDST**: DATA is the first VGPR of 0-4 consecutive source dwords. VDST receives load data or atomic pre-op data. No data-format conversion is done (there are no FORMAT variants, unlike MUBUF/MTBUF).
- **PTR32 mode**: a per-wave copy of the mode bit that selects 32- or 64-bit FLAT addressing.
- **FLAT_SCRATCH**: a 64-bit byte address, equal to the base (from an initialized SGPR or a constant buffer) plus the per-wave allocation offset (from an SGPR). It is sent automatically with every FLAT request. The kernel must set it if any lane can resolve to scratch.

## Mental Models
- Think of FLAT as **issuing an LDS op and a buffer op at once**: it is done only when both LGKM_CNT and VM_CNT have dropped, and the hardware cannot know beforehand which path a lane takes.
- Think of GLOBAL as FLAT with the LDS path cut off. Counter tracking becomes pure `vmcnt`, and you gain the SGPR-base + VGPR-offset mode, which saves VGPRs for 64-bit pointers.
- Use the GLOBAL/SCRATCH LDS-direct form (LDS=1, M0 = LDS offset) to stage memory into LDS without spending VGPRs. A plain FLAT instruction **cannot** return data to LDS, only to VGPRs.

## Anti-patterns
- **A partial `s_waitcnt vmcnt(N)` or `lgkmcnt(N)` after a FLAT op**: the race between the LDS and texture-cache latencies makes the counters unreliable. The only sensible wait after FLAT is zero.
- **Two in-flight FLAT loads writing the same VGPR**: FLAT ops complete out of order (an LDS hit can overtake a cache hit), so the final value is undefined.
- **Float atomics with SC[0]=1**: float atomics must use SC[0]=0, which means no return value.
- **Pointing a GLOBAL op at LDS**: it returns MEM_VIOL.
- **Relying on MODE for atomic float math**: FP32 atomics flush denorms to zero, FP64 and FP16 atomics keep denorms, and rounding is fixed at round-to-nearest-even.
- **Using SCRATCH atomics**: none exist. Atomics are FLAT/GLOBAL only.

## Code Examples
```
// Scratch address formed by the texture unit (10.3)
Address = VGPR[addr] + TID_in_wave * Size - private aperture base (in SH_MEM_BASES) + offset (from flat_scratch)

// LDS destination address for instructions returning data to LDS (10.3)
DWORDX1: LDS_ADDR = LDSbase(hw alloc) + LDSoffset(M0[17:2] * 4) + INST.OFFSET + ThreadID*4
DWORDX4: LDS_ADDR = LDSbase(hw alloc) + LDSoffset(M0[17:2] * 4) + INST.OFFSET + ThreadID*16
```
- **What it demonstrates**: LDS-direct loads write lane-contiguous data starting at the M0-provided (dword-aligned) offset plus INST.OFFSET, with each lane's stride equal to the transfer size.

## Reference Tables
**Microcode fields (Table 53).**

| Field | Bits | Meaning |
|---|---|---|
| OP | 7 | Opcode (Flat, Scratch or Global) |
| ADDR | 8 | Address VGPR (64-bit: ADDR = LSBs, ADDR+1 = MSBs) |
| DATA | 8 | First VGPR of store/atomic data (0-4 dwords) |
| VDST | 8 | Return VGPR (loads, atomics with SC[0]=1) |
| SC | 2 | Memory scope |
| NT | 1 | Non-temporal |
| ACC | 1 | DATA is an AccVGPR |
| SEG | 2 | 0=FLAT, 1=SCRATCH, 2=GLOBAL, 3=reserved |
| SVE | 1 | Scratch VGPR Enable (a VGPR contributes to the scratch address) |
| NV | 1 | Non-volatile memory |
| OFFSET | 13 | Scratch/Global: signed 13-bit; Flat: unsigned 12-bit (MSB ignored) |
| SADDR | 7 | SGPR offset/base; 0x7F = off |
| M0 | 16 | Implied, SCRATCH/GLOBAL with LDS=1 only: LDS address offset |

**Scratch addressing modes (Table 55).**

| SADDR | SVE | Mode |
|---|---|---|
| ==EXEC_HI (off) | 0 | ST: `flat_scratch + swizzle(inst.offset, threadID)` |
| !=EXEC_HI | 0 | SS: `flat_scratch + swizzle(sgpr_offset + inst.offset, threadID)` |
| ==EXEC_HI (off) | 1 | SV: `flat_scratch + swizzle(vgpr_offset + inst.offset, threadID)` |
| !=EXEC_HI | 1 | SVS: `flat_scratch + swizzle(sgpr_offset + vgpr_offset + inst.offset, threadID)` |

**Opcodes (Table 54).** The prefix is `FLAT_`, `GLOBAL_` or `SCRATCH_`, and the suffix set is identical across the three.

| Class | Suffixes | Scratch? |
|---|---|---|
| Loads | LOAD_UBYTE, LOAD_SBYTE, LOAD_{UBYTE,SBYTE}_D16, LOAD_{UBYTE,SBYTE}_D16_HI, LOAD_USHORT, LOAD_SSHORT, LOAD_SHORT_D16, LOAD_SHORT_D16_HI, LOAD_DWORD, LOAD_DWORDX2/X3/X4 | yes |
| Stores | STORE_BYTE, STORE_BYTE_D16_HI, STORE_SHORT, STORE_SHORT_D16_HI, STORE_DWORD, STORE_DWORDX2/X3/X4 | yes |
| Int atomics | ATOMIC_SWAP, CMPSWAP, ADD, SUB, SMIN, UMIN, SMAX, UMAX, AND, OR, XOR, INC, DEC (each also `_X2` = 64-bit) | no |
| Float atomics | ATOMIC_ADD_F32, ATOMIC_PK_ADD_F16, ATOMIC_PK_ADD_BF16, ATOMIC_ADD_F64, ATOMIC_MIN_F64, ATOMIC_MAX_F64 | no |

`_D16` loads and stores use the lower 16 bits of the VGPR, and `_D16_HI` uses the upper 16 bits (D16 rules are defined in ch09).

## Key Takeaways
1. Prefer GLOBAL_* over FLAT_* whenever the pointer is known to be global. You get `vmcnt`-only tracking, partial waits become legal, and LDS bandwidth is untouched.
2. After any FLAT_* op, the only correct wait is `s_waitcnt` to zero (both vmcnt and lgkmcnt).
3. Use the SADDR form (SGPR base + 32-bit VGPR offset) to avoid 64-bit VGPR pointers. Set SADDR=0x7F to turn it off.
4. Immediate offset range: GLOBAL/SCRATCH take a signed 13-bit offset. FLAT takes only 12-bit unsigned.
5. Float atomics are no-return only (SC[0]=0). Their denorm and rounding behavior is fixed per type, not taken from MODE. Atomics execute in the data fabric, so they are atomic with respect to host accesses.
6. GLOBAL/SCRATCH can load straight into LDS (M0 gives the LDS offset; per-lane stride is 4 or 16 bytes). FLAT cannot.
7. Set ACC=1 to source or sink AGPRs directly in loads and stores.

## Connects To
- **ch03**: M0 as the LDS offset, the FLAT_SCRATCH registers (operand codes 102/103), memory apertures (SHARED/PRIVATE_BASE/LIMIT), memory violations.
- **ch04**: s_waitcnt counters (VM_CNT, LGKM_CNT) and data dependency resolution.
- **ch07**: AccVGPRs, the target of the ACC bit.
- **ch09**: MUBUF/MTBUF; FLAT is "nearly identical to Buffer minus FORMAT ops". Float memory atomics.
- **ch11**: LDS addressing for the LDS-direct loads.
- **ch12**: per-opcode semantics (12.15 FLAT, Scratch and Global Instructions).
- **ch13**: FLAT/GLOBAL/SCRATCH encodings and opcode numbers (13.6), including the GLOBAL_LOAD_LDS_{UBYTE,SBYTE,USHORT,SSHORT,DWORD} and SCRATCH_LOAD_LDS_* opcodes (opcodes 38-42), which are not listed in this chapter.
