"""Per-message thumbs up/down feedback collected from the chat UI."""

import logging
from typing import Literal

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.feedback import MessageFeedback

logger = logging.getLogger(__name__)
router = APIRouter()


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class FeedbackRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=64)
    mode: Literal["writing", "research", "review"]
    model: str | None = Field(default=None, max_length=100)
    rating: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=4000)
    conversation_snapshot: list[ConversationMessage] = Field(default_factory=list, max_length=20)
    project_id: str | None = None


@router.post("/feedback")
async def submit_feedback(
    body: FeedbackRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    snapshot = [m.model_dump() for m in body.conversation_snapshot]

    # Upsert on (user_id, message_id) so users can flip up↔down or amend the comment
    # without duplicate rows. Reuses the unique constraint declared on the model.
    stmt = (
        pg_insert(MessageFeedback)
        .values(
            user_id=user["id"],
            project_id=body.project_id,
            message_id=body.message_id,
            mode=body.mode,
            model=body.model,
            rating=body.rating,
            comment=body.comment.strip() if body.comment else None,
            conversation_snapshot=snapshot,
        )
        .on_conflict_do_update(
            constraint="uq_message_feedback_user_message",
            set_={
                "rating": body.rating,
                "comment": body.comment.strip() if body.comment else None,
                "conversation_snapshot": snapshot,
                "model": body.model,
                "mode": body.mode,
                "project_id": body.project_id,
            },
        )
    )

    try:
        await db.execute(stmt)
        await db.commit()
    except IntegrityError as e:
        await db.rollback()
        sentry_sdk.capture_exception(e)
        logger.warning("feedback upsert failed for user %s message %s: %r", user.get("id"), body.message_id, e)
        raise HTTPException(status_code=400, detail="Could not save feedback")

    return {"saved": True}


@router.get("/feedback/{message_id}")
async def get_my_feedback(
    message_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the current user's rating for a single message, if any.

    Used by the UI to re-hydrate the thumbs state when a conversation is reloaded.
    """
    row = await db.scalar(
        select(MessageFeedback).where(
            MessageFeedback.user_id == user["id"],
            MessageFeedback.message_id == message_id,
        )
    )
    if not row:
        return {"rating": None, "comment": None}
    return {"rating": row.rating, "comment": row.comment}
