# syntax=docker/dockerfile:1
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

# The ROCm image of KDA: PyTorch, Triton, FlyDSL, hipcc and rocprofv3, plus Humanize and
# the agent CLIs. Build once from the repository root:
#   docker build -f runtimes/Dockerfile -t kda .
ARG BASE_IMAGE=rocm/pytorch:rocm7.2.4_ubuntu24.04_py3.12_pytorch_release_2.10.0
FROM ghcr.io/astral-sh/uv:0.11.19@sha256:b46b03ddfcfbf8f547af7e9eaefdf8a39c8cebcba7c98858d3162bd28cf536f6 AS uv

FROM ${BASE_IMAGE} AS humanize
COPY --from=uv /uv /usr/local/bin/
ENV UV_PYTHON_INSTALL_DIR=/opt/humanize/python UV_PROJECT_ENVIRONMENT=/opt/humanize/venv
RUN uv python install --no-bin 3.13.13
WORKDIR /build
COPY pyproject.toml uv.lock ./
COPY launcher/humanize.rev /opt/humanize/revision
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --only-group host --python 3.13.13 \
    && /opt/humanize/venv/bin/python -c 'from importlib.metadata import version; from pathlib import Path; assert version("hmz") == Path("/opt/humanize/revision").read_text().strip()'
COPY launcher/launch.py /opt/humanize/venv/lib/python3.13/site-packages/kda_fence.py
RUN echo 'import kda_fence' > /opt/humanize/venv/lib/python3.13/site-packages/kda_fence.pth \
    && /opt/humanize/venv/bin/python -P -c 'from hmz.runtime.flowing import harnessing; assert harnessing.fenced.tightened'

FROM ${BASE_IMAGE} AS toolchain
COPY --from=uv /uv /uvx /usr/local/bin/
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       bubblewrap ca-certificates curl git gnupg jq unzip xz-utils \
    && rm -rf /var/lib/apt/lists/*

# The base image's own environment holds the ROCm builds of PyTorch and Triton. KDA names it
# by the path its executors use.
ARG FLYDSL=0.6.1
RUN /opt/venv/bin/python -m pip install --no-cache-dir \
       "flydsl==${FLYDSL}" "safetensors>=0.4" einops ninja "pyyaml>=6.0" \
    && mkdir -p /opt/kda \
    && ln -s /opt/venv /opt/kda/.venv \
    && /opt/kda/.venv/bin/python -c 'import torch, triton, flydsl.expr, safetensors; assert torch.version.hip'
ENV UV_PROJECT_ENVIRONMENT=/opt/kda/.venv ROCM_PATH=/opt/rocm

ENTRYPOINT []
CMD ["/bin/bash"]

# The same image runs the agent, jobs and judge in separate containers.
FROM toolchain AS kda
ARG CLAUDE_CODE
ARG CODEX
ARG PI
ENV IS_SANDBOX=1 DISABLE_AUTOUPDATER=1
RUN --mount=type=cache,target=/root/.npm \
    --mount=type=bind,source=launcher/install-clis.sh,target=/tmp/install-clis.sh \
    sh /tmp/install-clis.sh

# Humanize has its own Python 3.13 interpreter. The GPU interpreter stays on 3.12.
COPY --from=humanize /opt/humanize /opt/humanize
RUN ln -s /opt/humanize/venv/bin/hmz /usr/local/bin/hmz && hmz --version
COPY src/kda/resources/gpu-run /usr/local/bin/gpu-run
RUN chmod 0755 /usr/local/bin/gpu-run

ENTRYPOINT []
CMD ["/bin/bash"]
