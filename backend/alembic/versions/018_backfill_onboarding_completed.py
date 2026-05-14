"""backfill onboarding_completed for users with role + organization

Revision ID: 018
Revises: 017
Create Date: 2026-05-15
"""
from alembic import op


revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Signup step 2 already collects role + organization, but pre-fix users were then
    # bounced to a separate /onboarding page that set onboarding_completed. Anyone who
    # finished both steps already has the data — mark them complete so the new flow
    # doesn't show them the post-auth completion step.
    op.execute(
        """
        UPDATE users
        SET onboarding_completed = TRUE
        WHERE onboarding_completed = FALSE
          AND role IS NOT NULL
          AND organization IS NOT NULL
        """
    )


def downgrade() -> None:
    # No-op. We don't un-complete users.
    pass
