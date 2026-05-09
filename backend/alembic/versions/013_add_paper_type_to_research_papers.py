"""Add paper_type column to research_papers."""

from alembic import op

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS paper_type VARCHAR(50)")


def downgrade() -> None:
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS paper_type")
