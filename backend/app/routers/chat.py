import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.user import ChatMessage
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
    # {path: pre-edit content} for every file the turn touched. Optional: the
    # single-file fields above remain the fast path and the shape older clients
    # send. When present, Rewind restores ALL of these — a turn that edits the
    # .tex and the .bib must undo both, or the document lands in a state the
    # user never saw.
    files: dict[str, str] | None = None


@router.get("/projects/{project_id}/chat/messages")
async def list_messages(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ChatMessage)
        .where(ChatMessage.user_id == user["id"], ChatMessage.project_id == project_id)
        .order_by(ChatMessage.created_at.asc())
    )
    messages = result.scalars().all()

    # Batch-fetch which message_ids have snapshots (one query, not N).
    snapshot_ids: set[uuid.UUID] = set()
    if messages:
        msg_ids = [m.id for m in messages]
        snap_result = await db.execute(
            select(ChatSnapshot.message_id).where(
                ChatSnapshot.message_id.in_(msg_ids)
            )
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


@router.post("/projects/{project_id}/chat/messages")
async def save_message(
    project_id: str,
    body: SaveMessageRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # The server now saves answers itself. A browser still running the previous build
    # also posts its copy: hand back the row we have instead of storing it twice.
    if body.role == "assistant":
        last = await db.scalar(
            select(ChatMessage)
            .where(ChatMessage.user_id == user["id"], ChatMessage.project_id == project_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        if last is not None and last.role == "assistant" and last.content == body.content:
            return {"id": str(last.id)}

    msg = ChatMessage(
        user_id=user["id"],
        project_id=project_id,
        role=body.role,
        content=body.content,
        context=body.context,
    )
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    return {"id": str(msg.id)}


@router.delete("/projects/{project_id}/chat/messages")
async def clear_messages(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        delete(ChatMessage).where(
            ChatMessage.user_id == user["id"],
            ChatMessage.project_id == project_id,
        )
    )
    await db.commit()
    return {"cleared": True}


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
        existing.files = body.files
    else:
        db.add(
            ChatSnapshot(
                message_id=uuid.UUID(message_id),
                project_id=uuid.UUID(project_id),
                content=body.content,
                file_path=body.file_path,
                files=body.files,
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
    # `files` wins when present; the single-file fields stay in the response so
    # an older client keeps working unchanged.
    return {
        "content": snap.content,
        "file_path": snap.file_path,
        "files": snap.files or {snap.file_path: snap.content},
    }
