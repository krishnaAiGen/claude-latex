"""Add source column to projects table

Revision ID: 002
Revises: 001
Create Date: 2026-04-30
"""
from alembic import op
import sqlalchemy as sa

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("source", sa.String(20), nullable=False, server_default="writing"))


def downgrade() -> None:
    op.drop_column("projects", "source")
