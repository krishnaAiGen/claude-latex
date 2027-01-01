"""Sandbox orchestrator.

The only component with Docker access. The backend reaches it over
authenticated HTTP; it never faces the public internet and it has no notion of
end-user identity beyond the opaque ids the backend passes in — authorization
(does this user own this project?) is the backend's job, done before any call
lands here.
"""
from __future__ import annotations

import asyncio
import contextlib
import secrets


import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.docker_api import DockerError, close_docker, get_docker
from app.docker_runtime import SandboxImageMissing
from app.manager import CapacityError, SandboxManager, SandboxStartError

app = FastAPI(title="Sagittra Sandbox Orchestrator", version="0.1.0")

manager: SandboxManager | None = None


# ── auth ────────────────────────────────────────────────────────────────────
async def require_token(authorization: str = Header(default="")) -> None:
    if not settings.orchestrator_token:
        # Refuse to run unauthenticated. An open orchestrator is a remote code
        # execution endpoint for anyone who can route to it.
        raise HTTPException(status_code=500, detail="orchestrator_token is not configured")
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    presented = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(presented, settings.orchestrator_token):
        raise HTTPException(status_code=401, detail="invalid token")


def mgr() -> SandboxManager:
    if manager is None:
        raise HTTPException(status_code=503, detail="orchestrator is still starting")
    return manager


# ── models ──────────────────────────────────────────────────────────────────
class EnsureRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    gateway_token: str | None = None
    model: str | None = None
    # Model slugs the gateway will accept. A custom openai-compatible provider
    # must declare its models or opencode cannot resolve a model ref at all.
    models: list[str] | None = None


class ExecRequest(BaseModel):
    command: str = Field(min_length=1, max_length=8000)
    cwd: str = ""
    timeout: int = 120
    figures: bool = False  # keep what plt.show() would have shown


# ── lifecycle ───────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup() -> None:
    global manager
    docker = get_docker()
    if not await docker.ping():
        raise RuntimeError(f"cannot reach the Docker daemon at {settings.docker_socket}")
    manager = SandboxManager(docker)
    await manager.start()
    print(f"[orchestrator] ready — image={settings.sandbox_image} runtime={settings.sandbox_runtime or 'runc'}")


@app.on_event("shutdown")
async def shutdown() -> None:
    if manager:
        await manager.shutdown()
    await close_docker()


@app.exception_handler(DockerError)
async def _docker_error_handler(request: Request, exc: DockerError) -> JSONResponse:
    print(f"[orchestrator] docker error on {request.url.path}: {exc!r}")
    return JSONResponse(status_code=502, content={"detail": "sandbox backend error"})


@app.get("/health")
async def health() -> dict:
    docker = get_docker()
    try:
        ok = await docker.ping()
    except Exception:  # noqa: BLE001
        ok = False
    return {
        "status": "ok" if ok else "degraded",
        "docker": ok,
        "sandboxes_running": manager.running_count() if manager else 0,
        "capacity": settings.max_running_sandboxes,
    }


# ── sandbox lifecycle ───────────────────────────────────────────────────────
@app.post("/sandboxes", dependencies=[Depends(require_token)])
async def ensure_sandbox(body: EnsureRequest) -> dict:
    try:
        state = await mgr().ensure_running(
            body.user_id, body.project_id,
            gateway_token=body.gateway_token, model=body.model, models=body.models,
        )
    except CapacityError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except SandboxImageMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except SandboxStartError as exc:
        raise HTTPException(status_code=504, detail=str(exc))
    return state.public_dict() | {"sandbox_token": mgr().sandbox_token(state.sandbox_id)}


@app.get("/sandboxes", dependencies=[Depends(require_token)])
async def list_sandboxes() -> dict:
    return {"sandboxes": [s.public_dict() for s in mgr().list_states()]}


@app.get("/sandboxes/{sandbox_id}", dependencies=[Depends(require_token)])
async def get_sandbox(sandbox_id: str) -> dict:
    state = mgr().get(sandbox_id)
    if not state:
        raise HTTPException(status_code=404, detail="no such sandbox")
    return state.public_dict()


@app.post("/sandboxes/{sandbox_id}/stop", dependencies=[Depends(require_token)])
async def stop_sandbox(sandbox_id: str, snapshot: bool = True) -> dict:
    await mgr().stop(sandbox_id, snapshot=snapshot)
    return {"ok": True}


@app.get("/sandboxes/{sandbox_id}/stats", dependencies=[Depends(require_token)])
async def sandbox_stats(sandbox_id: str) -> dict:
    """CPU and memory for one sandbox, normalised for a UI meter.

    Docker reports cumulative CPU nanoseconds, so a percentage only exists as a
    delta between two samples — see `container_stats` for why one-shot mode
    cannot produce one.
    """
    state = mgr().get(sandbox_id)
    if not state:
        raise HTTPException(status_code=404, detail="no such sandbox")
    if state.status != "ready":
        return {"status": state.status, "cpu_percent": None, "memory_bytes": None}

    raw = await get_docker().container_stats(state.container_id)
    if not raw:
        return {"status": state.status, "cpu_percent": None, "memory_bytes": None}

    cpu = raw.get("cpu_stats") or {}
    pre = raw.get("precpu_stats") or {}
    cpu_delta = (cpu.get("cpu_usage") or {}).get("total_usage", 0) - (pre.get("cpu_usage") or {}).get("total_usage", 0)
    sys_delta = cpu.get("system_cpu_usage", 0) - pre.get("system_cpu_usage", 0)
    # `online_cpus` is absent on some platforms; fall back to the per-cpu list.
    cpus = cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or []) or 1
    cpu_percent = (cpu_delta / sys_delta) * cpus * 100.0 if cpu_delta > 0 and sys_delta > 0 else 0.0

    mem = raw.get("memory_stats") or {}
    used = mem.get("usage", 0)
    # Docker counts page cache in `usage`; subtracting it matches what `docker
    # stats` shows and stops an idle sandbox reading as near-full.
    cache = (mem.get("stats") or {}).get("inactive_file", 0)
    used = max(0, used - cache)

    return {
        "status": state.status,
        "cpu_percent": round(min(cpu_percent, 100.0 * cpus), 1),
        "cpu_limit_percent": round(settings.sandbox_cpus * 100, 1),
        "memory_bytes": used,
        "memory_limit_bytes": mem.get("limit") or settings.sandbox_memory_mb * 1024 * 1024,
    }


@app.post("/sandboxes/{sandbox_id}/snapshot", dependencies=[Depends(require_token)])
async def snapshot_sandbox(sandbox_id: str) -> dict:
    return {"ok": await mgr().snapshot_now(sandbox_id)}


@app.delete("/sandboxes/{sandbox_id}", dependencies=[Depends(require_token)])
async def delete_sandbox(sandbox_id: str, delete_workspace: bool = False) -> dict:
    await mgr().destroy(sandbox_id, delete_workspace=delete_workspace)
    return {"ok": True}


# ── in-sandbox access ───────────────────────────────────────────────────────
def _ready(sandbox_id: str, *, passive: bool = False):
    state = mgr().get(sandbox_id)
    if not state:
        raise HTTPException(status_code=404, detail="no such sandbox")
    if state.status != "ready":
        raise HTTPException(status_code=409, detail=f"sandbox is {state.status}")
    if not passive:
        state.touch()
    return state


@app.post("/sandboxes/{sandbox_id}/exec", dependencies=[Depends(require_token)])
async def exec_in_sandbox(sandbox_id: str, body: ExecRequest) -> dict:
    state = _ready(sandbox_id)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(body.timeout + 30)) as client:
            resp = await client.post(
                f"{state.supervisor_url}/exec",
                json=body.model_dump(),
                headers={"X-Sandbox-Token": mgr().sandbox_token(sandbox_id)},
            )
    except httpx.HTTPError as exc:
        # In-memory state said "ready" but the container is not answering —
        # it was removed out from under us, or it died. Mark it so the next
        # call restarts it instead of dialing a dead address again.
        mgr().mark_unreachable(sandbox_id)
        raise HTTPException(status_code=502, detail=f"sandbox unreachable: {exc!r}")
    return resp.json()


# Proxies. Two targets inside each sandbox: the supervisor (fast filesystem and
# git operations) and opencode (the agent). Both are reached only by container
# IP on the private sandbox network.
PASSIVE_HEADER = "x-sandbox-passive"
_PROXY_TARGETS = {"supervisor": "supervisor_url", "opencode": "opencode_url"}

# Hop-by-hop headers must not be forwarded, and we set our own auth downstream.
_STRIPPED_REQUEST_HEADERS = {
    "host", "content-length", "connection", "keep-alive", "transfer-encoding",
    "upgrade", "proxy-authorization", "authorization", PASSIVE_HEADER,
}
_STRIPPED_RESPONSE_HEADERS = {
    "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade",
}


@app.api_route(
    "/sandboxes/{sandbox_id}/proxy/{target}/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    dependencies=[Depends(require_token)],
)
async def proxy(sandbox_id: str, target: str, path: str, request: Request):
    """Forward a request into the sandbox, streaming the response back.

    Streaming matters: opencode's event endpoints are long-lived SSE, and the
    whole chat experience depends on deltas arriving as they are produced
    rather than being buffered until the run ends.
    """
    if target not in _PROXY_TARGETS:
        raise HTTPException(status_code=404, detail="unknown proxy target")
    # An open tab watches its sandbox constantly. Those reads must not count as
    # use, or a forgotten tab would hold a sandbox slot forever.
    passive = request.headers.get(PASSIVE_HEADER) == "1"
    state = _ready(sandbox_id, passive=passive)
    base = getattr(state, _PROXY_TARGETS[target])
    url = f"{base}/{path}"

    headers = {k: v for k, v in request.headers.items() if k.lower() not in _STRIPPED_REQUEST_HEADERS}
    if target == "supervisor":
        headers["X-Sandbox-Token"] = mgr().sandbox_token(sandbox_id)

    body = await request.body()
    # read=None so an SSE stream is never cut off by a client-side read timeout.
    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=None))
    req = client.build_request(
        request.method, url, params=dict(request.query_params),
        headers=headers, content=body or None,
    )
    try:
        resp = await client.send(req, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        mgr().mark_unreachable(sandbox_id)
        raise HTTPException(status_code=502, detail=f"sandbox unreachable: {exc!r}")

    async def body_iter():
        # Keep the sandbox marked active for the whole stream, so a long agent
        # run is never reaped out from under the user mid-turn.
        try:
            async for chunk in resp.aiter_raw():
                if not passive:
                    state.touch()
                yield chunk
        finally:
            await resp.aclose()
            await client.aclose()

    out_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _STRIPPED_RESPONSE_HEADERS}
    return StreamingResponse(
        body_iter(),
        status_code=resp.status_code,
        headers=out_headers,
        media_type=resp.headers.get("content-type"),
    )


@app.websocket("/sandboxes/{sandbox_id}/pty/{pty_id}")
async def pty_bridge(websocket: WebSocket, sandbox_id: str, pty_id: str):
    """Bridge a browser WebSocket to opencode's PTY socket inside the sandbox.

    The orchestrator token is checked from the query string because browsers
    cannot set headers on a WebSocket handshake. In production the browser
    never holds this token — the backend does, and it is the backend that dials
    here, so this path is service-to-service.
    """
    token = websocket.query_params.get("token", "")
    if not settings.orchestrator_token or not secrets.compare_digest(token, settings.orchestrator_token):
        await websocket.close(code=4401)
        return

    state = mgr().get(sandbox_id) if manager else None
    if not state or state.status != "ready":
        await websocket.close(code=4404)
        return

    import websockets

    # Mint a single-use ticket; opencode requires one to open the PTY socket.
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            ticket_resp = await client.post(f"{state.opencode_url}/api/pty/{pty_id}/connect-token")
            ticket = (ticket_resp.json().get("data") or {}).get("ticket")
        except Exception as exc:  # noqa: BLE001
            print(f"[orchestrator] pty ticket failed for {sandbox_id}/{pty_id}: {exc!r}")
            await websocket.close(code=4500)
            return

    upstream_url = f"ws://{state.opencode_endpoint}/api/pty/{pty_id}/connect"
    if ticket:
        upstream_url += f"?ticket={ticket}"

    await websocket.accept()
    try:
        async with websockets.connect(upstream_url, max_size=None, ping_interval=20) as upstream:
            async def client_to_sandbox():
                while True:
                    msg = await websocket.receive()
                    if msg["type"] == "websocket.disconnect":
                        raise WebSocketDisconnect()
                    state.touch()
                    if (data := msg.get("bytes")) is not None:
                        await upstream.send(data)
                    elif (text := msg.get("text")) is not None:
                        await upstream.send(text)

            async def sandbox_to_client():
                async for message in upstream:
                    state.touch()
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            done, pending = await asyncio.wait(
                [asyncio.create_task(client_to_sandbox()), asyncio.create_task(sandbox_to_client())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[orchestrator] pty bridge error {sandbox_id}/{pty_id}: {exc!r}")
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, log_level="info")
