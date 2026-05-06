"""Add unique constraint on (project_id, title) for research_papers.

Removes existing duplicates first (keeps oldest row), then adds the constraint.
"""
from alembic import op
from sqlalchemy import text

revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # Remove duplicate rows — keep the one with the smallest id (inserted first)
    conn.execute(text("""
        DELETE FROM research_papers a
        USING research_papers b
        WHERE a.project_id = b.project_id
          AND a.title = b.title
          AND a.id > b.id
    """))
    # Add unique constraint
    conn.execute(text("""
        ALTER TABLE research_papers
        ADD CONSTRAINT uq_research_paper_project_title UNIQUE (project_id, title)
    """))


def downgrade() -> None:
    op.execute("ALTER TABLE research_papers DROP CONSTRAINT IF EXISTS uq_research_paper_project_title")
