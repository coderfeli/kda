# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Select local kernel skills and mount each experiment's copies read-only."""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import NamedTuple


class GpuTarget(NamedTuple):
    capability: str
    arch: str
    hardware_skill: str


# --gpu describes the worker, which may be remote from the launcher.
GPU_TARGETS = {
    "mi300x": GpuTarget("gfx942", "gfx942", "cdna3-isa"),
    "mi325x": GpuTarget("gfx942", "gfx942", "cdna3-isa"),
    "mi350x": GpuTarget("gfx950", "gfx950", "cdna4-isa"),
    "mi355x": GpuTarget("gfx950", "gfx950", "cdna4-isa"),
    "mi400": GpuTarget("gfx1250", "gfx1250", "cdna5-isa"),
    "mi455x": GpuTarget("gfx1250", "gfx1250", "cdna5-isa"),
}

# Keys are directory names under skills/. Values go into the cell's AGENTS.md.
SKILLS = {
    "cdna3-isa": "Check CDNA3 (MI300/MI325) limits, LDS/AGPR/VGPR usage and synchronization.",
    "cdna4-isa": "Check CDNA4 (MI350/MI355) limits, LDS/AGPR/VGPR usage and synchronization.",
    "cdna5-isa": "Check CDNA5 (MI400/MI455) limits, LDS/AGPR/VGPR usage and synchronization.",
    "flydsl-kernel-authoring": "Write, build and test FlyDSL kernels (Python DSL lowering to HIP/LLVM) on CDNA.",
    "flydsl-tile-programming": "Tile-programming model of FlyDSL: layouts, thread mapping, async copies and pipelining.",
    "debug-flydsl-kernel": "Debug failing or wrong-answer FlyDSL kernels: IR dumps, compilation errors, runtime faults.",
    "kernel-trace-analysis": "Read kernel traces (rocprof/ATT) to find stalls, gaps and hot instructions.",
    "lds-optimization": "Reduce LDS traffic, bank conflicts and LDS footprint in CDNA kernels.",
    "prefetch-data-load": "Software prefetching for global loads in CDNA kernels.",
    "gemm-optimization": "Optimize GEMM-family kernels on CDNA (tiling, MFMA scheduling, epilogue).",
    "oob-detection": "Detect and verify out-of-bounds accesses in kernels.",
    "kernel-code-cleanup": "Clean up kernel code while keeping performance.",
    "kernel-profiling": (
        "Plan the pipeline, measure the critical path and analyze rocprofv3 / "
        "rocprof-compute reports. Profile a separate probe because the benchmark "
        "already uses the GPU-side event timer."
    ),
}

# Codex also discovers .agents/skills. Mounting there would list each skill twice.
SKILL_DESTINATIONS = (".claude/skills", ".codex/skills", ".kimi-code/skills")
_IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", "*.pyc", ".pytest_cache", ".ruff_cache"
)


def default_skills(gpu: str) -> tuple[str, str]:
    return GPU_TARGETS[gpu].hardware_skill, "kernel-profiling", "flydsl-kernel-authoring"


def _usage(name: str) -> str:
    if name not in SKILLS:
        raise ValueError(f"unknown skill: {name}")
    return SKILLS[name]


def parse_skills(names: str) -> tuple[str, ...]:
    """An explicit list replaces the defaults. An empty list disables skills."""
    wanted = tuple(dict.fromkeys(n.strip() for n in names.split(",") if n.strip()))
    for name in wanted:
        _usage(name)
    hardware = {target.hardware_skill for target in GPU_TARGETS.values()}
    if len(hardware.intersection(wanted)) > 1:
        raise ValueError("choose one hardware skill per cell")
    return wanted


def agents_section(names: Iterable[str]) -> str:
    lines = [f"- `{name}` — {_usage(name)}\n" for name in names]
    return "\n## Skills\n\n" + "".join(lines) if lines else ""


def skill_dir(root: Path, name: str) -> Path:
    _usage(name)
    path = root / name
    if not (path / "SKILL.md").is_file():
        raise FileNotFoundError(f"skill has no SKILL.md: {path}")
    return path


def snapshot_skills(source: Path, root: Path, names: Iterable[str]) -> None:
    """Copy a skill on its first use. Later seeds share the experiment's snapshot."""
    for name in names:
        if (root / name).exists():
            skill_dir(root, name)
        else:
            shutil.copytree(skill_dir(source, name), root / name, ignore=_IGNORE)


def stage_skills(work_dir: Path, skills: Iterable[Path]) -> None:
    """For manual workspaces, copy skill directories instead of using bind mounts."""
    for skill in skills:
        if not (skill / "SKILL.md").is_file():
            raise FileNotFoundError(f"skill has no SKILL.md: {skill}")
        for destination in SKILL_DESTINATIONS:
            shutil.copytree(
                skill,
                work_dir / destination / skill.name,
                ignore=_IGNORE,
                dirs_exist_ok=True,
            )


def skill_mounts(
    root: Path, names: Iterable[str], repo: PurePosixPath
) -> list[tuple[Path, PurePosixPath]]:
    """(host directory, path in the container) for each skill at each agent's destination."""
    mounts = []
    for name in names:
        skill = skill_dir(root, name)
        mounts += [
            (skill, repo / destination / name) for destination in SKILL_DESTINATIONS
        ]
    return mounts


def prepare_mountpoints(repo: Path, names: Iterable[str]) -> None:
    """Create the empty mountpoints in a cell's repo and keep them out of its git status.

    Docker would otherwise create missing mountpoints itself, as root on a rootful daemon.
    """
    lines = [
        f"/{destination}/{name}/"
        for name in names
        for destination in SKILL_DESTINATIONS
    ]
    for line in lines:
        (repo / line.strip("/")).mkdir(parents=True, exist_ok=True)
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    have = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    new = [line for line in lines if line not in have.splitlines()]
    if new:
        sep = "" if not have or have.endswith("\n") else "\n"
        exclude.write_text(have + sep + "\n".join(new) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="KDA agent skills")
    sub = parser.add_subparsers(dest="cmd", required=True)
    volumes = sub.add_parser("volumes", help="print the docker -v arguments for skills")
    volumes.add_argument("skills", help="comma-separated skill names")
    volumes.add_argument(
        "--root", type=Path, required=True, help="the experiment skill snapshots"
    )
    volumes.add_argument(
        "--repo", default="/workspace/repo", help="the repo in the container"
    )
    args = parser.parse_args(argv)
    try:
        mounts = skill_mounts(
            args.root, parse_skills(args.skills), PurePosixPath(args.repo)
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"kda.skills: {exc}", file=sys.stderr)
        return 1
    for host, container in mounts:
        print(f"-v\n{host}:{container}:ro")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
