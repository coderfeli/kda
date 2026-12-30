# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""What a cell's container mounts, held against what its fenced agent may touch.

No container is started: ``cellctl.sh`` runs against a stand-in ``docker`` that records its
arguments, and the fence is the one ``launch.py`` draws, as paths.
"""

from __future__ import annotations

import importlib.util
import itertools
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parents[2]
GPU_UUID = "GPU-000000000000ab00"
JUDGE_ROOTS = ("/judge", "/opt/kda-source")


def _load(name: str):
    path = ROOT / "launcher" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_isolation_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _script(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class _Cell:
    """A staged cell, and a cellctl whose docker and GPU are stand-ins."""

    def __init__(
        self,
        tmp_path: Path,
        monkeypatch,
        backend: str,
        agents: str | None = None,
        rootless: bool = False,
        landlock: bool = True,
    ) -> None:
        stage = _load("stage_cells")
        self.root = tmp_path / "experiment"
        argv = [str(self.root), "s1", "kda_forward", "--gpus", "0"]
        argv += ["--gpu", "mi355x", "--language", "cuda"]
        if agents is not None:
            argv += ["--agents", agents]
        assert stage.main([*argv, "--backend", backend]) == 0
        (self.dir,) = self.root.glob("*/*/*/s1")
        (self.judge,) = (self.root / ".judge/cells").iterdir()

        checkout = tmp_path / "checkout"
        self.checkout = checkout
        shutil.copytree(ROOT / "launcher", checkout / "launcher")
        for name in ("workflows", "runtimes", "src"):
            (checkout / name).symlink_to(ROOT / name)
        (checkout / "datasets").mkdir()
        # The preflight on stdin leases a GPU, and `-c` asks for one: of the stand-in host that
        # AMD_HOST names. All else is the real package.
        self.amd_host = tmp_path / "amd-host"
        self.render_node = self.amd_host / "dri/renderD128"
        node = self.amd_host / "kfd/topology/nodes/1"
        node.mkdir(parents=True)
        (node / "gpu_id").write_text("1000\n")
        (node / "properties").write_text(
            f"drm_render_minor 128\nunique_id {0xAB00}\ngfx_target_version 90500\n"
        )
        self.render_node.parent.mkdir()
        self.render_node.touch()
        prelude = (
            "import pathlib; from kda.harness import amd_gpu; "
            f"root = pathlib.Path({str(self.amd_host)!r}); "
            'amd_gpu.KFD, amd_gpu.DRI = root / "kfd", root / "dri"'
        )
        _script(
            checkout / ".venv/bin/python",
            f"""#!/bin/bash
if [[ "$1" == - ]]; then touch "$4" "$4.lock"; exit; fi
export PYTHONPATH={ROOT / "src"}
if [[ "$1" == -c ]]; then
  code={shlex.quote(prelude)}$'\\n'"$2"; shift 2
  exec {sys.executable} -c "$code" "$@"
fi
exec {sys.executable} "$@"
""",
        )
        self.argv_file = tmp_path / "docker-run"
        _script(
            tmp_path / "bin/docker",
            "#!/bin/bash\n"
            f'case "$1" in\n'
            f'  run) printf "%s\\0" "$@" > {self.argv_file}; echo cid\n'
            f'    echo "agent running" > {self.dir}/.runs/dedicated-status ;;\n'
            "  inspect) echo true ;;\n"
            + ("  info) echo '[\"name=rootless\"]' ;;\n" if rootless else "")
            + "esac\n",
        )
        # Whether this kernel has Landlock is the test's to say.
        _script(
            tmp_path / "bin/grep",
            "#!/bin/bash\n"
            f'[[ "$*" == *security/lsm* ]] && exit {0 if landlock else 1}\n'
            f'exec {shutil.which("grep")} "$@"\n',
        )
        self.cellctl = checkout / "launcher/cellctl.sh"
        self.env = {
            **os.environ,
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "DOCKER_HOST": "unix:///test/docker.sock",
        }

    def run_cellctl(self, command: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.cellctl), command, str(self.dir), *args],
            env=self.env,
            check=False,
            capture_output=True,
            text=True,
        )

    def docker_run(self) -> list[str]:
        """The arguments of the last ``docker run``."""
        return self.argv_file.read_text().split("\0")[:-1]

    def control(self, command: str, *args: str) -> list[str]:
        """Run one cellctl command; the arguments of the ``docker run`` it made."""
        done = self.run_cellctl(command, *args)
        assert done.returncode == 0, done.stderr
        return self.docker_run()


def _mounts(argv: list[str]) -> list[tuple[str, str, str]]:
    """(host path, container path, mode) of every ``-v``."""
    found = []
    for flag, value in itertools.pairwise(argv):
        if flag == "-v":
            source, target, *mode = value.split(":")
            found.append((source, target, mode[0] if mode else "rw"))
    return found


def _options(argv: list[str], flag: str) -> list[str]:
    return [value for name, value in itertools.pairwise(argv) if name == flag]


@pytest.fixture
def dedicated(tmp_path, monkeypatch):
    cell = _Cell(tmp_path, monkeypatch, "dedicated")
    try:
        cell.run = cell.control("start")
        yield cell
    finally:
        cell.control("stop")  # its stopper would sleep for the cell's whole duration


def test_only_selected_skills_are_mounted_read_only(dedicated):
    mounts = {
        (target, mode)
        for _, target, mode in _mounts(dedicated.run)
        if target.startswith("/workspace/repo/") and "/skills/" in target
    }
    assert mounts == {
        (f"/workspace/repo/{cli}/skills/{name}", "ro")
        for cli in (".claude", ".codex", ".kimi-code")
        for name in ("cdna4-isa", "kernel-profiling", "flydsl-kernel-authoring")
    }


def _agent_fence(monkeypatch, targets: list[str]):
    """The fence of an agent turn in a dedicated container with these mounts."""
    flows = pytest.importorskip("hmz.flows")
    harnessing = pytest.importorskip("hmz.runtime.flowing.harnessing")
    # What humanize draws for an offline flow's agent, before launch.py tightens it.
    drawn = harnessing.fenced(
        flows.Permission(network=False),
        workdir="/workspace/repo",
        home="/workspace",
        profile=None,
        environ={},
    )
    top = {"bin", "dev", "etc", "lib", "opt", "proc", "run", "sys", "tmp", "usr", "var"}
    listing = {
        "/": sorted(top | {target.split("/")[1] for target in targets}),
        "/opt": ["hooks", "humanize", "kda", "kda-source", "uv-python"],
    }
    with monkeypatch.context() as container:
        container.setattr(os, "listdir", lambda path: listing[str(path)])
        container.setattr(os.path, "isdir", lambda path: path == "/opt/kda-source")
        container.setattr(os.path, "exists", lambda path: True)
        launch = _load("launch")
        return launch.tightened(drawn, "/workspace")


def test_everything_of_a_dedicated_judge_is_mounted_where_its_agent_cannot_reach(
    dedicated, monkeypatch
):
    mounts = _mounts(dedicated.run)
    fence = _agent_fence(monkeypatch, [target for _source, target, _mode in mounts])
    transport = dedicated.judge.resolve() / "transport"
    agents_own = {}
    judges = set()
    for source, target, mode in mounts:
        if Path(source).is_relative_to(transport):
            agents_own[target] = mode
        elif source.startswith(str(dedicated.root / ".judge")) or target.startswith(
            JUDGE_ROOTS
        ):
            judges.add(target)
            assert target.startswith(JUDGE_ROOTS), (source, target)
            assert not fence.allows(target), target
            assert not fence.allows(target, write=True), target
    assert {
        "/judge/cell",
        "/judge/ledger.csv",
        "/judge/per_workload",
        "/judge/accuracy",
    } <= judges
    assert "/opt/kda-source/task/kda_forward" in judges
    # Its own transport: submissions to write, results to read.
    assert agents_own == {
        "/workspace/repo/.runs/judge/submissions": "rw",
        "/workspace/repo/.runs/judge/results": "ro",
    }

    entry = dedicated.run[
        dedicated.run.index("/opt/kda-source/launcher/dedicated.py") :
    ]
    assert entry[entry.index("--ledger") + 1] == "/judge/ledger.csv"
    assert entry[entry.index("--per-workload-dir") + 1] == "/judge/per_workload"
    # The datasets keep their host path, which the workspace links to, and are readable.
    (datasets,) = [t for s, t, _m in mounts if s == t]
    assert datasets.endswith("/datasets")


def test_a_dedicated_agent_can_read_datasets_wherever_the_host_keeps_them(monkeypatch):
    for target in ("/example/home/kda/datasets", "/data/kda/datasets", "/mnt/datasets"):
        fence = _agent_fence(monkeypatch, ["/judge/cell", target])
        assert fence.allows(target)
        assert not fence.allows(target, write=True)
        assert not fence.allows("/judge/cell/work/.snapshot-x/digest/task/holdout.py")


def test_the_dedicated_judge_keeps_everything_it_writes_out_of_its_agents_reach(
    monkeypatch, tmp_path
):
    fence = _agent_fence(monkeypatch, ["/judge/cell"])
    dedicated = _load("dedicated")
    task = ROOT / "tasks/mlsys27/kda_forward"
    (tmp_path / ".runs").mkdir()
    given = {}

    class Built(Exception):
        pass

    def build(**kwargs):
        given.update(kwargs)
        raise Built

    def container_path(raw):
        path = Path(raw)
        if path.is_relative_to("/workspace"):
            return tmp_path / path.relative_to("/workspace")
        return path

    monkeypatch.setattr(dedicated, "Path", container_path)
    monkeypatch.setattr(dedicated, "require_idle_gpu", lambda uuid: None)
    monkeypatch.setattr(dedicated, "build_native_server", build)
    with pytest.raises(Built):
        dedicated.run(
            SimpleNamespace(
                gpu=GPU_UUID,
                task=None,
                task_dir=task,
                ledger=Path("/judge/ledger.csv"),
                per_workload_dir=Path("/judge/per_workload"),
                command=["--", "true"],
            )
        )
    for name in (
        "submissions_dir",
        "results_dir",
        "work_root",
        "ledger",
        "per_workload_dir",
    ):
        assert not fence.allows(given[name]), name
        assert not fence.allows(given[name], write=True), name


def test_dedicated_agent_cannot_modify_the_bundled_runtime(monkeypatch):
    fence = _agent_fence(monkeypatch, ["/judge/cell"])
    assert not fence.allows("/opt/humanize/venv", write=True)


@pytest.mark.parametrize("rootless", [True, False])
def test_a_dedicated_cell_opens_its_one_card(tmp_path, monkeypatch, rootless):
    cell = _Cell(tmp_path, monkeypatch, "dedicated", rootless=rootless)
    try:
        argv = cell.control("start")
    finally:
        cell.control("stop")
    user = "0:0" if rootless else f"{os.getuid()}:{os.getgid()}"
    assert _options(argv, "--user") == [user]
    assert _options(argv, "--device") == ["/dev/kfd", str(cell.render_node)]
    # The groups of the device nodes, which the agent's user must be in to open them.
    group = cell.render_node.stat().st_gid
    assert group == 0 or str(group) in _options(argv, "--group-add")
    assert _options(argv, "--gpu") == [GPU_UUID]
    assert not {"--gpus", "--runtime", "--privileged"} & set(argv)


def test_a_dedicated_cell_whose_card_is_absent_does_not_start(tmp_path, monkeypatch):
    cell = _Cell(tmp_path, monkeypatch, "dedicated")
    shutil.rmtree(cell.amd_host / "kfd/topology/nodes/1")
    done = cell.run_cellctl("start")
    assert done.returncode != 0
    assert "cellctl: cannot resolve GPU 0" in done.stderr
    # Only the preflight container ran. It holds no GPU and sees no credentials.
    check = cell.docker_run()
    assert "--check-runtime" in check
    assert _options(check, "--runtime") == ["runc"]
    assert _options(check, "--network") == ["none"]
    assert "--gpus" not in check and "--device" not in check
    assert [target for _, target, _ in _mounts(check)] == ["/workspace/.boot"]


def test_a_broker_cell_agent_container_holds_no_gpu(tmp_path, monkeypatch):
    argv = _Cell(tmp_path, monkeypatch, "docker").control("exec", "true")
    assert _options(argv, "--runtime") == ["runc"]
    assert not {"--gpus", "--device", "--group-add", "--privileged"} & set(argv)
    assert not [a for a in argv if "/dev/kfd" in a or "/dev/dri" in a]


@pytest.mark.parametrize("landlock", [True, False])
def test_only_a_kernel_without_landlock_loosens_the_container_for_bubblewrap(
    tmp_path, monkeypatch, landlock
):
    cell = _Cell(tmp_path, monkeypatch, "docker", landlock=landlock)
    argv = cell.control("exec", "true")
    assert _options(argv, "--cap-add") == ["SYS_PTRACE"]
    assert _options(argv, "--security-opt") == (
        [] if landlock else ["seccomp=unconfined", "systempaths=unconfined"]
    )


def test_an_agent_only_reads_the_results_of_a_broker_cell(tmp_path, monkeypatch):
    cell = _Cell(tmp_path, monkeypatch, "docker")
    views = {
        target: mode
        for source, target, mode in _mounts(cell.control("exec", "true"))
        if Path(source).is_relative_to(cell.judge.resolve())
    }
    assert views == {
        "/workspace/repo/.runs/judge/submissions": "rw",
        "/workspace/repo/.runs/judge/results": "ro",
    }


def test_a_named_claude_account_mounts_its_provider_store(tmp_path, monkeypatch):
    cell = _Cell(
        tmp_path,
        monkeypatch,
        "docker",
        agents="-a agent=claude@acct1/claude-opus-5-5:max",
    )
    provider = cell.checkout / ".humanize/providers/claude/acct1"
    provider.mkdir(parents=True)

    argv = cell.control("exec", "true")
    assert (
        str(provider),
        "/workspace/.local/share/hmz/providers/claude/acct1",
        "rw",
    ) in _mounts(argv)


def test_an_unnamed_agy_role_mounts_only_the_hosts_agy_token(tmp_path, monkeypatch):
    cell = _Cell(
        tmp_path,
        monkeypatch,
        "docker",
        agents="-a agent=agy/gemini-4-carbon-high",
    )
    token = tmp_path / ".gemini/antigravity-cli/antigravity-oauth-token"
    token.parent.mkdir(parents=True)
    token.write_text("{}\n")

    argv = cell.control("exec", "true")
    gemini = [m for m in _mounts(argv) if "/.gemini" in m[1]]
    assert gemini == [
        (
            str(token),
            "/workspace/.gemini/antigravity-cli/antigravity-oauth-token",
            "rw",
        )
    ]


@pytest.mark.parametrize("ca", [True, False])
def test_a_pi_role_gets_a_copy_of_its_models_and_the_gateways_certificate(
    tmp_path, monkeypatch, ca
):
    cell = _Cell(
        tmp_path, monkeypatch, "docker", agents="-a agent=pi/gateway/some-model:high"
    )
    home = tmp_path / "pi-home"
    home.mkdir()
    (home / "models.json").write_text('{"providers": {}}\n')
    (home / "auth.json").write_text("{}\n")
    if ca:
        (home / "ca.pem").write_text("certificate\n")
    cell.env["KDA_PI_HOME"] = str(home)

    argv = cell.control("exec", "true")
    copy = cell.dir / ".pi/agent/models.json"
    assert copy.read_text() == (home / "models.json").read_text()
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    # Nothing of the account's directory is mounted but the certificate.
    mounted = [m for m in _mounts(argv) if Path(m[0]).is_relative_to(home)]
    trusted = "NODE_EXTRA_CA_CERTS=/etc/kda-pi-ca.pem" in _options(argv, "-e")
    assert trusted is ca
    assert mounted == (
        [(str(home / "ca.pem"), "/etc/kda-pi-ca.pem", "ro")] if ca else []
    )


def _hmzs_python(tmp_path: Path) -> Path:
    """The Python site directory installed by the image build."""
    site = tmp_path / "site-packages"
    site.mkdir()
    shutil.copy(ROOT / "launcher/launch.py", site / "kda_fence.py")
    (site / "kda_fence.pth").write_text("import kda_fence\n")
    return site


def test_every_process_of_hmzs_python_draws_the_tightened_fence(tmp_path):
    """Humanize draws an agent's fence in its daemon's processes, not in launch.py's."""
    pytest.importorskip("hmz.runtime.flowing.harnessing")
    probe = (
        "import site, sys\n"
        "site.addsitedir(sys.argv[1])\n"  # as the interpreter does its own site-packages
        "from hmz.flows import Permission\n"
        "from hmz.runtime.flowing import harnessing\n"
        "fence = harnessing.fenced(Permission(network=False), workdir=sys.argv[2],"
        " home=sys.argv[3], profile=None, environ={})\n"
        "print(harnessing.fenced.tightened, '/' in fence.read, sys.argv[3] in fence.read)\n"
    )
    home = tmp_path / "home"
    done = subprocess.run(
        [sys.executable, "-P", "-c", probe, str(_hmzs_python(tmp_path))]
        + [str(home / "repo"), str(home)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["True", "False", "False"]


def test_hmz_does_not_start_where_its_python_draws_humanizes_own_fence(tmp_path):
    pytest.importorskip("hmz")
    argv = tmp_path / "argv.json"
    argv.write_text('["--version"]')
    done = subprocess.run(
        [sys.executable, str(ROOT / "launcher/launch.py"), str(argv)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1
    assert "kda_fence" in done.stderr


def test_cell_checks_the_runtime_from_the_current_checkout(tmp_path, monkeypatch):
    cell = _Cell(tmp_path, monkeypatch, "docker")
    cell.control("exec", "true")
    assert (cell.dir / ".boot/humanize.rev").read_bytes() == (
        ROOT / "launcher/humanize.rev"
    ).read_bytes()


def test_invalid_runtime_stops_before_broker_and_judge(tmp_path, monkeypatch):
    cell = _Cell(tmp_path, monkeypatch, "docker")
    _script(tmp_path / "bin/docker", '#!/bin/bash\n[[ "$*" != *--check-runtime* ]]\n')
    result = subprocess.run(
        ["bash", str(cell.cellctl), "start", str(cell.dir)],
        env=cell.env,
        check=False,
        capture_output=True,
    )
    assert result.returncode != 0
    assert not (cell.dir / ".runs/broker.pid").exists()
    assert not (cell.judge / "judge.pid").exists()
