"""Research mode models — indexed papers in a collection."""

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


class ResearchPaperGraph(Base):
    """One cached knowledge graph per project — nodes/edges/clusters serialised as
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
