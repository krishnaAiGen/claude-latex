"""add kind to collab_documents for multi-doc collab per project

Revision ID: 022
Revises: 021
Create Date: 2026-05-23

Real-time collab now needs to support more than one Y.Doc per project:

- kind='latex'    — main.tex source (existing)
- kind='research' — research-mode Tiptap notes (new)

Each row is one independent CRDT document. PK becomes composite
(project_id, kind). Existing rows are backfilled to 'latex'.
"""
from alembic import op
import sqlalchemy as sa


revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Add the column. NOT NULL with default 'latex' backfills existing rows
    #    in a single statement; the server_default stays on the column so naive
    #    INSERTs from old code paths keep working.
    op.add_column(
        "collab_documents",
        sa.Column("kind", sa.String(16), nullable=False, server_default="latex"),
    )

    # 2. Swap PK from (project_id) → (project_id, kind). Drop+create is the
    #    only portable way; the table is small enough that this is cheap.
    op.drop_constraint("collab_documents_pkey", "collab_documents", type_="primary")
    op.create_primary_key(
        "collab_documents_pkey",
        "collab_documents",
        ["project_id", "kind"],
    )


def downgrade() -> None:
    # Drop any non-latex rows so the (project_id) PK becomes valid again.
    op.execute("DELETE FROM collab_documents WHERE kind <> 'latex'")
    op.drop_constraint("collab_documents_pkey", "collab_documents", type_="primary")
    op.create_primary_key("collab_documents_pkey", "collab_documents", ["project_id"])
    op.drop_column("collab_documents", "kind")
