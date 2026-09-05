"""research-mode skills — skills.mode + users.active_research_skill_id

Revision ID: 045
Revises: 044
Create Date: 2026-09-06

Skills grow a `mode` discriminator ("writing" | "research") so one table serves
both agents. Existing rows are all writing-mode (backfilled by the server
default). A SECOND active pointer on users keeps the two selections independent:
your research skill and your writing skill must not fight over one slot.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
import sqlalchemy as sa
from alembic import op

revision = "045"
down_revision = "044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "skills",
        sa.Column("mode", sa.String(16), nullable=False, server_default="writing"),
    )
    op.add_column(
        "users",
        sa.Column("active_research_skill_id", sa.String(120), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "active_research_skill_id")
    op.drop_column("skills", "mode")
