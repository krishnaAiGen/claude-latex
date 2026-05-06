"""Add venue metadata columns to research_papers (SJR, H-index, quartile, publisher)

Revision ID: 008
Revises: 007
Create Date: 2026-05-05
"""
from alembic import op
from sqlalchemy import text

revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS sjr DOUBLE PRECISION"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS h_index INTEGER"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS sjr_quartile VARCHAR(5)"))
    conn.execute(text("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS publisher VARCHAR(255)"))


def downgrade() -> None:
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS publisher")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS sjr_quartile")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS h_index")
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS sjr")
