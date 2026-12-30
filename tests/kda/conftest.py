# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

import pytest

from kda.harness import amd_gpu


class AmdHost:
    """A host's KFD and DRM trees, holding two CPUs and the cards a test adds."""

    def __init__(self, root: Path) -> None:
        self.kfd, self.drm, self.dri = root / "kfd", root / "drm", root / "dri"
        self.kfd_device = self.dri / "kfd"
        for path in (self.kfd / "proc", self.drm, self.dri):
            path.mkdir(parents=True)
        self.kfd_device.touch()
        self._nodes = 0
        for _ in range(2):
            self._node(0, "simd_count 0\n")

    def _node(self, gpu_id: int, properties: str) -> None:
        node = self.kfd / "topology/nodes" / str(self._nodes)
        node.mkdir(parents=True)
        (node / "gpu_id").write_text(f"{gpu_id}\n")
        (node / "properties").write_text(properties)
        self._nodes += 1

    def add_card(
        self, *, version: int = 90500, opens: bool = True, **device: str
    ) -> int:
        """Add one card and return its index. ``opens``: this process holds its render node.
        ``device``: files of its sysfs device directory."""
        index = self._nodes - 2
        self._node(
            1000 + index,
            f"drm_render_minor {128 + index}\ngfx_target_version {version}\n"
            f"location_id {(index + 1) << 8}\ndomain 1\nunique_id {0xAB00 + index}\n",
        )
        if opens:
            self.render_node(index).touch()
        files = self.drm / f"renderD{128 + index}/device"
        files.mkdir(parents=True)
        for name, text in device.items():
            (files / name).write_text(text)
        return index

    def render_node(self, index: int) -> Path:
        return self.dri / f"renderD{128 + index}"

    def device_nodes(self, *cards: int) -> list[str]:
        """What a container holding these cards, and no other, is given."""
        return [str(self.kfd_device), *(str(self.render_node(card)) for card in cards)]

    @staticmethod
    def uuid(index: int) -> str:
        return f"GPU-{0xAB00 + index:016x}"

    def add_process(self, pid: int, card: int, *, vram: int = 0, queues: int = 0):
        process = self.kfd / "proc" / str(pid)
        (process / "queues").mkdir(parents=True)
        (process / f"vram_{1000 + card}").write_text(f"{vram}\n")
        for queue in range(queues):
            (process / "queues" / str(queue)).mkdir()
            (process / "queues" / str(queue) / "gpuid").write_text(f"{1000 + card}\n")


@pytest.fixture
def amd_host(tmp_path_factory, monkeypatch) -> AmdHost:
    """The host kda sees, in place of the one the tests run on."""
    host = AmdHost(tmp_path_factory.mktemp("amd-host"))
    monkeypatch.setattr(amd_gpu, "KFD", host.kfd)
    monkeypatch.setattr(amd_gpu, "DRM", host.drm)
    monkeypatch.setattr(amd_gpu, "DRI", host.dri)
    monkeypatch.setattr(amd_gpu, "KFD_DEVICE", host.kfd_device)
    return host
