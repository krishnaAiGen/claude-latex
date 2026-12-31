"""Connecting a code project to its owner's computer.

    1. The owner asks for a code in the browser (`/projects/{id}/computer`).
    2. They run the connector (`/connector/app`) and type the code there. It
       shows which project and account the code belongs to and asks first, so
       nobody can be talked into connecting their machine to a stranger's.
    3. The connector swaps the code for a credential tied to that one project
       (`/connector/pair`) and dials in (`/connector/ws`).

Only the project's owner can connect, and only they can use a connected
project: anyone who can open it can run commands on that computer.
"""
from __future__ import annotations

import functools
import io
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user, require_project_role
from app.middleware.rate_limit import limiter
from app.routers.code import _audit, _project_or_404, _require_enabled
from app.services.computers import computers
from app.services.sandbox_client import SandboxUnavailable

router = APIRouter(prefix="/code", tags=["code"])

_CONNECTOR_DIR = Path(__file__).resolve().parent.parent / "connector"


class CodeBody(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class PairBody(CodeBody):
    name: str = Field(min_length=1, max_length=120)
    folder: str = Field(min_length=1, max_length=2000)


async def _owned(db: AsyncSession, project_id: str, user: dict):
    project = await _project_or_404(db, project_id)
    if str(project.user_id) != user["id"]:
        raise HTTPException(status_code=403, detail="Only the project's owner can connect a computer")
    return project


@router.post("/projects/{project_id}/computer")
async def request_code(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """A one-time code the owner types into the connector."""
    _require_enabled()
    project = await _owned(db, project_id, user)
    code, expires_in = computers.new_code(project, user["email"])
    return {"code": f"{code[:4]}-{code[4:]}", "expires_in": expires_in}


@router.delete("/projects/{project_id}/computer")
async def disconnect(
    project_id: str,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    await computers.unlink(await _owned(db, project_id, user))
    await _audit(user["id"], project_id, "computer.disconnect", None)
    return {"ok": True}


@functools.cache
def _bundle() -> bytes:
    """The connector as one file that `python3` can run."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as bundle:
        for source in sorted(_CONNECTOR_DIR.glob("*.py")):
            bundle.write(source, source.name)
    return buf.getvalue()


@router.get("/connector/app")
async def download_connector():
    _require_enabled()
    return Response(_bundle(), media_type="application/octet-stream", headers={
        "Content-Disposition": 'attachment; filename="sagitra.pyz"'})


@router.post("/connector/models")
async def connector_models():
    """What to declare to the agent. The gateway still decides what may run."""
    _require_enabled()
    return {"models": settings.code_allowed_models, "default": settings.code_model}


@router.post("/connector/check")
@limiter.limit("20/minute")
async def check_code(request: Request, body: CodeBody):
    """What a code is for, so the person typing it can say whether it's right."""
    _require_enabled()
    if not (pending := computers.read_code(body.code)):
        raise HTTPException(status_code=404, detail="That code is wrong or has expired")
    return {"project": pending["project"], "account": pending["account"], "project_id": pending["project_id"]}


@router.post("/connector/pair")
@limiter.limit("20/minute")
async def pair(request: Request, body: PairBody):
    _require_enabled()
    if not (pending := computers.read_code(body.code, consume=True)):
        raise HTTPException(status_code=404, detail="That code is wrong or has expired")
    token = await computers.pair(pending, body.name, body.folder)
    await _audit(pending["user_id"], pending["project_id"], "computer.connect", f"{body.name}: {body.folder}")
    return {"token": token}


@router.get("/connector/files")
async def project_files(authorization: str = Header(default="")):
    """The project's files, for a computer that was just connected."""
    _require_enabled()
    owner = await computers.authenticate(authorization.removeprefix("Bearer ").strip())
    if not owner:
        raise HTTPException(status_code=401, detail="This connection is no longer valid")
    project_id, user_id = owner
    try:
        data = await computers.files_for(user_id, project_id)
    except SandboxUnavailable as exc:
        print(f"[computers] {exc}")
        raise HTTPException(status_code=503, detail="The project's cloud files can't be read right now")
    if data is None:
        return Response(status_code=202)
    return Response(data, media_type="application/gzip")


@router.websocket("/connector/ws")
async def connector_socket(websocket: WebSocket):
    token = websocket.headers.get("authorization", "").removeprefix("Bearer ").strip()
    owner = await computers.authenticate(token) if settings.code_mode else None
    if not owner:
        # Refused at the handshake, which the connector sees as HTTP 403.
        await websocket.close(code=4401)
        return
    await websocket.accept()
    await computers.serve(websocket, *owner)
