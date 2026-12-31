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

from pycrdt import Doc, Map, Text
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import AsyncSessionLocal
from app.models.collab import CollabDocument
from app.services.udiff import (
    ApplyResult,
    apply_udiff,
    minimal_char_edits,
    parse_udiff,
)
from app.services.s3_store import unix_newlines

if TYPE_CHECKING:
    from fastapi import WebSocket


# Document root keys per kind.
#   latex    — Y.Map under "files" keyed by file path → Y.Text per file. The
#              CodeMirror binding picks the Y.Text matching the active file,
#              and the compile pipeline reads the same Y.Text via file_path.
#              (Legacy snapshots may carry a single Y.Text under "source";
#              get_or_create_session migrates that into files["main.tex"]
#              on first hydration.)
#   research — Tiptap's Collaboration extension defaults to a Y.XmlFragment
#              under "default". We don't materialize it server-side; the
#              binary CRDT state in `yjs_state` is the source of truth.
DOC_ROOT_KEY = "source"  # legacy LaTeX-only constant — kept for external imports
LATEX_ROOT_KEY = "source"  # legacy — see migration in get_or_create_session
LATEX_FILES_KEY = "files"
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


def _clear(ytext: Text) -> None:
    """Empty a Y.Text. `len(str(ytext))` is NOT its length: see `_splice`."""
    if len(ytext):
        del ytext[0 : len(ytext)]


def _splice(ytext: Text, current: str, edits: list[tuple[int, int, str]]) -> None:
    """Apply (start, end, replacement) edits given in CHARACTER positions of `current`.

    pycrdt addresses text by UTF-8 BYTE. The two only agree while everything before
    the edit is ASCII: one "é" or "–" earlier in the file used to shift every later
    splice, which scrambled the paragraph being edited.
    """
    plain = current.isascii()

    def byte(i: int) -> int:
        return i if plain else len(current[:i].encode("utf-8"))

    # High offsets first, so earlier ones stay valid.
    for start, end, repl in sorted(edits, reverse=True):
        at = byte(start)
        if end > start:
            del ytext[at : byte(end)]
        if repl:
            ytext.insert(at, repl)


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

    # Snapshot debouncer state
    pending_updates: int = 0
    last_snapshot_at: float = 0.0
    _snapshot_task: asyncio.Task | None = None
    _eviction_task: asyncio.Task | None = None

    # ─── Text materialization ───────────────────────────────────────────

    def materialize_file_text(self, file_path: str) -> str:
        """Return current text for a single file in the latex Y.Map. Empty
        string when the file isn't in the map yet (a client hasn't opened it
        in this session) or for non-latex kinds. The compile path uses this
        instead of materialize_text() so the correct file's CRDT contents
        get written to disk before pdflatex runs."""
        if self.kind != "latex" or not file_path:
            return ""
        files = self.ydoc.get(LATEX_FILES_KEY, type=Map)
        if file_path not in files:
            return ""
        return str(files[file_path])

    def materialize_text(self) -> str:
        """Back-compat shim: return main.tex's text from the latex Y.Map.
        Older callers (snapshot.content column, diagnostics) used to call
        this without knowing about file paths. New code paths should call
        materialize_file_text(path) explicitly."""
        return self.materialize_file_text("main.tex")

    def replace_text(self, new_text: str) -> bytes | None:
        """Atomically replace the entire Y.Text content and return the CRDT update.

        Used to apply server-side AI edits to the live doc so every connected
        editor sees the change immediately via the Yjs broadcast (no reload, no
        manual Accept). Returns the update bytes the caller should broadcast,
        or None if `new_text` already matches the current materialized text
        (no-op short-circuit avoids spamming peers with empty deltas).
        """
        ytext = self.ydoc.get(DOC_ROOT_KEY, type=Text)
        current = str(ytext)
        if current == new_text:
            return None
        state_before = self.ydoc.get_state()
        with self.ydoc.transaction():
            _clear(ytext)
            if new_text:
                ytext.insert(0, new_text)
        self.pending_updates += 1
        return self.ydoc.get_update(state_before)

    def replace_file_text(self, file_path: str, new_text: str) -> bytes | None:
        """Replace (or create) a file's Y.Text in the LATEX_FILES_KEY map.

        Returns the CRDT update bytes to broadcast, or None if no-op.
        Works for both existing files (in-place update) and new files (inserts
        into the Y.Map so all connected clients see the new entry immediately).
        """
        if self.kind != "latex":
            return None
        new_text = unix_newlines(new_text)
        files = self.ydoc.get(LATEX_FILES_KEY, type=Map)
        current = self.materialize_file_text(file_path)
        if current == new_text:
            return None
        state_before = self.ydoc.get_state()
        with self.ydoc.transaction():
            if file_path in files:
                ytext = files[file_path]
                _clear(ytext)
                if new_text:
                    ytext.insert(0, new_text)
            else:
                files[file_path] = Text(new_text)
        self.pending_updates += 1
        return self.ydoc.get_update(state_before)

    def use_unix_newlines(self) -> None:
        """Convert files saved before `unix_newlines` existed. Only safe before anyone
        has joined, which is when `get_or_create_session` calls it."""
        if self.kind != "latex":
            return
        for path, text in list(self.ydoc.get(LATEX_FILES_KEY, type=Map).items()):
            if "\r" in str(text):
                self.replace_file_text(path, str(text))

    def has_file(self, path: str) -> bool:
        """Whether the latex files Y.Map holds a live Y.Text for this path."""
        if self.kind != "latex" or not path:
            return False
        return path in self.ydoc.get(LATEX_FILES_KEY, type=Map)

    def remove_file(self, path: str) -> bytes | None:
        """Remove a file (or a folder's whole subtree) from the latex files
        Y.Map and return the CRDT update to broadcast, or None if nothing
        was removed.

        This is the collaborative half of an authoritative delete: DELETE
        /files/{path} clears S3 and the compile cache, and this clears the
        third copy — the live Y.Doc (and, once snapshotted, its Postgres
        state). Without it the deleted file's Y.Text survived and every
        subsequent compile/autosave resurrected the file.

        Whole-entry removal deliberately trumps concurrent character edits:
        a peer typing into the file at the exact moment it's deleted loses
        those keystrokes, same as deleting a file out from under an editor
        anywhere else.
        """
        if self.kind != "latex" or not path:
            return None
        files = self.ydoc.get(LATEX_FILES_KEY, type=Map)
        doomed = [k for k in files.keys() if k == path or k.startswith(path + "/")]
        # Legacy pre-per-file snapshots keep main.tex's text in a Y.Text under
        # "source"; get_or_create_session migrates it back into
        # files["main.tex"] on every cold hydration. Clear it too, or a
        # deleted main.tex would resurrect on the next server restart.
        legacy = self.ydoc.get(LATEX_ROOT_KEY, type=Text) if path == "main.tex" else None
        legacy_len = len(str(legacy)) if legacy is not None else 0
        if not doomed and not legacy_len:
            return None
        state_before = self.ydoc.get_state()
        with self.ydoc.transaction():
            for key in doomed:
                del files[key]
            if legacy is not None and legacy_len:
                _clear(legacy)
        self.pending_updates += 1
        return self.ydoc.get_update(state_before)

    def apply_udiff_to_file(
        self, file_path: str, udiff: str, fallback_text: str = ""
    ) -> tuple[bytes | None, ApplyResult]:
        """Apply a unified diff to a file's live Y.Text as MINIMAL, RE-ANCHORED
        localized splices — the CRDT-safe alternative to replace_file_text's
        whole-file delete+insert.

        Two properties this buys us versus a full replace:
        1. Re-anchoring: the diff is applied against the file's CURRENT live text
           (not the snapshot the AI generated it from), using udiff's tolerant
           4-tier cascade. So edits a collaborator made *during* the review window
           are honoured, and a hunk whose context drifted still lands.
        2. Locality: only the changed character spans are spliced, so concurrent
           edits in untouched regions of the file merge cleanly instead of being
           swallowed by a document-spanning delete.

        Returns (update_bytes_to_broadcast | None, ApplyResult). ApplyResult.failed
        lists hunks that could not be anchored — the caller surfaces those to the
        user; the document is left unchanged at those positions. Returns
        (None, result) when the diff is a no-op against current text.

        `fallback_text` is the base content to use when the file is not yet in the
        live Y.Map (no client has opened it this session) — typically the text the
        edit tool read from S3. With no live editors there is no concurrency to
        protect, so the new content is written in one shot.
        """
        empty = ApplyResult(document="")
        if self.kind != "latex" or not file_path:
            return None, empty

        files = self.ydoc.get(LATEX_FILES_KEY, type=Map)
        in_map = file_path in files
        current = self.materialize_file_text(file_path) if in_map else (fallback_text or "")

        hunks = parse_udiff(udiff)
        if not hunks:
            return None, ApplyResult(document=current)
        result = apply_udiff(current, hunks)
        new_text = result.document
        if new_text == current:
            return None, result

        return self._splice_text(files, file_path, in_map, current, new_text), result

    def _splice_text(
        self, files: Map, file_path: str, in_map: bool, current: str, new_text: str
    ) -> bytes | None:
        """Write `new_text` over `current` as minimal localized CRDT splices.

        Shared by `apply_udiff_to_file` and `apply_text_to_file` — the splice
        mechanics are the CRDT-safety-critical part and must not diverge between
        the two edit formats.
        """
        new_text = unix_newlines(new_text)
        state_before = self.ydoc.get_state()
        with self.ydoc.transaction():
            if in_map:
                _splice(files[file_path], current, minimal_char_edits(current, new_text))
            else:
                # Not live yet → no concurrent editors; seed the whole file.
                files[file_path] = Text(new_text)
        self.pending_updates += 1
        return self.ydoc.get_update(state_before)

    def apply_text_to_file(
        self, file_path: str, new_text: str, fallback_text: str = ""
    ) -> bytes | None:
        """Apply an already-computed full text as minimal localized splices.

        The counterpart of `apply_udiff_to_file` for the str-replace edit path,
        where the matcher has already produced the finished document. Same
        locality guarantee — only changed spans are touched, so a collaborator's
        concurrent edit elsewhere in the file merges instead of being swallowed.

        It does NOT re-anchor: a str-replace edit is computed against the text
        the tool read, and `minimal_char_edits` diffs against the CURRENT live
        text, so drift shows up as a larger (but still minimal) splice set
        rather than a clobber.
        """
        if self.kind != "latex" or not file_path:
            return None
        files = self.ydoc.get(LATEX_FILES_KEY, type=Map)
        in_map = file_path in files
        current = self.materialize_file_text(file_path) if in_map else (fallback_text or "")
        if new_text == current:
            return None
        return self._splice_text(files, file_path, in_map, current, new_text)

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
            # A persisted snapshot means real edits happened in the collaborative
            # editor (the path most writing/research work actually takes). Touch
            # the parent so the dashboard sorts it to the top; throttled inside,
            # so frequent snapshots collapse to one row write.
            from app.services.project_activity import touch_project
            await touch_project(db, self.project_id)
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
      - "latex"    — provision an empty Y.Map under "files"; clients lazily
                     seed each path's Y.Text from S3 when they first open
                     the file in this session. Legacy snapshots with a
                     single Y.Text under "source" are migrated in-place
                     into files["main.tex"] on first hydration.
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

        if kind == "latex":
            # Ensure the files Y.Map exists. `doc.get(key, type=Map)` is a
            # no-op when the snapshot already populated it; on a fresh doc
            # it materializes an empty Y.Map under "files".
            files_map = ydoc.get(LATEX_FILES_KEY, type=Map)
            # Legacy migration: a snapshot from before per-file storage will
            # have a non-empty Y.Text at "source" and an empty files map.
            # Move that text into files["main.tex"] so the new code path
            # finds it. We don't delete "source" — keeping it empty-friendly
            # for any straggler tooling, and it costs ~0 bytes once empty.
            legacy = ydoc.get(LATEX_ROOT_KEY, type=Text)
            legacy_str = str(legacy)
            if legacy_str and "main.tex" not in files_map:
                migrated = Text()
                files_map["main.tex"] = migrated
                migrated += legacy_str
                print(
                    f"[COLLAB] migrated legacy 'source' Y.Text "
                    f"({len(legacy_str)} chars) into files['main.tex'] "
                    f"for project {project_id}"
                )

        session = CollabSession(
            project_id=project_id,
            owner_id=owner_id,
            ydoc=ydoc,
            kind=kind,
            last_snapshot_at=time.monotonic(),
        )
        session.use_unix_newlines()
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
