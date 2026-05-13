"""Per-message user feedback (thumbs up / down + optional comment) for chat replies."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, DateTime, Text, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID, JSONB

from app.db import Base


class MessageFeedback(Base):
    __tablename__ = "message_feedback"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)

    # Client-generated UUID for the rated assistant message. Not an FK — chat messages live
    # in LangGraph's checkpointer state and aren't a normal table. The conversation_snapshot
    # below carries the message content so the feedback row stays meaningful on its own.
    message_id: Mapped[str] = mapped_column(String(64), nullable=False)

    mode: Mapped[str] = mapped_column(String(20), nullable=False)        # writing | research | review
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)

    rating: Mapped[str] = mapped_column(String(10), nullable=False)      # up | down
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Last ~10 messages around the rated one, stored as [{role, content}, ...].
    # Lets admins read the row standalone without joining the chat-history side.
    conversation_snapshot: Mapped[list] = mapped_column(JSONB, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        UniqueConstraint("user_id", "message_id", name="uq_message_feedback_user_message"),
    )
