# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A host's AMD cards, read from a stand-in KFD and DRM tree."""

import os

import pytest

from kda import gpu_locks
from kda.harness import amd_gpu


def test_cards_are_the_gpu_nodes_in_topology_order(amd_host):
    # Twelve nodes: their numeric order (9, 10, 11) is not their names' (10, 11, 9).
    for _ in range(10):
        amd_host.add_card()
    cards = amd_gpu.cards()
    assert [card.index for card in cards] == list(range(10))
    assert [card.gpu_id for card in cards] == list(range(1000, 1010))
    last = cards[9]
    assert last.uuid == amd_host.uuid(9) == "GPU-000000000000ab09"
    assert last.pci_bus_id == "0001:0a:00.0"
    assert last.arch == "gfx950"
    assert list(last.device_nodes) == amd_host.device_nodes(9)


@pytest.mark.parametrize(
    ("version", "arch"),
    [
        (90402, "gfx942"),
        (90500, "gfx950"),
        (90010, "gfx90a"),
        (110001, "gfx1101"),
        (120500, "gfx1250"),
    ],
)
def test_arch_names(amd_host, version, arch):
    amd_host.add_card(version=version)
    assert amd_gpu.cards()[0].arch == arch


def test_visible_cards_keep_the_hosts_index(amd_host):
    for index in range(4):
        amd_host.add_card(opens=index in (1, 3))
    assert [card.index for card in amd_gpu.visible_cards()] == [1, 3]


def test_a_card_is_named_by_index_or_uuid(amd_host):
    for _ in range(2):
        amd_host.add_card()
    assert amd_gpu.card(1) == amd_gpu.card("1") == amd_gpu.card(amd_host.uuid(1))
    with pytest.raises(amd_gpu.AmdGpuError, match="no AMD GPU '2'"):
        amd_gpu.card(2)


def test_a_host_without_the_kfd_driver(tmp_path, monkeypatch):
    monkeypatch.setattr(amd_gpu, "KFD", tmp_path / "absent")
    with pytest.raises(amd_gpu.AmdGpuError, match="no KFD topology"):
        amd_gpu.cards()
    assert amd_gpu.query_gpu("0") == ("unknown", "unknown")


def test_compute_pids_are_a_cards_queues_and_large_allocations(amd_host):
    for _ in range(2):
        amd_host.add_card()
    amd_host.add_process(30, 0, queues=2)
    amd_host.add_process(20, 0, vram=amd_gpu.FOREIGN_VRAM_BYTES + 1)
    # HIP reserves this much on every card it sees, whichever one the process uses.
    amd_host.add_process(40, 0, vram=amd_gpu.FOREIGN_VRAM_BYTES)
    amd_host.add_process(50, 1, queues=1)
    (amd_host.kfd / "proc/self").mkdir()
    assert amd_gpu.compute_pids(0) == [20, 30]
    assert amd_gpu.compute_pids(amd_host.uuid(1)) == [50]
    assert gpu_locks.foreign_pids(0) == [20, 30]


def test_a_job_is_not_foreign_to_its_own_container(amd_host):
    amd_host.add_card()
    amd_host.add_process(os.getpid(), 0, queues=1)
    with open("/proc/self/cgroup", encoding="utf-8") as cgroup:
        own = cgroup.read().strip()
    assert gpu_locks.foreign_pids(0, "another-container") == [os.getpid()]
    assert gpu_locks.foreign_pids(0, own) == []


def test_device_state_is_read_from_sysfs(amd_host):
    amd_host.add_card(
        product_name="AMD Instinct MI355X\n",
        mem_info_vram_used="4096\n",
        gpu_busy_percent="37\n",
        pp_dpm_sclk="0: 200Mhz\n1: 1450Mhz *\n2: 2400Mhz\n",
        pp_dpm_mclk="0: 900Mhz\n",
    )
    power = amd_host.drm / "renderD128/device/hwmon/hwmon3"
    power.mkdir(parents=True)
    (power / "power1_cap").write_text("1400000000\n")
    assert amd_gpu.product_name(0) == "AMD Instinct MI355X"
    assert amd_gpu.memory_and_load(0) == (4096, 37)
    assert amd_gpu.clocks_mhz(0) == (1450, 2400)
    assert amd_gpu.clocks_mhz(0, "mclk") == (None, 900)
    assert amd_gpu.power_cap_mw(0) == 1_400_000

    silent = amd_host.add_card()
    assert amd_gpu.product_name(silent) == "AMD gfx950"
    assert amd_gpu.memory_and_load(silent) == (0, 0)
    assert amd_gpu.clocks_mhz(silent) == (None, None)
    assert amd_gpu.power_cap_mw(silent) is None


def test_hip_version():
    text = "HIP version: 7.2.26015-fc0010cf6a\nAMD clang version 20.0.0git\n"
    assert amd_gpu.hip_version(text) == "7.2"
    assert amd_gpu.hip_version("") == "unknown"
