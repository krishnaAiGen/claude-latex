"""influencer discount codes: influencer_codes + influencer_code_redemptions

Revision ID: 033
Revises: 032
Create Date: 2026-06-23

Backs influencer-marketing discount codes (e.g. POORVA20). A code grants a
one-time discount on the FIRST charge of a monthly Plus/Pro subscription
(applied by Razorpay via an offer_id; these tables gate eligibility + attribute
the signup to the influencer for engagement tracking).

  * `influencer_codes` — one row per code (code, influencer, percent_off, caps)
  * `influencer_code_redemptions` — one row per use; UNIQUE(user_id) enforces
    "first paid subscription only, once per user".

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "033"
down_revision = "032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "influencer_codes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("influencer_name", sa.String(255), nullable=False),
        sa.Column("influencer_handle", sa.String(255), nullable=True),
        sa.Column("percent_off", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("max_redemptions", sa.Integer(), nullable=True),
        sa.Column("times_redeemed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
    )
    op.create_index("ix_influencer_codes_code", "influencer_codes", ["code"])

    op.create_table(
        "influencer_code_redemptions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "code_id",
            UUID(as_uuid=True),
            sa.ForeignKey("influencer_codes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("razorpay_subscription_id", sa.String(64), nullable=True),
        sa.Column("plan_id", sa.String(20), nullable=False),
        sa.Column("billing_cycle", sa.String(20), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("discount_amount", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="applied"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("NOW()"), nullable=False),
        # First paid subscription only — one influencer discount per user, ever.
        sa.UniqueConstraint("user_id", name="uq_influencer_redemption_user"),
    )
    op.create_index("ix_influencer_redemptions_code", "influencer_code_redemptions", ["code_id"])
    op.create_index(
        "ix_influencer_redemptions_sub",
        "influencer_code_redemptions",
        ["razorpay_subscription_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_influencer_redemptions_sub", table_name="influencer_code_redemptions")
    op.drop_index("ix_influencer_redemptions_code", table_name="influencer_code_redemptions")
    op.drop_table("influencer_code_redemptions")
    op.drop_index("ix_influencer_codes_code", table_name="influencer_codes")
    op.drop_table("influencer_codes")
