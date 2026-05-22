"""add collab_documents + compile_jobs for real-time editing

Revision ID: 020
Revises: 019
Create Date: 2026-05-20

Real-time collaborative editing (Yjs CRDT). Two new tables:

- collab_documents: one row per project. Holds the authoritative shared Yjs
  state as a binary blob (`yjs_state`) plus a `state_vector` for fast diff
  sync on reconnect. `content` mirrors the materialized text so the rest of
  the codebase (compile, AI agent, version snapshots) can keep reading plain
  TEXT without learning CRDT.

  Deliberately separate from `document_drafts` (which is per-user and feeds
  the existing push-to-main flow). This keeps the migration surgical — the
  fork-and-push semantics stay intact, and the shared canvas is layered on
  top. The push handler materializes the live Yjs text into the pusher's
  draft at push time.

- compile_jobs: serializes compiles per-project. When two collaborators hit
  Compile within the same window, older queued jobs are marked `superseded`
  so only one PDF is produced and broadcast to everyone.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "collab_documents",
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("yjs_state", sa.LargeBinary(), nullable=True),
        sa.Column("yjs_state_vector", sa.LargeBinary(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("snapshot_seq", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table(
        "compile_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("triggered_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        # queued | running | success | error | superseded
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("pdf_url", sa.Text(), nullable=True),
        sa.Column("log", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_compile_jobs_project_status", "compile_jobs", ["project_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_compile_jobs_project_status", table_name="compile_jobs")
    op.drop_table("compile_jobs")
    op.drop_table("collab_documents")
