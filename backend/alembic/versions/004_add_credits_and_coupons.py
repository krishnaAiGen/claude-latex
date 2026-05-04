"""Add credit tracking, coupon tables, and user plan columns

Revision ID: 004
Revises: 003
Create Date: 2026-05-04
"""
from alembic import op
from sqlalchemy import text

revision = "004"
down_revision = "003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # ── Users: add plan + credits_limit columns ──────────────────────────
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS plan VARCHAR(20) NOT NULL DEFAULT 'free'"
    ))
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS credits_limit INTEGER NOT NULL DEFAULT 0"
    ))

    # ── Token usage table ────────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS token_usage (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
            category VARCHAR(20) NOT NULL,
            model VARCHAR(100) NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            credits_used DOUBLE PRECISION NOT NULL DEFAULT 0,
            source VARCHAR(50) NOT NULL,
            created_at TIMESTAMPTZ DEFAULT now()
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_token_usage_user_created ON token_usage (user_id, created_at)"
    ))

    # ── Coupons table ────────────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS coupons (
            id UUID PRIMARY KEY,
            code VARCHAR(20) NOT NULL UNIQUE,
            credits INTEGER NOT NULL DEFAULT 1000,
            is_unlimited BOOLEAN NOT NULL DEFAULT FALSE,
            max_redemptions INTEGER NOT NULL DEFAULT 1,
            times_redeemed INTEGER NOT NULL DEFAULT 0,
            expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ DEFAULT now()
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_coupons_code ON coupons (code)"
    ))

    # ── Coupon redemptions table ─────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS coupon_redemptions (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            coupon_id UUID NOT NULL REFERENCES coupons(id) ON DELETE CASCADE,
            credits_added INTEGER NOT NULL,
            redeemed_at TIMESTAMPTZ DEFAULT now(),
            CONSTRAINT uq_user_coupon UNIQUE (user_id, coupon_id)
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_coupon_redemptions_user ON coupon_redemptions (user_id)"
    ))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS coupon_redemptions")
    op.execute("DROP TABLE IF EXISTS coupons")
    op.execute("DROP TABLE IF EXISTS token_usage")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS credits_limit")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS plan")
