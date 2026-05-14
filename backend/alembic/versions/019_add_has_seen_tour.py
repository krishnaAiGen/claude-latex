"""add has_seen_tour to users

Revision ID: 019
Revises: 018
Create Date: 2026-05-15
"""
from alembic import op
import sqlalchemy as sa


revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default keeps existing rows valid without an explicit backfill.
    # All current users get FALSE → they'll see the first-run tour once on their
    # next dashboard visit (the product changed; that's the intent).
    op.add_column(
        "users",
        sa.Column("has_seen_tour", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("users", "has_seen_tour")
