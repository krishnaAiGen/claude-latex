"""add billing fields to users + billed_user_id to token_usage

Revision ID: 021
Revises: 020
Create Date: 2026-05-21

Free/Plus/Pro plan split + project-owner-pays-for-AI semantics.

Changes:

- `users` gets four new columns:
    * `monthly_credit_grant` — number of credits granted on each billing cycle
      rollover. 0 for free/unlimited, 7000 for plus, 15000 for pro.
    * `billing_period_end` — when the current cycle's credits expire and
      refill. Null for free (no recurring grant) and unlimited (no refill).
    * `stripe_customer_id` / `stripe_subscription_id` — set by Stripe webhooks
      once integration lands. Null for everyone until then.
    * `signup_bonus_granted` — set true after the one-time 1000-credit trial
      bonus has been given so users can't double-claim by re-onboarding.

- `token_usage` gets `billed_user_id` — who PAID for this call. Distinct from
  `user_id` (who CALLED it) so that AI inside a shared project bills the
  project owner while the call itself is attributed to the caller. Existing
  rows are backfilled so `billed_user_id = user_id` — caller and biller were
  the same before this change.

The existing `User.plan` enum (`free|pro|unlimited`) is extended to include
`plus` at the application layer. The DB column is String(20) so no schema
change is needed for the enum addition.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ─── users: billing fields ───────────────────────────────────────────────
    op.add_column(
        "users",
        sa.Column(
            "monthly_credit_grant",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "billing_period_end",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column("stripe_customer_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("stripe_subscription_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "signup_bonus_granted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )

    # ─── token_usage: bill attribution ──────────────────────────────────────
    op.add_column(
        "token_usage",
        sa.Column(
            "billed_user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )

    # Backfill: every row prior to this migration billed the caller. So
    # `billed_user_id = user_id` for the entire historical table. After this
    # statement we'll add NOT NULL.
    op.execute("UPDATE token_usage SET billed_user_id = user_id WHERE billed_user_id IS NULL")
    op.alter_column("token_usage", "billed_user_id", nullable=False)

    # Index for the "show me what was billed to user X" lookup the billing
    # dashboard will need. Mirrors the existing user-side index.
    op.create_index(
        "ix_token_usage_billed_created",
        "token_usage",
        ["billed_user_id", "created_at"],
    )
    op.create_index(
        "ix_token_usage_billed_status_created",
        "token_usage",
        ["billed_user_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_token_usage_billed_status_created", table_name="token_usage")
    op.drop_index("ix_token_usage_billed_created", table_name="token_usage")
    op.drop_column("token_usage", "billed_user_id")

    op.drop_column("users", "signup_bonus_granted")
    op.drop_column("users", "stripe_subscription_id")
    op.drop_column("users", "stripe_customer_id")
    op.drop_column("users", "billing_period_end")
    op.drop_column("users", "monthly_credit_grant")
