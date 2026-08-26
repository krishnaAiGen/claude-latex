"""workshop_batches + workshop_registrations.batch_id

Revision ID: 043
Revises: 042
Create Date: 2026-08-26

Attendees pick a batch (a date window) at registration. Batches fill in order:
exactly one is open at a time, and the next unlocks only when the current one
is full. The last batch has no cap, so registration never dead-ends.

Capacity is a nullable column on purpose — NULL means unlimited, which is what
makes the final batch the terminal one. A batch is "full" when
seats_sold >= capacity; a NULL-capacity batch is never full, so nothing after
it can ever unlock.

Seeds the four batches for AWS-2026-01 (40 / 50 / 60 / unlimited). Existing
registrations get batch_id = NULL — they predate batches and are left alone.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "043"
down_revision = "042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workshop_batches",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "workshop_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workshops.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # 1-based display order AND fill order — batch N unlocks when N-1 is full.
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        # NULL = no cap. The last batch uses this so registration never closes.
        sa.Column("capacity", sa.Integer(), nullable=True),
        sa.Column("seats_sold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("workshop_id", "position", name="uq_workshop_batch_position"),
    )
    op.create_index("ix_workshop_batches_workshop", "workshop_batches", ["workshop_id", "position"])

    op.add_column(
        "workshop_registrations",
        sa.Column(
            "batch_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workshop_batches.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_index("ix_workshop_registrations_batch", "workshop_registrations", ["batch_id"])

    # Seed the four batches for the first workshop. Idempotent: skips entirely if
    # the workshop row is absent (fresh DB where 041's seed didn't run).
    op.execute(
        """
        INSERT INTO workshop_batches (workshop_id, position, label, capacity, starts_on, ends_on)
        SELECT w.id, v.position, v.label, v.capacity, v.starts_on::date, v.ends_on::date
        FROM workshops w
        CROSS JOIN (VALUES
            (1, 'Batch 1', 40,   '2026-09-01', '2026-09-03'),
            (2, 'Batch 2', 50,   '2026-09-06', '2026-09-08'),
            (3, 'Batch 3', 60,   '2026-09-13', '2026-09-16'),
            (4, 'Batch 4', NULL, '2026-09-20', '2026-09-22')
        ) AS v(position, label, capacity, starts_on, ends_on)
        WHERE w.code = 'AWS-2026-01'
        ON CONFLICT ON CONSTRAINT uq_workshop_batch_position DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index("ix_workshop_registrations_batch", table_name="workshop_registrations")
    op.drop_column("workshop_registrations", "batch_id")
    op.drop_index("ix_workshop_batches_workshop", table_name="workshop_batches")
    op.drop_table("workshop_batches")
