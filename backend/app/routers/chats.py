"""Multi-chat registry for writing- and research-mode conversations.

A project has many `chats` per (user, mode). Writing chats are private per-user;
research chats are communal (owned by the project owner, shared with editors).
Each chat is an independent conversation — its own message history, its own
LangGraph thread (writing), and optionally a paper-collection scope.

Review mode does NOT use this router — its conversations are ReviewChatSession
rows tied to a review (see app.routers.review).
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.chat_conversation import Chat
from app.models.user import ChatMessage
from app.services.collaboration import get_member_role

router = APIRouter()


# ── Schemas ───────────────────────────────────────────────────────────────────


class ChatCreateRequest(BaseModel):
    title: str | None = None
    mode: str = "writing"  # "writing" | "research"
    collection_refs: list[dict] | None = None


class ChatRenameRequest(BaseModel):
    title: str


class ForkRequest(BaseModel):
    message_id: str  # copy history up to and including this message


def _serialize(c: Chat) -> dict:
    return {
        "id": str(c.id),
        "project_id": str(c.project_id),
        "mode": c.mode,
        "title": c.title,
        "collection_refs": c.collection_refs,
        "forked_from_chat_id": str(c.forked_from_chat_id) if c.forked_from_chat_id else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "last_message_at": c.last_message_at.isoformat() if c.last_message_at else None,
    }


# ── Shared helpers (imported by chat.py / chat_stream.py) ──────────────────────


async def _owner_id(db: AsyncSession, project_id: str) -> str | None:
    from app.models.user import Project

    proj = await db.get(Project, project_id)
    return str(proj.user_id) if proj else None


async def _scope_user_id(db: AsyncSession, project_id: str, caller_id: str, mode: str) -> str:
    """The user_id a chat row is keyed by: the caller for writing (private), the
    project owner for research (communal)."""
    if mode == "research":
        owner = await _owner_id(db, project_id)
        return owner or caller_id
    return caller_id


async def resolve_or_create_default_chat(
    db: AsyncSession, project_id: str, caller_id: str, mode: str = "writing"
) -> Chat:
    """Return the most-recent chat for (project, scope-user, mode), creating a
    default one if none exists. Used for backwards-compat when no chat_id is
    supplied. Commits if it creates."""
    scope_uid = await _scope_user_id(db, project_id, caller_id, mode)
    existing = (
        await db.execute(
            select(Chat)
            .where(Chat.project_id == project_id, Chat.user_id == scope_uid, Chat.mode == mode)
            .order_by(Chat.last_message_at.desc().nullslast(), Chat.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    chat = Chat(project_id=project_id, user_id=scope_uid, mode=mode, title="Chat 1")
    db.add(chat)
    await db.commit()
    await db.refresh(chat)
    return chat


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("/projects/{project_id}/chats")
async def list_chats(
    project_id: str,
    mode: str = Query(default="writing"),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    scope_uid = await _scope_user_id(db, project_id, str(user["id"]), mode)
    rows = (
        await db.execute(
            select(Chat)
            .where(Chat.project_id == project_id, Chat.user_id == scope_uid, Chat.mode == mode)
            .order_by(Chat.last_message_at.desc().nullslast(), Chat.created_at.desc())
        )
    ).scalars().all()
    return {"chats": [_serialize(c) for c in rows]}


@router.post("/projects/{project_id}/chats")
async def create_chat(
    project_id: str,
    body: ChatCreateRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    mode = body.mode if body.mode in ("writing", "research") else "writing"
    scope_uid = await _scope_user_id(db, project_id, str(user["id"]), mode)

    # Validate (and keep only) collection refs the caller may actually use.
    collection_refs = None
    if body.collection_refs:
        from app.routers.ws import _resolve_collection_refs

        resolved, err = await _resolve_collection_refs(body.collection_refs, str(user["id"]), db)
        if err:
            raise HTTPException(status_code=400, detail=err)
        # Store the compact form; re-validated/hydrated at run time.
        collection_refs = body.collection_refs if resolved else None

    # Research mode: if this is the project's FIRST research chat, inherit the
    # legacy single-thread S3 history so the existing conversation isn't lost.
    inherit_legacy = False
    if mode == "research":
        count = (
            await db.execute(
                select(func.count(Chat.id)).where(
                    Chat.project_id == project_id, Chat.mode == "research"
                )
            )
        ).scalar() or 0
        inherit_legacy = count == 0

    chat = Chat(
        project_id=project_id,
        user_id=scope_uid,
        mode=mode,
        title=(body.title or "New chat").strip()[:255] or "New chat",
        collection_refs=collection_refs,
    )
    db.add(chat)
    await db.commit()
    await db.refresh(chat)

    if inherit_legacy:
        await _copy_legacy_research_history(db, project_id, scope_uid, str(chat.id))

    return _serialize(chat)


@router.patch("/projects/{project_id}/chats/{chat_id}")
async def rename_chat(
    project_id: str,
    chat_id: str,
    body: ChatRenameRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    chat = await _get_owned_chat(db, project_id, chat_id, str(user["id"]))
    chat.title = (body.title or "").strip()[:255] or chat.title
    chat.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(chat)
    return _serialize(chat)


@router.delete("/projects/{project_id}/chats/{chat_id}")
async def delete_chat(
    project_id: str,
    chat_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    chat = await _get_owned_chat(db, project_id, chat_id, str(user["id"]))
    mode = chat.mode
    scope_uid = str(chat.user_id)
    # Hard delete — cascades chat_messages for writing chats.
    await db.delete(chat)
    await db.commit()
    if mode == "research":
        await _delete_research_history(project_id, scope_uid, chat_id)
    return {"deleted": True}


@router.post("/projects/{project_id}/chats/{chat_id}/fork")
async def fork_chat(
    project_id: str,
    chat_id: str,
    body: ForkRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new chat that copies the conversation up to (and including) the
    given message, branching the thread from that point."""
    src = await _get_owned_chat(db, project_id, chat_id, str(user["id"]))
    new_chat = Chat(
        project_id=project_id,
        user_id=src.user_id,
        mode=src.mode,
        title=f"Fork of {src.title}"[:255],
        collection_refs=src.collection_refs,
        forked_from_chat_id=src.id,
    )
    db.add(new_chat)
    await db.commit()
    await db.refresh(new_chat)

    if src.mode == "writing":
        await _fork_writing_messages(db, src.id, new_chat.id, body.message_id)
    else:
        await _fork_research_history(db, project_id, str(src.user_id), chat_id, str(new_chat.id), body.message_id)

    await db.refresh(new_chat)
    return _serialize(new_chat)


# ── Internals ──────────────────────────────────────────────────────────────────


async def _get_owned_chat(db: AsyncSession, project_id: str, chat_id: str, caller_id: str) -> Chat:
    chat = await db.get(Chat, chat_id)
    if chat is None or str(chat.project_id) != str(project_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    # Writing chats are private to their user; research chats are project-wide
    # (owner-scoped) so any editor of the project may manage them.
    if chat.mode == "writing" and str(chat.user_id) != str(caller_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    if chat.mode == "research":
        role = await get_member_role(db, project_id, caller_id)
        owner = await _owner_id(db, project_id)
        if owner != caller_id and role not in ("owner", "editor"):
            raise HTTPException(status_code=403, detail="Editors only")
    return chat


async def _fork_writing_messages(db: AsyncSession, src_chat_id, new_chat_id, message_id: str) -> None:
    target = await db.get(ChatMessage, message_id)
    if target is None or str(target.chat_id) != str(src_chat_id):
        # Nothing to copy (fork point not in this chat) — leave the new chat empty.
        return
    rows = (
        await db.execute(
            select(ChatMessage)
            .where(ChatMessage.chat_id == src_chat_id, ChatMessage.created_at <= target.created_at)
            .order_by(ChatMessage.created_at.asc())
        )
    ).scalars().all()
    last_at = None
    for m in rows:
        db.add(
            ChatMessage(
                user_id=m.user_id,
                project_id=m.project_id,
                chat_id=new_chat_id,
                role=m.role,
                content=m.content,
                context=m.context,
                created_at=m.created_at,
            )
        )
        last_at = m.created_at
    if last_at is not None:
        new_chat = await db.get(Chat, new_chat_id)
        if new_chat is not None:
            new_chat.last_message_at = last_at
    await db.commit()


# ── Research S3 helpers ─────────────────────────────────────────────────────────


async def _read_research(owner_id: str, project_id: str, chat_id: str | None) -> list[dict]:
    from app.routers.research import research_chat_key
    from app.services.s3_store import aget_object_bytes

    try:
        key = research_chat_key(owner_id, project_id, chat_id)
        data = json.loads((await aget_object_bytes(key)).decode("utf-8"))
        return data.get("messages", [])
    except Exception:
        return []


async def _write_research(owner_id: str, project_id: str, chat_id: str, messages: list[dict]) -> None:
    from app.routers.research import research_chat_key
    from app.services.s3_store import aput_object_bytes

    key = research_chat_key(owner_id, project_id, chat_id)
    await aput_object_bytes(key, json.dumps({"messages": messages}).encode("utf-8"), "application/json")


async def _copy_legacy_research_history(db: AsyncSession, project_id: str, owner_id: str, new_chat_id: str) -> None:
    legacy = await _read_research(owner_id, project_id, None)
    if legacy:
        await _write_research(owner_id, project_id, new_chat_id, legacy)


async def _delete_research_history(project_id: str, owner_id: str, chat_id: str) -> None:
    from app.routers.research import research_chat_key
    from app.services.s3_store import get_s3
    from app.config import settings

    try:
        s3 = get_s3()
        key = research_chat_key(owner_id, project_id, chat_id)
        s3.delete_object(Bucket=settings.s3_bucket, Key=key)
    except Exception:
        pass


async def _fork_research_history(
    db: AsyncSession, project_id: str, owner_id: str, src_chat_id: str, new_chat_id: str, message_id: str
) -> None:
    msgs = await _read_research(owner_id, project_id, src_chat_id)
    # Research messages are S3 array entries; the frontend forks by the client id
    # it stored. Match on `id` if present, else fall back to copying everything.
    cut = len(msgs)
    for i, m in enumerate(msgs):
        if str(m.get("id")) == str(message_id):
            cut = i + 1
            break
    await _write_research(owner_id, project_id, new_chat_id, msgs[:cut])
