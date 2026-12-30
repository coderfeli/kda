# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Lock and reset a card's SM clock from the host, for a ``gpu-run`` job that asks for it.

A job's container cannot change clocks: on a rootful host ``rocm-smi --setperflevel`` was refused
in the broker's job container (the agent's uid with an ambient SYS_ADMIN), as container root with
docker's default capabilities, and in the judge's container; only container root with SYS_ADMIN
may, which is close to host root and is not given to an agent. So the broker (or the Docker-free
``gpu-run``) locks every card of the job on the host before the job starts and resets them after
the job, with ``sudo -n rocm-smi --setperflevel high`` (plain when it runs as root). A host that does
not let that user change clocks refuses the lock, and the job is not run.
"""

from __future__ import annotations

import os
import subprocess

# What a job sees when its card is locked.
ENV = "LOCKED_GPU_CLOCK_MHZ"
# gpu-run's exit status when the host does not allow locking (as the skills' run_on_exclusive_gpu.sh).
NO_PERMISSION = 4
MAX_MHZ = 10_000

_TIMEOUT_S = 60
# A refusal, in sudo's words (the user may not run rocm-smi without a password) or in
# rocm-smi's (it ran without the privilege).
_DENIED = (
    "a password is required",
    "a terminal is required",
    "is not allowed to execute",
    "is not in the sudoers file",
    "may not run sudo",
    "does not have permission",
    "insufficient permissions",
)


class ClockLockDenied(RuntimeError):
    """This host does not let the caller change GPU clocks."""


class ClockLockFailed(RuntimeError):
    """rocm-smi did not lock the clock for another reason (a clock it rejects, a driver error)."""


def valid_mhz(value: object) -> int | None:
    """``value`` as a clock to lock at, or ``None`` when it is not one (1 to ``MAX_MHZ``)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 < value <= MAX_MHZ else None


def _smi(gpu: int | str, *args: str) -> subprocess.CompletedProcess[str]:
    sudo = [] if os.geteuid() == 0 else ["sudo", "-n"]
    return subprocess.run(
        [*sudo, "rocm-smi", "-d", str(gpu), *args],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        check=False,
    )


def lock_sm_clock(gpu: int | str, mhz: int) -> None:
    """Lock card ``gpu``'s SM clock at ``mhz`` (its least and its most).

    Raises:
      ClockLockDenied: the host does not let this user change clocks.
      ClockLockFailed: rocm-smi failed otherwise; the card may be locked, so reset it.
    """
    try:
        done = _smi(gpu, "--setperflevel", "high")
    except FileNotFoundError as exc:  # no sudo on this host
        raise ClockLockDenied(f"{exc.filename} not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise ClockLockFailed(f"rocm-smi took over {_TIMEOUT_S}s") from exc
    if done.returncode == 0:
        return
    output = " ".join((done.stdout + done.stderr).split())
    if any(marker in output.lower() for marker in _DENIED):
        raise ClockLockDenied(output)
    raise ClockLockFailed(output or f"rocm-smi exited {done.returncode}")


def applied_sm_clock(gpu: int | str) -> int | None:
    """The SM clock card ``gpu`` runs at right after :func:`lock_sm_clock`, or ``None`` if unknown.

    A card holds a locked clock even when idle, and snaps a request to one of its supported clocks (an H200
    locked 1501 at 1515 and anything above 1830 at 1830), so this is the clock the job really gets.
    """
    from kda import amd_probe

    return amd_probe.current_sclk_mhz(gpu)


def reset_sm_clock(gpu: int | str) -> bool:
    """Undo :func:`lock_sm_clock` on card ``gpu``; whether it worked."""
    try:
        return _smi(gpu, "--setperflevel", "auto").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
