# Sandbox base image for code mode.
#
# One container per (user, project). Runs `opencode serve` on loopback plus a
# small supervisor API that the orchestrator on the host talks to. Nothing in
# here is trusted: the agent writes and executes arbitrary user code, so the
# image carries no credentials and the container is started with a hardened
# runtime profile (see app/services/sandbox/docker_runtime.py).
FROM node:22-bookworm-slim

ARG OPENCODE_VERSION=latest

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_NO_CACHE_DIR=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      git \
      ripgrep \
      python3 \
      python3-pip \
      python3-venv \
      build-essential \
      procps \
      less \
      unzip \
    && rm -rf /var/lib/apt/lists/*

# Data and plotting, used by the LaTeX editor's run_python and by code mode.
RUN pip install numpy pandas scipy matplotlib seaborn openpyxl

# opencode ships prebuilt binaries per-platform via npm.
RUN npm install -g "opencode-ai@${OPENCODE_VERSION}" \
    && npm cache clean --force \
    && opencode --version

# The supervisor is a tiny stdlib-only HTTP server; no pip deps so the image
# stays reproducible and offline-buildable after the base layers are cached.
COPY supervisor.py /opt/sandbox/supervisor.py
COPY entrypoint.sh /opt/sandbox/entrypoint.sh
RUN chmod +x /opt/sandbox/entrypoint.sh

# Unprivileged runtime user. uid 10001 is arbitrary but fixed so host-side
# bind-mounted workspaces have stable ownership.
RUN useradd --uid 10001 --create-home --shell /bin/bash sandbox \
    && mkdir -p /workspace /home/sandbox/.local/share/opencode \
    && chown -R sandbox:sandbox /workspace /home/sandbox

USER sandbox
WORKDIR /workspace

ENV HOME=/home/sandbox \
    SANDBOX_WORKSPACE=/workspace \
    OPENCODE_PORT=4096 \
    SUPERVISOR_PORT=8080

EXPOSE 8080 4096

ENTRYPOINT ["/opt/sandbox/entrypoint.sh"]
