"""add multi-chat (chats + chat_id, review_chat_sessions + session_id)

Adds per-project multiple conversations across writing/research (the `chats`
table + `chat_messages.chat_id`) and review (the `review_chat_sessions` table +
`review_chat_messages.session_id`). Backfills one default conversation per
(project, user) / (review, user) that currently has messages and assigns the
existing rows to it, so nothing is orphaned.

`chat_messages` / `review_chat_messages` are baseline tables not created by an
Alembic migration, so we ALTER them idempotently (IF NOT EXISTS) — never CREATE.
"""
from alembic import op

revision = "033"
down_revision = "032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── Writing/research conversations ───────────────────────────────────────
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS chats (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            mode VARCHAR(20) NOT NULL DEFAULT 'writing',
            title VARCHAR(255) NOT NULL DEFAULT 'New chat',
            collection_refs JSONB,
            forked_from_chat_id UUID,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_message_at TIMESTAMPTZ
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_chats_project_id ON chats(project_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chats_user_id ON chats(user_id)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_chats_project_user_mode ON chats(project_id, user_id, mode)"
    )

    op.execute(
        "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS chat_id UUID REFERENCES chats(id) ON DELETE CASCADE"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_chat_messages_chat_id ON chat_messages(chat_id)")

    # Backfill: one default writing chat per (project, user) with messages.
    op.execute(
        """
        INSERT INTO chats (id, project_id, user_id, mode, title, created_at, updated_at, last_message_at)
        SELECT gen_random_uuid(), m.project_id, m.user_id, 'writing', 'Chat 1',
               MIN(m.created_at), MAX(m.created_at), MAX(m.created_at)
        FROM chat_messages m
        WHERE m.chat_id IS NULL
        GROUP BY m.project_id, m.user_id
        """
    )
    op.execute(
        """
        UPDATE chat_messages m
        SET chat_id = c.id
        FROM chats c
        WHERE m.chat_id IS NULL
          AND c.project_id = m.project_id
          AND c.user_id = m.user_id
          AND c.mode = 'writing'
        """
    )

    # ── Review chat sessions ─────────────────────────────────────────────────
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS review_chat_sessions (
            id VARCHAR PRIMARY KEY,
            review_id VARCHAR NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title VARCHAR NOT NULL DEFAULT 'Main',
            forked_from_session_id VARCHAR,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_message_at TIMESTAMPTZ
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_chat_sessions_review_id ON review_chat_sessions(review_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_chat_sessions_user_id ON review_chat_sessions(user_id)"
    )

    op.execute(
        "ALTER TABLE review_chat_messages ADD COLUMN IF NOT EXISTS session_id VARCHAR REFERENCES review_chat_sessions(id) ON DELETE CASCADE"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_review_chat_messages_session_id ON review_chat_messages(session_id)"
    )

    # Backfill: one default ("Main") session per (review, user) with messages.
    op.execute(
        """
        INSERT INTO review_chat_sessions (id, review_id, user_id, title, created_at, updated_at, last_message_at)
        SELECT gen_random_uuid()::text, m.review_id, m.user_id, 'Main',
               MIN(m.created_at), MAX(m.created_at), MAX(m.created_at)
        FROM review_chat_messages m
        WHERE m.session_id IS NULL
        GROUP BY m.review_id, m.user_id
        """
    )
    op.execute(
        """
        UPDATE review_chat_messages m
        SET session_id = s.id
        FROM review_chat_sessions s
        WHERE m.session_id IS NULL
          AND s.review_id = m.review_id
          AND s.user_id = m.user_id
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_review_chat_messages_session_id")
    op.execute("ALTER TABLE review_chat_messages DROP COLUMN IF EXISTS session_id")
    op.execute("DROP TABLE IF EXISTS review_chat_sessions")

    op.execute("DROP INDEX IF EXISTS ix_chat_messages_chat_id")
    op.execute("ALTER TABLE chat_messages DROP COLUMN IF EXISTS chat_id")
    op.execute("DROP TABLE IF EXISTS chats")
