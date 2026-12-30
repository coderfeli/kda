# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Candidate execution has a single run entry point."""

from __future__ import annotations

import importlib.util
import sys
from collections import namedtuple
from types import ModuleType, SimpleNamespace

import pytest

from kda.resources import harness_root


def _load_worker(monkeypatch):
    torch = ModuleType("torch")
    torch.__path__ = []  # a package, so the worker's submodule imports resolve
    torch.Tensor = type("Tensor", (), {})
    torch.strided = object()
    torch.no_grad = lambda: None
    torch.device = lambda text: text
    torch.cuda = SimpleNamespace()
    # Bound as the worker is imported; a test that allocates says how.
    torch.empty_strided = lambda *args, **like: torch.allocate(*args, **like)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(
        sys.modules, "torch.multiprocessing", ModuleType("torch.multiprocessing")
    )
    path = harness_root() / "candidate_worker.py"
    spec = importlib.util.spec_from_file_location("_test_candidate_worker", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_run_is_the_only_entry(monkeypatch):
    worker = _load_worker(monkeypatch)

    def run(x):
        return x + 1

    assert worker._candidate_run(SimpleNamespace(run=run)) is run
    with pytest.raises(TypeError, match="run"):
        worker._candidate_run(SimpleNamespace(run=42))


@pytest.mark.parametrize("name", ["prepare", "prepare_benchmark"])
@pytest.mark.parametrize("binding", [None, lambda: None])
def test_worker_rejects_other_entry_points(monkeypatch, name, binding):
    worker = _load_worker(monkeypatch)
    module = SimpleNamespace(run=lambda x: x, **{name: binding})
    with pytest.raises(TypeError, match="run"):
        worker._candidate_run(module)


def test_gdn_passes_the_actual_maximum_for_each_layout(monkeypatch):
    torch = pytest.importorskip("torch")
    from kda.tasks import resolve_task

    root = resolve_task("gdn_prefill").task_dir
    spec = importlib.util.spec_from_file_location("_gdn_inputs", root / "eval.py")
    task = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(task)
    monkeypatch.setattr(task, "_entry_seed", lambda _entry: 1)

    def load(offsets, device):
        assert device.type == "cpu"
        return torch.tensor(offsets, dtype=torch.int64)

    monkeypatch.setattr(task, "load_safetensor", load)
    entry = {"axes": {"total_seq_len": 6, "num_seqs": 2}}
    for offsets, expected in [([0, 3, 6], 3), ([0, 5, 6], 5)]:
        entry["raw"] = {"inputs": {"cu_seqlens": offsets, "scale": {"value": 0.5}}}
        args = task.make_inputs(entry, torch.device("cpu"))
        assert args[8].tolist() == offsets
        assert args[9:] == [0.5, expected]
        assert type(args[10]) is int
    args = task.make_inputs(
        {"axes": {"total_seq_len": 7, "num_seqs": 3}, "raw": None}, torch.device("cpu")
    )
    assert args[8].tolist() == [0, 3, 5, 7]
    assert args[-1] == 3


def test_dsa_uses_the_longest_valid_row_not_the_padded_width(monkeypatch):
    torch = pytest.importorskip("torch")
    from kda.tasks import resolve_task

    root = resolve_task("dsa_attention").task_dir
    spec = importlib.util.spec_from_file_location("_dsa_inputs", root / "eval.py")
    task = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(task)
    monkeypatch.setattr(task, "seed_for_entry", lambda *_: 1)
    indices = torch.tensor([[3, -1, -1, -1], [4, 1, -1, -1]], dtype=torch.int32)
    monkeypatch.setattr(task, "load_safetensor", lambda *args: indices)
    entry = {
        "axes": {"num_tokens": 2, "num_pages": 1},
        "raw": {"inputs": {"sparse_indices": {}, "sm_scale": {"value": 0.5}}},
    }
    args = task.make_inputs(entry, torch.device("cpu"))
    assert torch.equal(args[4], indices)
    assert args[5:] == [0.5, 2]
    assert type(args[6]) is int
    synthetic = task.make_inputs({**entry, "raw": None}, torch.device("cpu"))
    assert synthetic[6] == synthetic[4].shape[-1] == 2048


def test_batch_discloses_sample_only_after_timing_and_counts_all_calls(monkeypatch):
    worker = _load_worker(monkeypatch)
    sent = []
    warmup = 2
    count = warmup + 3

    def messages():
        for i in range(count):
            k = i - warmup
            step = {"call_index": i, "timed_index": k if k >= 0 else None}
            yield dict(status="need_input", **step)
            yield dict(status="iteration_complete", call_wall_ms=2.0, **step)
        assert len(sent) == count
        assert all(set(msg) == {"request_id", "call_index", "args"} for msg in sent)
        yield dict(status="timed_batch", measured_ms=[1.0, 1.0, 10.0], call_count=count)
        assert sent[-1] == {"request_id": 1, "index": 1}
        yield dict(status="ok", output="checked")

    stream = messages()
    client = SimpleNamespace(
        _assert_no_child_processes=lambda: None,
        _send=lambda *a, **kw: 1,
        _receive=lambda request: next(stream),
        _connection=SimpleNamespace(send=sent.append),
        _load_output=lambda request, data: data,
    )
    result = worker.CandidateWorker.time_batch(
        client,
        lambda i, k: ((i,), k),
        warmup=warmup,
        iters=3,
        capture_index=1,
    )
    assert result[:2] == (4.0, "rocm-event")
    assert result[3:5] == ("checked", 1)


def test_the_worker_runs_on_its_own_copies_of_the_shared_inputs(monkeypatch):
    worker = _load_worker(monkeypatch)

    class Tensor(worker.torch.Tensor):
        dtype = "float32"

        def __init__(self, size, stride, dtype="float32", device="cuda:0"):
            self._size, self._stride, self.device = size, stride, device
            self.is_cuda = device != "cpu"
            self.source = None

        def size(self):
            return self._size

        def stride(self):
            return self._stride

        def copy_(self, source):
            self.source = source
            return self

        def clone(self):
            return Tensor((), ()).copy_(self)

    worker.torch.allocate = Tensor
    monkeypatch.setattr(worker.rocm_timer, "torch", worker.torch)
    Pair = namedtuple("Pair", "a b")
    shared = Tensor((2, 3), (1, 2))  # a transposed layout
    broadcast = Tensor((4, 3), (0, 1))
    host = Tensor((2,), (1,), device="cpu")

    copied = worker.rocm_timer.own_copy(([shared, 7], {"k": Pair(broadcast, host)}))

    ([own, number], named) = copied
    assert type(copied) is tuple and type(named["k"]) is Pair and number == 7
    assert own is not shared and own.source is shared
    assert (own.size(), own.stride()) == ((2, 3), (1, 2))
    assert named["k"].a is not broadcast and named["k"].a.source is broadcast
    assert named["k"].b is host  # not shared memory of a card


@pytest.mark.parametrize(
    ("allowed", "landlock", "fenced"),
    [("1", False, False), ("1", True, True), ("", False, True)],
)
def test_a_candidate_is_unfenced_only_on_request_and_without_landlock(
    monkeypatch, tmp_path, capsys, allowed, landlock, fenced
):
    worker = _load_worker(monkeypatch)
    for name in ("HOME", "TMPDIR", "XDG_CACHE_HOME"):
        monkeypatch.setenv(name, str(tmp_path))  # _confine points them at its scratch
    monkeypatch.setenv("KDA_ALLOW_UNFENCED", allowed)
    monkeypatch.setattr(worker.tempfile, "tempdir", None)
    monkeypatch.setattr(sys, "path", list(sys.path))
    listdir = worker.os.listdir
    monkeypatch.setattr(
        worker.os,
        "listdir",
        lambda path=".": ["1"] if path == "/proc/self/task" else listdir(path),
    )
    drawn = []
    monkeypatch.setattr(worker.fence, "available", lambda: landlock)
    monkeypatch.setattr(worker.fence, "confine", lambda **paths: drawn.append(paths))
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    worker._confine(tmp_path / "submission/kernel.py", scratch)

    assert len(drawn) == fenced
    assert ("runs unfenced" in capsys.readouterr().err) is not fenced
