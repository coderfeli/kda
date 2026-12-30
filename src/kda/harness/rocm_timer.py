# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""GPU-side kernel timing for ROCm, in place of the upstream CUPTI timer.

Timed work sits between two HIP events, whose timestamps the GPU's command processor takes.
The events alone would also count the host's time to launch: an idle queue runs the first
event at once and then waits for the kernel. So a pass over a large buffer, long enough to
cover a launch, is queued first, and the host queues both events and the work behind it. The
first event then fires as the pass ends, with the kernel already waiting.

What a kernel finds in the caches, and leaves there, decides more than its own code does:

- behind a pass that writes, it pays for writing that pass's lines back. A kernel with plain
  stores took twice as long and one with streaming stores did not: a 1.9x speedup that was
  1.1x behind any other kernel. So the pass reads;
- timed alone, a kernel that leaves its output in the caches ends early and the next one pays.
  Plain stores beat streaming ones by 5%, which back-to-back launches did not show.

So a scored graph holds several launches, each on inputs and outputs of its own that together
overflow the caches, and is replayed twice within a span: every launch but the first follows
one of its own kind, as in a model. :func:`launches_for` says how many.

Two events with nothing between them are still some 4 us apart, and a graph replay adds about
7 us of markers of its own. Both are the same for any kernel: a timer measures them once, with
tiny kernels, and takes them off.
"""

from __future__ import annotations

import statistics

import torch

# The pass ahead of a span: larger than the last-level cache.
_FLUSH_BYTES = 1 << 30
# What the launches of a graph read together, at least: three times the last-level cache.
_GRAPH_BYTES = 3 << 28
_LEAST_LAUNCHES, _MOST_LAUNCHES = 3, 16
REPLAYS = 2  # of the graph within a span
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


def own_copy(value):
    """``value`` with every CUDA tensor in memory of its own, laid out as it came.

    The conductor's inputs reach a candidate as IPC mappings, whose lifetime ROCm does not
    always keep (see ``HSA_ENABLE_IPC_MODE_LEGACY`` in bench_common). A captured graph reads its
    inputs for as long as it is replayed, so it reads copies, and no mapping outlives its
    request."""
    if isinstance(value, torch.Tensor):
        if not value.is_cuda:
            return value
        if 0 in value.stride():
            return value.clone()
        return torch.empty_strided(
            value.size(), value.stride(), dtype=value.dtype, device=value.device
        ).copy_(value)
    if isinstance(value, dict):
        return {key: own_copy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = [own_copy(item) for item in value]
        return getattr(type(value), "_make", type(value))(items)
    return value


def _tensor_bytes(value) -> int:
    if isinstance(value, torch.Tensor):
        return value.numel() * value.element_size()
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, (list, tuple)):
        return 0
    return sum(map(_tensor_bytes, value))


def launches_for(args) -> int:
    """How many launches on copies of ``args`` a scored graph holds."""
    each = max(1, _tensor_bytes(args))
    return min(_MOST_LAUNCHES, max(_LEAST_LAUNCHES, -(-_GRAPH_BYTES // each)))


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

    def replays(self, run, argument_sets):
        """A call that replays, :data:`REPLAYS` times, a graph of ``run`` on each of the sets."""
        self._sync(self._device)
        graph = self._graph()
        with self._capture(graph):
            # Held until the capture ends, so that no launch writes into another's output.
            outputs = [run(*args) for args in argument_sets]
        replay = graph.replay

        def call(kept=(outputs, argument_sets)):
            for _ in range(REPLAYS):
                replay()

        return call

    def fixed_ms(self, replay: bool) -> float:
        """What a span takes beside its kernels: a call's, or ``REPLAYS`` replays of a graph."""
        if replay not in self._fixed:
            tiny = self._empty(64, dtype=self._int8, device=self._device)
            taken = []
            for count in _TINY_COUNTS:

                def call(count=count):
                    for _ in range(count):
                        self._zero(tiny)

                call()
                if replay:
                    call = self.replays(call, [()])
                for _ in range(10):
                    self._span(call)
                taken.append(
                    self._median([self._span(call)[0] for _ in range(_TINY_ITERS)])
                )
            few, many = _TINY_COUNTS
            each = (taken[1] - taken[0]) / (many - few)
            self._fixed[replay] = max(0.0, taken[0] - few * each)
        return self._fixed[replay]

    def span(self, call):
        """One eager call's kernels on the GPU: ``(milliseconds, what the call returned)``."""
        fixed = self.fixed_ms(False)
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
        self, call, *, warmup: int, iters: int, launches: int | None = None
    ) -> list[float]:
        """The GPU milliseconds of a launch, from each of ``iters`` spans after ``warmup``
        untimed ones. ``launches``: ``call`` is one of :meth:`replays`, whose graph holds so
        many; ``None`` for an eager call."""
        fixed = self.fixed_ms(launches is not None)
        each = 1 if launches is None else launches * REPLAYS
        for _ in range(warmup):
            call()
        self._sync(self._device)
        return [
            max(_LEAST_MS, (self._span(call)[0] - fixed) / each) for _ in range(iters)
        ]
