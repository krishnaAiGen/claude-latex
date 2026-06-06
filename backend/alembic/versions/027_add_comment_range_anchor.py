"""add precise selection-range anchor to comments

Revision ID: 027
Revises: 026
Create Date: 2026-06-05

Comments previously stored only `line_number`, so clicking a comment highlighted
the whole line/paragraph. These nullable columns persist the exact selection range
(start_col + end_line + end_col, with line_number as the start line) plus the quoted
selected_text, so the editor can flash the precise span the comment was made on.
All nullable: legacy comments and replies (no anchor) are unaffected.
"""
from alembic import op
import sqlalchemy as sa

revision = "027"
down_revision = "026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("comments", sa.Column("start_col", sa.Integer(), nullable=True))
    op.add_column("comments", sa.Column("end_line", sa.Integer(), nullable=True))
    op.add_column("comments", sa.Column("end_col", sa.Integer(), nullable=True))
    op.add_column("comments", sa.Column("selected_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("comments", "selected_text")
    op.drop_column("comments", "end_col")
    op.drop_column("comments", "end_line")
    op.drop_column("comments", "start_col")
