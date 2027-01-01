"""Sandbox lifecycle: get-or-create, readiness, idle reaping, periodic snapshots.

In-memory state is a cache, not the record. Docker labels are authoritative, so
an orchestrator restart re-adopts the sandboxes already running on the host
instead of orphaning them.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.config import settings
from app.docker_api import DockerClient, DockerError
from app.docker_runtime import (
    LABEL_PROJECT,
    LABEL_SANDBOX,
    LABEL_USER,
    SandboxHandle,
    SandboxRuntime,
    container_name_for,
    derive_sandbox_token,
    extract_endpoints,
    sandbox_id_for,
)
from app.workspace import (
    forget_snapshot,
    hydrate_from_s3,
    restore_chats,
    save_chats,
    snapshot_to_s3,
    workspace_is_empty,
)


class CapacityError(RuntimeError):
    """Host is at its running-sandbox ceiling."""


class SandboxStartError(RuntimeError):
    """Container started but never became ready."""


@dataclass
class SandboxState:
    sandbox_id: str
    user_id: str
    project_id: str
    container_id: str
    opencode_endpoint: str | None = None
    supervisor_endpoint: str | None = None
    status: str = "stopped"            # stopped | starting | ready | error
    last_activity: float = field(default_factory=time.time)
    last_snapshot: float = 0.0
    # When its gateway token was minted, which is whenever it last started.
    token_issued: float = field(default_factory=time.time)
    created_at: float = field(default_factory=time.time)
    error: str | None = None

    def touch(self) -> None:
        self.last_activity = time.time()

    @property
    def addressable(self) -> bool:
        return bool(self.opencode_endpoint and self.supervisor_endpoint)

    @property
    def opencode_url(self) -> str:
        return f"http://{self.opencode_endpoint}"

    @property
    def supervisor_url(self) -> str:
        return f"http://{self.supervisor_endpoint}"

    def public_dict(self) -> dict:
        return {
            "sandbox_id": self.sandbox_id,
            "user_id": self.user_id,
            "project_id": self.project_id,
            "status": self.status,
            "last_activity": self.last_activity,
            "created_at": self.created_at,
            "idle_seconds": int(time.time() - self.last_activity),
            "error": self.error,
        }


def _started_at(info: dict | None) -> float:
    """A container's start time, from Docker's nanosecond ISO timestamp."""
    raw = ((info or {}).get("State") or {}).get("StartedAt") or ""
    try:
        return datetime.strptime(raw[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return time.time()


class SandboxManager:
    def __init__(self, docker: DockerClient):
        self.docker = docker
        self.runtime = SandboxRuntime(docker)
        self._states: dict[str, SandboxState] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._reaper: asyncio.Task | None = None
        # Long read timeout: proxied SSE streams stay open for the whole run.
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None))

    # ── startup / shutdown ──────────────────────────────────────────────────
    async def start(self) -> None:
        await self.runtime.ensure_prerequisites()
        await self._adopt_existing()
        self._reaper = asyncio.create_task(self._reap_loop())

    async def shutdown(self) -> None:
        if self._reaper:
            self._reaper.cancel()
            try:
                await self._reaper
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._reaper = None
        await self._http.aclose()

    async def _adopt_existing(self) -> None:
        """Rebuild in-memory state from containers already on the host."""
        try:
            containers = await self.runtime.list_sandboxes()
        except DockerError as exc:
            print(f"[manager] could not list sandboxes on startup: {exc!r}")
            return
        for c in containers:
            labels = c.get("Labels") or {}
            sid = labels.get(LABEL_SANDBOX)
            if not sid:
                continue
            running = c.get("State") == "running"
            if running:
                try:
                    await self.runtime.join_network(sid)
                except DockerError as exc:
                    print(f"[manager] could not rejoin the network of {sid}: {exc!r}")
            info = await self.docker.inspect_container(c["Id"]) if running else None
            oc_ep, sup_ep = extract_endpoints(info) if info else (None, None)
            self._states[sid] = SandboxState(
                sandbox_id=sid,
                user_id=labels.get(LABEL_USER, ""),
                project_id=labels.get(LABEL_PROJECT, ""),
                container_id=c["Id"],
                opencode_endpoint=oc_ep,
                supervisor_endpoint=sup_ep,
                status="ready" if running else "stopped",
                token_issued=_started_at(info),
            )
        if self._states:
            print(f"[manager] adopted {len(self._states)} existing sandbox(es)")

    # ── helpers ─────────────────────────────────────────────────────────────
    def _lock(self, sandbox_id: str) -> asyncio.Lock:
        if sandbox_id not in self._locks:
            self._locks[sandbox_id] = asyncio.Lock()
        return self._locks[sandbox_id]

    def get(self, sandbox_id: str) -> SandboxState | None:
        return self._states.get(sandbox_id)

    def list_states(self) -> list[SandboxState]:
        return list(self._states.values())

    def running_count(self) -> int:
        return sum(1 for s in self._states.values() if s.status in ("ready", "starting"))

    def sandbox_token(self, sandbox_id: str) -> str:
        return derive_sandbox_token(sandbox_id)

    def mark_unreachable(self, sandbox_id: str) -> None:
        """Demote a sandbox whose address stopped answering.

        In-memory state is a cache of what Docker is doing, and the two can
        diverge — a container removed by an operator, an OOM kill, a host
        restart. Without this, every later request keeps dialing a dead
        address and failing; demoting to "stopped" makes the next
        `ensure_running` restart it instead.
        """
        state = self._states.get(sandbox_id)
        if state and state.status == "ready":
            print(f"[manager] sandbox {sandbox_id} became unreachable; marking stopped")
            state.status = "stopped"
            state.opencode_endpoint = None
            state.supervisor_endpoint = None

    # ── lifecycle ───────────────────────────────────────────────────────────
    async def ensure_running(
        self,
        user_id: str,
        project_id: str,
        *,
        gateway_token: str | None = None,
        model: str | None = None,
        models: list[str] | None = None,
    ) -> SandboxState:
        sandbox_id = sandbox_id_for(user_id, project_id)
        async with self._lock(sandbox_id):
            state = self._states.get(sandbox_id)
            if state and state.status == "ready" and await self._is_alive(state):
                state.touch()
                if not (gateway_token and await self._needs_new_token(state)):
                    await self.runtime.join_network(sandbox_id)
                    return state
                print(f"[manager] restarting {sandbox_id} to renew its gateway token")
                await self.runtime.stop(sandbox_id)
                state.status = "stopped"
                state.opencode_endpoint = None
                state.supervisor_endpoint = None

            if state is None or state.status != "starting":
                if self.running_count() >= settings.max_running_sandboxes:
                    # Try to make room by reaping the least recently used idle
                    # sandbox before refusing outright.
                    if not await self._evict_one(exclude=sandbox_id):
                        raise CapacityError(
                            f"host is at capacity ({settings.max_running_sandboxes} running sandboxes)"
                        )

            existing = await self.runtime.find(sandbox_id)
            if existing is None:
                handle = await self.runtime.create(
                    user_id=user_id, project_id=project_id,
                    gateway_token=gateway_token, model=model, models=models,
                )
                await restore_chats(self.docker, handle.container_id, sandbox_id)
            else:
                handle = SandboxHandle(
                    sandbox_id=sandbox_id, container_id=existing["Id"],
                    container_name=container_name_for(sandbox_id),
                    user_id=user_id, project_id=project_id,
                )
                if gateway_token:
                    # Tokens are short-lived; refresh on every cold start so a
                    # resumed sandbox is not left holding an expired one.
                    try:
                        await self.runtime.refresh_config(
                            sandbox_id, gateway_token=gateway_token, model=model, models=models
                        )
                    except DockerError as exc:
                        print(f"[manager] config refresh failed for {sandbox_id}: {exc!r}")

            state = self._states.get(sandbox_id) or SandboxState(
                sandbox_id=sandbox_id, user_id=user_id, project_id=project_id,
                container_id=handle.container_id,
            )
            state.container_id = handle.container_id
            state.status = "starting"
            state.error = None
            self._states[sandbox_id] = state

            try:
                handle = await self.runtime.start(handle)
                state.opencode_endpoint = handle.opencode_endpoint
                state.supervisor_endpoint = handle.supervisor_endpoint
                await self._wait_ready(state)

                # Restore prior work on a cold start. Only when the volume is
                # genuinely empty — never overwrite a warm workspace with an
                # older snapshot.
                # A new container does not mean a new volume.
                if await workspace_is_empty(self.docker, sandbox_id):
                    restored = await hydrate_from_s3(
                        self.docker, state.container_id, user_id, project_id
                    )
                    if restored:
                        print(f"[manager] hydrated {sandbox_id} from S3")

                state.status = "ready"
                if gateway_token:
                    state.token_issued = time.time()
                state.touch()
                return state
            except Exception as exc:  # noqa: BLE001
                state.status = "error"
                state.error = str(exc)
                logs = await self.docker.container_logs(state.container_id, tail=40)
                print(f"[manager] sandbox {sandbox_id} failed to start: {exc!r}\n{logs}")
                raise

    async def _needs_new_token(self, state: SandboxState) -> bool:
        """Whether to restart a running sandbox so it picks up a fresh token.

        opencode reads its key once per process: rewriting the config, patching
        it over the API and disposing the instance all leave an open session on
        the old one. So a sandbox kept warm past the token's lifetime had every
        model call refused, and only a restart cures it. Never mid-run.
        """
        if time.time() - state.token_issued < settings.gateway_token_max_age_seconds:
            return False
        try:
            resp = await self._http.get(f"{state.opencode_url}/api/session/active", timeout=5.0)
            return resp.status_code < 400 and not resp.json().get("data")
        except (httpx.HTTPError, ValueError):
            return False

    async def _is_alive(self, state: SandboxState) -> bool:
        if not state.addressable:
            return False
        try:
            resp = await self._http.get(f"{state.supervisor_url}/health", timeout=3.0)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def _wait_ready(self, state: SandboxState) -> None:
        """Both halves must answer before we call a sandbox ready."""
        deadline = time.time() + settings.start_timeout_seconds
        sup_ok = oc_ok = False
        last_err: str | None = None
        while time.time() < deadline:
            if not state.addressable:
                info = await self.docker.inspect_container(state.container_id)
                if info:
                    if not info["State"]["Running"]:
                        raise SandboxStartError("container exited during startup")
                    state.opencode_endpoint, state.supervisor_endpoint = extract_endpoints(info)
            if state.addressable:
                try:
                    if not sup_ok:
                        r = await self._http.get(f"{state.supervisor_url}/health", timeout=3.0)
                        sup_ok = r.status_code == 200
                    if not oc_ok:
                        r = await self._http.get(f"{state.opencode_url}/api/health", timeout=3.0)
                        oc_ok = r.status_code == 200
                except httpx.HTTPError as exc:
                    last_err = repr(exc)
            if sup_ok and oc_ok:
                return
            await asyncio.sleep(1.0)
        raise SandboxStartError(
            f"sandbox not ready within {settings.start_timeout_seconds}s "
            f"(supervisor={sup_ok} opencode={oc_ok} last_error={last_err})"
        )

    async def stop(self, sandbox_id: str, *, snapshot: bool = True) -> None:
        async with self._lock(sandbox_id):
            state = self._states.get(sandbox_id)
            if snapshot and state and state.status == "ready":
                await self._snapshot(state)
            await self.runtime.stop(sandbox_id)
            if state:
                state.status = "stopped"
                state.opencode_endpoint = None
                state.supervisor_endpoint = None

    async def destroy(self, sandbox_id: str, *, delete_workspace: bool = False) -> None:
        async with self._lock(sandbox_id):
            state = self._states.get(sandbox_id)
            if state and state.status == "ready":
                await self._snapshot(state)
            await self.runtime.destroy(sandbox_id, delete_workspace=delete_workspace)
            if delete_workspace:
                await forget_snapshot(sandbox_id)
            self._states.pop(sandbox_id, None)

    async def _snapshot(self, state: SandboxState) -> bool:
        ok = await snapshot_to_s3(self.docker, state.sandbox_id, state.user_id, state.project_id)
        await save_chats(self.docker, state.sandbox_id)
        if ok:
            state.last_snapshot = time.time()
        return ok

    async def snapshot_now(self, sandbox_id: str) -> bool:
        state = self._states.get(sandbox_id)
        if not state or state.status != "ready":
            return False
        return await self._snapshot(state)

    async def _evict_one(self, *, exclude: str) -> bool:
        """Stop the least-recently-used ready sandbox to free a slot."""
        candidates = [
            s for s in self._states.values()
            if s.status == "ready" and s.sandbox_id != exclude
        ]
        if not candidates:
            return False
        victim = min(candidates, key=lambda s: s.last_activity)
        print(f"[manager] evicting {victim.sandbox_id} (idle {int(time.time() - victim.last_activity)}s) to free capacity")
        # Not via self.stop(): we already hold the caller's lock and a different
        # sandbox's lock is a separate object, but going through the runtime
        # directly keeps the eviction path free of lock-ordering hazards.
        try:
            await self._snapshot(victim)
            await self.runtime.stop(victim.sandbox_id)
            victim.status = "stopped"
            victim.opencode_endpoint = None
            victim.supervisor_endpoint = None
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[manager] eviction of {victim.sandbox_id} failed: {exc!r}")
            return False

    # ── background reaper ───────────────────────────────────────────────────
    async def _reap_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(settings.reaper_interval_seconds)
                await self._reap_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the reaper must never die
                print(f"[manager] reaper iteration failed: {exc!r}")

    async def _reconcile(self) -> None:
        """Drop cached state for containers Docker no longer has.

        Docker is the source of truth. A container can vanish without going
        through us — removed by an operator, killed by the OOM reaper, lost to
        a host restart — and a cached "ready" entry for one is worse than no
        entry at all, because it keeps the capacity slot occupied and sends
        every request to a dead address.
        """
        try:
            live = {
                (c.get("Labels") or {}).get(LABEL_SANDBOX)
                for c in await self.runtime.list_sandboxes()
            }
        except DockerError as exc:
            print(f"[manager] reconcile could not list containers: {exc!r}")
            return
        for sandbox_id in list(self._states):
            if sandbox_id not in live:
                print(f"[manager] sandbox {sandbox_id} no longer exists in Docker; forgetting it")
                self._states.pop(sandbox_id, None)
                self._locks.pop(sandbox_id, None)

    async def _reap_once(self) -> None:
        await self._reconcile()
        now = time.time()
        for state in list(self._states.values()):
            if state.status != "ready":
                continue
            idle = now - state.last_activity
            if idle >= settings.idle_timeout_seconds:
                print(f"[manager] reaping idle sandbox {state.sandbox_id} ({int(idle)}s)")
                try:
                    await self.stop(state.sandbox_id, snapshot=True)
                except Exception as exc:  # noqa: BLE001
                    print(f"[manager] reap of {state.sandbox_id} failed: {exc!r}")
            elif now - state.last_snapshot >= settings.snapshot_interval_seconds:
                # Periodic snapshot so an unclean host death costs minutes of
                # work, not the whole session.
                try:
                    await self._snapshot(state)
                except Exception as exc:  # noqa: BLE001
                    print(f"[manager] periodic snapshot of {state.sandbox_id} failed: {exc!r}")
            if state.status == "ready":
                # The gate may have been replaced under a sandbox that is in use.
                try:
                    await self.runtime.join_network(state.sandbox_id)
                except DockerError as exc:
                    print(f"[manager] could not rejoin the network of {state.sandbox_id}: {exc!r}")
