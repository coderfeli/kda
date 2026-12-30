# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""GPU-side kernel timing for ROCm, in place of the upstream CUPTI timer.

A timed call sits between two HIP events, whose timestamps the GPU's command processor
takes. The events alone would also count the host's time to launch the call: an idle queue
runs the first event at once and then waits for the kernel. So a flush of the caches, long
enough to cover a launch, is queued first, and the host queues both events and the call
behind it. The first event then fires as the flush ends, with the kernel already waiting.

The flush reads. A flush that writes leaves the caches full of its own dirty lines, and the
timed kernel is charged for writing them back when it allocates lines of its own: it doubled
the time of a kernel with plain stores and left one with streaming stores alone, a 1.9x
speedup that was 1.1x behind any other kernel.

Two events with nothing between them are still some 4 us apart, and a graph replay adds
about 7 us of markers of its own: more than a short kernel takes. Both are the same for any
kernel, so a timer measures them once, from launches of one and of nine tiny kernels, and
takes them off.
"""

from __future__ import annotations

import statistics

import torch

# Larger than the last-level cache, so every timed call starts cold.
_FLUSH_BYTES = 1 << 30
_TINY_COUNTS = (1, 9)
_TINY_ITERS = 80
# A kernel is never reported faster than this, whatever is taken off.
_LEAST_MS = 5e-4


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
        self._sum = torch.sum
        self._float32 = torch.float32
        self._empty = torch.empty
        self._int8 = torch.int8
        self._graph = torch.cuda.CUDAGraph
        self._capture = torch.cuda.graph
        self._median = statistics.median
        self._flushed = None
        self._fixed: dict[bool, float] = {}

    def fixed_ms(self, replay: bool) -> float:
        """What a span takes beside its kernels, with or without a graph around them."""
        if replay not in self._fixed:
            tiny = self._empty(64, dtype=self._int8, device=self._device)
            taken = []
            for count in _TINY_COUNTS:

                def call(count=count):
                    for _ in range(count):
                        self._zero(tiny)

                call()
                if replay:
                    self._sync(self._device)
                    graph = self._graph()
                    with self._capture(graph):
                        call()
                    call = graph.replay
                for _ in range(10):
                    self._span(call)
                taken.append(
                    self._median([self._span(call)[0] for _ in range(_TINY_ITERS)])
                )
            few, many = _TINY_COUNTS
            each = (taken[1] - taken[0]) / (many - few)
            self._fixed[replay] = max(0.0, taken[0] - few * each)
        return self._fixed[replay]

    def span(self, call, *, replay: bool = False):
        """One call's kernels on the GPU: ``(milliseconds, what the call returned)``."""
        fixed = self.fixed_ms(replay)
        elapsed, result = self._span(call)
        return max(_LEAST_MS, elapsed - fixed), result

    def _span(self, call):
        if self._flushed is None:
            self._flushed = self._zero(
                self._empty(_FLUSH_BYTES // 4, dtype=self._float32, device=self._device)
            )
            self._total = self._empty((), dtype=self._float32, device=self._device)
        start = self._event(enable_timing=True)
        end = self._event(enable_timing=True)
        self._sum(self._flushed, 0, out=self._total)
        self._record(start)
        result = call()
        self._record(end)
        self._finish(end)
        return float(self._elapsed(start, end)), result

    def measure(
        self, call, *, warmup: int, iters: int, replay: bool = False
    ) -> list[float]:
        """The GPU milliseconds of each of ``iters`` calls, after ``warmup`` untimed ones.
        ``replay``: the call replays a graph."""
        self.fixed_ms(replay)
        for _ in range(warmup):
            call()
        self._sync(self._device)
        return [self.span(call, replay=replay)[0] for _ in range(iters)]
