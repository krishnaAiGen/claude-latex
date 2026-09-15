"""code mode — code_sessions + sandbox_audit_log

Revision ID: 047
Revises: 046
Create Date: 2026-09-15

Code mode gives a project a sandbox container running opencode as its agent.
Two tables back it.

`code_sessions` is the pointer from a project to its opencode session. The
sandbox owns the live conversation, but sandboxes are reaped when idle, so
without a durable pointer every reopen would start a fresh session with no
memory of the project. `last_seq` stores opencode's durable event cursor so a
reconnecting client resumes mid-run instead of replaying the conversation.

`sandbox_audit_log` records privileged actions — what was executed, what was
approved, and whether a human or autonomous mode approved it. Sandboxes run
model-written code; when a bill or an abuse report needs explaining, this is
the record that explains it.

Both tables are new and additive. Nothing existing reads or writes them, so a
downgrade is a clean drop.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "047"
down_revision = "046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "code_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("opencode_session_id", sa.String(64), nullable=False),
        sa.Column("last_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_code_sessions_project_id", "code_sessions", ["project_id"])
    op.create_index("ix_code_sessions_user_id", "code_sessions", ["user_id"])
    # One live session per project — the reattach lookup depends on it being
    # unambiguous, and a duplicate would silently split a conversation in two.
    op.create_unique_constraint("uq_code_sessions_project", "code_sessions", ["project_id"])

    op.create_table(
        "sandbox_audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(20), nullable=False, server_default="user"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_sandbox_audit_log_user_id", "sandbox_audit_log", ["user_id"])
    op.create_index("ix_sandbox_audit_log_project_id", "sandbox_audit_log", ["project_id"])
    op.create_index("ix_sandbox_audit_log_created_at", "sandbox_audit_log", ["created_at"])


def downgrade() -> None:
    op.drop_table("sandbox_audit_log")
    op.drop_table("code_sessions")
