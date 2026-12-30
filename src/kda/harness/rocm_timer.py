# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""GPU-side kernel timing for ROCm, in place of the upstream CUPTI timer.

A timed call sits between two HIP events, whose timestamps the GPU's command processor
takes. The events alone would also count the host's time to launch the call: an idle queue
runs the first event at once and then waits for the kernel. So a flush of the caches, long
enough to cover a launch, is queued first, and the host queues both events and the call
behind it. The first event then fires as the flush ends, with the kernel already waiting.
"""

from __future__ import annotations

import torch

# Larger than the last-level cache, so every timed call starts cold.
_FLUSH_BYTES = 1 << 30


def timer_version() -> str:
    return f"torch {torch.__version__} (hip {torch.version.hip or 'missing'})"


def require_rocm_timer() -> str:
    """The HIP version of this PyTorch build.

    Raises:
      RuntimeError: it is not a ROCm build. No other timer stands in.
    """
    hip = getattr(torch.version, "hip", None)
    if not hip:
        raise RuntimeError(
            "ROCm PyTorch build is required (torch.version.hip is empty); "
            "timer fallback is forbidden"
        )
    return str(hip)


class GpuTimer:
    """Times calls on one card.

    Every PyTorch entry point is bound here, so that a timer made before a candidate is
    imported does not look any of them up in a module the candidate can change.
    """

    def __init__(self, device: torch.device) -> None:
        self._device = device
        self._event = torch.cuda.Event
        self._record = torch.cuda.Event.record
        self._elapsed = torch.cuda.Event.elapsed_time
        self._finish = torch.cuda.Event.synchronize
        self._sync = torch.cuda.synchronize
        self._zero = torch.Tensor.zero_
        self._empty = torch.empty
        self._int8 = torch.int8
        self._flushed = None

    def span(self, call):
        """Run ``call()`` between two events: ``(milliseconds, what it returned)``."""
        if self._flushed is None:
            self._flushed = self._empty(
                _FLUSH_BYTES, dtype=self._int8, device=self._device
            )
        start = self._event(enable_timing=True)
        end = self._event(enable_timing=True)
        self._zero(self._flushed)
        self._record(start)
        result = call()
        self._record(end)
        self._finish(end)
        return float(self._elapsed(start, end)), result

    def measure(self, call, *, warmup: int, iters: int) -> list[float]:
        """The GPU milliseconds of each of ``iters`` calls, after ``warmup`` untimed ones."""
        for _ in range(warmup):
            call()
        self._sync(self._device)
        return [self.span(call)[0] for _ in range(iters)]
