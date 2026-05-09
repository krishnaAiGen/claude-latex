"""Add core_rank column to research_papers for CORE CS conference rankings."""

from alembic import op

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS core_rank VARCHAR(5)")


def downgrade() -> None:
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS core_rank")
