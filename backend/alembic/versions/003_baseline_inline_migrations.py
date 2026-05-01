"""Baseline: move all inline run_migrations() SQL into Alembic

Captures all tables and columns previously created by db.run_migrations()
at startup. Uses IF NOT EXISTS / IF EXISTS guards so this is safe to run
on databases that already have these objects.

Revision ID: 003
Revises: 002
Create Date: 2026-04-30
"""
from alembic import op
from sqlalchemy import text

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()

    # ── Users table alterations ──────────────────────────────────────────
    conn.execute(text(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_id VARCHAR(255) UNIQUE"
    ))
    conn.execute(text(
        "ALTER TABLE users ALTER COLUMN password DROP NOT NULL"
    ))

    # ── Projects table alterations ───────────────────────────────────────
    conn.execute(text(
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS doc_version INTEGER NOT NULL DEFAULT 0"
    ))
    conn.execute(text(
        "ALTER TABLE projects ADD COLUMN IF NOT EXISTS link_access VARCHAR(20) NOT NULL DEFAULT 'none'"
    ))

    # ── Collaboration: project_members ───────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS project_members (
            id VARCHAR(36) PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role VARCHAR(20) NOT NULL DEFAULT 'editor',
            joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_project_member UNIQUE (project_id, user_id)
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_project_members_project_id ON project_members(project_id)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_project_members_user_id ON project_members(user_id)"
    ))

    # ── Collaboration: project_invitations ───────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS project_invitations (
            id VARCHAR(36) PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            invited_by VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            email VARCHAR(255) NOT NULL,
            role VARCHAR(20) NOT NULL DEFAULT 'editor',
            token VARCHAR(64) UNIQUE NOT NULL,
            accepted BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_project_invitations_token ON project_invitations(token)"
    ))

    # ── Comments ─────────────────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS comments (
            id VARCHAR(36) PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            parent_id VARCHAR(36) REFERENCES comments(id) ON DELETE CASCADE,
            line_number INTEGER,
            content TEXT NOT NULL,
            resolved BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_comments_project_id ON comments(project_id)"
    ))

    # ── Document drafts ──────────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS document_drafts (
            id VARCHAR(36) PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            content TEXT NOT NULL DEFAULT '',
            forked_from_version INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_document_draft UNIQUE (project_id, user_id)
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_document_drafts_project_id ON document_drafts(project_id)"
    ))

    # ── Document versions ────────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS document_versions (
            id VARCHAR(36) PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            pushed_by VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            version_number INTEGER NOT NULL,
            content TEXT NOT NULL,
            ai_summary TEXT NOT NULL DEFAULT '',
            diff_stats JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_document_versions_project_version ON document_versions(project_id, version_number)"
    ))

    # ── Reviews ──────────────────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS reviews (
            id VARCHAR(36) PRIMARY KEY,
            project_id VARCHAR(36) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            venue VARCHAR(100) NOT NULL,
            topic TEXT NOT NULL,
            mode VARCHAR(50) NOT NULL,
            status VARCHAR(50) NOT NULL DEFAULT 'pending',
            progress_pct INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            findings_json TEXT,
            strengths_json TEXT,
            scores_json TEXT,
            meta_json TEXT,
            benchmarks_json TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            completed_at TIMESTAMPTZ
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_reviews_project_id ON reviews(project_id)"
    ))

    # Knowledge base column for review chatbot
    conn.execute(text(
        "ALTER TABLE reviews ADD COLUMN IF NOT EXISTS knowledge_base_json TEXT"
    ))

    # ── Review chat messages ─────────────────────────────────────────────
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS review_chat_messages (
            id VARCHAR(36) PRIMARY KEY,
            review_id VARCHAR(36) NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role VARCHAR(20) NOT NULL,
            content TEXT NOT NULL,
            context JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_review_chat_messages_review_id ON review_chat_messages(review_id)"
    ))


def downgrade() -> None:
    conn = op.get_bind()

    # Drop tables in reverse dependency order
    conn.execute(text("DROP TABLE IF EXISTS review_chat_messages"))
    conn.execute(text("ALTER TABLE reviews DROP COLUMN IF EXISTS knowledge_base_json"))
    conn.execute(text("DROP TABLE IF EXISTS reviews"))
    conn.execute(text("DROP TABLE IF EXISTS document_versions"))
    conn.execute(text("DROP TABLE IF EXISTS document_drafts"))
    conn.execute(text("DROP TABLE IF EXISTS comments"))
    conn.execute(text("DROP TABLE IF EXISTS project_invitations"))
    conn.execute(text("DROP TABLE IF EXISTS project_members"))

    # Revert column alterations
    conn.execute(text("ALTER TABLE projects DROP COLUMN IF EXISTS link_access"))
    conn.execute(text("ALTER TABLE projects DROP COLUMN IF EXISTS doc_version"))
    conn.execute(text("ALTER TABLE users DROP COLUMN IF EXISTS google_id"))
    conn.execute(text("ALTER TABLE users ALTER COLUMN password SET NOT NULL"))
