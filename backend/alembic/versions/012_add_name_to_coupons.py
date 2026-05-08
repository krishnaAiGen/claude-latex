"""Add name column to coupons table."""

from alembic import op

revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE coupons ADD COLUMN IF NOT EXISTS name VARCHAR(255)")


def downgrade() -> None:
    op.execute("ALTER TABLE coupons DROP COLUMN IF EXISTS name")
