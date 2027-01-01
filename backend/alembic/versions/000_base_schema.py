"""Base schema: the tables that existed before Alembic was adopted

Migration 001 was written against databases whose first tables came from
`Base.metadata.create_all` at startup. That call is gone (see app/db.py), so
without this revision an EMPTY database cannot be migrated: 001 alters
`reviews`, which nothing creates.

The DDL is frozen from the models as they were just before 001, not generated
from today's models, so every later migration finds the shape it expects.

Databases already past 001 never run this: Alembic treats it as an ancestor of
the revision they are on.

Revision ID: 000
Revises: None
"""
from alembic import op

revision = "000"
down_revision = None
branch_labels = None
depends_on = None

_TABLES = (
    """
    CREATE TABLE users (
        id UUID PRIMARY KEY,
        email VARCHAR(255) NOT NULL,
        password VARCHAR(255),
        name VARCHAR(255),
        google_id VARCHAR(255),
        is_admin BOOLEAN NOT NULL,
        created_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX ix_users_email ON users (email)",
    "CREATE UNIQUE INDEX ix_users_google_id ON users (google_id)",
    """
    CREATE TABLE projects (
        id UUID PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        name VARCHAR(255) NOT NULL,
        description TEXT,
        doc_version INTEGER NOT NULL,
        link_access VARCHAR(20) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX ix_projects_user_id ON projects (user_id)",
    """
    CREATE TABLE chat_messages (
        id UUID PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        role VARCHAR(20) NOT NULL,
        content TEXT NOT NULL,
        context JSON,
        created_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX ix_chat_messages_project_id ON chat_messages (project_id)",
    "CREATE INDEX ix_chat_messages_user_id ON chat_messages (user_id)",
    """
    CREATE TABLE comments (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        parent_id UUID REFERENCES comments (id) ON DELETE CASCADE,
        line_number INTEGER,
        content TEXT NOT NULL,
        resolved BOOLEAN NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX ix_comments_project_id ON comments (project_id)",
    """
    CREATE TABLE document_drafts (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        content TEXT NOT NULL,
        forked_from_version INTEGER NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL,
        CONSTRAINT uq_document_draft UNIQUE (project_id, user_id)
    )
    """,
    "CREATE INDEX ix_document_drafts_project_id ON document_drafts (project_id)",
    "CREATE INDEX ix_document_drafts_user_id ON document_drafts (user_id)",
    """
    CREATE TABLE document_versions (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        pushed_by UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        version_number INTEGER NOT NULL,
        content TEXT NOT NULL,
        ai_summary TEXT NOT NULL,
        diff_stats JSON,
        created_at TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX ix_document_versions_project_id ON document_versions (project_id)",
    "CREATE INDEX ix_document_versions_project_version ON document_versions (project_id, version_number)",
    """
    CREATE TABLE project_invitations (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        invited_by UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        email VARCHAR(255) NOT NULL,
        role VARCHAR(20) NOT NULL,
        token VARCHAR(64) NOT NULL,
        accepted BOOLEAN NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        expires_at TIMESTAMPTZ
    )
    """,
    "CREATE INDEX ix_project_invitations_project_id ON project_invitations (project_id)",
    "CREATE UNIQUE INDEX ix_project_invitations_token ON project_invitations (token)",
    """
    CREATE TABLE project_members (
        id UUID PRIMARY KEY,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        role VARCHAR(20) NOT NULL,
        joined_at TIMESTAMPTZ NOT NULL,
        CONSTRAINT uq_project_member UNIQUE (project_id, user_id)
    )
    """,
    "CREATE INDEX ix_project_members_project_id ON project_members (project_id)",
    "CREATE INDEX ix_project_members_user_id ON project_members (user_id)",
    """
    CREATE TABLE reviews (
        id VARCHAR PRIMARY KEY,
        project_id UUID NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        venue VARCHAR NOT NULL,
        topic VARCHAR NOT NULL,
        mode VARCHAR NOT NULL,
        status VARCHAR NOT NULL,
        progress_pct INTEGER NOT NULL,
        error_message VARCHAR,
        findings_json VARCHAR,
        scores_json VARCHAR,
        meta_json VARCHAR,
        benchmarks_json VARCHAR,
        created_at TIMESTAMP DEFAULT NOW() NOT NULL,
        completed_at TIMESTAMP
    )
    """,
    "CREATE INDEX ix_reviews_project_id ON reviews (project_id)",
    # 003 also has a CREATE for this one, but with a VARCHAR user_id that cannot
    # reference the UUID users.id. Live databases got the table from create_all.
    """
    CREATE TABLE review_chat_messages (
        id VARCHAR PRIMARY KEY,
        review_id VARCHAR NOT NULL REFERENCES reviews (id) ON DELETE CASCADE,
        user_id UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
        role VARCHAR NOT NULL,
        content VARCHAR NOT NULL,
        context VARCHAR,
        created_at TIMESTAMP DEFAULT NOW() NOT NULL
    )
    """,
    "CREATE INDEX ix_review_chat_messages_review_id ON review_chat_messages (review_id)",
)


def upgrade() -> None:
    for statement in _TABLES:
        op.execute(statement)


def downgrade() -> None:
    for table in (
        "review_chat_messages", "reviews", "project_members", "project_invitations", "document_versions",
        "document_drafts", "comments", "chat_messages", "projects", "users",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table}")
