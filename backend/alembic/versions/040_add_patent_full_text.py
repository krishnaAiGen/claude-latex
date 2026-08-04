"""research_papers.full_text — scraped patent text for Read Mode + Ask with AI

Revision ID: 040
Revises: 039
Create Date: 2026-08-04

Google Patents never exposes a PDF, so a patent could not be read or questioned
in Read Mode — only its abstract was stored, and the SerpAPI snippet truncates
even that. The Firecrawl scrape that fetches the abstract already downloads the
whole page for its one credit (Firecrawl bills cached hits identically), so we
now keep the readable sections — Abstract, Description, Claims — in `full_text`.

`full_text_source` records where the text came from ("firecrawl" today) so a
later extractor change can re-index selectively. Both nullable: every existing
row keeps working, and papers with a PDF never populate them.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa

revision = "040"
down_revision = "039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("research_papers", sa.Column("full_text", sa.Text(), nullable=True))
    op.add_column(
        "research_papers", sa.Column("full_text_source", sa.String(length=20), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("research_papers", "full_text_source")
    op.drop_column("research_papers", "full_text")
