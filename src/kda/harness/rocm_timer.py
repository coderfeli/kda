# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""GPU-side kernel timing for ROCm, replacing the upstream NVIDIA CUPTI timer.

Each timed call is bracketed by a pair of torch.cuda.Event timestamps, which are
recorded on the GPU clock (not host wall clock), after an L2 flush through a
large buffer write so cold-cache numbers stay comparable. The keyword arguments
match FlashInfer's ``bench_gpu_time_with_cupti`` so call sites only swap the
timer.
"""

from __future__ import annotations

import importlib.metadata
import torch

TIMER_NAME = "rocm-event"
_FLUSH_BYTES = 256 * 1024 * 1024
_flush_buffers: dict = {}


def toolkit_version() -> str:
    try:
        return importlib.metadata.version("torch")
    except importlib.metadata.PackageNotFoundError:
        return "missing"


def timer_version() -> str:
    return f"torch {torch.__version__} (hip {torch.version.hip or 'missing'})"


def require_rocm_timer() -> str:
    """Fail on a non-ROCm torch build: the timer must be GPU-side and ROCm-native."""
    hip = getattr(torch.version, "hip", None)
    if not hip:
        raise RuntimeError(
            "ROCm PyTorch build is required (torch.version.hip is empty); "
            "timer fallback is forbidden"
        )
    return str(hip)


def _flush_l2(device_index: int) -> None:
    buf = _flush_buffers.get(device_index)
    if buf is None:
        buf = torch.empty(_FLUSH_BYTES, dtype=torch.int8, device=f"cuda:{device_index}")
        _flush_buffers[device_index] = buf
    buf.zero_()


def bench_gpu_time(
    fn,
    *,
    dry_run_iters: int = 0,
    repeat_iters: int = 1,
    input_args=(),
    cold_l2_cache: bool = True,
    use_cuda_graph: bool = False,
):
    """Return ``repeat_iters`` per-call GPU times in milliseconds."""
    args = tuple(input_args)
    call = (lambda: fn(*args)) if args else (lambda: fn())
    for _ in range(max(0, int(dry_run_iters))):
        call()
    torch.cuda.synchronize()
    graph = None
    if use_cuda_graph:
        graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(graph):
            call()
        torch.cuda.synchronize()
    start = torch.cuda.Event(enable_timing=True)
    end = torch.cuda.Event(enable_timing=True)
    index = torch.cuda.current_device()
    times = []
    for _ in range(int(repeat_iters)):
        if cold_l2_cache:
            _flush_l2(index)
        start.record()
        if graph is not None:
            graph.replay()
        else:
            call()
        end.record()
        end.synchronize()
        times.append(float(start.elapsed_time(end)))
    return times
