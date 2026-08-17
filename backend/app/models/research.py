"""Research mode models — conversations and the indexed papers they draw on.

A research project holds MANY conversations (chats). Papers stay one row per
(project, title) — `uq_research_paper_project_title` is the ON CONFLICT target for
all three insert paths — and `research_conversation_papers` says which chats can
see each one. That keeps a single canonical row (one PDF, one embedding, one
pin/notes state, one entry against the account-wide PDF cap) while letting the
same paper belong to several chats, which is what "import this chat's collection"
needs.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Boolean, DateTime, Text, Integer, Float, ForeignKey, Index, JSON, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class ResearchPaper(Base):
    __tablename__ = "research_papers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors: Mapped[str] = mapped_column(Text, nullable=False, default="")
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    venue: Mapped[str | None] = mapped_column(String(255), nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    abstract_source: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    link: Mapped[str | None] = mapped_column(Text, nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)  # open-access PDF source URL
    doi: Mapped[str | None] = mapped_column(String(255), nullable=True)
    citations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)  # arXiv, IEEE Xplore, PubMed, etc.
    tags: Mapped[list | None] = mapped_column(JSON, nullable=True)  # ["Multimodal FL", "Mental Health"]
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_pdf: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)  # relevance score
    # Venue metadata (from SCImago lookup)
    sjr: Mapped[float | None] = mapped_column(Float, nullable=True)
    h_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sjr_quartile: Mapped[str | None] = mapped_column(String(5), nullable=True)  # Q1, Q2, Q3, Q4
    publisher: Mapped[str | None] = mapped_column(String(255), nullable=True)
    paper_type: Mapped[str | None] = mapped_column(String(50), nullable=True)  # "journal-article", "proceedings-article", etc.
    core_rank: Mapped[str | None] = mapped_column(String(5), nullable=True)   # "A+", "A", "B", "C" (CORE CS)
    user_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    sections_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Readable body for sources that have no PDF — today, patents scraped from
    # Google Patents (Abstract + Description + Claims as markdown). Powers Read
    # Mode and the Ask-with-AI RAG path exactly like a PDF does. Deferred: it's
    # tens of KB per row and no list/search query needs it.
    full_text: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    full_text_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Cached abstract embedding (JSON float array) for the knowledge graph — lets a
    # graph rebuild re-embed only new papers instead of the whole library. Deferred
    # so the large vector isn't loaded on every paper-list query (only the graph
    # builder reads it).
    abstract_embedding: Mapped[list | None] = mapped_column(JSON, nullable=True, deferred=True)
    added_by: Mapped[str] = mapped_column(String(20), nullable=False, default="ai")  # "ai" | "manual"
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_research_papers_project", "project_id"),
        UniqueConstraint("project_id", "title", name="uq_research_paper_project_title"),
    )


class ResearchConversation(Base):
    """One chat thread inside a research project.

    Messages live in S3 (`research/{owner}/{project}/conversations/{id}/chat_history.json`)
    like the single-thread blob they replace; only the metadata the UI needs to draw
    a tab strip lives here. `user_message_count` is maintained by the history PUT so
    the stats endpoint can count turns without reading every blob.
    """

    __tablename__ = "research_conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False, default="New chat")
    # True once a title is settled — either the LLM titler ran or the user renamed.
    # Conversations created by the 038 backfill start True so the titler never
    # renames a thread that existed before this feature.
    title_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    user_message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_research_conversations_project", "project_id"),
        # The "default conversation" is the project's oldest row — used by the legacy
        # chat-history shims, the lazy blob seed, and the delete re-link rule.
        Index("ix_research_conversations_project_created", "project_id", "created_at"),
    )


class ResearchConversationPaper(Base):
    """Which papers a conversation can see. Many-to-many by design: importing another
    chat's collection adds LINKS, never duplicate paper rows (the (project, title)
    unique constraint forbids duplicates, and forking a row would split its PDF,
    embedding, pin and notes state).

    `added_by` describes the LINK, not the paper: an "import"ed link must never be a
    prune candidate in the chat that imported it, even though the underlying paper
    row was originally found by an agent search.
    """

    __tablename__ = "research_conversation_papers"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("research_conversations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    paper_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("research_papers.id", ondelete="CASCADE"),
        primary_key=True,
    )
    added_by: Mapped[str] = mapped_column(String(20), nullable=False, default="ai")  # ai | manual | import
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        # Reverse lookup: "is this paper linked to any OTHER conversation?" — the
        # orphan check that runs when a conversation is deleted.
        Index("ix_research_conversation_papers_paper", "paper_id"),
    )


class ResearchConversationGraph(Base):
    """Cached knowledge graph per CONVERSATION — same payload as the older
    per-project `ResearchPaperGraph`, keyed to a chat because each chat now has its
    own paper set.

    Deliberately a new table rather than a primary-key change on
    `research_paper_graphs`: deploys run `alembic upgrade head` BEFORE swapping
    containers, so the old image keeps serving against the new schema for the length
    of a build. Re-keying the existing table would break its `db.get(..., project_id)`
    reads during that window (and permanently on a rollback). `research_paper_graphs`
    is now unused and can be dropped in a later cleanup migration.
    """

    __tablename__ = "research_conversation_graphs"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("research_conversations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    graph_json: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    paper_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embed_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    label_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    built_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_research_conversation_graphs_project", "project_id"),
    )


class ResearchPaperGraph(Base):
    """DEPRECATED — superseded by `ResearchConversationGraph`.

    Kept so the pre-conversations image can still read it during a deploy window and
    so a container rollback stays functional. Migration 038 copies its rows across
    and never writes here again; drop the table in a later cleanup migration.

    One cached knowledge graph per project — nodes/edges/clusters serialised as
    JSON. `fingerprint` (hash of sorted paper IDs) lets the read endpoint detect
    when the library changed so the UI can offer a rebuild."""

    __tablename__ = "research_paper_graphs"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    graph_json: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    paper_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embed_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    label_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    built_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
