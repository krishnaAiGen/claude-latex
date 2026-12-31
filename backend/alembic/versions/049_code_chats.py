"""code mode — several chats per project

Revision ID: 049
Revises: 048
Create Date: 2027-01-01

A project had exactly one agent conversation. Each `code_sessions` row is now
one chat, so several agents can work side by side.

`on_computer` says where a chat's conversation lives. Connecting a computer
used to set the one cloud session aside in `code_computers.cloud_session_id`;
with several, the rows simply stay and are filtered. That column is still read
for projects connected before this ran.

`queue` holds messages sent while the agent was busy. The agent has a queue of
its own, but nothing can be taken out of it, so a message left waiting when the
user pressed Stop came back to life with their next one.

Additive for the version still serving while this runs. The downgrade keeps the
oldest chat of each project.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "049"
down_revision = "048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("uq_code_sessions_project", "code_sessions", type_="unique")
    op.alter_column("code_sessions", "opencode_session_id", existing_type=sa.String(64), nullable=True)
    op.add_column("code_sessions", sa.Column("title", sa.String(120), nullable=True))
    op.add_column("code_sessions", sa.Column("queue", postgresql.JSONB(), nullable=True))
    op.add_column("code_sessions", sa.Column(
        "on_computer", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Until now a linked project's only row was the computer's.
    op.execute(
        "UPDATE code_sessions SET on_computer = true "
        "WHERE project_id IN (SELECT project_id FROM code_computers)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM code_sessions WHERE opencode_session_id IS NULL")
    op.execute(
        "UPDATE code_computers c SET cloud_session_id = s.opencode_session_id FROM ("
        "  SELECT DISTINCT ON (project_id) project_id, opencode_session_id FROM code_sessions"
        "  WHERE NOT on_computer ORDER BY project_id, created_at, id"
        ") s WHERE s.project_id = c.project_id"
    )
    op.execute(
        "DELETE FROM code_sessions WHERE on_computer <> "
        "(project_id IN (SELECT project_id FROM code_computers))"
    )
    op.execute(
        "DELETE FROM code_sessions a USING code_sessions b WHERE a.project_id = b.project_id "
        "AND (a.created_at, a.id) > (b.created_at, b.id)"
    )
    op.drop_column("code_sessions", "on_computer")
    op.drop_column("code_sessions", "queue")
    op.drop_column("code_sessions", "title")
    op.alter_column("code_sessions", "opencode_session_id", existing_type=sa.String(64), nullable=False)
    op.create_unique_constraint("uq_code_sessions_project", "code_sessions", ["project_id"])
