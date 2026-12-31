import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class CodeSession(Base):
    """Binds a project to its opencode session inside the sandbox.

    The sandbox owns the live conversation; this row is the pointer that
    survives a sandbox being reaped, so reopening a project reattaches to the
    same session instead of starting a fresh one with no memory.

    `last_seq` is the durable event cursor from opencode
    (`durable.seq` on each event). Persisting it is what makes a reconnect
    resume mid-run rather than replaying a whole conversation.
    """

    __tablename__ = "code_sessions"
    __table_args__ = (UniqueConstraint("project_id", name="uq_code_sessions_project"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    opencode_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class SandboxAuditLog(Base):
    """Append-only record of privileged actions taken inside a sandbox.

    Sandboxes execute model-written code. When something goes wrong — a
    surprising bill, a support ticket, an abuse report — this is the record
    that says which user's project ran what, and whether a human approved it.
    """

    __tablename__ = "sandbox_audit_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # sandbox.start | sandbox.stop | exec | permission.reply | file.write | file.delete
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    # The concrete target: a command line, a file path, a permission action.
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "user" when a human approved it, "agent" when autonomous mode did.
    actor: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


class CodeComputer(Base):
    """A project that runs on its owner's computer instead of in a sandbox.

    The row outlives any one connection. While it exists the project belongs to
    that computer, connected or not.
    """

    __tablename__ = "code_computers"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # sha256 of the connector's credential, which exists only on that computer.
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    computer_name: Mapped[str] = mapped_column(String(120), nullable=False)
    folder: Mapped[str] = mapped_column(Text, nullable=False)
    # The sandbox's conversation, put back if the owner returns to the cloud.
    cloud_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
