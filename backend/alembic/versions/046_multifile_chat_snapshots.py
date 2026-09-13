"""multi-file rewind — chat_snapshots.files

Revision ID: 046
Revises: 045
Create Date: 2026-09-13

A rewind snapshot stores ONE file: `content` + `file_path`. That was adequate
when a turn edited main.tex, but the citation flow now routinely edits two
files in a single turn (the .tex gets the \\cite, the .bib gets the entry), and
autonomous mode applies them without a review step. Rewinding such a turn
restored the .tex and left the .bib ahead of it — a half-undo, which is worse
than none because the document is then in a state the user never saw.

Adds a nullable `files` JSONB column holding {path: content} for every file the
turn touched. Nullable and additive on purpose:

* every existing row keeps working — the reader falls back to
  `content`/`file_path` when `files` is NULL;
* the old columns stay as the single-file fast path and so that a rollback
  loses nothing.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "046"
down_revision = "045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_snapshots",
        sa.Column(
            "files",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="{path: pre-edit content} for every file the turn touched. "
                    "NULL for rows written before multi-file rewind; readers "
                    "fall back to content/file_path.",
        ),
    )


def downgrade() -> None:
    op.drop_column("chat_snapshots", "files")
