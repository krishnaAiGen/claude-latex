import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import String, DateTime, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base

if TYPE_CHECKING:
    from app.models.user import Project, ChatMessage


class Chat(Base):
    """A named conversation within a project.

    Backs writing- and research-mode multi-chat. A project can have many chats
    per (user, mode); writing chats are private per-user, research chats are
    communal (owned by the project owner). Review mode uses its own
    ReviewChatSession (see app.models.review) since its messages live in a
    separate table.
    """

    __tablename__ = "chats"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # "writing" | "research"
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="writing", server_default="writing")
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="New chat", server_default="New chat")
    # Optional paper-collection scope: [{"project_id": "...", "paper_id": "..."?}]
    collection_refs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Provenance when this chat was created by forking another chat.
    forked_from_chat_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped["Project"] = relationship("Project", back_populates="chats")  # noqa: F821
    messages: Mapped[list["ChatMessage"]] = relationship(  # noqa: F821
        "ChatMessage", back_populates="chat", cascade="all, delete-orphan"
    )
