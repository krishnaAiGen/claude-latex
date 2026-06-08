"""add plan + plan_days to coupons

Revision ID: 031
Revises: 030
Create Date: 2026-06-08

Lets a coupon grant a paid plan (plus/pro) on redemption, not just credits.
`plan` is the tier to set (NULL = credit-only coupon, unchanged behavior);
`plan_days` is how long the granted plan stays active before lapsing to free
(defaults to 30 at redeem time when NULL). Used for personal grants and for
plus/pro testing without a real subscription.
"""
from alembic import op

revision = "031"
down_revision = "030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE coupons ADD COLUMN IF NOT EXISTS plan VARCHAR(20)")
    op.execute("ALTER TABLE coupons ADD COLUMN IF NOT EXISTS plan_days INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE coupons DROP COLUMN IF EXISTS plan_days")
    op.execute("ALTER TABLE coupons DROP COLUMN IF EXISTS plan")
