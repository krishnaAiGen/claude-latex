from __future__ import annotations

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # ── identity / auth ──────────────────────────────────────────────────────
    # Shared secret the backend presents on every call. The orchestrator holds
    # Docker access, so this is the single most sensitive credential in the
    # system after the DB password — it must be long and environment-supplied.
    orchestrator_token: str = ""
    # Per-sandbox supervisor tokens are derived from this with HMAC, so the
    # orchestrator never has to persist one secret per container.
    sandbox_token_secret: str = ""

    host: str = "0.0.0.0"
    port: int = 8900

    # ── docker ───────────────────────────────────────────────────────────────
    docker_socket: str = "/var/run/docker.sock"
    sandbox_image: str = "sagittra-sandbox:dev"
    # gVisor. Absent on macOS/Docker Desktop, so local dev leaves this empty and
    # falls back to runc; production sets it to "runsc".
    sandbox_runtime: str = ""
    sandbox_network: str = "sagittra-sandboxes"
    container_prefix: str = "sbx"
    # How the orchestrator reaches a sandbox.
    #
    #   "network"   — dial the container's IP on the shared sandbox network.
    #                 Nothing is published to the host. This is the production
    #                 setting and it requires the orchestrator to run as a
    #                 container attached to `sandbox_network`.
    #   "published" — publish the sandbox's ports to ephemeral 127.0.0.1 ports
    #                 and dial those. Needed for local dev on macOS, where
    #                 Docker Desktop gives the host no route to container IPs.
    #                 Loopback-only, but any process on the host can then reach
    #                 a sandbox, so do not use it on a shared machine.
    connect_mode: str = "network"

    # Give every sandbox a network of its own with no route anywhere: not the
    # internet, not the host, not the LAN. The only neighbours are this service
    # and the container named in `gate_container`, which decides what may pass.
    # For computers where harden-sandbox-host.sh cannot be used (see local/).
    isolate_networks: bool = False
    gate_container: str = ""
    # Name the gate answers to inside each sandbox network.
    gate_alias: str = "gate"
    # HTTP proxy handed to sandboxes, e.g. http://gate:8902. Empty = direct.
    sandbox_proxy_url: str = ""

    # ── resource caps (per sandbox) ──────────────────────────────────────────
    sandbox_memory_mb: int = 2048
    sandbox_cpus: float = 1.5
    sandbox_pids_limit: int = 512
    sandbox_tmpfs_mb: int = 512
    # Ceiling on simultaneously *running* sandboxes on this host. Sizing is
    # driven by this number, not by how many users exist.
    max_running_sandboxes: int = 24

    # ── lifecycle ────────────────────────────────────────────────────────────
    idle_timeout_seconds: int = 1800        # stop + snapshot after 30m quiet
    reaper_interval_seconds: int = 60
    start_timeout_seconds: int = 120        # wait for opencode + supervisor ready
    snapshot_interval_seconds: int = 600    # periodic snapshot of live sandboxes

    # ── workspace persistence ────────────────────────────────────────────────
    # S3 is durable storage; a named Docker volume is the fast local cache. Same
    # split the LaTeX side already uses (S3 source of truth, local cache dir).
    s3_bucket: str = ""
    s3_prefix: str = "code-workspaces"
    # Keep snapshots in this folder instead of S3.
    snapshot_dir: str = ""
    aws_region: str = "us-east-1"
    # Cap on what we will pull back out of a sandbox — stops a runaway build
    # from trying to push a multi-GB node_modules tree into S3.
    max_snapshot_mb: int = 512

    # ── LLM gateway ──────────────────────────────────────────────────────────
    # Where sandboxes send model traffic. NEVER the raw OpenRouter URL: that
    # would put the real key inside untrusted containers.
    llm_gateway_url: str = ""
    # Restart a running, idle sandbox once its gateway token is this old. Must
    # stay below the backend's SANDBOX_GATEWAY_TOKEN_TTL_SECONDS (6h): the gap
    # is the longest a single agent run can last.
    gateway_token_max_age_seconds: int = 14400

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
