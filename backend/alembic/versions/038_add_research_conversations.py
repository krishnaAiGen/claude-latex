"""research conversations — multiple chats per research project

Revision ID: 038
Revises: 037
Create Date: 2026-07-26

Research mode had exactly one chat per project: history was a single S3 blob and
every paper in the project was visible to it. This adds first-class chats so a user
can switch topics without creating a new project, where a new chat starts with a
CLEAN paper collection and can optionally import another chat's papers.

Three new tables, nothing else touched:

  1. research_conversations — chat metadata (title, counters, timestamps). Messages
     stay in S3, at research/{owner}/{project}/conversations/{id}/chat_history.json.

  2. research_conversation_papers — which papers each chat can see. Many-to-many on
     purpose: `uq_research_paper_project_title` means a paper cannot be duplicated
     per chat (and duplicating would fork its PDF, embedding, pin and notes state,
     and double-count the account-wide PDF cap), so "import that chat's collection"
     has to be a union of LINKS.

  3. research_conversation_graphs — the cached knowledge graph, re-keyed from project
     to conversation because each chat now has its own paper set.

THIS MIGRATION IS DELIBERATELY ADDITIVE: three CREATE TABLEs and three backfill
INSERTs. No ALTER, no DROP, no column added to an existing table, no existing row
modified. Both deploy workflows run `alembic upgrade head` BEFORE swapping
containers, so the previous image keeps serving against this schema for the length
of a build — anything destructive (e.g. moving research_paper_graphs' primary key to
conversation_id, as first designed) would break that image mid-deploy and stay
broken on a rollback. research_paper_graphs is therefore left in place, unused, and
can be dropped in a later cleanup migration once the rollout has settled.

Backfill gives every EXISTING research project one conversation holding all of its
current papers, with title_generated=TRUE so the new LLM titler never renames a
thread that predates this feature. Chat history is NOT copied here: the read path
lazily falls back to the legacy chat_history.json for a project's oldest
conversation, so no S3 work happens during the migration and the legacy object is
never mutated. Downgrade drops the three tables and returns exactly to the
pre-feature state (S3 conversation blobs written after the upgrade are left behind,
harmlessly).

Conversation UUIDs are generated in Python rather than with gen_random_uuid() so the
migration carries no pgcrypto/PG-version dependency.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "038"
down_revision = "037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_conversations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default="New chat"),
        sa.Column("title_generated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_message_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_research_conversations_project", "research_conversations", ["project_id"])
    op.create_index(
        "ix_research_conversations_project_created",
        "research_conversations",
        ["project_id", "created_at"],
    )

    op.create_table(
        "research_conversation_papers",
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("research_conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "paper_id",
            UUID(as_uuid=True),
            sa.ForeignKey("research_papers.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("added_by", sa.String(20), nullable=False, server_default="ai"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_research_conversation_papers_paper", "research_conversation_papers", ["paper_id"]
    )

    op.create_table(
        "research_conversation_graphs",
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("research_conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("graph_json", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("paper_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("embed_model", sa.String(120), nullable=True),
        sa.Column("label_model", sa.String(120), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_research_conversation_graphs_project", "research_conversation_graphs", ["project_id"]
    )

    conn = op.get_bind()

    # ── 1. One default conversation per EXISTING research project ────────────────
    # Only source='research'. Writing projects legitimately accumulate paper rows via
    # tool_agent._save_papers_to_index and must not sprout a chat.
    project_ids = [
        row[0]
        for row in conn.execute(sa.text("SELECT id FROM projects WHERE source = 'research'")).fetchall()
    ]
    for project_id in project_ids:
        conn.execute(
            sa.text(
                """
                INSERT INTO research_conversations
                    (id, project_id, title, title_generated, user_message_count,
                     last_message_at, created_at, updated_at)
                VALUES
                    (:id, :project_id, 'Research chat', TRUE, 0, NOW(), NOW(), NOW())
                """
            ),
            {"id": str(uuid.uuid4()), "project_id": str(project_id)},
        )

    # ── 2. Link every existing paper to its project's new conversation ───────────
    # Safe as one set-based statement: each research project has exactly one
    # conversation at this point, so there is no fan-out.
    op.execute(
        """
        INSERT INTO research_conversation_papers (conversation_id, paper_id, added_by, created_at)
        SELECT c.id, rp.id, COALESCE(rp.added_by, 'ai'), COALESCE(rp.created_at, NOW())
        FROM research_conversations c
        JOIN research_papers rp ON rp.project_id = c.project_id
        """
    )

    # ── 3. Carry over cached knowledge graphs so nobody has to rebuild ──────────
    # Read-only on research_paper_graphs.
    op.execute(
        """
        INSERT INTO research_conversation_graphs
            (conversation_id, project_id, graph_json, fingerprint, paper_count,
             embed_model, label_model, built_at)
        SELECT c.id, g.project_id, g.graph_json, g.fingerprint, g.paper_count,
               g.embed_model, g.label_model, g.built_at
        FROM research_paper_graphs g
        JOIN research_conversations c ON c.project_id = g.project_id
        """
    )


def downgrade() -> None:
    # Existing tables were never modified, so dropping these three restores the
    # pre-feature state exactly. S3 conversation blobs are left behind and the legacy
    # chat_history.json was never mutated, so research chat reverts to its old thread.
    op.drop_index("ix_research_conversation_graphs_project", table_name="research_conversation_graphs")
    op.drop_table("research_conversation_graphs")
    op.drop_index("ix_research_conversation_papers_paper", table_name="research_conversation_papers")
    op.drop_table("research_conversation_papers")
    op.drop_index("ix_research_conversations_project_created", table_name="research_conversations")
    op.drop_index("ix_research_conversations_project", table_name="research_conversations")
    op.drop_table("research_conversations")
