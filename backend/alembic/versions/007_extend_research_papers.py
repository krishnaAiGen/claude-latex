"""Extend research_papers with source, tags, pinned, has_pdf, score

Revision ID: 007
Revises: 006
Create Date: 2026-05-05
"""
from alembic import op
from sqlalchemy import text

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS source VARCHAR(50)"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS tags JSONB"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT FALSE"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS has_pdf BOOLEAN NOT NULL DEFAULT FALSE"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS score DOUBLE PRECISION NOT NULL DEFAULT 0"))


def downgrade() -> None:
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS score")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS has_pdf")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS pinned")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS tags")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS source")
