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
import json
import uuid
from typing import AsyncIterator

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import AsyncSessionLocal, get_db
from app.middleware.auth import get_current_user, require_project_role
from app.models.code import CodeSession, SandboxAuditLog
from app.models.user import Project
from app.services.sandbox_client import SandboxUnavailable, orchestrator, sandbox_id_for

router = APIRouter(prefix="/code", tags=["code"])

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
        return await orchestrator.ensure_sandbox(owner_id, project_id, model=model)
    except SandboxUnavailable as exc:
        status = 503 if exc.status not in (503, 504) else exc.status
        raise HTTPException(status_code=status, detail=str(exc))


def _sandbox_id(project: Project) -> str:
    owner_id, project_id = _owner_scope(project)
    return sandbox_id_for(owner_id, project_id)


async def _supervisor(project: Project, path: str, *, method: str = "GET",
                      json_body: dict | None = None, params: dict | None = None) -> dict:
    resp = await orchestrator.call(
        _sandbox_id(project), "supervisor", path,
        method=method, json_body=json_body, params=params,
    )
    if resp.status_code == 409:
        raise HTTPException(status_code=409, detail="Sandbox is not running")
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("error") or resp.json().get("detail") or "sandbox error"
        except Exception:  # noqa: BLE001
            detail = "sandbox error"
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


async def _opencode(project: Project, path: str, *, method: str = "GET",
                    json_body: dict | None = None, params: dict | None = None) -> dict:
    resp = await orchestrator.call(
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
    state = await orchestrator.get_sandbox(_sandbox_id(project))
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
    await orchestrator.stop_sandbox(_sandbox_id(project))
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
                               json_body={"path": body.path, "content": body.content})
    await _audit(user["id"], project_id, "file.write", body.path)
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
        return await orchestrator.exec(
            _sandbox_id(project), body.command, cwd=body.cwd, timeout=body.timeout
        )
    except SandboxUnavailable as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))


# ── agent chat ──────────────────────────────────────────────────────────────
async def _get_or_create_session(db: AsyncSession, project: Project, model: str | None) -> CodeSession:
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()

    if row:
        # Confirm the session still exists in the sandbox. A reaped-and-restarted
        # sandbox keeps its state volume, so it usually does — but if the volume
        # was rebuilt, a stale pointer would make every prompt 404 forever.
        resp = await orchestrator.call(
            _sandbox_id(project), "opencode", f"api/session/{row.opencode_session_id}"
        )
        if resp.status_code < 400:
            return row
        print(f"[code] opencode session {row.opencode_session_id} is gone; starting a new one")

    created = await _opencode(project, "api/session", method="POST", json_body={})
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
    await _ensure_sandbox(project, model=body.model)
    session = await _get_or_create_session(db, project, body.model)

    await _opencode(project, f"api/session/{session.opencode_session_id}/prompt",
                    method="POST", json_body={"prompt": {"text": body.text}})
    await _audit(user["id"], project_id, "chat.send", body.text[:200])

    if body.edit_mode == "autonomous":
        _start_autonomous_driver(project, session.opencode_session_id, user["id"])

    return {"session_id": session.opencode_session_id, "last_seq": session.last_seq}


@router.get("/projects/{project_id}/chat/stream")
async def chat_stream(
    project_id: str,
    request: Request,
    after: str | None = None,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    """Proxy opencode's per-session SSE feed to the browser.

    `after` is opencode's durable cursor. Passing the last seq the client saw
    makes a dropped connection resume exactly where it left off, which is the
    same guarantee writing mode's SSE transport already provides.
    """
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="No agent session for this project yet")

    session_id = row.opencode_session_id
    sandbox_id = _sandbox_id(project)
    params = {"after": after} if after else None

    async def relay() -> AsyncIterator[bytes]:
        try:
            async for chunk in orchestrator.stream(
                sandbox_id, "opencode", f"api/session/{session_id}/event", params=params
            ):
                if await request.is_disconnected():
                    break
                yield chunk
        except SandboxUnavailable as exc:
            payload = json.dumps({"type": "sandbox.error", "data": {"message": str(exc)}})
            yield f"data: {payload}\n\n".encode()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            sentry_sdk.capture_exception(exc)
            payload = json.dumps({"type": "sandbox.error", "data": {"message": "stream failed"}})
            yield f"data: {payload}\n\n".encode()

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/projects/{project_id}/chat/history")
async def chat_history(
    project_id: str,
    after: str | None = None,
    limit: int = 500,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("viewer")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    row = (await db.execute(
        select(CodeSession).where(CodeSession.project_id == project.id)
    )).scalar_one_or_none()
    if not row:
        return {"data": [], "session_id": None}

    params: dict = {"limit": str(limit)}
    if after:
        params["after"] = after
    result = await _opencode(project, f"api/session/{row.opencode_session_id}/history", params=params)
    return result | {"session_id": row.opencode_session_id}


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
def _start_autonomous_driver(project: Project, session_id: str, user_id: str) -> None:
    existing = _autonomous_drivers.get(session_id)
    if existing and not existing.done():
        return
    task = asyncio.create_task(_drive_autonomous(project, session_id, user_id))
    _autonomous_drivers[session_id] = task
    task.add_done_callback(lambda t: _autonomous_drivers.pop(session_id, None))


def _stop_autonomous_driver(session_id: str) -> None:
    task = _autonomous_drivers.pop(session_id, None)
    if task and not task.done():
        task.cancel()


async def _drive_autonomous(project: Project, session_id: str, user_id: str) -> None:
    """Auto-approve permission requests for an autonomous run.

    Runs server-side rather than in the browser so closing the tab does not
    strand the agent waiting on an approval nobody will ever give. It watches
    the same event stream the UI does, and every auto-approval is written to
    the audit log with actor="agent" so the decision is still attributable.

    Note the gate is never disabled in the sandbox — opencode still raises each
    request. That keeps manual and autonomous on one code path, and means a
    driver crash fails closed (the agent stalls) rather than open.
    """
    sandbox_id = _sandbox_id(project)
    project_id = str(project.id)
    # An idle session emits nothing; the stream ending is our finish signal.
    try:
        buffer = ""
        async for chunk in orchestrator.stream(
            sandbox_id, "opencode", f"api/session/{session_id}/event"
        ):
            buffer += chunk.decode("utf-8", "replace")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue

                if event.get("type") != "permission.v2.asked":
                    continue
                data = event.get("data") or {}
                request_id = data.get("id")
                if not request_id:
                    continue
                try:
                    await orchestrator.call(
                        sandbox_id, "opencode",
                        f"api/session/{session_id}/permission/{request_id}/reply",
                        method="POST", json_body={"reply": "once"},
                    )
                    await _audit(
                        user_id, project_id, "permission.reply",
                        f"{data.get('action')}:{','.join(data.get('resources') or [])[:200]}",
                        actor="agent",
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"[code] autonomous auto-approve failed for {request_id}: {exc!r}")
    except asyncio.CancelledError:
        raise
    except SandboxUnavailable:
        pass
    except Exception as exc:  # noqa: BLE001
        sentry_sdk.capture_exception(exc)
        print(f"[code] autonomous driver for {session_id} died: {exc!r}")
