import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Text, ForeignKey, DateTime, BigInteger, LargeBinary, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class CollabDocument(Base):
    """Shared Yjs state for real-time collaborative editing.

    One row per (project_id, kind). `kind` distinguishes independent Y.Docs
    that live in the same project — e.g. 'latex' for main.tex source and
    'research' for the research-mode Tiptap notes.

    `yjs_state` is the compacted CRDT blob produced by
    `Y.encodeStateAsUpdate(doc)`; `yjs_state_vector` is the matching state
    vector used to compute diffs for reconnecting clients. `content` is the
    materialized plain-text snapshot LaTeX-mode code paths (compile, AI agent,
    search) keep reading — for research the column stays empty since the
    Tiptap doc is not plain text.
    """
    __tablename__ = "collab_documents"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True, default="latex")
    yjs_state: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    yjs_state_vector: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snapshot_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class CompileJob(Base):
    """One row per compile attempt; lets us serialize compiles and supersede
    stale ones when multiple users hit Compile in quick succession."""
    __tablename__ = "compile_jobs"
    __table_args__ = (
        Index("ix_compile_jobs_project_status", "project_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    triggered_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # queued | running | success | error | superseded
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    log: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
