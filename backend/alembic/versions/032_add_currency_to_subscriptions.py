"""add currency to subscriptions

Subscriptions are now created in a GeoIP-selected currency (INR for Indian
users, USD otherwise), backed by distinct Razorpay Plans per currency. Persist
the mandate currency so renewal Payment rows record the right currency and the
charge path doesn't assume INR. Existing rows default to INR (the prior
implicit behavior).
"""
from alembic import op

revision = "032"
down_revision = "031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'INR'")


def downgrade() -> None:
    op.execute("ALTER TABLE subscriptions DROP COLUMN IF EXISTS currency")
