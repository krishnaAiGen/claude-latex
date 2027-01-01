"""Projects that run on the user's own computer.

A small program there (app/connector) dials OUT to us and holds one WebSocket
open. Everything the backend would ask of a sandbox — a file, a command, an
event feed, a terminal — is sent down that socket instead, and the program
answers from the same two services a sandbox runs. `Workspaces` picks the route,
so the rest of code mode does not care where a project lives.

Links are held in memory: the backend is one process, as the autonomous drivers
in routers/code.py already assume. Running several would need the socket's
process to be found first.

Wire format, JSON text frames. We send:
    {id, op: "http", target, method, path, params, body}
    {id, op: "pty", pty_id}            {id, op: "send", text|b64}
    {id, op: "ack", n}                 {id, op: "cancel"}
    {op: "token", token}               {op: "unlinked"}
and receive {id, op: "head", status, headers}, {id, op: "data", b64},
{id, op: "text", text}, {id, op: "end"}, {id, op: "error", message}.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
import json
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import AsyncIterator

import httpx
from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import delete, select, update
from sqlalchemy.exc import ProgrammingError

from app.config import settings
from app.db import AsyncSessionLocal
from app.models.code import CodeComputer, CodeSession
from app.models.user import Project
from app.services import code_sync
from app.services.sandbox_client import (
    OrchestratorClient,
    SandboxNotRunning,
    SandboxUnavailable,
    mint_gateway_token,
    sandbox_id_for,
)

OFFLINE = "offline"

# No 0/O/1/I/L: the code is read off one screen and typed on another.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_CODE_TTL_SECONDS = 600
# The connector stops sending a stream once this much is unacknowledged, so a
# flood of terminal output cannot pile up here behind a slow browser.
_ACK_EVERY = 128 * 1024


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class ComputerLink:
    """One live connection to a user's computer."""

    def __init__(self, websocket: WebSocket, project_id: str, user_id: str, info: dict):
        self.project_id = project_id
        self.user_id = user_id
        self.name = str(info.get("name") or "Your computer")[:120]
        self.folder = str(info.get("folder") or "")[:2000]
        self.system = str(info.get("system") or "")[:120]
        self._ws = websocket
        self._ids = itertools.count(1)
        self._streams: dict[int, asyncio.Queue] = {}
        self._send_lock = asyncio.Lock()
        self.closed = False
        # Set when files change there. Older connectors don't report it.
        self.syncs = bool(info.get("sync"))
        self.changed = asyncio.Event()

    async def send(self, frame: dict) -> None:
        if self.closed:
            raise SandboxNotRunning(OFFLINE)
        try:
            async with self._send_lock:
                await self._ws.send_text(json.dumps(frame))
        except (RuntimeError, WebSocketDisconnect) as exc:
            raise SandboxNotRunning(OFFLINE) from exc

    async def receive_forever(self) -> None:
        """Hand each incoming frame to whoever is waiting for it."""
        try:
            while True:
                frame = json.loads(await self._ws.receive_text())
                if frame.get("op") == "changed":
                    self.changed.set()
                elif queue := self._streams.get(frame.get("id")):
                    queue.put_nowait(frame)
        except (WebSocketDisconnect, RuntimeError, ValueError, KeyError):
            pass
        finally:
            self.closed = True
            for queue in self._streams.values():
                queue.put_nowait(None)

    async def mirror_files(self) -> None:
        """Keep the cloud copy of the project's files up to date."""
        while self.syncs:
            await self.changed.wait()
            self.changed.clear()
            try:
                resp = await self.request("connector", "export", timeout=300)
                await code_sync.save(self.user_id, self.project_id, code_sync.MIRROR, resp.content)
                await self.send({"op": "saved"})
            except SandboxNotRunning:
                return
            except Exception as exc:  # noqa: BLE001 - storage or a slow line; try again
                print(f"[computers] could not copy files of {self.project_id}: {exc!r}")
                self.changed.set()
                await asyncio.sleep(30)

    async def refresh_token(self) -> None:
        """Keep the connector's model credential fresh for as long as it is on."""
        while True:
            await self.send({"op": "token", "token": mint_gateway_token(self.user_id, self.project_id)})
            await asyncio.sleep(settings.sandbox_gateway_token_ttl_seconds / 2)

    async def close(self, *, unlinked: bool = False) -> None:
        try:
            if unlinked:
                await self.send({"op": "unlinked"})
            await self._ws.close()
        except (SandboxUnavailable, RuntimeError, WebSocketDisconnect):
            pass
        self.closed = True

    async def open(self, frame: dict) -> "_Exchange":
        exchange = _Exchange(self, next(self._ids))
        self._streams[exchange.id] = exchange.queue
        try:
            await self.send({**frame, "id": exchange.id})
        except BaseException:
            self._streams.pop(exchange.id, None)
            raise
        return exchange

    async def request(self, target: str, path: str, *, method: str = "GET", json_body: dict | None = None,
                      params: dict | None = None, timeout: float) -> httpx.Response:
        exchange = await self.open(_http_frame(target, path, method, json_body, params))
        try:
            async with asyncio.timeout(timeout):
                status, headers = await exchange.head()
                body = b"".join([chunk async for chunk in exchange.chunks()])
        except TimeoutError as exc:
            raise SandboxUnavailable("your computer took too long to answer") from exc
        finally:
            await exchange.close()
        return httpx.Response(status, headers=headers, content=body)

    async def stream(self, target: str, path: str, *, method: str = "GET", json_body: dict | None = None,
                     params: dict | None = None) -> AsyncIterator[bytes]:
        exchange = await self.open(_http_frame(target, path, method, json_body, params))
        try:
            status, _ = await exchange.head()
            if status >= 400:
                raise SandboxUnavailable(f"HTTP {status} from your computer", status=status)
            async for chunk in exchange.chunks():
                yield chunk
        finally:
            await exchange.close()


class _Exchange:
    """One request, stream or terminal travelling over a link."""

    def __init__(self, link: ComputerLink, exchange_id: int):
        self.id = exchange_id
        self.queue: asyncio.Queue = asyncio.Queue()
        self._link = link
        self._ended = False
        self._unacked = 0

    async def _next(self) -> dict | None:
        """The next frame, or None once the other side has finished."""
        frame = await self.queue.get()
        if frame is None:
            self._ended = True
            raise SandboxNotRunning(OFFLINE)
        if frame["op"] in ("end", "error"):
            self._ended = True
            if frame["op"] == "error":
                raise SandboxUnavailable(str(frame.get("message") or "request failed")[:300])
            return None
        return frame

    async def head(self) -> tuple[int, dict]:
        frame = await self._next()
        if not frame or frame["op"] != "head":
            raise SandboxUnavailable("unexpected answer from your computer")
        return int(frame["status"]), frame.get("headers") or {}

    async def frames(self) -> AsyncIterator[bytes | str]:
        while frame := await self._next():
            data = frame["text"] if frame["op"] == "text" else base64.b64decode(frame["b64"])
            yield data
            self._unacked += len(data)
            if self._unacked >= _ACK_EVERY:
                await self._link.send({"id": self.id, "op": "ack", "n": self._unacked})
                self._unacked = 0

    async def chunks(self) -> AsyncIterator[bytes]:
        async for data in self.frames():
            yield data.encode() if isinstance(data, str) else data

    async def send(self, data: bytes | str) -> None:
        body = {"text": data} if isinstance(data, str) else {"b64": base64.b64encode(data).decode()}
        await self._link.send({"id": self.id, "op": "send", **body})

    async def close(self) -> None:
        self._link._streams.pop(self.id, None)
        if not self._ended and not self._link.closed:
            try:
                await self._link.send({"id": self.id, "op": "cancel"})
            except SandboxUnavailable:
                pass


def _http_frame(target: str, path: str, method: str, body: dict | None, params: dict | None) -> dict:
    return {"op": "http", "target": target, "method": method, "path": path.lstrip("/"),
            "params": params or {}, "body": body}


class Computers:
    """Which projects run on a computer, and which of those are connected."""

    def __init__(self) -> None:
        self._links: dict[str, ComputerLink] = {}
        # Sandbox id -> project id for every linked project, connected or not.
        # Asked on every sandbox call, hence the copy in memory.
        self._linked: dict[str, str] | None = None
        self._codes: dict[str, dict] = {}
        # project id -> the task collecting its cloud files for a computer
        self._captures: dict[str, asyncio.Task] = {}

    # ── lookup ──────────────────────────────────────────────────────────────
    async def is_linked(self, sandbox_id: str) -> bool:
        if self._linked is None:
            try:
                async with AsyncSessionLocal() as db:
                    rows = (await db.execute(
                        select(CodeComputer.project_id, Project.user_id)
                        .join(Project, Project.id == CodeComputer.project_id)
                    )).all()
            except ProgrammingError as exc:
                # Migration 048 has not run here, so nothing can be linked yet.
                print(f"[computers] code_computers is unavailable: {exc.orig!r}")
                return False
            self._linked = {sandbox_id_for(str(u), str(p)): str(p) for p, u in rows}
        return sandbox_id in self._linked

    async def owner_of(self, project_id: str) -> str | None:
        """Who owns the computer a project runs on; None if it runs in a sandbox."""
        await self.is_linked("")
        if project_id not in (self._linked or {}).values():
            return None
        async with AsyncSessionLocal() as db:
            owner = await db.scalar(select(Project.user_id).where(Project.id == uuid.UUID(project_id)))
        return str(owner) if owner else None

    def is_online(self, sandbox_id: str) -> bool:
        link = self._links.get(sandbox_id)
        return link is not None and not link.closed

    def link(self, sandbox_id: str) -> ComputerLink:
        link = self._links.get(sandbox_id)
        if link is None or link.closed:
            raise SandboxNotRunning(OFFLINE)
        return link

    async def describe(self, sandbox_id: str) -> dict:
        """The project's computer, in the shape of a sandbox's status."""
        async with AsyncSessionLocal() as db:
            row = await db.get(CodeComputer, uuid.UUID((self._linked or {})[sandbox_id]))
        link = self._links.get(sandbox_id)
        live = link is not None and not link.closed
        return {"sandbox_id": sandbox_id, "status": "ready" if live else OFFLINE, "computer": {
            "name": row.computer_name if row else "Your computer",
            "folder": row.folder if row else "",
            "system": link.system if live else "",
            # Tells the page a newly connected computer from the one before it.
            "paired_at": row.created_at.isoformat() if row else None,
        }}

    # ── pairing ─────────────────────────────────────────────────────────────
    def new_code(self, project: Project, account: str) -> tuple[str, int]:
        now = time.monotonic()
        project_id = str(project.id)
        # Expired codes, and any earlier one for this project.
        self._codes = {c: p for c, p in self._codes.items()
                       if p["expires"] > now and p["project_id"] != project_id}
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
        self._codes[code] = {
            "project_id": project_id, "user_id": str(project.user_id), "project": project.name,
            "account": account, "expires": now + _CODE_TTL_SECONDS,
        }
        return code, _CODE_TTL_SECONDS

    def read_code(self, code: str, *, consume: bool = False) -> dict | None:
        code = "".join(c for c in code.upper() if c.isalnum())
        pending = self._codes.get(code)
        if not pending or pending["expires"] < time.monotonic():
            return None
        if consume:
            del self._codes[code]
        return pending

    async def pair(self, pending: dict, name: str, folder: str) -> str:
        """Link a computer to a project and return its credential."""
        token = secrets.token_urlsafe(32)
        project_id = uuid.UUID(pending["project_id"])
        sandbox_id = sandbox_id_for(pending["user_id"], pending["project_id"])
        if not await self.is_linked(sandbox_id):
            self._capture(pending["user_id"], pending["project_id"])
        async with AsyncSessionLocal() as db:
            # Chats held on a computer connected before mean nothing to this one.
            # The sandbox's stay, for when the project goes back to it.
            await db.execute(delete(CodeSession).where(
                CodeSession.project_id == project_id, CodeSession.on_computer))
            row = await db.get(CodeComputer, project_id)
            if row is None:
                row = CodeComputer(project_id=project_id, user_id=uuid.UUID(pending["user_id"]))
                db.add(row)
            row.token_hash = _hash(token)
            row.computer_name = name[:120]
            row.folder = folder[:2000]
            row.created_at = row.last_seen_at = datetime.now(timezone.utc)
            await db.commit()
        self._linked[sandbox_id] = pending["project_id"]
        await self._drop(sandbox_id, unlinked=True)
        return token

    # ── files for a newly connected computer ────────────────────────────────
    def _capture(self, user_id: str, project_id: str) -> asyncio.Task:
        task = asyncio.create_task(workspaces.capture_cloud(user_id, project_id))
        self._captures[project_id] = task
        # Reads the result, so a failure nobody asks about isn't logged as lost.
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        return task

    async def files_for(self, user_id: str, project_id: str) -> bytes | None:
        """The project's latest files, or None while they are being collected.

        From the last computer if there was one, otherwise from the sandbox.
        """
        task = self._captures.get(project_id)
        if task is None:
            for kind in (code_sync.MIRROR, code_sync.CLOUD):
                if data := await code_sync.load(user_id, project_id, kind):
                    return data
            task = self._capture(user_id, project_id)
        done, _ = await asyncio.wait([task], timeout=20)
        if not done:
            return None
        if self._captures.get(project_id) is task:
            del self._captures[project_id]
        if task.exception():
            # The sandbox can't be read. A copy from an earlier computer that it
            # never took back is still better than nothing.
            if data := await code_sync.load(user_id, project_id, code_sync.MIRROR):
                return data
            raise SandboxUnavailable(f"cloud files unavailable: {task.exception()}")
        return task.result()

    async def unlink(self, project: Project, *, keep_files: bool = True) -> None:
        """Back to the cloud sandbox, with the conversation it had there and the
        computer's files (unless the project itself is going)."""
        sandbox_id = sandbox_id_for(str(project.user_id), str(project.id))
        if not await self.is_linked(sandbox_id):
            return
        async with AsyncSessionLocal() as db:
            if row := await db.get(CodeComputer, project.id):
                await db.execute(delete(CodeSession).where(
                    CodeSession.project_id == project.id, CodeSession.on_computer))
                # Connected before a project could have several chats, when its
                # only one was set aside here.
                if row.cloud_session_id:
                    db.add(CodeSession(id=uuid.uuid4(), project_id=project.id, user_id=project.user_id,
                                       opencode_session_id=row.cloud_session_id))
                await db.delete(row)
                await db.commit()
        # The newest files, while the computer can still be asked for them.
        link = self._links.get(sandbox_id)
        if keep_files and link and not link.closed and link.syncs:
            try:
                resp = await link.request("connector", "export", timeout=60)
                await code_sync.save(link.user_id, link.project_id, code_sync.MIRROR, resp.content)
                await link.send({"op": "saved"})
            except Exception as exc:  # noqa: BLE001 - the copy made moments ago will do
                print(f"[computers] last copy of {project.id} failed: {exc!r}")
        self._linked.pop(sandbox_id, None)
        workspaces.expect_restore(sandbox_id)
        await self._drop(sandbox_id, unlinked=True)

    async def _drop(self, sandbox_id: str, *, unlinked: bool = False) -> None:
        if link := self._links.pop(sandbox_id, None):
            await link.close(unlinked=unlinked)

    # ── the connection itself ───────────────────────────────────────────────
    async def authenticate(self, token: str) -> tuple[str, str] | None:
        """(project_id, owner_id) for a connector's credential."""
        if not token:
            return None
        async with AsyncSessionLocal() as db:
            row = (await db.execute(
                select(CodeComputer.project_id, Project.user_id)
                .join(Project, Project.id == CodeComputer.project_id)
                .where(CodeComputer.token_hash == _hash(token))
            )).one_or_none()
        return (str(row[0]), str(row[1])) if row else None

    async def serve(self, websocket: WebSocket, project_id: str, user_id: str) -> None:
        """Run one accepted connection until it drops."""
        sandbox_id = sandbox_id_for(user_id, project_id)
        await self.is_linked(sandbox_id)
        try:
            hello = json.loads(await asyncio.wait_for(websocket.receive_text(), 15))
        except (TimeoutError, ValueError, KeyError, WebSocketDisconnect):
            return
        link = ComputerLink(websocket, project_id, user_id, hello if isinstance(hello, dict) else {})
        # A reconnect replaces the old socket, which may not know it is dead.
        await self._drop(sandbox_id)
        self._links[sandbox_id] = link
        await self._seen(link)
        print(f"[computers] {sandbox_id} connected")
        helpers = [asyncio.create_task(link.refresh_token()), asyncio.create_task(link.mirror_files())]
        try:
            await link.receive_forever()
        finally:
            for helper in helpers:
                helper.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            if self._links.get(sandbox_id) is link:
                del self._links[sandbox_id]
            print(f"[computers] {sandbox_id} disconnected")

    async def _seen(self, link: ComputerLink) -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(CodeComputer).where(CodeComputer.project_id == uuid.UUID(link.project_id)).values(
                    last_seen_at=datetime.now(timezone.utc), computer_name=link.name, folder=link.folder)
            )
            await db.commit()


computers = Computers()


class Workspaces(OrchestratorClient):
    """The sandbox client, except where a project runs on its owner's computer."""

    def __init__(self) -> None:
        super().__init__()
        self._restored: set[str] = set()   # nothing left to bring back from a computer
        self._expecting: set[str] = set()  # just left a computer; files not back yet
        self._restore_locks: dict[str, asyncio.Lock] = {}

    def expect_restore(self, sandbox_id: str) -> None:
        self._restored.discard(sandbox_id)
        self._expecting.add(sandbox_id)

    async def _cloud_sandbox(self, user_id: str, project_id: str, model: str | None = None) -> dict:
        """The sandbox, running, with any files a computer left for it."""
        sandbox_id = sandbox_id_for(user_id, project_id)
        state = await super().ensure_sandbox(user_id, project_id, model=model)
        if sandbox_id not in self._restored:
            async with self._restore_locks.setdefault(sandbox_id, asyncio.Lock()):
                if sandbox_id not in self._restored:
                    await code_sync.restore(super(), sandbox_id, user_id, project_id)
                    self._restored.add(sandbox_id)
                    self._expecting.discard(sandbox_id)
            self._restore_locks.pop(sandbox_id, None)
        return state

    async def capture_cloud(self, user_id: str, project_id: str) -> bytes:
        await self._cloud_sandbox(user_id, project_id)
        return await code_sync.capture(super(), sandbox_id_for(user_id, project_id), user_id, project_id)

    async def archive(self, user_id: str, project_id: str) -> bytes | None:
        """The project's files as they are now, or as last copied if its computer is off."""
        sandbox_id = sandbox_id_for(user_id, project_id)
        if not await computers.is_linked(sandbox_id):
            return await code_sync.fetch(super(), sandbox_id)
        link = computers.link(sandbox_id) if computers.is_online(sandbox_id) else None
        if link and link.syncs:
            return (await link.request("connector", "export", timeout=120)).content
        return await code_sync.load(user_id, project_id, code_sync.MIRROR)

    async def ensure_sandbox(self, user_id: str, project_id: str, *, model: str | None = None) -> dict:
        sandbox_id = sandbox_id_for(user_id, project_id)
        if await computers.is_linked(sandbox_id):
            computers.link(sandbox_id)
            return await computers.describe(sandbox_id)
        return await self._cloud_sandbox(user_id, project_id, model)

    async def get_sandbox(self, sandbox_id: str) -> dict | None:
        if await computers.is_linked(sandbox_id):
            return await computers.describe(sandbox_id)
        if sandbox_id in self._expecting:
            # Running or not, it holds old files until it is next started.
            return {"sandbox_id": sandbox_id, "status": "stopped"}
        return await super().get_sandbox(sandbox_id)

    async def sandbox_stats(self, sandbox_id: str) -> dict:
        if await computers.is_linked(sandbox_id):
            return (await self.call(sandbox_id, "connector", "stats")).json()
        return await super().sandbox_stats(sandbox_id)

    async def exec(self, sandbox_id: str, command: str, *, cwd: str = "", timeout: int = 120,
                   figures: bool = False) -> dict:
        if await computers.is_linked(sandbox_id):
            resp = await computers.link(sandbox_id).request(
                "supervisor", "exec", method="POST", timeout=timeout + 30,
                json_body={"command": command, "cwd": cwd, "timeout": timeout, "figures": figures},
            )
            return resp.json()
        return await super().exec(sandbox_id, command, cwd=cwd, timeout=timeout, figures=figures)

    async def call(self, sandbox_id: str, target: str, path: str, *, method: str = "GET",
                   json_body: dict | None = None, params: dict | None = None,
                   passive: bool = False) -> httpx.Response:
        if await computers.is_linked(sandbox_id):
            return await computers.link(sandbox_id).request(
                target, path, method=method, json_body=json_body, params=params, timeout=60)
        return await super().call(sandbox_id, target, path, method=method, json_body=json_body,
                                  params=params, passive=passive)

    async def stream(self, sandbox_id: str, target: str, path: str, *, method: str = "GET",
                     json_body: dict | None = None, params: dict | None = None,
                     passive: bool = False) -> AsyncIterator[bytes]:
        if await computers.is_linked(sandbox_id):
            source = computers.link(sandbox_id).stream(
                target, path, method=method, json_body=json_body, params=params)
        else:
            source = super().stream(sandbox_id, target, path, method=method, json_body=json_body,
                                    params=params, passive=passive)
        async for chunk in source:
            yield chunk


workspaces = Workspaces()
