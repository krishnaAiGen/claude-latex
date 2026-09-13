import uuid
from datetime import datetime, timezone

from sqlalchemy import String, DateTime, Text, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db import Base


class ChatSnapshot(Base):
    __tablename__ = "chat_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_messages.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Single-file fast path, and the compatibility shape for rows written before
    # multi-file rewind existed.
    content: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(
        String(255), nullable=False, default="main.tex"
    )
    # {path: pre-edit content} for EVERY file the turn touched. The citation flow
    # routinely edits two files in one turn (.tex gets the \cite, .bib gets the
    # entry), and autonomous mode applies both without a review step — restoring
    # only one of them is a half-undo, which leaves the document in a state the
    # user never saw. NULL on legacy rows; readers fall back to content/file_path.
    files: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )
