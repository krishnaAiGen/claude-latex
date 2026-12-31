"""Code mode API.

Everything the code-mode UI talks to. This layer owns authorization — every
route resolves the caller's role on the project before touching a sandbox —
and the orchestrator trusts it to have done so.

The agent conversation is proxied from opencode running inside the sandbox.
Two things make that safe to expose:

  * the browser never learns the sandbox address, the orchestrator token, or
    the supervisor token; it only ever names a project it can prove it owns;
  * every mutating tool call raises a permission request that is either shown
    to the user as an approval card or auto-approved by a server-side driver —
    mirroring how writing mode's `_drive_run` decides between the two.
"""
from __future__ import annotations

import asyncio
import codecs
import contextlib
import json
import uuid
from typing import AsyncIterator

import httpx
import sentry_sdk
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from app.config import settings
from app.db import AsyncSessionLocal, get_db
from app.middleware.auth import get_current_user, require_project_role
from app.models.code import CodeSession, SandboxAuditLog
from app.models.user import Project
from app.services.auth import decode_token
from app.services.collaboration import require_role
from app.services import code_sync
from app.services.computers import computers, workspaces
from app.services.sandbox_client import (
    SandboxNotRunning,
    SandboxUnavailable,
    sandbox_id_for,
)


async def _owner_only_on_a_computer(request: HTTPConnection) -> None:
    """A project on someone's own computer is theirs alone.

    Collaborators can normally run commands and read files here. In a sandbox
    that is the point; on a connected computer it would hand them the machine.
    """
    project_id = request.path_params.get("project_id")
    payload = decode_token(request.headers.get("authorization", "").removeprefix("Bearer ").strip())
    if not project_id or not payload:
        return  # not about a project, or signed out (pty_socket checks its own token)
    owner_id = await computers.owner_of(project_id)
    if owner_id and owner_id != payload.get("sub"):
        raise HTTPException(status_code=403, detail="This project runs on its owner's computer, so only they can open it")


router = APIRouter(prefix="/code", tags=["code"], dependencies=[Depends(_owner_only_on_a_computer)])

# Autonomous runs are driven server-side so they survive the browser closing.
# One driver per opencode session; the key is the session id.
_autonomous_drivers: dict[str, asyncio.Task] = {}


def _require_enabled() -> None:
    if not settings.code_mode:
        raise HTTPException(status_code=404, detail="Code mode is not enabled")


# ── request models ──────────────────────────────────────────────────────────
class ExecBody(BaseModel):
    command: str = Field(min_length=1, max_length=8000)
    cwd: str = ""
    timeout: int = Field(default=120, ge=1, le=900)


class WriteFileBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=8_000_000)
    # Fail if the path already exists, instead of replacing it.
    create: bool = False


class RenameBody(BaseModel):
    from_path: str = Field(min_length=1, max_length=1024)
    to_path: str = Field(min_length=1, max_length=1024)


class PathBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class SendBody(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    # "manual" surfaces every permission ask as an approval card; "autonomous"
    # auto-approves via the server-side driver. Same switch writing mode uses.
    edit_mode: str = "manual"
    model: str | None = None
    # What happens when a message arrives while the agent is still working.
    # "steer" interrupts the running turn and redirects it — what a user
    # expects when they type a correction mid-run. "queue" lets the turn finish
    # first. This is deliberately explicit: steering aborts in-flight tool
    # calls, so a client that resends (a retry, a double-click) with the
    # default would destroy work it did not mean to.
    delivery: str = Field(default="steer", pattern="^(steer|queue)$")


class ModeBody(BaseModel):
    autonomous: bool


class QuestionBody(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    # One list of chosen labels (or typed text) per question asked.
    # None dismisses the request, which the agent sees as "declined to answer".
    answers: list[list[str]] | None = None


class PermissionBody(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    reply: str = Field(pattern="^(once|always|reject)$")


# ── helpers ─────────────────────────────────────────────────────────────────
async def _project_or_404(db: AsyncSession, project_id: str) -> Project:
    project = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.source != "code":
        raise HTTPException(status_code=400, detail="Not a code project")
    # End the read transaction now: almost every caller's next await is an
    # orchestrator call that can run for seconds-to-minutes (cold sandbox
    # start, exec). Holding the transaction across that await pins a pooled
    # connection idle-in-transaction until RDS kills it. Sessions here are
    # expire_on_commit=False, so the returned object stays fully usable and
    # any later statement simply opens a fresh transaction.
    await db.commit()
    return project


def _owner_scope(project: Project) -> tuple[str, str]:
    """Sandboxes are keyed to the project OWNER, not the caller.

    A collaborator opening a shared project must land in the same sandbox as
    everyone else — otherwise each member would get a private copy of the
    workspace and their edits would never meet.
    """
    return str(project.user_id), str(project.id)


async def _audit(user_id: str, project_id: str, action: str, detail: str | None, actor: str = "user") -> None:
    try:
        async with AsyncSessionLocal() as db:
            db.add(SandboxAuditLog(
                id=uuid.uuid4(), user_id=uuid.UUID(user_id), project_id=uuid.UUID(project_id),
                action=action, detail=(detail or "")[:4000] or None, actor=actor,
            ))
            await db.commit()
    except Exception as exc:  # noqa: BLE001 - auditing must never break the request
        sentry_sdk.capture_exception(exc)
        print(f"[code] audit write failed ({action}): {exc!r}")


async def _ensure_sandbox(project: Project, *, model: str | None = None) -> dict:
    owner_id, project_id = _owner_scope(project)
    try:
        return await workspaces.ensure_sandbox(owner_id, project_id, model=model)
    except SandboxUnavailable as exc:
        status = 503 if exc.status not in (503, 504) else exc.status
        raise HTTPException(status_code=status, detail=str(exc))


def _sandbox_id(project: Project) -> str:
    owner_id, project_id = _owner_scope(project)
    return sandbox_id_for(owner_id, project_id)


async def _supervisor(project: Project, path: str, *, method: str = "GET",
                      json_body: dict | None = None, params: dict | None = None) -> dict:
    resp = await workspaces.call(
        _sandbox_id(project), "supervisor", path,
        method=method, json_body=json_body, params=params,
    )
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("error") or resp.json().get("detail") or "sandbox error"
        except Exception:  # noqa: BLE001
            detail = "sandbox error"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


async def _computer_copy(project: Project) -> bytes | None:
    """The last copy of a project whose computer is off, to look at meanwhile."""
    sandbox_id = _sandbox_id(project)
    if not await computers.is_linked(sandbox_id) or computers.is_online(sandbox_id):
        return None
    return await code_sync.load(*_owner_scope(project), code_sync.MIRROR)


async def _iter_sse(sandbox_id: str, path: str, params: dict | None = None):
    """Yield parsed events from an SSE endpoint inside the sandbox."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    buffer = ""
    async for chunk in workspaces.stream(
        sandbox_id, "opencode", path, params=params, passive=True
    ):
        buffer += decoder.decode(chunk)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if not line.startswith("data:"):
                continue
            try:
                yield json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue


# Requests a human has to answer. opencode publishes these ONLY on the global
# feed; they never reach the per-session one.
_INTERACTIVE_PREFIXES = ("permission.", "question.")
# Live typing. Also global-feed only: the per-session feed carries finished
# blocks, so without these a long answer appears all at once at the end.
_DELTA_TYPES = {
    "session.next.text.delta": "textID",
    "session.next.reasoning.delta": "reasoningID",
    "session.next.tool.input.delta": "callID",
}
_DELTA_FLUSH_SECONDS = 0.1
_WATCH_INTERVAL = 2.0


async def _session_id_of(project_id) -> str | None:
    async with AsyncSessionLocal() as db:
        return (await db.execute(
            select(CodeSession.opencode_session_id).where(CodeSession.project_id == project_id)
        )).scalar_one_or_none()


async def _is_active(sandbox_id: str, session_id: str, *, passive: bool = True) -> bool:
    """Whether opencode is working on this session right now.

    The events alone cannot answer that: a turn cut short by a declined
    permission, an interrupt or a crash simply stops producing any.
    """
    resp = await workspaces.call(sandbox_id, "opencode", "api/session/active", passive=passive)
    return resp.status_code < 400 and session_id in (resp.json().get("data") or {})


async def _pending(sandbox_id: str, session_id: str, kind: str) -> list[dict]:
    resp = await workspaces.call(
        sandbox_id, "opencode", f"api/session/{session_id}/{kind}", passive=True
    )
    return (resp.json().get("data") or []) if resp.status_code < 400 else []


async def _files_version(sandbox_id: str) -> str | None:
    resp = await workspaces.call(sandbox_id, "supervisor", "fs/version", passive=True)
    return resp.json().get("version") if resp.status_code < 400 else None


async def _workspace_events(project: Project, session_id: str | None, after: str | None = None):
    """Everything the workspace needs to stay current, as one feed.

      * the session's own durable events, resumable from `after`;
      * live typing and human-facing requests, from opencode's global feed;
      * `workspace.state`, every couple of seconds: whether the agent is
        working, what is waiting for an answer, and a marker that changes when
        any file does.

    The last one is what makes the UI self-correcting. A missed or absent event
    used to leave it wrong for good — an agent that had stopped still showing
    "Thinking…", an approval nobody was shown, a file that never appeared.
    """
    sandbox_id = _sandbox_id(project)
    queue: asyncio.Queue = asyncio.Queue(maxsize=5000)
    tasks: list[asyncio.Task] = []
    deltas: dict[tuple[str, str], dict] = {}

    async def session_feed() -> None:
        params = {"after": after} if after else None
        async for event in _iter_sse(sandbox_id, f"api/session/{session_id}/event", params):
            await queue.put(event)

    async def global_feed() -> None:
        async for event in _iter_sse(sandbox_id, "api/event"):
            etype = event.get("type", "")
            data = event.get("data") or {}
            # Never leak one session's traffic into another's stream.
            if data.get("sessionID") not in (None, session_id):
                continue
            if id_field := _DELTA_TYPES.get(etype):
                key = (etype, f"{data.get('assistantMessageID')}:{data.get(id_field)}")
                if held := deltas.get(key):
                    held["data"]["delta"] += data.get("delta") or ""
                else:
                    deltas[key] = event
            elif etype.startswith(_INTERACTIVE_PREFIXES):
                await queue.put(event)

    async def flush_deltas() -> None:
        # One frame per ~100ms instead of one per token.
        while True:
            await asyncio.sleep(_DELTA_FLUSH_SECONDS)
            for key in list(deltas):
                await queue.put(deltas.pop(key))

    async def watch() -> None:
        nonlocal session_id
        failures = 0
        while True:
            if session_id is None:
                # Opening the page before ever messaging the agent is the normal
                # first visit; attach as soon as the first prompt creates one.
                session_id = await _session_id_of(project.id)
            if session_id and len(tasks) == 1:
                tasks.extend(asyncio.create_task(run(f)) for f in (session_feed, global_feed, flush_deltas))
            try:
                version = await _files_version(sandbox_id)
                active = bool(session_id) and await _is_active(sandbox_id, session_id)
                permissions = questions = []
                if active:
                    permissions, questions = await asyncio.gather(
                        _pending(sandbox_id, session_id, "permission"),
                        _pending(sandbox_id, session_id, "question"),
                    )
                failures = 0
                await queue.put({"type": "workspace.state", "data": {
                    "active": active, "files": version,
                    "permissions": permissions, "questions": questions,
                }})
            except SandboxNotRunning:
                raise
            except (SandboxUnavailable, ValueError):
                failures += 1
                if failures >= 3:
                    raise
            await asyncio.sleep(_WATCH_INTERVAL)

    async def run(part) -> None:
        """Any part ending ends the feed; the client reconnects from its cursor."""
        try:
            await part()
        except SandboxNotRunning as exc:
            await queue.put({"type": "workspace.stopped", "data": {"status": exc.state}})
        except SandboxUnavailable as exc:
            print(f"[code] feed for {sandbox_id} dropped: {exc}")
            await queue.put({"type": "sandbox.error", "data": {"message": "Lost contact with the sandbox."}})
        except httpx.HTTPError as exc:
            print(f"[code] feed for {sandbox_id} dropped: {exc!r}")
        except Exception as exc:  # noqa: BLE001
            sentry_sdk.capture_exception(exc)
            print(f"[code] feed for {sandbox_id} failed: {exc!r}")
        await queue.put(None)

    tasks.append(asyncio.create_task(run(watch)))
    try:
        while (item := await queue.get()) is not None:
            yield item
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _opencode(project: Project, path: str, *, method: str = "GET",
                    json_body: dict | None = None, params: dict | None = None) -> dict:
    resp = await workspaces.call(
        _sandbox_id(project), "opencode", path,
        method=method, json_body=json_body, params=params,
    )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"agent error ({resp.status_code})")
    try:
        return resp.json()
    except Exception:  # noqa: BLE001
        return {}


# ── sandbox lifecycle ───────────────────────────────────────────────────────
@router.post("/projects/{project_id}/sandbox")
async def start_sandbox(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    state = await _ensure_sandbox(project)
    await _audit(user["id"], project_id, "sandbox.start", state.get("status"))
    return {"sandbox": state}


@router.get("/projects/{project_id}/sandbox")
async def sandbox_status(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    state = await workspaces.get_sandbox(_sandbox_id(project))
    return {"sandbox": state or {"status": "stopped"}}


@router.post("/projects/{project_id}/sandbox/stop")
async def stop_sandbox(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if await computers.is_linked(_sandbox_id(project)):
        raise HTTPException(status_code=409, detail="This project runs on your computer. Stop it there.")
    await workspaces.stop_sandbox(_sandbox_id(project))
    await _audit(user["id"], project_id, "sandbox.stop", None)
    return {"ok": True}


# ── filesystem ──────────────────────────────────────────────────────────────
@router.get("/projects/{project_id}/files")
async def list_files(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if (copy := await _computer_copy(project)) is not None:
        return await asyncio.to_thread(code_sync.listing, copy)
    return await _supervisor(project, "fs/tree")


@router.get("/projects/{project_id}/file")
async def read_file(
    project_id: str,
    path: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if (copy := await _computer_copy(project)) is not None:
        content, problem = await asyncio.to_thread(code_sync.read, copy, path)
        if problem:
            raise HTTPException(status_code=404, detail=problem)
        return {"path": path, "content": content, "size": len(content)}
    return await _supervisor(project, "fs/read", params={"path": path})


@router.put("/projects/{project_id}/file")
async def write_file(
    project_id: str,
    body: WriteFileBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    result = await _supervisor(project, "fs/write", method="POST",
                               json_body={"path": body.path, "content": body.content,
                                          "create": body.create})
    await _audit(user["id"], project_id, "file.write", body.path)
    return result


@router.post("/projects/{project_id}/folder")
async def create_folder(
    project_id: str,
    body: PathBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    result = await _supervisor(project, "fs/mkdir", method="POST",
                               json_body={"path": body.path, "create": True})
    await _audit(user["id"], project_id, "folder.create", body.path)
    return result


@router.post("/projects/{project_id}/file/delete")
async def delete_file(
    project_id: str,
    body: PathBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    result = await _supervisor(project, "fs/delete", method="POST", json_body={"path": body.path})
    await _audit(user["id"], project_id, "file.delete", body.path)
    return result


@router.post("/projects/{project_id}/file/rename")
async def rename_file(
    project_id: str,
    body: RenameBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    return await _supervisor(project, "fs/rename", method="POST",
                             json_body={"from": body.from_path, "to": body.to_path})


@router.get("/projects/{project_id}/sandbox/stats")
async def sandbox_stats(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """Live CPU/memory for the sandbox meters."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    try:
        return await workspaces.sandbox_stats(_sandbox_id(project))
    except SandboxUnavailable:
        return {"status": "stopped", "cpu_percent": None, "memory_bytes": None}


@router.get("/projects/{project_id}/vcs/status")
async def vcs_status(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """Per-file additions/deletions against git HEAD.

    Drives the file tree's change badges and status dots. Richer than
    `git/status`, which only reports porcelain codes.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    sandbox_id = _sandbox_id(project)
    # Branch and per-file status are separate upstream calls; the UI needs both
    # together on every refresh, so they are fetched concurrently and returned
    # as one payload rather than costing the client two round trips.
    status_resp, vcs_resp = await asyncio.gather(
        workspaces.call(sandbox_id, "opencode", "vcs/status"),
        workspaces.call(sandbox_id, "opencode", "vcs"),
        return_exceptions=True,
    )
    files = []
    if not isinstance(status_resp, BaseException) and status_resp.status_code < 400:
        files = status_resp.json()
    branch = None
    if not isinstance(vcs_resp, BaseException) and vcs_resp.status_code < 400:
        branch = (vcs_resp.json() or {}).get("branch")
    return {"files": files, "branch": branch}


@router.get("/projects/{project_id}/vcs/diff")
async def vcs_diff(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """Unified patches for the working tree, for the editor's diff view."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    # `mode` is required and only accepts "git" | "branch"; git is the working
    # tree against HEAD, which is what the editor shows.
    resp = await workspaces.call(
        _sandbox_id(project), "opencode", "vcs/diff", params={"mode": "git"}
    )
    if resp.status_code >= 400:
        return {"files": []}
    return {"files": resp.json()}


@router.get("/projects/{project_id}/chat/todo")
async def chat_todo(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """The agent's own task list, for the plan card."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    if not row:
        return {"todos": []}
    resp = await workspaces.call(
        _sandbox_id(project), "opencode", f"session/{row.opencode_session_id}/todo"
    )
    if resp.status_code >= 400:
        return {"todos": []}
    payload = resp.json()
    return {"todos": payload if isinstance(payload, list) else payload.get("data", [])}


@router.get("/projects/{project_id}/models")
async def list_models(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """Models this project may use.

    Served from the backend allowlist, not from the sandbox — a sandbox does
    not get to widen its own model choice. See llm_gateway._check_model.
    """
    _require_enabled()
    await _project_or_404(db, project_id)
    default = settings.code_model.partition("/")[2] or settings.code_model
    return {
        "models": [{"id": m, "label": m.split("/")[-1]} for m in settings.code_allowed_models],
        "default": default,
    }


@router.get("/projects/{project_id}/git/status")
async def git_status(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    return await _supervisor(project, "git/status")


@router.post("/projects/{project_id}/exec")
async def exec_command(
    project_id: str,
    body: ExecBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    await _audit(user["id"], project_id, "exec", body.command)
    try:
        return await workspaces.exec(
            _sandbox_id(project), body.command, cwd=body.cwd, timeout=body.timeout
        )
    except SandboxUnavailable as exc:
        if exc.status == 409:
            raise HTTPException(status_code=409, detail="Sandbox is not running")
        raise HTTPException(status_code=exc.status, detail=str(exc))


# ── terminal ────────────────────────────────────────────────────────────────
@router.post("/projects/{project_id}/pty")
async def create_pty(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Open a shell in the sandbox and return its id.

    The browser then connects a WebSocket to /pty/{pty_id}/ws. It never learns
    the sandbox address or the orchestrator token — the backend holds both.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    await _ensure_sandbox(project)
    state = await workspaces.get_sandbox(_sandbox_id(project)) or {}
    cwd = (state.get("computer") or {}).get("folder") or "/workspace"
    created = await _opencode(project, "api/pty", method="POST",
                              json_body={"command": "bash", "cwd": cwd})
    pty_id = (created.get("data") or {}).get("id")
    if not pty_id:
        raise HTTPException(status_code=502, detail="sandbox did not open a terminal")
    await _audit(user["id"], project_id, "pty.create", pty_id)
    return {"pty_id": pty_id}


@router.post("/projects/{project_id}/pty/{pty_id}/resize")
async def resize_pty(
    project_id: str,
    pty_id: str,
    rows: int = Query(ge=1, le=500),
    cols: int = Query(ge=1, le=500),
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    await _opencode(project, f"api/pty/{pty_id}", method="PUT",
                    json_body={"size": {"rows": rows, "cols": cols}})
    return {"ok": True}


@contextlib.asynccontextmanager
async def _pty(sandbox_id: str, pty_id: str):
    """An open terminal, as (send, incoming messages), wherever it runs."""
    if await computers.is_linked(sandbox_id):
        exchange = await computers.link(sandbox_id).open({"op": "pty", "pty_id": pty_id})
        try:
            yield exchange.send, exchange.frames()
        finally:
            await exchange.close()
        return

    import websockets

    base = settings.orchestrator_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://")
    url = f"{base}/sandboxes/{sandbox_id}/pty/{pty_id}?token={settings.orchestrator_token}"
    async with websockets.connect(url, max_size=None, ping_interval=20) as upstream:
        yield upstream.send, upstream


@router.websocket("/projects/{project_id}/pty/{pty_id}/ws")
async def pty_socket(websocket: WebSocket, project_id: str, pty_id: str):
    """Bridge the browser's terminal socket to the sandbox's PTY.

    Browsers cannot set headers on a WebSocket handshake, so the session token
    arrives as a query parameter. That is acceptable only because it is the
    user's own short-lived token over TLS and it never reaches the sandbox —
    but it does mean the token can land in proxy access logs, so this route
    must not be logged with query strings in production.
    """
    if not settings.code_mode:
        await websocket.close(code=4404)
        return

    token = websocket.query_params.get("token", "")
    payload = decode_token(token) if token else None
    if not payload or "sub" not in payload:
        await websocket.close(code=4401)
        return
    user_id = payload["sub"]

    async with AsyncSessionLocal() as db:
        project = (await db.execute(
            select(Project).where(Project.id == project_id)
        )).scalar_one_or_none()
        if not project or project.source != "code":
            await websocket.close(code=4404)
            return
        try:
            await require_role(db, project_id, user_id, "editor")
        except PermissionError:
            await websocket.close(code=4403)
            return

        if await computers.is_linked(_sandbox_id(project)) and str(project.user_id) != user_id:
            await websocket.close(code=4403)
            return

    await websocket.accept()
    try:
        async with _pty(_sandbox_id(project), pty_id) as (send, received):
            async def to_sandbox():
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        return
                    data = message.get("bytes")
                    await send(message.get("text") if data is None else data)

            async def to_browser():
                async for message in received:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            done, pending = await asyncio.wait(
                [asyncio.create_task(to_sandbox()), asyncio.create_task(to_browser())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[code] pty bridge failed for {project_id}/{pty_id}: {exc!r}")
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()


_HISTORY_MAX_PAGES = 200


# ── agent chat ──────────────────────────────────────────────────────────────
def _model_ref(model: str | None) -> dict:
    """The model to use, in opencode's {providerID, id} shape.

    Must be passed explicitly when creating a session. Without it opencode
    assigns the session whatever its own default provider is — which is not
    our gateway, so the first turn fails with the upstream provider's auth
    error and never bills through us.
    """
    provider, _, default = settings.code_model.partition("/")
    slug = (model or default).removeprefix(f"{provider}/")
    if slug not in settings.code_allowed_models:
        raise HTTPException(status_code=400, detail=f"{slug} is not available in code mode")
    return {"providerID": provider, "id": slug}


async def _get_or_create_session(db: AsyncSession, project: Project, model: dict | None) -> CodeSession:
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    # Same idle-in-transaction discipline as _project_or_404: the calls below
    # go to the sandbox and can stall; don't sit in a transaction meanwhile.
    await db.commit()

    if row:
        # Confirm the session still exists in the sandbox. A reaped-and-restarted
        # sandbox keeps its state volume, so it usually does — but if the volume
        # was rebuilt, a stale pointer would make every prompt 404 forever.
        resp = await workspaces.call(
            _sandbox_id(project), "opencode", f"api/session/{row.opencode_session_id}"
        )
        if resp.status_code < 400:
            # A session keeps the model it was created with, so a different
            # choice in the picker has to be applied to it.
            current = (resp.json().get("data") or {}).get("model") or {}
            if model and any(current.get(k) != v for k, v in model.items()):
                await _opencode(project, f"api/session/{row.opencode_session_id}/model",
                                method="POST", json_body={"model": model})
            return row
        print(f"[code] opencode session {row.opencode_session_id} is gone; starting a new one")

    created = await _opencode(project, "api/session", method="POST",
                              json_body={"model": model or _model_ref(None)})
    session_id = (created.get("data") or {}).get("id")
    if not session_id:
        raise HTTPException(status_code=502, detail="agent did not return a session")

    if row:
        row.opencode_session_id = session_id
        row.last_seq = 0
    else:
        row = CodeSession(
            id=uuid.uuid4(), project_id=project.id, user_id=project.user_id,
            opencode_session_id=session_id, last_seq=0,
        )
        db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@router.post("/projects/{project_id}/chat/send")
async def chat_send(
    project_id: str,
    body: SendBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    model = _model_ref(body.model) if body.model else None
    await _ensure_sandbox(project)
    session = await _get_or_create_session(db, project, model)
    session_id = session.opencode_session_id

    # Before the prompt, not after: the agent can raise its first permission
    # request before a driver started afterwards is listening. A manual message
    # also has to end any driver left from an autonomous one, or it would go on
    # approving things the user asked to be consulted about.
    if body.edit_mode == "autonomous":
        _start_autonomous_driver(project, session_id, user["id"])
    else:
        _stop_autonomous_driver(session_id)

    try:
        await _opencode(project, f"api/session/{session_id}/prompt", method="POST",
                        json_body={"prompt": {"text": body.text}, "delivery": body.delivery})
    except Exception:
        _stop_autonomous_driver(session_id)
        raise
    await _audit(user["id"], project_id, "chat.send", body.text[:200])

    return {"session_id": session.opencode_session_id, "last_seq": session.last_seq}


@router.get("/projects/{project_id}/chat/stream")
async def chat_stream(
    project_id: str,
    request: Request,
    after: str | None = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
):
    """The workspace's live feed. See `_workspace_events`.

    `after` is opencode's durable cursor. Passing the last seq the client saw
    makes a dropped connection resume exactly where it left off, which is the
    same guarantee writing mode's SSE transport already provides.

    Deliberately NOT `Depends(get_db)`: FastAPI holds a request-scoped session
    for the whole request, and this one lives as long as the agent run. That
    pins a pooled connection idle-in-transaction for minutes and exhausts the
    pool — the exact failure `middleware/auth.py` documents. Short sessions are
    opened where they are actually needed instead.
    """
    _require_enabled()
    async with AsyncSessionLocal() as db:
        project = await _project_or_404(db, project_id)
    session_id = await _session_id_of(project.id)

    async def relay() -> AsyncIterator[bytes]:
        async for event in _workspace_events(project, session_id, after):
            if await request.is_disconnected():
                break
            yield f"data: {json.dumps(event)}\n\n".encode()

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/projects/{project_id}/chat/history")
async def chat_history(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """The whole conversation as events, oldest first.

    opencode serves these 100 at a time FROM THE START, so a single page is
    only the beginning of any real conversation.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    session_id = await _session_id_of(project.id)
    events: list[dict] = []
    if not session_id:
        return {"data": events, "session_id": None}

    after: int | None = None
    for _ in range(_HISTORY_MAX_PAGES):
        params = {"limit": "100"} | ({"after": str(after)} if after is not None else {})
        resp = await workspaces.call(
            _sandbox_id(project), "opencode",
            f"api/session/{session_id}/history", params=params,
        )
        if resp.status_code >= 400:
            # A pointer to a session the sandbox no longer has — the volume was
            # rebuilt, say. `chat/send` repairs this by starting a new session;
            # an empty history is the honest answer until then.
            print(f"[code] history unavailable for {session_id} ({resp.status_code})")
            return {"data": events, "session_id": session_id, "stale": True}
        payload = resp.json()
        page = payload.get("data") or []
        events.extend(page)
        last = (page[-1].get("durable") or {}).get("seq") if page else None
        if not payload.get("hasMore") or last is None or last == after:
            break
        after = last
    return {"data": events, "session_id": session_id}


@router.get("/projects/{project_id}/chat/permissions")
async def chat_pending_permissions(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """Permission requests currently awaiting an answer.

    Permission asks are live-only events: they are published on the global
    event feed and never land in the session's durable history. A client that
    was not connected at the instant one fired — a page refresh, a reconnect, a
    second browser tab opened mid-run — would otherwise never see the card, and
    the agent would wait forever for an answer nobody was asked for.

    So the client reconciles against this on every (re)connect rather than
    relying on having caught the event.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    if not row:
        return {"data": []}
    result = await _opencode(project, f"api/session/{row.opencode_session_id}/permission")
    return {"data": result.get("data") or []}


@router.post("/projects/{project_id}/chat/permission")
async def chat_permission(
    project_id: str,
    body: PermissionBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No agent session for this project")

    await _opencode(
        project,
        f"api/session/{row.opencode_session_id}/permission/{body.request_id}/reply",
        method="POST", json_body={"reply": body.reply},
    )
    await _audit(user["id"], project_id, "permission.reply", f"{body.request_id}:{body.reply}")
    return {"ok": True}


@router.post("/projects/{project_id}/chat/question")
async def chat_question(
    project_id: str,
    body: QuestionBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Answer (or dismiss) a question the agent has stopped to ask."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    session_id = await _session_id_of(project.id)
    if not session_id:
        raise HTTPException(status_code=404, detail="No agent session for this project")
    path = f"api/session/{session_id}/question/{body.request_id}"
    if body.answers is None:
        await _opencode(project, f"{path}/reject", method="POST")
    else:
        await _opencode(project, f"{path}/reply", method="POST",
                        json_body={"answers": body.answers})
    return {"ok": True}


@router.post("/projects/{project_id}/chat/mode")
async def chat_mode(
    project_id: str,
    body: ModeBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Switch a run between automatic and manual approval while it is going.

    Also how a run gets its driver back after a backend restart: drivers live
    in memory, so without this the agent would wait on approvals for ever.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if session_id := await _session_id_of(project.id):
        if body.autonomous:
            _start_autonomous_driver(project, session_id, user["id"])
        else:
            _stop_autonomous_driver(session_id)
    return {"ok": True}


@router.post("/projects/{project_id}/chat/interrupt")
async def chat_interrupt(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    if not row:
        return {"ok": True}

    _stop_autonomous_driver(row.opencode_session_id)
    await _opencode(project, f"api/session/{row.opencode_session_id}/interrupt", method="POST")
    return {"ok": True}


# ── autonomous driver ───────────────────────────────────────────────────────
_DRIVER_POLL_SECONDS = 1.5
# How long a driver outlasts its run. Covers the gap between being started and
# the prompt it was started for reaching the agent.
_DRIVER_IDLE_SECONDS = 15.0
# Give up on a sandbox that has not answered for this long.
_DRIVER_LOST_SECONDS = 120.0


def _start_autonomous_driver(project: Project, session_id: str, user_id: str) -> None:
    # Always a fresh one, so a new message gets the full idle allowance.
    _stop_autonomous_driver(session_id)
    task = asyncio.create_task(_drive_autonomous(project, session_id, user_id))
    _autonomous_drivers[session_id] = task

    def forget(done: asyncio.Task) -> None:
        # Only if still ours: a replacement may already be registered.
        if _autonomous_drivers.get(session_id) is done:
            del _autonomous_drivers[session_id]

    task.add_done_callback(forget)


def _stop_autonomous_driver(session_id: str) -> None:
    task = _autonomous_drivers.pop(session_id, None)
    if task and not task.done():
        task.cancel()


async def _drive_autonomous(project: Project, session_id: str, user_id: str) -> None:
    """Auto-approve permission requests for an autonomous run.

    Runs server-side rather than in the browser so closing the tab does not
    strand the agent waiting on an approval nobody will ever give. Every
    auto-approval is written to the audit log with actor="agent" so the
    decision is still attributable.

    Note the gate is never disabled in the sandbox — opencode still raises each
    request. That keeps manual and autonomous on one code path, and means a
    driver crash fails closed (the agent stalls) rather than open.

    The event feed only wakes this up; what gets approved comes from asking
    which requests are open. Requests are announced once, live, so a driver
    that relied on hearing them stalled the agent for good whenever it
    connected a moment late or its feed dropped.
    """
    sandbox_id = _sandbox_id(project)
    project_id = str(project.id)
    wake = asyncio.Event()

    async def listen() -> None:
        while True:
            with contextlib.suppress(SandboxUnavailable, httpx.HTTPError):
                async for event in _iter_sse(sandbox_id, "api/event"):
                    if event.get("type") == "permission.v2.asked":
                        wake.set()
            await asyncio.sleep(1.0)

    async def approve(request: dict) -> None:
        resp = await workspaces.call(
            sandbox_id, "opencode",
            f"api/session/{session_id}/permission/{request['id']}/reply",
            method="POST", json_body={"reply": "once"},
        )
        if resp.status_code < 400:
            await _audit(
                user_id, project_id, "permission.reply",
                f"{request.get('action')}:{','.join(request.get('resources') or [])[:200]}",
                actor="agent",
            )

    listener = asyncio.create_task(listen())
    now = asyncio.get_running_loop().time
    last_active = last_contact = now()
    try:
        while now() - last_active < _DRIVER_IDLE_SECONDS and now() - last_contact < _DRIVER_LOST_SECONDS:
            wake.clear()
            try:
                for request in await _pending(sandbox_id, session_id, "permission"):
                    await approve(request)
                # Not passive: a run in progress is use, and must not be reaped
                # just because nobody has the page open.
                active = await _is_active(sandbox_id, session_id, passive=False)
                last_contact = now()
                if active:
                    last_active = last_contact
            except SandboxNotRunning:
                return
            except (SandboxUnavailable, ValueError) as exc:
                print(f"[code] autonomous driver for {session_id} retrying: {exc}")
                last_active = now()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), _DRIVER_POLL_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        sentry_sdk.capture_exception(exc)
        print(f"[code] autonomous driver for {session_id} died: {exc!r}")
    finally:
        listener.cancel()
