# SPDX-License-Identifier: Apache-2.0

"""ROCm hardware probes shared by the AMD backends (rocm-smi, hipcc, perf levels)."""

from __future__ import annotations

import json
import re
import subprocess

QUERY_TIMEOUT_S = 30

_HIP_RELEASE_RE = re.compile(r"HIP version:\s*([0-9]+\.[0-9]+)")
_MHZ_RE = re.compile(r"([0-9]+)\s*MHz", re.IGNORECASE)


def _run(cmd: list[str], env: dict[str, str] | None = None):
    try:
        return subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=QUERY_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _smi_json(args: list[str], env: dict[str, str] | None = None) -> dict:
    proc = _run(["rocm-smi", *args, "--json"], env=env)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _cards(data: dict) -> list[tuple[str, dict]]:
    return [
        (key, value)
        for key, value in data.items()
        if isinstance(value, dict) and key.lower() not in ("system", "summary")
    ]


def _card(data: dict, gpu: str | None) -> dict:
    cards = _cards(data)
    if not cards:
        return {}
    if gpu is None or not str(gpu).strip():
        return cards[0][1]
    token = str(gpu).strip()
    for key, value in cards:
        if key == token or key.endswith(token) or key.endswith(f"card{token}"):
            return value
    return cards[0][1]


def _first_field(card: dict, names: tuple[str, ...]) -> str:
    lowered = {str(k).lower(): v for k, v in card.items()}
    for name in names:
        value = lowered.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def gpu_indices(env: dict[str, str] | None = None) -> list[str]:
    """Every GPU index rocm-smi lists on this host."""
    proc = _run(["rocm-smi", "--showid"], env=env)
    if proc is None or proc.returncode != 0:
        return []
    found = re.findall(r"\bcard(\d+)\b", proc.stdout)
    return list(dict.fromkeys(found))


def query_gpu(gpu: str | None = "0", env: dict[str, str] | None = None) -> tuple[str, str]:
    """``(model, driver version)`` of one card, ``"unknown"`` where rocm-smi is silent."""
    data = _smi_json(["--showproductname", "--showdriverversion"], env)
    card = _card(data, gpu if gpu not in (None, "") else "0")
    model = _first_field(card, ("Card series", "Card model", "Card SKU", "card series"))
    driver = _first_field(card, ("Driver version", "driver version"))
    return model or "unknown", driver or "unknown"


def compiler_version(env: dict[str, str] | None = None) -> str:
    """HIP toolchain release (``hipcc --version``), ``"unknown"`` when absent."""
    proc = _run(["hipcc", "--version"], env=env)
    if proc is not None and proc.returncode == 0:
        match = _HIP_RELEASE_RE.search(proc.stdout)
        if match:
            return match.group(1)
    return "unknown"


def gpu_pids(gpu: str | None = None, env: dict[str, str] | None = None) -> list[str]:
    """PIDs rocm-smi reports on a card (empty when it cannot tell)."""
    args = ["--showpids"]
    if gpu not in (None, ""):
        args = ["-d", str(gpu), "--showpids"]
    data = _smi_json(args, env)
    card = _card(data, gpu)
    pids: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).strip().upper() in ("PID", "PIDS") or str(key).strip().isdigit():
                    if isinstance(value, dict):
                        for pid in value.keys():
                            if str(pid).strip().isdigit():
                                pids.append(str(pid).strip())
                    elif str(value).strip().isdigit():
                        pids.append(str(value).strip())
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(card)
    return list(dict.fromkeys(pids))


def perf_level(gpu: int | str, level: str) -> subprocess.CompletedProcess[str]:
    """Set card ``gpu``'s performance level (``high`` / ``auto``) through rocm-smi."""
    import os

    sudo: list[str] = []
    geteuid = getattr(os, "geteuid", None)
    if geteuid is not None and geteuid() != 0:
        sudo = ["sudo", "-n"]
    return subprocess.run(
        [*sudo, "rocm-smi", "-d", str(gpu), "--setperflevel", level],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def current_sclk_mhz(gpu: int | str) -> int | None:
    proc = _run(["rocm-smi", "-d", str(gpu), "--showclocks"])
    if proc is None or proc.returncode != 0:
        return None
    match = _MHZ_RE.search(proc.stdout)
    return int(match.group(1)) if match else None
