"""Backend -> orchestrator client.

The backend is the only thing that talks to the orchestrator, and it does so
only after it has already decided the caller is allowed to touch the project.
The orchestrator has no user model of its own; authorization lives here.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

import httpx
from jose import JWTError, jwt

from app.config import settings

# Claim marking a token as minted for a sandbox's LLM traffic. Without this a
# stolen sandbox token would be indistinguishable from a user session token,
# and could be replayed against the normal API.
GATEWAY_AUDIENCE = "sandbox-llm-gateway"


class SandboxUnavailable(RuntimeError):
    """The orchestrator refused or could not produce a sandbox."""

    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


class SandboxNotRunning(SandboxUnavailable):
    """The sandbox is stopped, or on its way up. `state` says which."""

    def __init__(self, state: str = "stopped"):
        super().__init__("Sandbox is not running", status=409)
        self.state = state


# Tells the orchestrator a request is background watching, not use.
_PASSIVE = {"X-Sandbox-Passive": "1"}


def sandbox_id_for(user_id: str, project_id: str) -> str:
    """Mirror of the orchestrator's id derivation.

    Duplicated rather than fetched so the backend can address a sandbox without
    a round-trip. The two must stay in step — see
    orchestrator/app/docker_runtime.py:sandbox_id_for.
    """
    return hashlib.sha256(f"{user_id}:{project_id}".encode()).hexdigest()[:24]


def mint_gateway_token(user_id: str, project_id: str) -> str:
    """Short-lived credential a sandbox presents to the LLM gateway.

    This is what lets us put *no* provider key inside an untrusted container:
    the sandbox holds a token that only works against our gateway, is scoped to
    one (user, project), expires, and is attributable for billing.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "project_id": project_id,
        "sandbox_id": sandbox_id_for(user_id, project_id),
        "aud": GATEWAY_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(seconds=settings.sandbox_gateway_token_ttl_seconds),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def verify_gateway_token(token: str) -> dict | None:
    """Validate a sandbox's gateway credential.

    The audience check is asserted here rather than left to the JWT library:
    python-jose treats a token with NO `aud` claim as satisfying any expected
    audience, so passing `audience=` alone would let an ordinary user session
    token authenticate as a sandbox. Requiring the claims explicitly closes
    that, and the `project_id` check means a token can never reach the gateway
    without a project to bill.
    """
    try:
        claims = jwt.decode(
            token, settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=GATEWAY_AUDIENCE,
        )
    except JWTError:
        return None
    if claims.get("aud") != GATEWAY_AUDIENCE:
        return None
    if not claims.get("sub") or not claims.get("project_id"):
        return None
    return claims


class OrchestratorClient:
    """Two separate HTTP clients, deliberately.

    Control calls (start/status/stop/exec/proxy) share a bounded pool; SSE
    event feeds live on their own unbounded client. With a single pooled
    client, every open chat tab parks 2+ never-ending stream connections in
    the pool until it saturates (httpx default: 100), after which a plain
    `GET /sandboxes/{id}` queues behind them for minutes — observed in prod as
    60s+ "Starting your sandbox…" hangs and IdleInTransactionSessionTimeout
    500s once RDS killed the request's stalled DB transaction.
    """

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._stream_client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=settings.orchestrator_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.orchestrator_token}"},
                # pool=10: if the pool is ever exhausted again, fail fast and
                # visibly instead of silently queueing past the DB's
                # idle-in-transaction timeout.
                timeout=httpx.Timeout(
                    settings.orchestrator_timeout_seconds, connect=10.0, pool=10.0
                ),
                limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            )
        return self._client

    def _stream_http(self) -> httpx.AsyncClient:
        if self._stream_client is None:
            self._stream_client = httpx.AsyncClient(
                base_url=settings.orchestrator_url.rstrip("/"),
                headers={"Authorization": f"Bearer {settings.orchestrator_token}"},
                # read=None so proxied SSE streams are never cut off mid-run.
                timeout=httpx.Timeout(settings.orchestrator_timeout_seconds, read=None, pool=10.0),
                limits=httpx.Limits(max_connections=None),
            )
        return self._stream_client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        if self._stream_client is not None:
            await self._stream_client.aclose()
            self._stream_client = None

    async def health(self) -> dict:
        resp = await self._http().get("/health", timeout=10.0)
        resp.raise_for_status()
        return resp.json()

    async def ensure_sandbox(
        self, user_id: str, project_id: str, *, model: str | None = None, gateway: bool = True
    ) -> dict:
        """`gateway=False` starts it with no LLM credential inside, for callers that
        only need to run code."""
        try:
            resp = await self._http().post("/sandboxes", json={
                "user_id": user_id,
                "project_id": project_id,
                "gateway_token": mint_gateway_token(user_id, project_id) if gateway else None,
                "model": model or settings.code_model,
                # The allowlist is the backend's, not the sandbox's — see
                # llm_gateway._check_model.
                "models": list(settings.code_allowed_models),
            })
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"sandbox service unreachable: {exc!r}") from exc
        if resp.status_code >= 400:
            detail = _detail(resp)
            # 503 = host at capacity, 504 = container never became ready. Both
            # are transient and the UI should say "try again", not "broken".
            raise SandboxUnavailable(detail, status=resp.status_code)
        # sandbox_token is the supervisor secret; it is orchestrator-internal
        # and must not travel any further towards the browser.
        return {k: v for k, v in resp.json().items() if k != "sandbox_token"}

    async def get_sandbox(self, sandbox_id: str) -> dict | None:
        # Status is an in-memory read on the orchestrator; if it takes more
        # than a few seconds something is wrong and the caller should hear
        # about it, not hang.
        try:
            resp = await self._http().get(f"/sandboxes/{sandbox_id}", timeout=10.0)
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"sandbox service unreachable: {exc!r}") from exc
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    async def list_sandboxes(self) -> list[dict]:
        try:
            resp = await self._http().get("/sandboxes", timeout=10.0)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"sandbox service unreachable: {exc!r}") from exc
        return resp.json()["sandboxes"]

    async def sandbox_stats(self, sandbox_id: str) -> dict:
        try:
            resp = await self._http().get(f"/sandboxes/{sandbox_id}/stats", timeout=20.0)
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"stats unavailable: {exc!r}") from exc
        if resp.status_code >= 400:
            raise SandboxUnavailable(_detail(resp), status=resp.status_code)
        return resp.json()

    async def stop_sandbox(self, sandbox_id: str) -> None:
        try:
            resp = await self._http().post(f"/sandboxes/{sandbox_id}/stop")
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"sandbox service unreachable: {exc!r}") from exc
        if resp.status_code >= 400:
            raise SandboxUnavailable(_detail(resp), status=resp.status_code)

    async def snapshot_sandbox(self, sandbox_id: str) -> bool:
        resp = await self._http().post(f"/sandboxes/{sandbox_id}/snapshot")
        return bool(resp.json().get("ok")) if resp.status_code < 400 else False

    async def delete_sandbox(self, sandbox_id: str, *, delete_workspace: bool = False) -> None:
        await self._http().delete(
            f"/sandboxes/{sandbox_id}",
            params={"delete_workspace": str(delete_workspace).lower()},
        )

    async def exec(self, sandbox_id: str, command: str, *, cwd: str = "", timeout: int = 120) -> dict:
        try:
            resp = await self._http().post(
                f"/sandboxes/{sandbox_id}/exec",
                json={"command": command, "cwd": cwd, "timeout": timeout},
                timeout=httpx.Timeout(timeout + 30),
            )
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"sandbox service unreachable: {exc!r}") from exc
        if resp.status_code >= 400:
            raise SandboxUnavailable(_detail(resp), status=resp.status_code)
        return resp.json()

    # ── proxied calls into a sandbox ────────────────────────────────────────
    async def call(
        self,
        sandbox_id: str,
        target: str,
        path: str,
        *,
        method: str = "GET",
        json_body: dict | None = None,
        params: dict | None = None,
        passive: bool = False,
    ) -> httpx.Response:
        """Forward one request into a sandbox.

        `passive` marks background watching, which must not keep an otherwise
        idle sandbox alive.
        """
        try:
            resp = await self._http().request(
                method,
                f"/sandboxes/{sandbox_id}/proxy/{target}/{path.lstrip('/')}",
                json=json_body, params=params, headers=_PASSIVE if passive else None,
            )
        except httpx.HTTPError as exc:
            raise SandboxUnavailable(f"sandbox service unreachable: {exc!r}") from exc
        if state := _not_running(resp):
            raise SandboxNotRunning(state)
        return resp

    async def stream(
        self,
        sandbox_id: str,
        target: str,
        path: str,
        *,
        method: str = "GET",
        json_body: dict | None = None,
        params: dict | None = None,
        passive: bool = False,
    ) -> AsyncIterator[bytes]:
        """Stream a sandbox response through, chunk by chunk.

        Used for opencode's SSE event feeds — buffering here would collapse the
        whole point of streaming deltas into the chat UI. Runs on the dedicated
        stream client: these connections stay open for the life of a chat tab
        and must never occupy the control pool.
        """
        async with self._stream_http().stream(
            method,
            f"/sandboxes/{sandbox_id}/proxy/{target}/{path.lstrip('/')}",
            json=json_body, params=params, headers=_PASSIVE if passive else None,
        ) as resp:
            if resp.status_code >= 400:
                await resp.aread()
                if state := _not_running(resp):
                    raise SandboxNotRunning(state)
                raise SandboxUnavailable(_detail(resp), status=resp.status_code)
            async for chunk in resp.aiter_raw():
                yield chunk


def _not_running(resp: httpx.Response) -> str | None:
    """The orchestrator's "no usable sandbox" answers, told apart from a 404 or
    409 that came from inside the sandbox (a missing file, a name clash)."""
    if resp.status_code not in (404, 409):
        return None
    detail = _detail(resp)
    if detail == "no such sandbox":
        return "stopped"
    if detail.startswith("sandbox is "):
        return detail.removeprefix("sandbox is ")
    return None


def _detail(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("detail") or resp.text)[:300]
    except Exception:  # noqa: BLE001
        return (resp.text or f"HTTP {resp.status_code}")[:300]


orchestrator = OrchestratorClient()
