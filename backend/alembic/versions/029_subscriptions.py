"""recurring subscriptions: subscriptions table + payment kind/subscription cols

Revision ID: 029
Revises: 028
Create Date: 2026-06-08

Adds the `subscriptions` table (one row per user's Razorpay recurring mandate)
and extends `payments` to record subscription charges alongside one-time orders:
  * `kind` — "order" | "subscription_charge"
  * `razorpay_subscription_id` — links a charge to its subscription
  * `razorpay_order_id` made NULLABLE (subscription charges carry no order_id)
  * `razorpay_payment_id` made UNIQUE (per-charge idempotency key)

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "029"
down_revision = "028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "subscriptions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("razorpay_subscription_id", sa.String(64), nullable=False, unique=True),
        sa.Column("razorpay_plan_id", sa.String(64), nullable=True),
        sa.Column("plan_id", sa.String(20), nullable=False),
        sa.Column("billing_cycle", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="created"),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("ix_subscriptions_razorpay_subscription_id", "subscriptions", ["razorpay_subscription_id"])
    op.create_index("ix_subscriptions_user_status", "subscriptions", ["user_id", "status"])

    # Extend payments for subscription charges.
    op.add_column("payments", sa.Column("kind", sa.String(24), nullable=False, server_default="order"))
    op.add_column("payments", sa.Column("razorpay_subscription_id", sa.String(64), nullable=True))
    op.create_index("ix_payments_razorpay_subscription_id", "payments", ["razorpay_subscription_id"])
    # order_id no longer mandatory (subscription charges have none).
    op.alter_column("payments", "razorpay_order_id", existing_type=sa.String(64), nullable=True)
    # payment_id becomes the per-charge idempotency key.
    op.create_unique_constraint("uq_payments_razorpay_payment_id", "payments", ["razorpay_payment_id"])


def downgrade() -> None:
    op.drop_constraint("uq_payments_razorpay_payment_id", "payments", type_="unique")
    op.alter_column("payments", "razorpay_order_id", existing_type=sa.String(64), nullable=False)
    op.drop_index("ix_payments_razorpay_subscription_id", table_name="payments")
    op.drop_column("payments", "razorpay_subscription_id")
    op.drop_column("payments", "kind")
    op.drop_index("ix_subscriptions_user_status", table_name="subscriptions")
    op.drop_index("ix_subscriptions_razorpay_subscription_id", table_name="subscriptions")
    op.drop_table("subscriptions")
