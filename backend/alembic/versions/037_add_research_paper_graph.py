"""research_paper_graph — cached 3D knowledge-graph + per-paper abstract embedding

Revision ID: 037
Revises: 036
Create Date: 2026-07-15

Backs the "Visualize papers" feature. Two additions:

  1. research_papers.abstract_embedding — caches each paper's abstract embedding
     (JSON float array) so a graph rebuild only re-embeds NEW papers instead of
     the whole library. Nullable; populated lazily on the first build.

  2. research_paper_graphs — one cached graph per project (nodes + edges +
     clusters, serialised as JSON). `fingerprint` is a hash of the project's
     sorted paper IDs; the read endpoint compares it against the live set to
     flag the cache stale when papers are added/deleted, prompting a rebuild.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "037"
down_revision = "036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "research_papers",
        sa.Column("abstract_embedding", sa.JSON(), nullable=True),
    )
    op.create_table(
        "research_paper_graphs",
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("graph_json", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("paper_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("embed_model", sa.String(120), nullable=True),
        sa.Column("label_model", sa.String(120), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("research_paper_graphs")
    op.drop_column("research_papers", "abstract_embedding")
