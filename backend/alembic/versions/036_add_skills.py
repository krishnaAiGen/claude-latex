"""skills table + users.active_skill_id — writing-mode Skills

Revision ID: 036
Revises: 035
Create Date: 2026-07-01

Adds user-defined writing-mode Skills (reusable prompt fragments) and the
per-user active-skill pointer. Global skills are code-defined and NOT stored
here; a `skills` row is either a from-scratch user skill (base_skill_id null)
or a private fork of a global skill (base_skill_id = "global:…"). The
users.active_skill_id column holds a global id or a skills.id UUID (as text);
null = no skill selected (default — zero-overhead, preserves prior behaviour).

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "036"
down_revision = "035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "skills",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("base_skill_id", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_skills_user", "skills", ["user_id"])
    op.create_unique_constraint("uq_skill_user_base", "skills", ["user_id", "base_skill_id"])

    op.add_column("users", sa.Column("active_skill_id", sa.String(length=120), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "active_skill_id")
    op.drop_constraint("uq_skill_user_base", "skills", type_="unique")
    op.drop_index("ix_skills_user", table_name="skills")
    op.drop_table("skills")
