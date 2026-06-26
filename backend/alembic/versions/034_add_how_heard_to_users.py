"""signup attribution: users.how_heard + users.referral_detail

Revision ID: 034
Revises: 033
Create Date: 2026-06-26

Captures "how did you hear about us?" at signup. `how_heard` is a canonical
lowercase channel slug (linkedin / twitter / instagram / friends / google /
other); `referral_detail` is an optional free-text detail (e.g. the Instagram
influencer's name). Both nullable here for legacy rows — "required" is enforced
at the API + UI layer, the same way role/organization are.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa

revision = "034"
down_revision = "033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("how_heard", sa.String(50), nullable=True))
    op.add_column("users", sa.Column("referral_detail", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "referral_detail")
    op.drop_column("users", "how_heard")
