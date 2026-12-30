# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""The SM clock lock a ``gpu-run`` job can ask for, which this ROCm port always refuses.

``rocm-smi --setperflevel`` and ``--setsclk`` need root, change the card for every user of the
host, and pick a performance level or a range, not one clock. So a job that asks for a locked
clock is told so and is not run, rather than run at a clock nobody checked.
"""

from __future__ import annotations

from kda.harness import amd_gpu

# What a job sees when its card is locked.
ENV = "LOCKED_GPU_CLOCK_MHZ"
# gpu-run's exit status when the host does not allow locking (as the skills' run_on_exclusive_gpu.sh).
NO_PERMISSION = 4
MAX_MHZ = 10_000


class ClockLockDenied(RuntimeError):
    """This host does not let the caller change GPU clocks."""


class ClockLockFailed(RuntimeError):
    """The clock was not locked for another reason (a clock it rejects, a driver error)."""


def valid_mhz(value: object) -> int | None:
    """``value`` as a clock to lock at, or ``None`` when it is not one (1 to ``MAX_MHZ``)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= MAX_MHZ else None


def lock_sm_clock(gpu: int | str, mhz: int) -> None:
    """Refuse to lock card ``gpu`` at ``mhz``.

    Raises:
      ClockLockDenied: always.
    """
    raise ClockLockDenied(f"no ROCm control locks GPU {gpu} at {mhz} MHz")


def applied_sm_clock(gpu: int | str) -> int | None:
    """The SM clock card ``gpu`` runs at now, or ``None`` if unknown."""
    try:
        return amd_gpu.clocks_mhz(gpu)[0]
    except amd_gpu.AmdGpuError:
        return None


def reset_sm_clock(gpu: int | str) -> bool:
    """Undo :func:`lock_sm_clock` on card ``gpu``, which never locked anything."""
    return True
