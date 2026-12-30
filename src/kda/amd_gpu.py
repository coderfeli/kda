# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""This host's AMD compute cards, read from the KFD and DRM sysfs trees.

No ROCm tool or library is needed, so the broker and the judge (on the host) and the
harness (in a job's container) see the same facts. A card's index is its position among the
KFD topology's GPU nodes, which is the order HIP numbers devices in; ``rocm-smi`` numbers
them by PCI address, so the two can differ on the same host.

A container shows the whole host in ``/sys`` but holds only the render nodes it was given:
:func:`visible_cards` keeps those, in HIP's order.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

KFD = Path("/sys/class/kfd/kfd")
DRM = Path("/sys/class/drm")
DRI = Path("/dev/dri")
KFD_DEVICE = Path("/dev/kfd")
# HIP reserves a little memory on every visible card as it starts, whichever card a process
# then uses: only a queue on the card, or more memory than that, makes a process its user.
FOREIGN_VRAM_BYTES = 256 << 20


class AmdGpuError(RuntimeError):
    """The KFD driver is absent, or a card it was asked for is."""


@dataclass(frozen=True)
class Card:
    index: int
    gpu_id: int  # KFD's own number, which names the card in every per-process file
    render_minor: int
    pci_bus_id: str
    uuid: str  # as ROCR_VISIBLE_DEVICES and rocminfo spell it: GPU-<16 hex digits>
    arch: str

    @property
    def render_node(self) -> Path:
        return DRI / f"renderD{self.render_minor}"

    @property
    def device_nodes(self) -> tuple[str, str]:
        """What a container needs to run on this card and on no other."""
        return str(KFD_DEVICE), str(self.render_node)


def _properties(path: Path) -> dict[str, int]:
    values = {}
    for line in path.read_text().splitlines():
        name, _, value = line.partition(" ")
        if value.strip().isdigit():
            values[name] = int(value)
    return values


def _arch(version: int) -> str:
    """90402 is gfx942 and 90010 is gfx90a: decimal major and minor, a hex stepping."""
    return f"gfx{version // 10000}{version // 100 % 100}{version % 100:x}"


def cards() -> list[Card]:
    """Every card of the host, in HIP's order."""
    try:
        nodes = sorted(
            (KFD / "topology/nodes").iterdir(), key=lambda node: int(node.name)
        )
    except OSError as exc:
        raise AmdGpuError(f"no KFD topology on this host: {exc}") from exc
    found: list[Card] = []
    for node in nodes:
        try:
            gpu_id = int((node / "gpu_id").read_text())
            if gpu_id == 0:  # a CPU
                continue
            said = _properties(node / "properties")
        except PermissionError:
            continue  # a card outside this process's device cgroup
        location = said.get("location_id", 0)
        found.append(
            Card(
                index=len(found),
                gpu_id=gpu_id,
                render_minor=said.get("drm_render_minor", 0),
                pci_bus_id=(
                    f"{said.get('domain', 0):04x}:{location >> 8 & 0xFF:02x}:"
                    f"{location >> 3 & 0x1F:02x}.{location & 7}"
                ),
                uuid=f"GPU-{said.get('unique_id', 0):016x}",
                arch=_arch(said.get("gfx_target_version", 0)),
            )
        )
    return found


def visible_cards() -> list[Card]:
    """The cards this process can open: all on a host, the leased ones in a container."""
    return [card for card in cards() if card.render_node.exists()]


def card(token: int | str) -> Card:
    """The host's card with this index or UUID.

    Raises:
      AmdGpuError: there is no such card.
    """
    text = str(token).strip()
    for one in cards():
        if text in (str(one.index), one.uuid):
            return one
    raise AmdGpuError(f"no AMD GPU {text!r} on this host")


def _read_int(path: Path) -> int:
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return 0


def compute_pids(token: int | str) -> list[int]:
    """The host PIDs of the processes using a card: a queue on it, or memory of their own."""
    gpu_id = card(token).gpu_id
    try:
        processes = [one for one in (KFD / "proc").iterdir() if one.name.isdigit()]
    except OSError:
        return []
    using = []
    for process in processes:
        vram = _read_int(process / f"vram_{gpu_id}")
        try:
            queues = list((process / "queues").iterdir())
        except OSError:
            queues = []
        if vram > FOREIGN_VRAM_BYTES or any(
            _read_int(queue / "gpuid") == gpu_id for queue in queues
        ):
            using.append(int(process.name))
    return sorted(using)


def driver_version() -> str:
    for path in ("/sys/module/amdgpu/version", "/proc/sys/kernel/osrelease"):
        try:
            return Path(path).read_text().strip()
        except OSError:
            continue
    return "unknown"


def _device_file(one: Card, name: str) -> str:
    try:
        return (DRM / f"renderD{one.render_minor}/device/{name}").read_text().strip()
    except OSError:
        return ""


def product_name(token: int | str) -> str:
    one = card(token)
    return _device_file(one, "product_name") or f"AMD {one.arch}"


def memory_and_load(token: int | str) -> tuple[int, int]:
    """``(bytes of memory in use, percent busy)`` of a card."""
    one = card(token)
    used = _device_file(one, "mem_info_vram_used")
    busy = _device_file(one, "gpu_busy_percent")
    return (
        int(used) if used.isdigit() else 0,
        int(busy) if busy.isdigit() else 0,
    )


def clocks_mhz(token: int | str, domain: str = "sclk") -> tuple[int | None, int | None]:
    """``(current, highest)`` of a card's ``sclk`` or ``mclk``; ``None`` where unknown."""
    current = highest = None
    for line in _device_file(card(token), f"pp_dpm_{domain}").splitlines():
        digits = "".join(c for c in line.partition(":")[2] if c.isdigit())
        if not digits:
            continue
        highest = max(highest or 0, int(digits))
        if line.rstrip().endswith("*"):
            current = int(digits)
    return current, highest


def power_cap_mw(token: int | str) -> int | None:
    root = DRM / f"renderD{card(token).render_minor}/device/hwmon"
    for path in sorted(root.glob("hwmon*/power1_cap")):
        if microwatts := _read_int(path):
            return microwatts // 1000
    return None


def query_gpu(token: int | str | None = "0") -> tuple[str, str]:
    """``(model, driver version)`` of a card, ``"unknown"`` where the host does not say."""
    try:
        return product_name(token or "0"), driver_version()
    except AmdGpuError:
        return "unknown", "unknown"


def hip_version(text: str) -> str:
    """``MAJOR.MINOR`` out of what ``hipcc --version`` prints."""
    match = re.search(r"HIP version:\s*([0-9]+\.[0-9]+)", text)
    return match.group(1) if match else "unknown"


def compiler_version(env: Mapping[str, str] | None = None) -> str:
    """The HIP release of the ``hipcc`` on ``env``'s PATH, ``"unknown"`` without one."""
    try:
        done = subprocess.run(
            ["hipcc", "--version"],
            env=None if env is None else dict(env),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return hip_version(done.stdout)


def device_groups(nodes: Iterable[str]) -> list[int]:
    """The groups owning device nodes, which a container's user must join to open them."""
    return sorted({os.stat(node).st_gid for node in nodes} - {0})
