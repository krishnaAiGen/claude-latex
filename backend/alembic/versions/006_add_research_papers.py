"""Add research_papers table

Revision ID: 006
Revises: 005
Create Date: 2026-05-05
"""
from alembic import op
from sqlalchemy import text

revision = "006"
down_revision = "005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS research_papers (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            authors TEXT NOT NULL DEFAULT '',
            year INTEGER,
            venue VARCHAR(255),
            abstract TEXT,
            abstract_source VARCHAR(20) NOT NULL DEFAULT 'none',
            link TEXT,
            doi VARCHAR(255),
            citations INTEGER NOT NULL DEFAULT 0,
            user_notes TEXT,
            added_by VARCHAR(20) NOT NULL DEFAULT 'ai',
            created_at TIMESTAMPTZ DEFAULT now()
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_research_papers_project ON research_papers (project_id)"
    ))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS research_papers")
