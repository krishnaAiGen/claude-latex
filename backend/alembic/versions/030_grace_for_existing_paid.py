"""grant existing paid users a 30-day grace before they must subscribe

Revision ID: 030
Revises: 029
Create Date: 2026-06-08

Existing users on plus/pro paid via the old one-time Order flow have no
auto-renewing subscription. Give them a 30-day grace window from cutover: their
plan/features stay active, after which `maybe_expire_paid_access` downgrades
them to free (no active subscription to renew). They keep their bonus credits.

`unlimited` comps are intentionally left untouched (billing_period_end stays
NULL → never expired), per the product decision to keep comps permanent.

This is a one-time, time-relative DATA migration (uses NOW()); it is not
reversible to a meaningful prior state, so downgrade() is a no-op.
"""
from alembic import op

revision = "030"
down_revision = "029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE users
        SET billing_period_end = NOW() + INTERVAL '30 days'
        WHERE plan IN ('plus', 'pro')
        """
    )


def downgrade() -> None:
    # Time-relative cutover — nothing meaningful to revert.
    pass
