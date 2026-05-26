"""add FX audit columns to payments

Revision ID: 024
Revises: 023
Create Date: 2026-05-26

We advertise USD prices but charge INR at the live FX rate. The two new
columns let us reconstruct disputes: `amount_usd_cents` is the price the
customer saw on the page, `fx_rate` is the USD→INR rate we locked at order
creation, and the existing `amount` is the paise we actually charged.

Both columns are NULLABLE so rows created before this migration (and any
future flow that charges a fixed INR price) keep working unchanged.
"""
from alembic import op
import sqlalchemy as sa


revision = "024"
down_revision = "023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payments",
        sa.Column("amount_usd_cents", sa.Integer(), nullable=True),
    )
    op.add_column(
        "payments",
        sa.Column("fx_rate", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("payments", "fx_rate")
    op.drop_column("payments", "amount_usd_cents")
