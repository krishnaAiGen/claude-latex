"""Container lifecycle for sandboxes, and the hardening profile they run under.

Everything a sandbox is allowed to do is decided here. The container runs
model-written code, so the posture is deny-by-default: no privileges, no
capabilities, bounded CPU/memory/pids, no published ports, and an isolated
network. Read `build_container_spec` as the security policy document it is.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import socket
import tarfile
import time
from dataclasses import dataclass

from app.config import settings
from app.docker_api import DockerClient, DockerError

LABEL_ROLE = "sagittra.role"
LABEL_USER = "sagittra.user_id"
LABEL_PROJECT = "sagittra.project_id"
LABEL_SANDBOX = "sagittra.sandbox_id"
LABEL_CREATED = "sagittra.created_at"

OPENCODE_PORT = 4096
SUPERVISOR_PORT = 8080
WORKSPACE_PATH = "/workspace"
HOME_PATH = "/home/sandbox"


class SandboxImageMissing(RuntimeError):
    """The sandbox image is not present on this host.

    A configuration problem, not a transient one — surfaced with its message so
    an operator reading the API response knows what to build, rather than the
    generic 500 a bare RuntimeError would produce.
    """


@dataclass
class SandboxHandle:
    sandbox_id: str
    container_id: str
    container_name: str
    user_id: str
    project_id: str
    opencode_endpoint: str | None = None
    supervisor_endpoint: str | None = None

    @property
    def opencode_url(self) -> str:
        return f"http://{self.opencode_endpoint}"

    @property
    def supervisor_url(self) -> str:
        return f"http://{self.supervisor_endpoint}"


def sandbox_id_for(user_id: str, project_id: str) -> str:
    """Stable id per (user, project) so reconnects find the same sandbox."""
    digest = hashlib.sha256(f"{user_id}:{project_id}".encode()).hexdigest()
    return digest[:24]


def container_name_for(sandbox_id: str) -> str:
    return f"{settings.container_prefix}-{sandbox_id}"


def workspace_volume_for(sandbox_id: str) -> str:
    return f"{settings.container_prefix}-ws-{sandbox_id}"


def state_volume_for(sandbox_id: str) -> str:
    return f"{settings.container_prefix}-home-{sandbox_id}"


def network_for(sandbox_id: str) -> str:
    if settings.isolate_networks:
        return f"{settings.container_prefix}-net-{sandbox_id}"
    return settings.sandbox_network


def derive_sandbox_token(sandbox_id: str) -> str:
    """Per-sandbox supervisor secret, derived rather than stored.

    HMAC of the sandbox id under a host secret means the orchestrator can
    recompute the token for any sandbox without a database, and a token leaked
    from one container is useless against another.
    """
    secret = (settings.sandbox_token_secret or settings.orchestrator_token or "dev-secret").encode()
    return hmac.new(secret, f"sandbox:{sandbox_id}".encode(), hashlib.sha256).hexdigest()


# Placeholder in `llm_gateway_url`, replaced with the sandbox bridge's gateway
# address — the host, as seen from inside a sandbox.
GATEWAY_HOST_PLACEHOLDER = "{host}"


def resolve_gateway_url(raw: str, gateway_host: str | None) -> str:
    """Expand `{host}` in the configured gateway URL.

    A sandbox sits on its own network and cannot resolve compose service names,
    so the gateway has to be addressed some other way. A public URL works only
    if the host's own traffic hairpins back to itself, which is infra-specific
    and silently wrong when it does not — it lands on whatever else answers
    that name. Addressing the bridge gateway keeps the call on the box.
    """
    if GATEWAY_HOST_PLACEHOLDER not in raw:
        return raw
    if not gateway_host:
        return ""
    return raw.replace(GATEWAY_HOST_PLACEHOLDER, gateway_host)


def build_opencode_config(
    sandbox_id: str,
    *,
    gateway_token: str | None,
    model: str | None,
    models: list[str] | None = None,
    gateway_host: str | None = None,
) -> dict:
    """The opencode config injected into the sandbox.

    Two things matter here. First, permissions are set to `ask` so every edit,
    shell command and network fetch raises a `permission.v2.asked` event the
    backend can surface as an approval card (autonomous mode auto-replies in the
    driver — the sandbox itself is never told to skip the gate). Second, model
    traffic is pointed at our gateway with a per-sandbox token, so the real
    OpenRouter key never enters an untrusted container.
    """
    config: dict = {
        "$schema": "https://opencode.ai/config.json",
        "permission": {
            "edit": "ask",
            "bash": "ask",
            "webfetch": "ask",
        },
        "autoupdate": False,
        "share": "disabled",
        # Telemetry/sharing off: sandbox contents are user code.
        "autoshare": False,
    }
    gateway_url = resolve_gateway_url(settings.llm_gateway_url, gateway_host)
    if gateway_url and gateway_token:
        # A custom openai-compatible provider must DECLARE its models.
        # opencode will not resolve a model ref against a provider that lists
        # none, so the run fails before it starts — with no error on the
        # session, which makes it look like the agent simply did nothing.
        # `tool_call` is the load-bearing flag: a coding agent that cannot call
        # tools can only talk.
        declared = {
            slug: {
                "id": slug,
                "name": slug.split("/")[-1],
                "tool_call": True,
                "reasoning": False,
                "attachment": False,
            }
            for slug in (models or ([model.partition("/")[2]] if model else []))
            if slug
        }
        config["provider"] = {
            "sagittra": {
                "name": "Sagittra Gateway",
                "npm": "@ai-sdk/openai-compatible",
                "options": {
                    "baseURL": gateway_url,
                    "apiKey": gateway_token,
                },
                "models": declared,
            }
        }
        # Only pin a model once the provider it names actually exists. Setting
        # it unconditionally would point opencode at a provider that was never
        # injected, and every prompt would fail to resolve a model.
        if model:
            config["model"] = model
    return config


def _config_tar(config: dict) -> bytes:
    """Tar carrying the opencode config, laid out relative to /home/sandbox."""
    payload = json.dumps(config, indent=2).encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        # Folders that are not listed are created as root, and then no other
        # program (matplotlib, pip) can keep its settings beside ours.
        for folder in (".config", ".config/opencode"):
            entry = tarfile.TarInfo(folder)
            entry.type, entry.mode, entry.uid, entry.gid = tarfile.DIRTYPE, 0o755, 10001, 10001
            entry.mtime = int(time.time())
            tar.addfile(entry)
        info = tarfile.TarInfo(".config/opencode/opencode.json")
        info.size = len(payload)
        info.mode = 0o600
        info.uid = 10001
        info.gid = 10001
        info.mtime = int(time.time())
        tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def build_container_spec(
    *,
    sandbox_id: str,
    user_id: str,
    project_id: str,
    image: str,
    env: dict[str, str],
) -> dict:
    """The hardening profile. Changes here change the blast radius."""
    mem_bytes = settings.sandbox_memory_mb * 1024 * 1024

    host_config: dict = {
        "Binds": [
            f"{workspace_volume_for(sandbox_id)}:{WORKSPACE_PATH}",
            f"{state_volume_for(sandbox_id)}:{HOME_PATH}",
        ],
        # ── privilege ────────────────────────────────────────────────────────
        "Privileged": False,
        # Drop every capability. A sandbox needs none of them: it compiles and
        # runs user code as an unprivileged uid and talks HTTP on loopback.
        "CapDrop": ["ALL"],
        "CapAdd": [],
        "SecurityOpt": [
            # Blocks setuid binaries from gaining privilege — defeats the
            # classic in-container escalation path even if one slips into an
            # image layer via a dependency.
            "no-new-privileges:true",
        ],
        # ── resources ────────────────────────────────────────────────────────
        "Memory": mem_bytes,
        # Equal to Memory = swap disabled. Without this a memory-capped
        # container silently swaps instead of being killed, and one runaway
        # build drags every other sandbox on the host down with it.
        "MemorySwap": mem_bytes,
        "NanoCpus": int(settings.sandbox_cpus * 1_000_000_000),
        "PidsLimit": settings.sandbox_pids_limit,
        "Ulimits": [
            {"Name": "nofile", "Soft": 4096, "Hard": 8192},
            # No core dumps: they are large, useless to us, and can contain
            # whatever secrets happened to be in the process's memory.
            {"Name": "core", "Soft": 0, "Hard": 0},
        ],
        # ── filesystem ───────────────────────────────────────────────────────
        "Tmpfs": {
            # `exec` is set EXPLICITLY because Docker defaults tmpfs mounts to
            # noexec, and that breaks real workloads: opencode's PTY dlopen()s a
            # native library it unpacks into /tmp (it fails with "failed to map
            # segment from shared object"), and pip/npm run build scripts from
            # a temp dir.
            #
            # It also buys nothing here. noexec on /tmp is a hardening measure
            # for systems that are not supposed to run arbitrary code; this
            # container exists to run arbitrary code, and /workspace is writable
            # and executable regardless. nosuid and nodev are kept — those do
            # still matter, since they block setuid and device-node tricks.
            "/tmp": f"rw,exec,nosuid,nodev,size={settings.sandbox_tmpfs_mb}m",
        },
        # ── network ──────────────────────────────────────────────────────────
        # In "network" mode nothing is published to the host at all; the only
        # way in is the orchestrator dialing the container IP on the private
        # sandbox network. "published" mode exists for macOS dev, where the
        # host has no route to container IPs — it binds ephemeral ports on
        # loopback only, never on a routable interface.
        "PortBindings": (
            {
                f"{OPENCODE_PORT}/tcp": [{"HostIp": "127.0.0.1", "HostPort": ""}],
                f"{SUPERVISOR_PORT}/tcp": [{"HostIp": "127.0.0.1", "HostPort": ""}],
            }
            if settings.connect_mode == "published"
            else {}
        ),
        "PublishAllPorts": False,
        "NetworkMode": network_for(sandbox_id),
        "ExtraHosts": [],
        # ── lifecycle ────────────────────────────────────────────────────────
        # Never auto-restart: a crash-looping sandbox should surface as an error
        # to the user, not silently churn and burn host CPU.
        "RestartPolicy": {"Name": "no"},
        "AutoRemove": False,
        "LogConfig": {"Type": "json-file", "Config": {"max-size": "10m", "max-file": "2"}},
    }

    if settings.sandbox_runtime:
        # gVisor (runsc) when the host provides it. Everything above still
        # applies; this swaps the syscall boundary for a much narrower one.
        host_config["Runtime"] = settings.sandbox_runtime

    return {
        "Image": image,
        "User": "10001:10001",
        "WorkingDir": WORKSPACE_PATH,
        "Env": [f"{k}={v}" for k, v in env.items()],
        "Labels": {
            LABEL_ROLE: "sandbox",
            LABEL_USER: user_id,
            LABEL_PROJECT: project_id,
            LABEL_SANDBOX: sandbox_id,
            LABEL_CREATED: str(int(time.time())),
        },
        "ExposedPorts": {f"{OPENCODE_PORT}/tcp": {}, f"{SUPERVISOR_PORT}/tcp": {}},
        "HostConfig": host_config,
        "NetworkingConfig": {"EndpointsConfig": {network_for(sandbox_id): {}}},
    }


class SandboxRuntime:
    """Creates, starts, stops and inspects sandbox containers."""

    def __init__(self, docker: DockerClient):
        self.docker = docker
        self._gateway_host: str | None = None

    async def ensure_prerequisites(self) -> None:
        """Startup checks. Warns rather than raises on a missing image.

        A missing image used to abort startup, which under a restart policy is a
        crash loop that buries the reason in log noise. Staying up means the
        backend gets a clean, specific error on the first sandbox request
        instead — and `create` raises the same message there.
        """
        if not settings.isolate_networks and not await self.docker.network_exists(settings.sandbox_network):
            await self.docker.create_network(settings.sandbox_network)
        if GATEWAY_HOST_PLACEHOLDER in settings.llm_gateway_url:
            self._gateway_host = await self.docker.network_gateway(settings.sandbox_network)
            if self._gateway_host:
                print(f"[orchestrator] gateway host for sandboxes: {self._gateway_host}")
            else:
                print(
                    "[orchestrator] WARNING: could not resolve the sandbox network's "
                    "gateway address; sandboxes will have no model access."
                )
        if not await self.docker.image_exists(settings.sandbox_image):
            print(
                f"[orchestrator] WARNING: sandbox image {settings.sandbox_image!r} is "
                f"missing. Build it with `docker build -t {settings.sandbox_image} "
                f"./sandbox`. Sandbox creation will fail until then."
            )

    async def _require_image(self) -> None:
        if not await self.docker.image_exists(settings.sandbox_image):
            raise SandboxImageMissing(
                f"sandbox image {settings.sandbox_image!r} is missing — build it with "
                f"`docker build -t {settings.sandbox_image} ./sandbox`"
            )

    async def find(self, sandbox_id: str) -> dict | None:
        return await self.docker.inspect_container(container_name_for(sandbox_id))

    async def create(
        self,
        *,
        user_id: str,
        project_id: str,
        gateway_token: str | None = None,
        model: str | None = None,
        models: list[str] | None = None,
    ) -> SandboxHandle:
        await self._require_image()
        sandbox_id = sandbox_id_for(user_id, project_id)
        name = container_name_for(sandbox_id)

        await self.docker.create_volume(workspace_volume_for(sandbox_id), {
            LABEL_ROLE: "sandbox-workspace", LABEL_SANDBOX: sandbox_id,
            LABEL_USER: user_id, LABEL_PROJECT: project_id,
        })
        await self.docker.create_volume(state_volume_for(sandbox_id), {
            LABEL_ROLE: "sandbox-state", LABEL_SANDBOX: sandbox_id,
            LABEL_USER: user_id, LABEL_PROJECT: project_id,
        })

        env = {
            "SANDBOX_TOKEN": derive_sandbox_token(sandbox_id),
            "SANDBOX_WORKSPACE": WORKSPACE_PATH,
            "OPENCODE_PORT": str(OPENCODE_PORT),
            "SUPERVISOR_PORT": str(SUPERVISOR_PORT),
            "HOME": HOME_PATH,
            # Make the sandbox identifiable from inside for debugging, but do
            # not leak the owning user's id into the container.
            "SANDBOX_ID": sandbox_id,
            **_proxy_env(),
        }
        await self.join_network(sandbox_id)

        spec = build_container_spec(
            sandbox_id=sandbox_id, user_id=user_id, project_id=project_id,
            image=settings.sandbox_image, env=env,
        )

        try:
            container_id = await self.docker.create_container(name, spec)
        except DockerError as exc:
            if exc.status == 409:
                # Lost a race with a concurrent create; adopt the existing one.
                existing = await self.docker.inspect_container(name)
                if existing:
                    container_id = existing["Id"]
                else:
                    raise
            else:
                raise

        # Inject config while the container is created-but-not-running, so
        # opencode reads it on its very first boot.
        config = build_opencode_config(
            sandbox_id, gateway_token=gateway_token, model=model, models=models,
            gateway_host=self._gateway_host,
        )
        await self.docker.put_archive(container_id, HOME_PATH, _config_tar(config))

        return SandboxHandle(
            sandbox_id=sandbox_id, container_id=container_id,
            container_name=name, user_id=user_id, project_id=project_id,
        )

    async def join_network(self, sandbox_id: str) -> None:
        """Make the sandbox's own network, with us and the gate on it. Repeated on
        every start: both lose their places when they are recreated."""
        if not settings.isolate_networks:
            return
        network = network_for(sandbox_id)
        if not await self.docker.network_exists(network):
            await self.docker.create_isolated_network(network, {
                LABEL_ROLE: "sandbox-network", LABEL_SANDBOX: sandbox_id})
        await self.docker.connect_network(network, socket.gethostname())
        if settings.gate_container:
            await self.docker.connect_network(network, settings.gate_container, [settings.gate_alias])

    async def start(self, handle: SandboxHandle) -> SandboxHandle:
        await self.join_network(handle.sandbox_id)
        info = await self.docker.inspect_container(handle.container_id)
        if info and not info["State"]["Running"]:
            await self.docker.start_container(handle.container_id)
            info = await self.docker.inspect_container(handle.container_id)
        if info:
            handle.opencode_endpoint, handle.supervisor_endpoint = extract_endpoints(info)
        return handle

    async def stop(self, sandbox_id: str, *, remove: bool = False) -> None:
        name = container_name_for(sandbox_id)
        await self.docker.stop_container(name)
        # Docker has room for about thirty networks, so a stopped sandbox must not
        # hold one. Its container goes too, as it cannot start without the network;
        # the work and the chats are in volumes.
        if remove or settings.isolate_networks:
            await self.docker.remove_container(name)
        if settings.isolate_networks:
            await self.docker.remove_network(
                network_for(sandbox_id), [n for n in (socket.gethostname(), settings.gate_container) if n])

    async def destroy(self, sandbox_id: str, *, delete_workspace: bool = False) -> None:
        await self.stop(sandbox_id, remove=True)
        await self.docker.remove_volume(state_volume_for(sandbox_id))
        if delete_workspace:
            await self.docker.remove_volume(workspace_volume_for(sandbox_id))

    async def list_sandboxes(self) -> list[dict]:
        """Ours only: another install on this host uses another prefix."""
        found = await self.docker.list_containers(label=f"{LABEL_ROLE}=sandbox")
        ours = f"/{settings.container_prefix}-"
        return [c for c in found if any(n.startswith(ours) for n in c.get("Names") or [])]

    async def refresh_config(self, sandbox_id: str, *, gateway_token: str | None,
                             model: str | None, models: list[str] | None = None) -> None:
        """Rewrite the opencode config in a live sandbox (e.g. rotated token)."""
        config = build_opencode_config(
            sandbox_id, gateway_token=gateway_token, model=model, models=models,
            gateway_host=self._gateway_host,
        )
        await self.docker.put_archive(container_name_for(sandbox_id), HOME_PATH, _config_tar(config))


def _proxy_env() -> dict[str, str]:
    """Point the usual tools (pip, npm, git, curl, Node) at the gate."""
    if not settings.sandbox_proxy_url:
        return {}
    proxies = {k: settings.sandbox_proxy_url for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
    direct = f"{settings.gate_alias},localhost,127.0.0.1,::1"
    return {**proxies, "NO_PROXY": direct, "no_proxy": direct, "NODE_USE_ENV_PROXY": "1",
            "OPENCODE_DISABLE_MODELS_FETCH": "1"}


def extract_ip(info: dict) -> str | None:
    networks = (info.get("NetworkSettings") or {}).get("Networks") or {}
    sandbox_id = ((info.get("Config") or {}).get("Labels") or {}).get(LABEL_SANDBOX, "")
    preferred = networks.get(network_for(sandbox_id))
    if preferred and preferred.get("IPAddress"):
        return preferred["IPAddress"]
    for net in networks.values():
        if net.get("IPAddress"):
            return net["IPAddress"]
    return (info.get("NetworkSettings") or {}).get("IPAddress") or None


def _published_port(info: dict, container_port: int) -> int | None:
    ports = (info.get("NetworkSettings") or {}).get("Ports") or {}
    bindings = ports.get(f"{container_port}/tcp") or []
    for binding in bindings:
        if binding.get("HostPort"):
            return int(binding["HostPort"])
    return None


def extract_endpoints(info: dict) -> tuple[str | None, str | None]:
    """Resolve (opencode_endpoint, supervisor_endpoint) as `host:port` strings.

    Returns (None, None) while the container has no usable address yet, which
    is normal for the first moment after start.
    """
    if settings.connect_mode == "published":
        oc = _published_port(info, OPENCODE_PORT)
        sup = _published_port(info, SUPERVISOR_PORT)
        if oc and sup:
            return f"127.0.0.1:{oc}", f"127.0.0.1:{sup}"
        return None, None

    ip = extract_ip(info)
    if not ip:
        return None, None
    return f"{ip}:{OPENCODE_PORT}", f"{ip}:{SUPERVISOR_PORT}"
