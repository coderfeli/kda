# KDA on AMD GPUs

This branch runs KDA's agents, GPU jobs and judge on AMD Instinct cards with ROCm.
It was run end to end on MI355X (gfx950) and MI308X (gfx942): agents wrote FlyDSL and
HIP kernels, and the judge checked and timed them.

## Run a task

Tasks for ROCm list `flydsl`, `hip` or `triton` in `languages`. The
[Top-K example](../examples/custom_task_example/README.md) supports all three; its
`[runtime]` lines for `tilelang` and `tirx` name images this branch does not build.

```sh
export DOCKER_HOST=unix:///var/run/docker.sock   # or your rootless daemon
docker build -f runtimes/Dockerfile -t kda .
uv sync --locked

uv run python tools/judge_matrix.py run --out matrix-topk \
  --task ../my-tasks/score_topk_selector --language flydsl --gpu-indices 0

uv run python launcher/stage_cells.py experiments/topk s1 \
  ../my-tasks/score_topk_selector --language flydsl --gpu mi355x --gpus 0 --hours 2 \
  --agents '-a agent=claude/claude-opus-5-5:max'
bash launcher/cellctl.sh start "$(realpath experiments/topk/*/*/*/s1)"
```

`--gpus` takes KFD's order, which is HIP's; `rocm-smi` numbers cards by PCI address.
`python -c 'from kda.harness import amd_gpu; print(*amd_gpu.cards(), sep="\n")'` lists both.

### Agents through pi

`-a agent=pi/PROVIDER/MODEL:EFFORT` runs any OpenAI-compatible model that pi's
`models.json` declares. The launcher copies `~/.pi/agent/models.json` into the cell
(`KDA_PI_HOME` names another directory). Put a gateway's own root certificate beside it
as `ca.pem`.

## What differs from upstream

| Part | On ROCm |
| --- | --- |
| Finding and leasing cards | KFD and DRM sysfs. A card is busy when a process has a queue on it or over 256 MiB of its memory. |
| Containers | `/dev/kfd` and the leased cards' render nodes. Agents' jobs get no capability. |
| Timer | HIP events around two replays of a graph of 3 to 16 launches, each on inputs and outputs of its own, after a read of 1 GiB. What the events and the replays take by themselves is taken off. The score is the time of a launch among others of its kind, not of one alone behind a flush. |
| `--lock-clock` | Always refused with exit code 4. |
| Profiling | `gpu-run -- rocprofv3 ...` |
| Input sharing | `HSA_ENABLE_IPC_MODE_LEGACY=1`, and the candidate's process works on copies. ROCm 7.2's default IPC mode mixed up tensors of one allocation. |

A kernel measured against itself comes out within 1% on average over a task's workloads,
and within 3% on any one of them. Launches of a graph do not write the caches back between
them as separate eager launches do, so a gain from cache policy may hold only in a graph.

### Kernels without Landlock

The judge confines a candidate with Landlock (Linux 5.13 or newer, `landlock` in
`/sys/kernel/security/lsm`). Elsewhere it refuses to run. `KDA_ALLOW_UNFENCED=1` in the
launcher's environment lets candidates run unfenced, and each run warns that they could
read private checks: use it to try KDA out, not for scores that matter. Agents are
still fenced there, by bubblewrap.

## Not ported

- The baselines of the eight built-in tasks, which need FlashInfer, CUTLASS or FlashKDA.
- The Slurm and KCoral workers, and the SGLang, TileLang and TIRx images.
- The engine workflows and skills under `engine/`.
