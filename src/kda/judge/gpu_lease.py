# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Exclusive GPU lease for the judge.

A submission must be timed on a physically exclusive card — co-tenancy perturbs
the latency measurement — so the judge shares the broker's arbitration: it uses
the same :mod:`kda.gpu_locks` KFD probe (never lease a card a foreign
compute process occupies) and the same per-card ``flock`` domain, so a card held
by an agent cell's ``gpu-run`` and a card held by a judge evaluation are never the
same physical GPU. The flock also prevents two concurrent judge evaluations on
this host from grabbing the same card, and fails open on a GPU-less host.
"""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path

from ..harness import amd_gpu
from ..gpu_locks import (
    DEFAULT_LOCK_DIR,
    card_lock_path,
    foreign_pids,
    normalize_gpu_indices,
    try_lock_card,
    unlock_card,
)

__all__ = [
    "DEFAULT_LOCK_DIR",
    "NoGpuAvailable",
    "card_lock_path",
    "cuda_visible_devices",
    "exclusive_gpus",
    "foreign_pids",
    "gpu_uuids",
    "visible_gpu_indices",
]


class NoGpuAvailable(RuntimeError):
    """Raised when no clean, unlocked GPU can be leased."""


def _named(cards: list[amd_gpu.Card], visible: str) -> list[amd_gpu.Card]:
    """The cards a ``*_VISIBLE_DEVICES`` value names, by position among ``cards`` or by UUID."""
    tokens = [token.strip() for token in visible.split(",") if token.strip()]
    return [
        card
        for token in tokens
        for position, card in enumerate(cards)
        if token in (str(position), card.uuid)
    ]


def visible_gpu_indices(*, cuda_python: Path | None = None) -> list[int]:
    """The GPU indices this process may use: ``ROCR_VISIBLE_DEVICES`` narrows the cards it can
    open, then ``HIP_VISIBLE_DEVICES`` or ``CUDA_VISIBLE_DEVICES`` those, as in ROCm."""
    try:
        cards = amd_gpu.visible_cards()
    except amd_gpu.AmdGpuError:
        return []
    hip = os.environ.get("HIP_VISIBLE_DEVICES", os.environ.get("CUDA_VISIBLE_DEVICES"))
    for visible in (os.environ.get("ROCR_VISIBLE_DEVICES"), hip):
        if visible is not None:
            cards = _named(cards, visible)
    return [card.index for card in cards]


def gpu_uuids(gpus) -> list[str]:
    """The UUIDs of the cards at these indices."""
    return [amd_gpu.card(gpu).uuid for gpu in gpus]


def cuda_visible_devices(gpus) -> str:
    """The cards as HIP must be told about them: their positions among those this process opens."""
    try:
        cards = [card.index for card in amd_gpu.visible_cards()]
    except amd_gpu.AmdGpuError:
        cards = []
    return ",".join(
        str(cards.index(gpu) if gpu in cards else gpu) for gpu in map(int, gpus)
    )


@contextlib.contextmanager
def exclusive_gpus(
    *,
    gpu_count: int = 1,
    cuda_python: Path | None = None,
    gpu_indices=None,
    lock_dir: Path = DEFAULT_LOCK_DIR,
    occupancy=foreign_pids,
    wait_timeout_s: float = 0.0,
    poll_interval_s: float = 1.0,
):
    """Lease a complete group of clean cards; release partial groups before waiting."""
    if isinstance(gpu_count, bool) or not isinstance(gpu_count, int) or gpu_count < 1:
        raise ValueError("GPU count must be a positive integer")
    lock_dir.mkdir(parents=True, exist_ok=True)
    candidates = list(
        normalize_gpu_indices(gpu_indices) or ()
        if gpu_indices is not None
        else visible_gpu_indices(cuda_python=cuda_python)
    )
    if gpu_indices is not None and os.environ.get("SLURM_JOB_ID"):
        visible = visible_gpu_indices(cuda_python=cuda_python)
        candidates = [gpu for gpu in candidates if gpu in visible]
    deadline = time.monotonic() + max(0.0, wait_timeout_s)
    while len(candidates) >= gpu_count:
        held = []
        try:
            for gpu in candidates:
                fd = try_lock_card(gpu, lock_dir)
                if fd is None:
                    continue
                held.append((gpu, fd))
                if occupancy(gpu):
                    unlock_card(held.pop()[1])
                    continue
                if len(held) == gpu_count:
                    yield [card for card, _fd in held]
                    return
        finally:
            for _gpu, fd in held:
                unlock_card(fd)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(poll_interval_s, remaining))
    raise NoGpuAvailable(
        f"cannot lease {gpu_count} clean, unlocked GPU(s) among {candidates}"
    )
