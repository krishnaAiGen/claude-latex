"""Real-time collaborative editing session manager (Yjs / CRDT).

One `CollabSession` exists per active project. It holds the authoritative
server-side Y.Doc (via `pycrdt`), fans incoming updates out to all connected
WebSockets, and debounces snapshots to Postgres.

Awareness (cursors / selections / colors) is kept in memory only and never
persisted — it's ephemeral by design.

Scaling note: today the registry is per-process. To scale across multiple
backend instances, replace `_broadcast` with a Redis pubsub fan-out on
channel `collab:{project_id}` and have each process subscribe at startup.
Yjs is a CRDT, so out-of-order arrival across processes still converges.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pycrdt import Doc, Text
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import AsyncSessionLocal
from app.models.collab import CollabDocument
from app.services.document_store import read_document

if TYPE_CHECKING:
    from fastapi import WebSocket


# Document root keys per kind.
#   latex    — single Y.Text under "source". The CodeMirror binding and the
#              server-side compile pipeline both rely on this exact name.
#   research — Tiptap's Collaboration extension defaults to a Y.XmlFragment
#              under "default". We don't materialize it server-side; the
#              binary CRDT state in `yjs_state` is the source of truth.
DOC_ROOT_KEY = "source"  # legacy LaTeX-only constant — keep for external imports
LATEX_ROOT_KEY = "source"
RESEARCH_ROOT_KEY = "default"

# Kinds we accept. Anything else is rejected at session-creation time.
COLLAB_KINDS = ("latex", "research")

# Snapshot cadence: write to Postgres at most this often, or after this many
# applied updates, whichever fires first. CRDT semantics tolerate large gaps;
# we just want a durable recovery point for the cold-start case.
SNAPSHOT_INTERVAL_SECONDS = 5.0
SNAPSHOT_UPDATES_THRESHOLD = 200

# Hard cap on concurrent clients per project. Beyond this we send WS close
# code 4003. Overleaf free is 1; we're being generous.
MAX_CLIENTS_PER_PROJECT = 25

# Eviction grace period — keep the session warm for this long after the last
# client disconnects, so a brief reconnect doesn't have to reload from DB.
EVICTION_GRACE_SECONDS = 60.0


@dataclass
class CollabClient:
    ws: "WebSocket"
    user_id: str
    user_name: str
    user_role: str
    # Awareness payload last seen for this client (cursor, selection, color).
    # Sent to peers on join so newcomers immediately see existing cursors.
    awareness: dict | None = None


@dataclass
class CollabSession:
    project_id: str
    owner_id: str
    ydoc: Doc
    kind: str = "latex"
    clients: list[CollabClient] = field(default_factory=list)
    compile_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    # Snapshot debouncer state
    pending_updates: int = 0
    last_snapshot_at: float = 0.0
    _snapshot_task: asyncio.Task | None = None
    _eviction_task: asyncio.Task | None = None

    # ─── Text materialization ───────────────────────────────────────────

    def materialize_text(self) -> str:
        """Return current document text. LaTeX-only — research mode has no
        meaningful plain-text projection (it's a structured Tiptap doc) and
        callers shouldn't be asking. Returns "" for non-latex kinds rather
        than raising, so any incidental call from logging/diagnostics
        degrades gracefully."""
        if self.kind != "latex":
            return ""
        ytext = self.ydoc.get(LATEX_ROOT_KEY, type=Text)
        return str(ytext)

    # ─── State sync (Yjs protocol step 1 / 2) ───────────────────────────

    def encode_state_vector(self) -> bytes:
        """Return the state vector — describes what updates this doc has seen.
        Peer compares against its own vector to compute missing updates."""
        return self.ydoc.get_state()

    def encode_state_as_update(self, peer_state_vector: bytes | None = None) -> bytes:
        """Return all updates the peer is missing. Without an argument,
        returns the full state."""
        if peer_state_vector:
            return self.ydoc.get_update(peer_state_vector)
        return self.ydoc.get_update()

    def apply_update(self, update_bytes: bytes) -> None:
        """Apply a peer's Yjs update to our authoritative doc. Raises on
        malformed input — the caller drops the update and continues."""
        self.ydoc.apply_update(update_bytes)
        self.pending_updates += 1

    # ─── Broadcasting ───────────────────────────────────────────────────

    @property
    def _tag_sync_update(self) -> int:
        """Outbound sync_update tag for this session's kind. Mirrors the
        client-side range in lib/yjs-provider.ts:
          latex    → 0x01
          research → 0x11
        """
        return 0x11 if self.kind == "research" else 0x01

    @property
    def _tag_sync_step_2(self) -> int:
        """Outbound sync_step_2 tag for this session's kind."""
        return 0x12 if self.kind == "research" else 0x02

    async def broadcast_update(self, update_bytes: bytes, exclude_ws: "WebSocket | None" = None) -> None:
        """Send a Yjs update as a BINARY WS frame to every other client in
        this session. Binary is ~25% smaller than base64 and matches the
        y-websocket wire format. The 1-byte type prefix is per-kind so the
        client dispatcher routes the frame to the right Y.Doc."""
        if not self.clients:
            return
        frame = bytes([self._tag_sync_update]) + update_bytes
        await self._broadcast_bytes(frame, exclude_ws)

    async def send_sync_step_2(self, ws: "WebSocket", state_vector_from_peer: bytes) -> None:
        """Reply to a peer's sync_step_1 with the updates they're missing."""
        try:
            diff = self.encode_state_as_update(state_vector_from_peer)
        except Exception as e:
            # pycrdt raises on a malformed/unsupported peer vector. We want
            # to know about this — silently swallowing was masking the bug.
            print(f"[COLLAB] sync_step_2 encode failed: {e!r} (peer_vec={state_vector_from_peer.hex() if state_vector_from_peer else None})")
            return
        # For research the doc isn't plaintext; materialize_text() returns ""
        # in that branch. Logging the length is purely diagnostic.
        text_len = len(self.materialize_text())
        print(f"[COLLAB] sync_step_2[{self.kind}] → diff={len(diff)}B text_len={text_len}")
        try:
            await ws.send_bytes(bytes([self._tag_sync_step_2]) + diff)
        except Exception as e:
            print(f"[COLLAB] sync_step_2 send failed: {e!r}")

    async def _broadcast_bytes(self, frame: bytes, exclude_ws: "WebSocket | None") -> None:
        stale: list[CollabClient] = []
        for c in list(self.clients):
            if c.ws is exclude_ws:
                continue
            try:
                await c.ws.send_bytes(frame)
            except Exception:
                stale.append(c)
        for c in stale:
            self.clients.remove(c)

    async def broadcast_json(self, payload: dict, exclude_ws: "WebSocket | None" = None) -> None:
        text = json.dumps(payload)
        stale: list[CollabClient] = []
        for c in list(self.clients):
            if c.ws is exclude_ws:
                continue
            try:
                await c.ws.send_text(text)
            except Exception:
                stale.append(c)
        for c in stale:
            self.clients.remove(c)

    # ─── Awareness (cursors / selections) ───────────────────────────────

    async def set_awareness(self, ws: "WebSocket", payload: dict) -> None:
        """Update one client's awareness state and fan out to peers. The
        outbound message carries `kind` so peer clients route the awareness
        update to the right CollabProvider (latex vs research). Older
        clients that don't know about `kind` treat it as latex by default."""
        client = self._find_client(ws)
        if client is None:
            return
        client.awareness = payload
        await self.broadcast_json(
            {
                "type": "awareness_update",
                "kind": self.kind,
                "user_id": client.user_id,
                "state": payload,
            },
            exclude_ws=ws,
        )

    async def clear_awareness(self, ws: "WebSocket") -> None:
        client = self._find_client(ws)
        if client is None:
            return
        await self.broadcast_json(
            {"type": "awareness_leave", "kind": self.kind, "user_id": client.user_id},
            exclude_ws=ws,
        )

    def _find_client(self, ws: "WebSocket") -> CollabClient | None:
        for c in self.clients:
            if c.ws is ws:
                return c
        return None

    # ─── Client lifecycle ───────────────────────────────────────────────

    def add_client(self, client: CollabClient) -> None:
        self.clients.append(client)
        # Cancel any pending eviction now that someone's back.
        if self._eviction_task is not None and not self._eviction_task.done():
            self._eviction_task.cancel()
            self._eviction_task = None

    def remove_client(self, ws: "WebSocket") -> int:
        """Remove a client and return how many remain."""
        self.clients = [c for c in self.clients if c.ws is not ws]
        return len(self.clients)

    # ─── Snapshot persistence ───────────────────────────────────────────

    def schedule_snapshot(self) -> None:
        """Trigger a snapshot if thresholds are exceeded. Idempotent — only
        one snapshot task runs at a time."""
        now = time.monotonic()
        elapsed = now - self.last_snapshot_at
        should_snapshot = (
            self.pending_updates >= SNAPSHOT_UPDATES_THRESHOLD
            or (self.pending_updates > 0 and elapsed >= SNAPSHOT_INTERVAL_SECONDS)
        )
        if not should_snapshot:
            return
        if self._snapshot_task is not None and not self._snapshot_task.done():
            return
        self._snapshot_task = asyncio.create_task(self._do_snapshot())

    async def _do_snapshot(self) -> None:
        try:
            await self.snapshot_now()
        except Exception as e:
            print(f"[COLLAB] Snapshot failed for {self.project_id}: {e!r}")

    async def snapshot_now(self) -> None:
        """Flush current Y.Doc state to Postgres.

        For LaTeX, `content` holds the materialized plaintext so non-CRDT
        consumers (compile, AI agent, search) keep reading TEXT. For research,
        the Tiptap doc has no useful plaintext projection so we store an
        empty string — the binary `yjs_state` is the source of truth.
        """
        state = self.ydoc.get_update(b"\x00")
        vector = self.ydoc.get_state()
        text = self.materialize_text()  # "" for non-latex kinds

        async with AsyncSessionLocal() as db:
            # UPSERT on composite PK (project_id, kind)
            stmt = pg_insert(CollabDocument).values(
                project_id=self.project_id,
                kind=self.kind,
                yjs_state=state,
                yjs_state_vector=vector,
                content=text,
                snapshot_seq=1,
            ).on_conflict_do_update(
                index_elements=["project_id", "kind"],
                set_={
                    "yjs_state": state,
                    "yjs_state_vector": vector,
                    "content": text,
                    "snapshot_seq": CollabDocument.snapshot_seq + 1,
                },
            )
            await db.execute(stmt)
            await db.commit()

        self.pending_updates = 0
        self.last_snapshot_at = time.monotonic()


# ─── Registry ───────────────────────────────────────────────────────────

# Registry key is (project_id, kind). Same project can have multiple sessions
# (one per Y.Doc — currently 'latex' and 'research').
_sessions: dict[tuple[str, str], CollabSession] = {}
_loading_locks: dict[tuple[str, str], asyncio.Lock] = {}


async def get_or_create_session(
    project_id: str,
    owner_id: str,
    kind: str = "latex",
) -> CollabSession:
    """Lazily build a CollabSession from the DB snapshot, or seed a fresh
    Y.Doc for first-ever use. Subsequent calls return the in-memory instance.

    kind:
      - "latex"    — seed from S3 main.tex if no snapshot exists.
      - "research" — start empty; the first connecting client pushes initial
                     content from S3 via a Y.XmlFragment transaction. We don't
                     hydrate server-side because converting Tiptap JSON to a
                     ProseMirror XmlFragment is non-trivial in Python.
    """
    if kind not in COLLAB_KINDS:
        raise ValueError(f"Unsupported collab kind: {kind!r}")

    reg_key = (project_id, kind)
    existing = _sessions.get(reg_key)
    if existing is not None:
        return existing

    lock = _loading_locks.setdefault(reg_key, asyncio.Lock())
    async with lock:
        # Double-checked: another coroutine may have built it while we waited
        existing = _sessions.get(reg_key)
        if existing is not None:
            return existing

        ydoc = Doc()
        if kind == "latex":
            ytext = Text()
            ydoc[LATEX_ROOT_KEY] = ytext
        # For research, no pre-bound shared type — Tiptap's Collaboration
        # extension creates the Y.XmlFragment lazily on first client mutation.

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(CollabDocument).where(
                    CollabDocument.project_id == project_id,
                    CollabDocument.kind == kind,
                )
            )
            row = result.scalar_one_or_none()

        if row is not None and row.yjs_state:
            # Hydrate from previous snapshot — same path for both kinds.
            ydoc.apply_update(row.yjs_state)
        elif kind == "latex":
            # Seed LaTeX from S3 main.tex so first-ever session starts from
            # the canonical text. Empty string if the file doesn't exist yet.
            try:
                main_text, _ = read_document(owner_id, project_id)
            except Exception:
                main_text = ""
            if main_text:
                # ytext is defined in the latex branch above
                ytext += main_text  # type: ignore[possibly-undefined]
        # Research first-ever connects start with an empty Y.Doc; the client
        # is responsible for the one-shot setContent() seed from S3.

        session = CollabSession(
            project_id=project_id,
            owner_id=owner_id,
            ydoc=ydoc,
            kind=kind,
            last_snapshot_at=time.monotonic(),
        )
        _sessions[reg_key] = session
        return session


def get_session(project_id: str, kind: str = "latex") -> CollabSession | None:
    return _sessions.get((project_id, kind))


def schedule_eviction(session: CollabSession) -> None:
    """When the last client disconnects, evict the session after a grace
    period. Cancelled automatically by add_client if someone reconnects."""
    async def _evict():
        try:
            await asyncio.sleep(EVICTION_GRACE_SECONDS)
            # Final flush before dropping in-memory state
            if session.pending_updates > 0:
                try:
                    await session.snapshot_now()
                except Exception:
                    pass
            _sessions.pop((session.project_id, session.kind), None)
        except asyncio.CancelledError:
            pass

    if session._eviction_task is not None and not session._eviction_task.done():
        session._eviction_task.cancel()
    session._eviction_task = asyncio.create_task(_evict())
