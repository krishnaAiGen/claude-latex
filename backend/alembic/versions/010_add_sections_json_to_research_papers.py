"""Add sections_json column to research_papers for lazy PDF AI indexing."""

from alembic import op

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE research_papers ADD COLUMN IF NOT EXISTS sections_json TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE research_papers DROP COLUMN IF EXISTS sections_json")
