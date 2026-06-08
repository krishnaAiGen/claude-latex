"""two-bucket credit model: cycle_anchor + bonus_credits

Revision ID: 028
Revises: 027
Create Date: 2026-06-07

Moves credits off the single cumulative-ledger ceiling (`credits_limit`) onto a
two-bucket model:
  * monthly allowance — `monthly_credit_grant`, consumed by usage since
    `cycle_anchor`, resets each billing cycle (use-it-or-lose-it)
  * `bonus_credits` — persistent balance from top-up packs + coupons, never reset

Backfill preserves every user's CURRENT spendable balance as bonus credits so
nobody loses credits, and zeroes the allowance (no active subscriptions exist
yet — the allowance is re-granted on the first subscription charge):

    bonus_credits      = max(0, credits_limit - Σ committed/pending usage)
    monthly_credit_grant = 0
    cycle_anchor       = now()

NOTE: hand-authored to match the existing 0NN_* migration style. Re-run
`alembic revision --autogenerate` against a live DB to confirm column types
before applying in production. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa

revision = "028"
down_revision = "027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("cycle_anchor", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "bonus_credits",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    # Backfill: current remaining (ledger ceiling minus all spend) becomes bonus;
    # allowance zeroed; cycle anchored now. GREATEST guards against any negative
    # drift from float usage rounding.
    op.execute(
        """
        UPDATE users u
        SET bonus_credits = GREATEST(
                0,
                u.credits_limit - COALESCE((
                    SELECT SUM(tu.credits_used)
                    FROM token_usage tu
                    WHERE tu.billed_user_id = u.id
                      AND tu.status IN ('committed', 'pending')
                ), 0)
            )::int,
            monthly_credit_grant = 0,
            cycle_anchor = NOW()
        """
    )


def downgrade() -> None:
    op.drop_column("users", "bonus_credits")
    op.drop_column("users", "cycle_anchor")
