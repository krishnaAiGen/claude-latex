"""Server-side writes to a research chat's transcript blob.

The client owns the transcript and PUTs it whole. That lost any answer that landed
while the browser was away, so the server now also records each answer it produces —
tagged with a `mid` — and merges rather than overwrites when the client saves next.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime, timezone
from weakref import WeakValueDictionary

from app.db import AsyncSessionLocal
from app.services import research_conversations as convs

logger = logging.getLogger("services.research_transcript")

# Read-modify-write on one blob from two directions (the run, the client's autosave).
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def transcript_lock(conversation_id: str) -> asyncio.Lock:
    lock = _locks.get(conversation_id)
    if lock is None:
        lock = _locks[conversation_id] = asyncio.Lock()
    return lock


def _same(a: dict, b: dict) -> bool:
    return a.get("role") == b.get("role") and a.get("content") == b.get("content")


def merge_server_answers(incoming: list[dict], existing: list[dict]) -> list[dict]:
    """`incoming` (the client's transcript) plus any server-recorded answer it lacks.

    Matched by `mid`, then by content for clients that predate it. A missing answer
    goes back where it was, right after the message it followed.
    """
    out = list(incoming)
    have = {m.get("mid") for m in out if m.get("mid")}
    for i, m in enumerate(existing):
        mid = m.get("mid")
        if not mid or mid in have or any(_same(m, o) for o in out):
            continue
        at = min(i, len(out))
        if i > 0:
            prev = next((j for j, o in enumerate(out) if _same(o, existing[i - 1])), None)
            if prev is not None:
                at = prev + 1
        out.insert(at, m)
    return out


async def record_answer(
    project_id: str, conversation_id: str, question: str, result: dict,
) -> str | None:
    """Append this turn's answer. Returns its `mid`, or None if it couldn't be saved
    (the client's own save still covers the connected case)."""
    from app.models.user import Project
    from app.routers.research import _conv_chat_history_key, _load_chat_history
    from app.services.s3_store import aput_object_bytes

    text = result.get("response_message") or ""
    if not conversation_id or not text:
        return None
    try:
        async with AsyncSessionLocal() as db:
            project = await db.get(Project, project_id)
            default = await convs.get_default(db, project_id)
        if project is None:
            return None
        owner_id = str(project.user_id)
        is_default = bool(default and str(default.id) == conversation_id)
        now = datetime.now(timezone.utc).isoformat()
        mid = str(uuid.uuid4())
        async with transcript_lock(conversation_id):
            messages = await _load_chat_history(
                owner_id, project_id, conversation_id, is_default, strict=True,
            )
            # The client's autosave is debounced; a tab closed right after sending
            # never saved the question either. It may show a decorated form of the
            # text ("📄 Paper — question"), hence endswith.
            last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
            if question and not (last_user and (last_user.get("content") or "").endswith(question)):
                messages.append({"role": "user", "content": question, "timestamp": now})
            entry = {"role": "assistant", "content": text, "timestamp": now, "mid": mid}
            for key in ("citations", "images", "sources"):
                if result.get(key):
                    entry[key] = result[key]
            messages.append(entry)
            await aput_object_bytes(
                _conv_chat_history_key(owner_id, project_id, conversation_id),
                json.dumps({"messages": messages}).encode("utf-8"), "application/json",
            )
        return mid
    except Exception:
        logger.warning("could not record research answer", exc_info=True)
        return None
