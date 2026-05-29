"""add chat_snapshots table

Revision ID: 025
Revises: 024
Create Date: 2026-05-28

One snapshot row per assistant chat message that the user accepted. Links
back to chat_messages via a UNIQUE FK so rewinding to any past turn is a
simple point-lookup.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "025"
down_revision = "024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_snapshots",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "message_id",
            UUID(as_uuid=True),
            sa.ForeignKey("chat_messages.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "file_path",
            sa.String(255),
            nullable=False,
            server_default="main.tex",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    )
    op.create_index("ix_chat_snapshots_message_id", "chat_snapshots", ["message_id"])
    op.create_index("ix_chat_snapshots_project_id", "chat_snapshots", ["project_id"])


def downgrade() -> None:
    op.drop_table("chat_snapshots")
