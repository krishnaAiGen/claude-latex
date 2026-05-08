"""add email verification fields to users

Revision ID: 011
Revises: 010
Create Date: 2026-05-08
"""
from alembic import op
import sqlalchemy as sa

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("is_verified", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("users", sa.Column("otp_code", sa.String(64), nullable=True))
    op.add_column("users", sa.Column("otp_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("otp_attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("otp_last_sent_at", sa.DateTime(timezone=True), nullable=True))
    # Existing users (and OAuth users) are already verified — backfill them
    op.execute("UPDATE users SET is_verified = true WHERE google_id IS NOT NULL OR password IS NOT NULL")


def downgrade() -> None:
    op.drop_column("users", "otp_last_sent_at")
    op.drop_column("users", "otp_attempts")
    op.drop_column("users", "otp_expires_at")
    op.drop_column("users", "otp_code")
    op.drop_column("users", "is_verified")
