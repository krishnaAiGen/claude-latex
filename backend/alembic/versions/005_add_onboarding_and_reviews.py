"""Add onboarding fields to users + user_reviews table

Revision ID: 005
Revises: 004
Create Date: 2026-05-05
"""
from alembic import op
from sqlalchemy import text

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # ── Users: onboarding + profile fields ───────────────────────────────
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed BOOLEAN NOT NULL DEFAULT FALSE"
    ))
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(50)"
    ))
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS organization VARCHAR(255)"
    ))
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS institution VARCHAR(255)"
    ))
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS has_reviewed BOOLEAN NOT NULL DEFAULT FALSE"
    ))

    # ── User reviews table ───────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS user_reviews (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            rating INTEGER NOT NULL,
            text TEXT,
            approved BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ DEFAULT now(),
            updated_at TIMESTAMPTZ DEFAULT now(),
            CONSTRAINT uq_user_review UNIQUE (user_id)
        )
    """))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS user_reviews")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS has_reviewed")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS institution")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS organization")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS role")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS onboarding_completed")
