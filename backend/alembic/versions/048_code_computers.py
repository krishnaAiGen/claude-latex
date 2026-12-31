"""code mode — code_computers

Revision ID: 048
Revises: 047
Create Date: 2026-12-31

Lets a code project run on its owner's own computer instead of a sandbox. A row
is the standing link between one project and one folder on one machine: it is
what stops a project from quietly falling back to a cloud sandbox, with
different files in it, whenever that machine happens to be asleep.

Only a hash of the connector's credential is stored. `cloud_session_id` sets
aside the sandbox's conversation so it is still there if the owner goes back.

New and additive; a downgrade is a clean drop.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "048"
down_revision = "047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "code_computers",
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("computer_name", sa.String(120), nullable=False),
        sa.Column("folder", sa.Text(), nullable=False),
        sa.Column("cloud_session_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_code_computers_user_id", "code_computers", ["user_id"])


def downgrade() -> None:
    op.drop_table("code_computers")
