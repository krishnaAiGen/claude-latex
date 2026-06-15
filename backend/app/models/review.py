from datetime import datetime
from sqlalchemy import ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column
from app.db import Base


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[str] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    venue: Mapped[str]
    topic: Mapped[str]
    mode: Mapped[str]          # "speed" | "depth" | "novelty" | "rebuttal"
    status: Mapped[str] = mapped_column(default="pending")  # "pending"|"running"|"done"|"error"
    progress_pct: Mapped[int] = mapped_column(default=0)
    error_message: Mapped[str | None] = mapped_column(default=None)
    findings_json: Mapped[str | None] = mapped_column(default=None)
    strengths_json: Mapped[str | None] = mapped_column(default=None)
    scores_json: Mapped[str | None] = mapped_column(default=None)
    meta_json: Mapped[str | None] = mapped_column(default=None)
    benchmarks_json: Mapped[str | None] = mapped_column(default=None)
    knowledge_base_json: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=text("NOW()"))
    completed_at: Mapped[datetime | None] = mapped_column(default=None)


class ReviewChatSession(Base):
    """A named chat thread within a review.

    Each review has one or more chat sessions; the default ("Main") session is
    the review's native chat. Forking a conversation creates an additional
    session. All sessions are review-aware because the review agent loads the
    review's findings/benchmarks regardless of session.
    """

    __tablename__ = "review_chat_sessions"

    id: Mapped[str] = mapped_column(primary_key=True)
    review_id: Mapped[str] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(default="Main")
    forked_from_session_id: Mapped[str | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(server_default=text("NOW()"))
    updated_at: Mapped[datetime] = mapped_column(server_default=text("NOW()"))
    last_message_at: Mapped[datetime | None] = mapped_column(default=None)


class ReviewChatMessage(Base):
    __tablename__ = "review_chat_messages"

    id: Mapped[str] = mapped_column(primary_key=True)
    review_id: Mapped[str] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"), index=True)
    # Multi-chat: which session this message belongs to. Nullable so legacy rows
    # and the resolve-or-create-default path keep working.
    session_id: Mapped[str | None] = mapped_column(
        ForeignKey("review_chat_sessions.id", ondelete="CASCADE"), nullable=True, index=True, default=None
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str]         # "user" | "assistant"
    content: Mapped[str]
    context: Mapped[str | None] = mapped_column(default=None)  # JSONB stored as text
    created_at: Mapped[datetime] = mapped_column(server_default=text("NOW()"))
