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
import re
import uuid
from typing import Annotated, AsyncIterator
from weakref import WeakValueDictionary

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
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from app.config import settings
from app.db import AsyncSessionLocal, get_db
from app.middleware.auth import get_current_user, require_project_role
from app.models.code import CodeSession, SandboxAuditLog
from app.models.user import Project
from app.services.auth import decode_token
from app.services.collaboration import require_role
from app.connector import files as connector_files
from app.services import code_chats, code_complete, code_sync, usage_tracker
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
# Hand over a chat's waiting messages, one per free agent. Keyed by chat id.
_dispatchers: dict[str, asyncio.Task] = {}
# Held while deciding whether a message goes to the agent or waits, so that
# sending, handing over and stopping can't interleave. Keyed by chat id.
_chat_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

# Which of the project's chats a request is about; the first when left out.
ChatId = Annotated[str | None, Query(max_length=36)]


def _require_enabled() -> None:
    if not settings.code_mode:
        raise HTTPException(status_code=404, detail="Code mode is not enabled")


# ── request models ──────────────────────────────────────────────────────────
class ExecBody(BaseModel):
    command: str = Field(min_length=1, max_length=8000)
    cwd: str = ""
    timeout: int = Field(default=120, ge=1, le=900)
    # Save what plt.show() would have shown, since there is no screen.
    figures: bool = False


class WriteFileBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=8_000_000)
    # Fail if the path already exists, instead of replacing it.
    create: bool = False


class CompleteBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    before: str = Field(max_length=20_000)
    after: str = Field(default="", max_length=20_000)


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


async def _chats(project: Project) -> list[CodeSession]:
    return await code_chats.list_chats(project.id, await computers.is_linked(_sandbox_id(project)))


async def _chat_of(project: Project, chat: str | None) -> CodeSession | None:
    return code_chats.pick(await _chats(project), chat)


def _lock_of(chat_id: uuid.UUID) -> asyncio.Lock:
    return _chat_locks.setdefault(str(chat_id), asyncio.Lock())


async def _active_sessions(sandbox_id: str, *, passive: bool = True) -> set[str]:
    """The sessions opencode is working on right now.

    The events alone cannot answer that: a turn cut short by a declined
    permission, an interrupt or a crash simply stops producing any.
    """
    resp = await workspaces.call(sandbox_id, "opencode", "api/session/active", passive=passive)
    return set(resp.json().get("data") or {}) if resp.status_code < 400 else set()


async def _pending(sandbox_id: str, session_id: str, kind: str) -> list[dict]:
    resp = await workspaces.call(
        sandbox_id, "opencode", f"api/session/{session_id}/{kind}", passive=True
    )
    return (resp.json().get("data") or []) if resp.status_code < 400 else []


async def _files_version(sandbox_id: str) -> str | None:
    resp = await workspaces.call(sandbox_id, "supervisor", "fs/version", passive=True)
    return resp.json().get("version") if resp.status_code < 400 else None


async def _workspace_events(project: Project, chat_id: str | None, after: str | None = None):
    """Everything the workspace needs to stay current, as one feed.

      * the session's own durable events, resumable from `after`;
      * live typing and human-facing requests, from opencode's global feed;
      * `workspace.state`, every couple of seconds: whether the agent is
        working, what is waiting for an answer, and a marker that changes when
        any file does; plus the messages waiting for it, and whether the
        project's other chats are working or need the user.

    The last one is what makes the UI self-correcting. A missed or absent event
    used to leave it wrong for good — an agent that had stopped still showing
    "Thinking…", an approval nobody was shown, a file that never appeared.
    """
    sandbox_id = _sandbox_id(project)
    session_id: str | None = None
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
            chats = await _chats(project)
            chat = code_chats.pick(chats, chat_id)
            if session_id is None and chat:
                # Opening the page before ever messaging the agent is the normal
                # first visit; attach as soon as the first prompt creates one.
                session_id = chat.opencode_session_id
            if session_id and len(tasks) == 1:
                tasks.extend(asyncio.create_task(run(f)) for f in (session_feed, global_feed, flush_deltas))
            for c in chats:
                if code_chats.waiting(c):
                    # Normally running already; not after a restart.
                    _start_dispatcher(project, c.id)
            try:
                version = await _files_version(sandbox_id)
                working = await _active_sessions(sandbox_id) if any(c.opencode_session_id for c in chats) else set()

                async def asks(session: str) -> tuple[list[dict], list[dict]]:
                    return await asyncio.gather(
                        _pending(sandbox_id, session, "permission"),
                        _pending(sandbox_id, session, "question"),
                    )

                busy = [c.opencode_session_id for c in chats if c.opencode_session_id in working]
                open_asks = dict(zip(busy, await asyncio.gather(*map(asks, busy))))
                permissions, questions = open_asks.get(session_id, ([], []))
                failures = 0
                await queue.put({"type": "workspace.state", "data": {
                    "active": session_id in working, "files": version,
                    "permissions": permissions, "questions": questions,
                    "queue": code_chats.public_queue(chat),
                    "chats": [{
                        "id": str(c.id), "title": c.title,
                        "active": c.opencode_session_id in working,
                        "asking": any(open_asks.get(c.opencode_session_id, ())),
                    } for c in chats],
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


@router.get("/projects/{project_id}/file/raw")
async def read_raw_file(
    project_id: str,
    path: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """A file's bytes, for what isn't text: pictures, PDFs, sound."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if (copy := await _computer_copy(project)) is not None:
        content = await asyncio.to_thread(code_sync.read_raw, copy, path)
        if content is None:
            raise HTTPException(status_code=404, detail="not found")
    else:
        resp = await workspaces.call(_sandbox_id(project), "supervisor", "fs/raw", params={"path": path})
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error") or "sandbox error"
            except ValueError:
                detail = "sandbox error"
            if detail == "no such route":  # a connector downloaded before this existed
                detail = ("The program on your computer is an older version. Use “Connect my computer” "
                          "again to get the new one, then this file can be shown.")
            raise HTTPException(status_code=resp.status_code, detail=detail)
        content = resp.content
    # Never a type the browser would open as a page on this address.
    return Response(content, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"})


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


@router.get("/projects/{project_id}/download")
async def download(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """The project's files as a zip. Installed packages, git history and very
    large files stay behind; the header says how many files were too large."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    try:
        data = await workspaces.archive(*_owner_scope(project))
    except SandboxUnavailable as exc:
        raise HTTPException(status_code=exc.status, detail="Couldn't collect the files. Please try again.")
    if data is None:
        raise HTTPException(status_code=404, detail="There's no copy of these files yet. Connect the computer first.")
    folder = re.sub(r"[^A-Za-z0-9._-]+", "-", project.name).strip("-.") or "project"
    bundle, left_out = await asyncio.to_thread(code_sync.to_zip, data, folder)
    return Response(bundle, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{folder}.zip"',
        "X-Left-Out": str(len(left_out)),
        "Access-Control-Expose-Headers": "X-Left-Out",
    })


@router.post("/projects/{project_id}/complete")
async def complete(
    project_id: str,
    body: CompleteBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
):
    """A suggestion for what to type next. Empty whenever there isn't a good
    one: nobody asked for it, so nothing here is worth an error message.

    No `Depends(get_db)`: it would hold a connection during the model call."""
    _require_enabled()
    nothing = {"text": ""}
    if connector_files.is_secret(body.path.rsplit("/", 1)[-1]):
        return nothing  # passwords and keys are not sent to a model
    payer = await usage_tracker.payer_with_credit(user["id"], project_id)
    if not payer:
        return nothing
    try:
        text, usage = await code_complete.suggest(body.path, body.before, body.after)
    except (httpx.HTTPError, ValueError) as exc:
        print(f"[code] suggestion failed: {exc!r}")
        return nothing
    try:
        await usage_tracker.record_usage(
            user_id=user["id"], project_id=project_id, billed_user_id=payer,
            category="code", source="code_autocomplete", model=settings.code_complete_model,
            input_tokens=usage.get("prompt_tokens", 0), output_tokens=usage.get("completion_tokens", 0))
    except Exception as exc:  # noqa: BLE001 - billing must not lose the suggestion
        sentry_sdk.capture_exception(exc)
    return {"text": text}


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
    chat: ChatId = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """The agent's own task list, for the plan card."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = await _chat_of(project, chat)
    if not row or not row.opencode_session_id:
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
            _sandbox_id(project), body.command, cwd=body.cwd, timeout=body.timeout, figures=body.figures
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


async def _open_session(project: Project, chat: CodeSession, model: dict | None) -> str:
    """The chat's opencode session, started if it has none that still exists."""
    if session_id := chat.opencode_session_id:
        # Confirm the session still exists in the sandbox. A reaped-and-restarted
        # sandbox keeps its state volume, so it usually does — but if the volume
        # was rebuilt, a stale pointer would make every prompt 404 forever.
        resp = await workspaces.call(_sandbox_id(project), "opencode", f"api/session/{session_id}")
        if resp.status_code < 400:
            # A session keeps the model it was created with, so a different
            # choice in the picker has to be applied to it.
            current = (resp.json().get("data") or {}).get("model") or {}
            if model and any(current.get(k) != v for k, v in model.items()):
                await _opencode(project, f"api/session/{session_id}/model",
                                method="POST", json_body={"model": model})
            return session_id
        print(f"[code] opencode session {session_id} is gone; starting a new one")

    created = await _opencode(project, "api/session", method="POST",
                              json_body={"model": model or _model_ref(None)})
    session_id = (created.get("data") or {}).get("id")
    if not session_id:
        raise HTTPException(status_code=502, detail="agent did not return a session")
    async with AsyncSessionLocal() as db:
        if row := await db.get(CodeSession, chat.id):
            row.opencode_session_id = session_id
            row.last_seq = 0
            await db.commit()
    return session_id


async def _deliver(project: Project, chat: CodeSession, message: dict) -> str:
    """Give the agent one message. Returns the session it went to."""
    session_id = await _open_session(project, chat, _model_ref(message["model"]) if message["model"] else None)
    # Before the prompt, not after: the agent can raise its first permission
    # request before a driver started afterwards is listening. A manual message
    # also has to end any driver left from an autonomous one, or it would go on
    # approving things the user asked to be consulted about.
    if message["edit_mode"] == "autonomous":
        _start_autonomous_driver(project, session_id, message["user_id"])
    else:
        _stop_autonomous_driver(session_id)
    try:
        await _opencode(project, f"api/session/{session_id}/prompt", method="POST",
                        json_body={"prompt": {"text": message["text"]}, "delivery": "steer"})
    except Exception:
        _stop_autonomous_driver(session_id)
        raise
    return session_id


def _start_dispatcher(project: Project, chat_id: uuid.UUID) -> None:
    key = str(chat_id)
    if key not in _dispatchers:
        _dispatchers[key] = asyncio.create_task(_dispatch_waiting(project, chat_id))


async def _dispatch_waiting(project: Project, chat_id: uuid.UUID) -> None:
    """Hand over a chat's waiting messages, each once the agent is free.

    Runs here rather than in the browser so they still go out if the page is
    closed. They are saved, so whoever opens the page after a restart, or after
    a computer has reconnected, sets this going again.
    """
    sandbox_id = _sandbox_id(project)
    now = asyncio.get_running_loop().time
    last_contact = now()
    try:
        while now() - last_contact < _DRIVER_LOST_SECONDS:
            async with _lock_of(chat_id):
                # Looked up through the project, so a chat left behind in the
                # sandbox is not delivered to a computer connected since.
                chat = await _chat_of(project, str(chat_id))
                messages = code_chats.waiting(chat)
                if not messages:
                    # Inside the lock: a message added next must find no
                    # dispatcher, not one that is about to leave.
                    _dispatchers.pop(str(chat_id), None)
                    return
                try:
                    working = await _active_sessions(sandbox_id, passive=False)
                    if chat.opencode_session_id not in working:
                        await _deliver(project, chat, messages[0])
                        await code_chats.change_queue(
                            chat_id, lambda items: [i for i in items if i["id"] != messages[0]["id"]])
                    last_contact = now()
                except SandboxNotRunning:
                    return
                except (SandboxUnavailable, HTTPException, ValueError) as exc:
                    print(f"[code] waiting message for chat {chat_id} not delivered yet: {exc!r}")
            await asyncio.sleep(_DISPATCH_POLL_SECONDS)
    except Exception as exc:  # noqa: BLE001
        sentry_sdk.capture_exception(exc)
        print(f"[code] dispatcher for chat {chat_id} died: {exc!r}")
    finally:
        if _dispatchers.get(str(chat_id)) is asyncio.current_task():
            del _dispatchers[str(chat_id)]


@router.get("/projects/{project_id}/chats")
async def chat_list(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """The project's chats, oldest first. There is always at least one: the
    first is listed before it is saved, which its first message does."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    linked = await computers.is_linked(_sandbox_id(project))
    chats = await code_chats.list_chats(project.id, linked)
    return {"chats": [{"id": str(c.id), "title": c.title} for c in chats]
            or [{"id": str(code_chats.default_id(project.id, linked)), "title": None}]}


@router.post("/projects/{project_id}/chats")
async def chat_create(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Open another chat: a second agent on the same files."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    linked = await computers.is_linked(_sandbox_id(project))
    chats = await code_chats.list_chats(project.id, linked)
    if len(chats) >= code_chats.MAX_CHATS:
        raise HTTPException(status_code=409, detail=f"A project can have {code_chats.MAX_CHATS} chats. Close one first.")
    if not chats:
        # The first one has only been shown so far, never saved.
        db.add(code_chats.new_chat(project, linked, code_chats.default_id(project.id, linked)))
        await db.flush()
    chat = code_chats.new_chat(project, linked)
    db.add(chat)
    await db.commit()
    return {"chat": {"id": str(chat.id), "title": None}}


@router.delete("/projects/{project_id}/chats/{chat_id}")
async def chat_close(
    project_id: str,
    chat_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Close a chat for good, stopping its agent."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if not (row := await _chat_of(project, chat_id)):
        return {"ok": True}
    async with _lock_of(row.id):
        row = await _chat_of(project, chat_id)
        if row and row.opencode_session_id:
            _stop_autonomous_driver(row.opencode_session_id)
            # An agent nobody can see must not be left working. One that can't
            # be reached isn't.
            with contextlib.suppress(SandboxUnavailable):
                await _opencode(project, f"api/session/{row.opencode_session_id}/interrupt", method="POST")
        await db.execute(delete(CodeSession).where(CodeSession.id == uuid.UUID(chat_id)))
        await db.commit()
    await _audit(user["id"], project_id, "chat.close", chat_id)
    return {"ok": True}


async def _chat_to_send_to(project: Project, chat: str | None) -> CodeSession:
    linked = await computers.is_linked(_sandbox_id(project))
    chats = await code_chats.list_chats(project.id, linked)
    if row := code_chats.pick(chats, chat):
        return row
    first = code_chats.default_id(project.id, linked)
    if chats or chat not in (None, str(first)):
        raise HTTPException(status_code=404, detail="This chat was closed")
    async with AsyncSessionLocal() as db:
        row = code_chats.new_chat(project, linked, first)
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:  # two first messages at once
            await db.rollback()
            row = await db.get(CodeSession, first)
    return row


@router.post("/projects/{project_id}/chat/send")
async def chat_send(
    project_id: str,
    body: SendBody,
    chat: ChatId = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Give the agent a message, or keep it until the agent is free.

    A working agent is never interrupted by one: that would abort whatever
    command it is in the middle of.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if body.model:
        _model_ref(body.model)  # refuse an unknown model now, not on delivery
    await _ensure_sandbox(project)
    chat_id = (await _chat_to_send_to(project, chat)).id
    message = {"id": uuid.uuid4().hex, "text": body.text, "model": body.model,
               "edit_mode": body.edit_mode, "user_id": user["id"]}

    async with _lock_of(chat_id):
        row = await _chat_of(project, str(chat_id))
        if row is None:
            raise HTTPException(status_code=404, detail="This chat was closed")
        waiting = code_chats.waiting(row)
        session_id = row.opencode_session_id
        if waiting or (session_id and session_id in await _active_sessions(_sandbox_id(project))):
            if len(waiting) >= code_chats.MAX_WAITING:
                raise HTTPException(status_code=409, detail="Too many messages are waiting already")
            queue = await code_chats.change_queue(chat_id, lambda items: [*items, message])
            _start_dispatcher(project, chat_id)
        else:
            session_id = await _deliver(project, row, message)
            queue = code_chats.public_queue(row)
            message = None
        if not row.title:
            if saved := await db.get(CodeSession, chat_id):
                saved.title = code_chats.title_from(body.text)
                await db.commit()
    await _audit(user["id"], project_id, "chat.send", body.text[:200])

    return {"session_id": session_id, "queued": message is not None, "queue": queue}


@router.delete("/projects/{project_id}/chat/queue/{message_id}")
async def chat_unqueue(
    project_id: str,
    message_id: str,
    chat: ChatId = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Take back a message the agent has not been given yet."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    if not (row := await _chat_of(project, chat)):
        return {"queue": code_chats.public_queue(None)}
    async with _lock_of(row.id):
        return {"queue": await code_chats.change_queue(
            row.id, lambda items: [i for i in items if i["id"] != message_id])}


@router.get("/projects/{project_id}/chat/stream")
async def chat_stream(
    project_id: str,
    request: Request,
    after: str | None = None,
    chat: ChatId = None,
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

    async def relay() -> AsyncIterator[bytes]:
        async for event in _workspace_events(project, chat, after):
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
    chat: ChatId = None,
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
    row = await _chat_of(project, chat)
    session_id = row.opencode_session_id if row else None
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
    chat: ChatId = None,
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
    row = await _chat_of(project, chat)
    if not row or not row.opencode_session_id:
        return {"data": []}
    result = await _opencode(project, f"api/session/{row.opencode_session_id}/permission")
    return {"data": result.get("data") or []}


@router.post("/projects/{project_id}/chat/permission")
async def chat_permission(
    project_id: str,
    body: PermissionBody,
    chat: ChatId = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = await _chat_of(project, chat)
    if not row or not row.opencode_session_id:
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
    chat: ChatId = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Answer (or dismiss) a question the agent has stopped to ask."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = await _chat_of(project, chat)
    session_id = row.opencode_session_id if row else None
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
    """Switch the project between automatic and manual approval mid-run.

    Every chat at once: the switch reads as "stop acting without asking", which
    has to include an agent working in a tab that is not on screen.

    Also how a run gets its driver back after a backend restart: drivers live
    in memory, so without this the agent would wait on approvals for ever.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    chats = await _chats(project)
    edit_mode = "autonomous" if body.autonomous else "manual"
    for row in chats:
        if code_chats.waiting(row):
            async with _lock_of(row.id):
                await code_chats.change_queue(
                    row.id, lambda items: [{**i, "edit_mode": edit_mode} for i in items])
    sessions = [c.opencode_session_id for c in chats if c.opencode_session_id]
    if not body.autonomous:
        for session_id in sessions:
            _stop_autonomous_driver(session_id)
    elif sessions:
        working = await _active_sessions(_sandbox_id(project))
        for session_id in sessions:
            if session_id in working:
                _start_autonomous_driver(project, session_id, user["id"])
    return {"ok": True}


@router.post("/projects/{project_id}/chat/interrupt")
async def chat_interrupt(
    project_id: str,
    chat: ChatId = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = await _chat_of(project, chat)
    if not row or not row.opencode_session_id:
        return {"ok": True}

    async with _lock_of(row.id):
        row = await _chat_of(project, str(row.id))
        if not row:
            return {"ok": True}
        _stop_autonomous_driver(row.opencode_session_id)
        await _opencode(project, f"api/session/{row.opencode_session_id}/interrupt", method="POST")
        # Stop means stop: what was waiting goes back to the user, unsent.
        returned = [i["text"] for i in code_chats.waiting(row)]
        queue = await code_chats.change_queue(row.id, lambda _: []) if returned else code_chats.public_queue(row)
    return {"ok": True, "returned": returned, "queue": queue}


# ── autonomous driver ───────────────────────────────────────────────────────
_DRIVER_POLL_SECONDS = 1.5
# How long a driver outlasts its run. Covers the gap between being started and
# the prompt it was started for reaching the agent.
_DRIVER_IDLE_SECONDS = 15.0
# Give up on a sandbox that has not answered for this long.
_DRIVER_LOST_SECONDS = 120.0
_DISPATCH_POLL_SECONDS = 0.7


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
                active = session_id in await _active_sessions(sandbox_id, passive=False)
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
