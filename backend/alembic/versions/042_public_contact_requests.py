"""support_requests: allow anonymous (logged-out) contact submissions

Revision ID: 042
Revises: 041
Create Date: 2026-08-25

The public Contact form on the login page reuses `support_requests` so there is
one durable record for every inbound message, logged-in or not. Two changes:

- `user_id` becomes NULLABLE — an anonymous sender has no user row to point at.
- `sender_email` / `sender_name` carry the reply-to identity for those rows.
  For authenticated submissions both stay NULL and the identity is read from
  the joined user, exactly as before.

Backfill is a no-op: existing rows all have a user_id and no sender columns.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa


revision = "042"
down_revision = "041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "support_requests",
        "user_id",
        existing_type=sa.dialects.postgresql.UUID(as_uuid=True),
        nullable=True,
    )
    op.add_column("support_requests", sa.Column("sender_email", sa.String(320), nullable=True))
    op.add_column("support_requests", sa.Column("sender_name", sa.String(255), nullable=True))


def downgrade() -> None:
    # Anonymous rows have no user to attribute to, so they cannot survive a
    # NOT NULL user_id. Drop them before tightening the column back.
    op.execute("DELETE FROM support_requests WHERE user_id IS NULL")
    op.drop_column("support_requests", "sender_name")
    op.drop_column("support_requests", "sender_email")
    op.alter_column(
        "support_requests",
        "user_id",
        existing_type=sa.dialects.postgresql.UUID(as_uuid=True),
        nullable=False,
    )
