"""add status column to token_usage for credit reservations

Revision ID: 016
Revises: 015
Create Date: 2026-05-13
"""
from alembic import op
import sqlalchemy as sa


revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "token_usage",
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default=sa.text("'committed'"),
        ),
    )
    op.create_index(
        "ix_token_usage_user_status_created",
        "token_usage",
        ["user_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_token_usage_user_status_created", table_name="token_usage")
    op.drop_column("token_usage", "status")
