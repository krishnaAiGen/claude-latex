"""research_papers.pdf_url — open-access PDF link for one-click fetch

Revision ID: 035
Revises: 034
Create Date: 2026-06-29

Stores the open-access PDF URL (Semantic Scholar openAccessPdf.url) so the UI can
show a "Get PDF" button and the backend can fetch + store the file without a
manual upload. Nullable for legacy rows; the fetch endpoint falls back to a live
Semantic Scholar lookup by DOI/title when this column is null.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa

revision = "035"
down_revision = "034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("research_papers", sa.Column("pdf_url", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("research_papers", "pdf_url")
