# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import pytest

from kda.judge.gpu_lease import NoGpuAvailable, exclusive_gpus


def _occ(foreign_on):
    return lambda gpu: [999] if gpu in foreign_on else []


def test_lease_skips_foreign_and_takes_clean(tmp_path):
    # GPU 0 has a foreign process; 1 is clean.
    with exclusive_gpus(
        gpu_indices=[0, 1, 2], lock_dir=tmp_path, occupancy=_occ({0})
    ) as gpu:
        assert gpu == [1]


def test_concurrent_lease_does_not_share_a_card(tmp_path):
    occ = _occ({0})
    with exclusive_gpus(gpu_indices=[0, 1, 2], lock_dir=tmp_path, occupancy=occ) as g1:
        assert g1 == [1]
        # a second lease must skip the held card (1) and take the next clean one (2)
        with exclusive_gpus(
            gpu_indices=[0, 1, 2], lock_dir=tmp_path, occupancy=occ
        ) as g2:
            assert g2 == [2]


def test_no_gpu_available_when_all_busy(tmp_path):
    with (
        pytest.raises(NoGpuAvailable),
        exclusive_gpus(gpu_indices=[0, 1], lock_dir=tmp_path, occupancy=lambda g: [1]),
    ):
        pass


def test_lease_waits_for_busy_gpu(tmp_path, monkeypatch):
    busy = True

    def occupancy(_gpu):
        return [1] if busy else []

    def release_gpu(_seconds):
        nonlocal busy
        busy = False

    monkeypatch.setattr("kda.judge.gpu_lease.time.sleep", release_gpu)
    with exclusive_gpus(
        gpu_indices=[0],
        lock_dir=tmp_path,
        occupancy=occupancy,
        wait_timeout_s=1.0,
    ) as gpu:
        assert gpu == [0]


def test_lock_released_after_block(tmp_path):
    occ = _occ(set())
    with exclusive_gpus(gpu_indices=[0], lock_dir=tmp_path, occupancy=occ) as g:
        assert g == [0]
    # after the block the lock is free again, so the same card leases
    with exclusive_gpus(gpu_indices=[0], lock_dir=tmp_path, occupancy=occ) as g:
        assert g == [0]


def test_raising_occupancy_does_not_leak_lock(tmp_path):
    def boom(gpu):
        raise RuntimeError("probe boom")

    with (
        pytest.raises(RuntimeError),
        exclusive_gpus(gpu_indices=[0], lock_dir=tmp_path, occupancy=boom),
    ):
        pass
    # the lock must have been released, so a clean lease on the same card succeeds
    with exclusive_gpus(
        gpu_indices=[0], lock_dir=tmp_path, occupancy=lambda g: []
    ) as g:
        assert g == [0]


@pytest.mark.parametrize("count", [2, 4])
def test_group_lease_holds_all_cards_and_releases_on_error(tmp_path, count):
    from kda.gpu_locks import is_card_locked_elsewhere

    with (
        pytest.raises(RuntimeError, match="failed job"),
        exclusive_gpus(
            gpu_count=count,
            gpu_indices=range(count),
            lock_dir=tmp_path,
            occupancy=lambda g: [],
        ) as gpus,
    ):
        assert gpus == list(range(count))
        assert all(is_card_locked_elsewhere(gpu, tmp_path) for gpu in gpus)
        raise RuntimeError("failed job")
    assert all(not is_card_locked_elsewhere(gpu, tmp_path) for gpu in range(count))


def test_partial_group_is_released_before_waiting(tmp_path, monkeypatch):
    waited = []

    def sleep(_seconds):
        with exclusive_gpus(
            gpu_indices=[0], lock_dir=tmp_path, occupancy=lambda g: []
        ) as gpu:
            waited.extend(gpu)
        raise RuntimeError("stop waiting")

    monkeypatch.setattr("kda.judge.gpu_lease.time.sleep", sleep)
    with (
        pytest.raises(RuntimeError, match="stop waiting"),
        exclusive_gpus(
            gpu_count=2,
            gpu_indices=[0, 1],
            lock_dir=tmp_path,
            occupancy=_occ({1}),
            wait_timeout_s=1,
        ),
    ):
        pass
    assert waited == [0]


def test_concurrent_groups_never_overlap(tmp_path):
    kwargs = {
        "gpu_count": 2,
        "gpu_indices": range(4),
        "lock_dir": tmp_path,
        "occupancy": lambda g: [],
    }
    with exclusive_gpus(**kwargs) as first, exclusive_gpus(**kwargs) as second:
        assert set(first).isdisjoint(second)
        with pytest.raises(NoGpuAvailable), exclusive_gpus(**kwargs):
            pass


def test_empty_visible_devices_never_expands_to_host_gpus(monkeypatch):
    from kda.judge.gpu_lease import visible_gpu_indices

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    assert visible_gpu_indices() == []


@pytest.fixture
def container(amd_host, monkeypatch):
    """A process holding cards 1 and 3 of a host's four."""
    for name in ("CUDA_VISIBLE_DEVICES", "SLURM_JOB_ID"):
        monkeypatch.delenv(name, raising=False)
    for index in range(4):
        amd_host.add_card(opens=index in (1, 3))
    return amd_host


def test_a_process_leases_the_cards_it_can_open(container, monkeypatch):
    from kda.judge.gpu_lease import visible_gpu_indices

    assert visible_gpu_indices() == [1, 3]
    # HIP numbers the cards of this process from 0; a UUID names one wherever it is.
    for visible, cards in (
        ("1", [3]),
        ("1,0", [3, 1]),
        (container.uuid(3), [3]),
        (container.uuid(2), []),  # another's card
        ("2", []),
    ):
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", visible)
        assert visible_gpu_indices() == cards, visible


def test_a_job_is_told_its_cards_as_hip_numbers_them(container):
    from kda.judge import gpu_lease

    assert gpu_lease.cuda_visible_devices([3, 1]) == "1,0"
    assert gpu_lease.gpu_uuids([3, 1]) == [container.uuid(3), container.uuid(1)]


def test_a_slurm_job_never_leases_a_named_card_outside_its_allocation(
    container, monkeypatch, tmp_path
):
    monkeypatch.setenv("SLURM_JOB_ID", "123")
    lease = {"lock_dir": tmp_path, "occupancy": _occ(set())}
    with exclusive_gpus(gpu_indices=[0, 3], **lease) as gpus:
        assert gpus == [3]
    with pytest.raises(NoGpuAvailable), exclusive_gpus(gpu_indices=[0], **lease):
        pass


def test_a_host_without_the_kfd_driver_has_no_gpu(monkeypatch, tmp_path):
    from kda.harness import amd_gpu
    from kda.judge import gpu_lease

    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(amd_gpu, "KFD", tmp_path / "absent")
    assert gpu_lease.visible_gpu_indices() == []
    assert gpu_lease.cuda_visible_devices([2]) == "2"
