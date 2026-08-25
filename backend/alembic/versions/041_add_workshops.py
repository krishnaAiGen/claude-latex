"""workshops + workshop_registrations + workshop_participants

Revision ID: 041
Revises: 040
Create Date: 2026-08-24

Paid workshop registration, public (no login). Three tables so future workshops
are a new ROW, never a new table:

- `workshops`        — one row per event. `code` is the public slug in the URL.
                       `pricing` (JSONB) holds the per-seat price ladder for both
                       tiers, so repricing / a new workshop needs no migration.
                       `form_version` + `workshop_participants.answers` carry
                       future form changes without schema churn.
- `workshop_registrations` — one row per checkout (1-3 people) AND the Razorpay
                       order. `razorpay_order_id` UNIQUE is the idempotency key
                       shared by the verify endpoint and the webhook, mirroring
                       the `payments` table.
- `workshop_participants`  — one row per person, with the unique 6-char code
                       assigned at payment time (never for unpaid forms).

Seeds workshop #1 (AWS-2026-01). Its title/date are placeholders — update the
row with `scripts/create_workshop.py --update` rather than editing this file.

Hand-authored to match the 0NN_* style. `alembic current` is the source of truth.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB

revision = "041"
down_revision = "040"
branch_labels = None
depends_on = None


# Per-seat price in paise. Keys are the seat count (1-3); a group of 2 pays
# `early.2` EACH, not in total. Mirrored in app/services/workshops.py only as a
# fallback — the DB row is authoritative.
_PRICING = (
    '{"early": {"1": 9900, "2": 7900, "3": 6900}, '
    '"standard": {"1": 14900, "2": 12900, "3": 11900}}'
)


def upgrade() -> None:
    op.create_table(
        "workshops",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("subtitle", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("pricing", JSONB(), nullable=False),
        sa.Column("early_bird_seat_limit", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("seats_sold", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_seats_per_registration", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("form_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("form_schema", JSONB(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "workshop_registrations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workshop_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workshops.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("form_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("contact_name", sa.String(length=255), nullable=False),
        sa.Column("contact_email", sa.String(length=255), nullable=False),
        sa.Column("contact_phone", sa.String(length=32), nullable=False),
        sa.Column("seats", sa.Integer(), nullable=False),
        sa.Column("price_tier", sa.String(length=16), nullable=False),
        sa.Column("unit_amount", sa.Integer(), nullable=False),
        sa.Column("total_amount", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("razorpay_order_id", sa.String(length=64), nullable=True, unique=True),
        sa.Column("razorpay_payment_id", sa.String(length=64), nullable=True, unique=True),
        sa.Column("razorpay_signature", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("source", sa.String(length=32), nullable=True),
        sa.Column("client_ip", sa.String(length=64), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_workshop_registrations_workshop_status",
        "workshop_registrations",
        ["workshop_id", "status"],
    )
    op.create_index(
        "ix_workshop_registrations_contact_email",
        "workshop_registrations",
        ["contact_email"],
    )

    op.create_table(
        "workshop_participants",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "registration_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workshop_registrations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workshop_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workshops.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("university", sa.String(length=255), nullable=False),
        sa.Column("preferred_topic", sa.String(length=255), nullable=True),
        sa.Column("whatsapp", sa.String(length=32), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("role_other", sa.String(length=120), nullable=True),
        sa.Column("challenge", sa.Text(), nullable=True),
        sa.Column("mentorship_reason", sa.String(length=500), nullable=True),
        # Assigned only when the registration is paid — unpaid forms never burn
        # a code. UNIQUE across ALL workshops so a code alone identifies a person.
        sa.Column("code", sa.String(length=8), nullable=True, unique=True),
        sa.Column("answers", JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_workshop_participants_registration",
        "workshop_participants",
        ["registration_id"],
    )
    op.create_index(
        "ix_workshop_participants_workshop_email",
        "workshop_participants",
        ["workshop_id", "email"],
    )

    # Seed workshop #1. `status='open'` so the page and banner are live as soon
    # as this migration lands; flip to 'closed' to take both down without a deploy.
    op.execute(
        sa.text(
            """
            INSERT INTO workshops
                (id, code, title, subtitle, currency, pricing, early_bird_seat_limit,
                 seats_sold, max_seats_per_registration, form_version, status)
            VALUES
                (gen_random_uuid(), 'AWS-2026-01',
                 'Academic Writing & Literature Review Workshop',
                 'A hands-on session on writing papers and running a literature review that holds up.',
                 'INR', CAST(:pricing AS jsonb), 100, 0, 3, 1, 'open')
            ON CONFLICT (code) DO NOTHING
            """
        ).bindparams(pricing=_PRICING)
    )


def downgrade() -> None:
    op.drop_index("ix_workshop_participants_workshop_email", table_name="workshop_participants")
    op.drop_index("ix_workshop_participants_registration", table_name="workshop_participants")
    op.drop_table("workshop_participants")
    op.drop_index("ix_workshop_registrations_contact_email", table_name="workshop_registrations")
    op.drop_index("ix_workshop_registrations_workshop_status", table_name="workshop_registrations")
    op.drop_table("workshop_registrations")
    op.drop_table("workshops")
