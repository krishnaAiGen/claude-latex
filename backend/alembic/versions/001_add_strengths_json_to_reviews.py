"""Add strengths_json column to reviews table

Revision ID: 001
Revises: 000
Create Date: 2026-04-27
"""
from alembic import op
import sqlalchemy as sa

revision = "001"
down_revision = "000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column("strengths_json", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("reviews", "strengths_json")
