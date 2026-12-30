# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What the ROCm timer takes off and reports, on a card with a clock of its own."""

from __future__ import annotations

import contextlib
import importlib.util
import sys
from types import ModuleType, SimpleNamespace

import pytest

from kda.resources import harness_root

# Milliseconds: between two events, for a graph replay's markers, for a tiny kernel, for a flush.
EVENT, REPLAY, TINY, FLUSH = 0.004, 0.007, 0.001, 5.0


class Card:
    def __init__(self) -> None:
        self.now = 0.0
        self.capturing: list[float] | None = None
        self.flushes = self.dirtied = 0

    def run(self, ms: float) -> None:
        if self.capturing is None:
            self.now += ms
        else:
            self.capturing.append(ms)


@pytest.fixture
def card():
    return Card()


@pytest.fixture
def rocm_timer(monkeypatch, card):
    class Tensor:
        def __init__(self, size):
            self.size = size

        def zero_(self):
            card.dirtied += self.size > 1024
            card.run(TINY)
            return self

    def read(tensor, dim, *, out):
        card.flushes += 1
        card.run(FLUSH)

    class Event:
        def __init__(self, enable_timing):
            assert enable_timing

        def record(self):
            card.now += EVENT
            self.at = card.now

        def synchronize(self):
            pass

        def elapsed_time(self, end):
            return end.at - self.at

    class Graph:
        def replay(self):
            card.now += REPLAY + sum(self.kernels)

    @contextlib.contextmanager
    def capture(graph):
        card.capturing = graph.kernels = []
        yield
        card.capturing = None

    torch = ModuleType("torch")
    torch.__version__ = "2.9.1"
    torch.version = SimpleNamespace(hip="7.2")
    torch.int8 = "int8"
    torch.Tensor = Tensor
    torch.float32 = "float32"
    torch.sum = read
    torch.empty = lambda size, dtype, device: Tensor(size)
    torch.cuda = SimpleNamespace(
        Event=Event, CUDAGraph=Graph, graph=capture, synchronize=lambda device: None
    )
    monkeypatch.setitem(sys.modules, "torch", torch)
    spec = importlib.util.spec_from_file_location(
        "_test_rocm_timer", harness_root() / "rocm_timer.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("replay", "fixed"), [(False, EVENT), (True, EVENT + REPLAY)])
def test_the_events_and_the_graphs_own_time_is_taken_off(
    rocm_timer, card, replay, fixed
):
    timer = rocm_timer.GpuTimer("cuda:0")
    assert timer.fixed_ms(replay) == pytest.approx(fixed)
    # It is measured once.
    now = card.now
    timer.fixed_ms(replay)
    assert card.now == now

    def call():
        card.now += 0.25 + (REPLAY if replay else 0)
        return "out"

    flushes = card.flushes
    assert timer.span(call, replay=replay) == (pytest.approx(0.25), "out")
    assert card.flushes == flushes + 1  # the call started cold
    # The caches were filled by reading: a call would be charged for writing back dirty lines.
    assert card.dirtied == 1  # as the timer was set up


def test_a_call_is_never_reported_faster_than_the_floor(rocm_timer):
    timer = rocm_timer.GpuTimer("cuda:0")
    assert timer.span(lambda: None)[0] == rocm_timer._LEAST_MS > 0


def test_measure_times_each_call_after_the_warmup(rocm_timer, card):
    timer = rocm_timer.GpuTimer("cuda:0")
    costs = iter([9.0, 9.0, 1.0, 2.0, 3.0])
    values = timer.measure(lambda: card.run(next(costs)), warmup=2, iters=3)
    assert values == pytest.approx([1.0, 2.0, 3.0])


def test_only_a_rocm_build_of_pytorch_has_the_timer(rocm_timer):
    assert rocm_timer.require_rocm_timer() == "7.2"
    assert rocm_timer.timer_version() == "torch 2.9.1 (hip 7.2)"
    rocm_timer.torch.version.hip = None
    with pytest.raises(RuntimeError, match="fallback is forbidden"):
        rocm_timer.require_rocm_timer()
