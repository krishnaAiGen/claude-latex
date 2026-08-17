"""project kind — paper vs ppt (beamer) writing projects

Revision ID: 039
Revises: 038
Create Date: 2026-08-04

Writing mode used to produce exactly one thing: a paper seeded from
`constants.DEFAULT_LATEX`. This adds a second flavour — a beamer deck — created
from the same dashboard, edited in the same editor, compiled by the same
latexmk run. `kind` is what creation branches on (which seed file to write) and
what the UI branches on (Paper vs PPT badge, "Compile" vs "Build slides",
frame-aware outline).

Why a column instead of sniffing `\\documentclass{beamer}` out of the .tex:
`utils.latex_parser.parse_latex` already extracts document_class, so inference is
possible — but the dashboard renders a badge per project card, and inference
would mean an S3 read per project on every dashboard load. The column is one
join-free field on a row we already fetch.

ADDITIVE AND BACKWARD-COMPATIBLE: one ALTER TABLE ADD COLUMN with a server_default,
no existing row rewritten in a way the previous image can't read. Both deploy
workflows run `alembic upgrade head` BEFORE swapping containers, so the old image
keeps serving against this schema for the length of a build — it simply never
selects the new column. `source` is untouched: kind is orthogonal to it (a ppt is
still source='writing'), so research/review projects keep the 'paper' default and
ignore it.

Existing rows get 'paper', which is exactly what they are.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa

revision = "039"
down_revision = "038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default (not just a Python-side default) so rows written by the
    # PREVIOUS image — still live while the containers swap — get 'paper' too.
    op.add_column(
        "projects",
        sa.Column("kind", sa.String(20), nullable=False, server_default="paper"),
    )


def downgrade() -> None:
    op.drop_column("projects", "kind")
