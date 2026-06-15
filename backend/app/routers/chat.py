import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.user import ChatMessage
from app.models.chat_conversation import Chat
from app.models.chat_snapshot import ChatSnapshot
from app.services import entitlements

router = APIRouter()


class SaveMessageRequest(BaseModel):
    role: str
    content: str
    context: dict | None = None


class SnapshotRequest(BaseModel):
    content: str
    file_path: str = "main.tex"


async def _list_for(project_id: str, chat_id: str | None, user: dict, db: AsyncSession) -> dict:
    """Fetch messages for a project, optionally narrowed to one chat. When
    chat_id is None this is the legacy "all messages in project" behavior."""
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.user_id == user["id"], ChatMessage.project_id == project_id)
        .order_by(ChatMessage.created_at.asc())
    )
    if chat_id is not None:
        stmt = stmt.where(ChatMessage.chat_id == chat_id)
    messages = (await db.execute(stmt)).scalars().all()

    # Batch-fetch which message_ids have snapshots (one query, not N).
    snapshot_ids: set[uuid.UUID] = set()
    if messages:
        msg_ids = [m.id for m in messages]
        snap_result = await db.execute(
            select(ChatSnapshot.message_id).where(ChatSnapshot.message_id.in_(msg_ids))
        )
        snapshot_ids = {row[0] for row in snap_result.all()}

    return {
        "messages": [
            {
                "id": str(m.id),
                "role": m.role,
                "content": m.content,
                "context": m.context,
                "created_at": m.created_at.isoformat(),
                "has_snapshot": m.id in snapshot_ids,
            }
            for m in messages
        ]
    }


async def _save_for(project_id: str, chat_id: str | None, body: SaveMessageRequest, user: dict, db: AsyncSession) -> dict:
    # Legacy (no chat_id): resolve-or-create the project's default chat so every
    # message still gets a home conversation.
    if chat_id is None:
        from app.routers.chats import resolve_or_create_default_chat

        chat = await resolve_or_create_default_chat(db, project_id, str(user["id"]), "writing")
        chat_id = str(chat.id)

    msg = ChatMessage(
        user_id=user["id"],
        project_id=project_id,
        chat_id=chat_id,
        role=body.role,
        content=body.content,
        context=body.context,
    )
    db.add(msg)
    # Bump the chat's recency so the list sorts correctly.
    chat_row = await db.get(Chat, chat_id)
    if chat_row is not None:
        now = datetime.now(timezone.utc)
        chat_row.last_message_at = now
        chat_row.updated_at = now
    await db.commit()
    await db.refresh(msg)
    return {"id": str(msg.id)}


async def _clear_for(project_id: str, chat_id: str | None, user: dict, db: AsyncSession) -> dict:
    stmt = delete(ChatMessage).where(
        ChatMessage.user_id == user["id"], ChatMessage.project_id == project_id
    )
    if chat_id is not None:
        stmt = stmt.where(ChatMessage.chat_id == chat_id)
    await db.execute(stmt)
    await db.commit()
    return {"cleared": True}


# ── Legacy flat routes (single default chat) ────────────────────────────────────


@router.get("/projects/{project_id}/chat/messages")
async def list_messages(project_id: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _list_for(project_id, None, user, db)


@router.post("/projects/{project_id}/chat/messages")
async def save_message(project_id: str, body: SaveMessageRequest, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _save_for(project_id, None, body, user, db)


@router.delete("/projects/{project_id}/chat/messages")
async def clear_messages(project_id: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _clear_for(project_id, None, user, db)


# ── Chat-scoped routes (multi-chat) ─────────────────────────────────────────────


@router.get("/projects/{project_id}/chats/{chat_id}/messages")
async def list_chat_messages(project_id: str, chat_id: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _list_for(project_id, chat_id, user, db)


@router.post("/projects/{project_id}/chats/{chat_id}/messages")
async def save_chat_message(project_id: str, chat_id: str, body: SaveMessageRequest, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _save_for(project_id, chat_id, body, user, db)


@router.delete("/projects/{project_id}/chats/{chat_id}/messages")
async def clear_chat_messages(project_id: str, chat_id: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _clear_for(project_id, chat_id, user, db)


@router.post(
    "/projects/{project_id}/chat/messages/{message_id}/snapshot",
    status_code=201,
)
async def save_snapshot(
    project_id: str,
    message_id: str,
    body: SnapshotRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    msg = await db.scalar(
        select(ChatMessage).where(
            ChatMessage.id == message_id,
            ChatMessage.project_id == project_id,
            ChatMessage.user_id == user["id"],
        )
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")

    existing = await db.scalar(
        select(ChatSnapshot).where(ChatSnapshot.message_id == message_id)
    )
    if existing:
        existing.content = body.content
        existing.file_path = body.file_path
    else:
        db.add(
            ChatSnapshot(
                message_id=uuid.UUID(message_id),
                project_id=uuid.UUID(project_id),
                content=body.content,
                file_path=body.file_path,
            )
        )
    await db.commit()
    return {"saved": True}


@router.get("/projects/{project_id}/chat/messages/{message_id}/snapshot")
async def get_snapshot(
    project_id: str,
    message_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Rewind (undo agent edits) is a Plus+ feature (`draft_system`). The frontend
    # hides the rewind button for non-Plus users; enforce it here too so the
    # endpoint can't be called directly to bypass the UI gate. Caller-self
    # feature — gate on the caller's own plan.
    if not entitlements.has_feature(user["plan"], "draft_system"):
        raise HTTPException(
            status_code=403,
            detail="Rewind is a Plus feature. Upgrade to Plus or Pro to undo agent edits.",
        )

    snap = await db.scalar(
        select(ChatSnapshot)
        .join(ChatMessage, ChatSnapshot.message_id == ChatMessage.id)
        .where(
            ChatSnapshot.message_id == message_id,
            ChatMessage.project_id == project_id,
            ChatMessage.user_id == user["id"],
        )
    )
    if not snap:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return {"content": snap.content, "file_path": snap.file_path}
