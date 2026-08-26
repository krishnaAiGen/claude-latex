"""Paid workshop registration — event config, checkout groups, participants.

Three tables, shaped so a FUTURE workshop is a new `workshops` row rather than
new schema:

- Prices live in `workshops.pricing` (JSONB), not in Python. Repricing or a new
  event is an UPDATE/INSERT, not a deploy.
- `form_version` + `WorkshopParticipant.answers` (JSONB) absorb form changes:
  the columns here cover the v1 questions, anything new lands in `answers`.

Payment mirrors `app/models/payment.py`: one row per Razorpay order, with
`razorpay_order_id` UNIQUE as the idempotency key that the synchronous verify
endpoint and the async webhook both converge on under a row lock.
"""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import String, Integer, Text, Date, DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID, JSONB

from app.db import Base


class Workshop(Base):
    __tablename__ = "workshops"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Public slug — the URL is /workshop/<code>, and it's what the banner and
    # every future "which workshop?" lookup keys on.
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(Text, nullable=True)

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    # {"early": {"1": 9900, ...}, "standard": {"1": 14900, ...}} — per-seat price
    # in the smallest currency unit (paise), keyed by how many seats the group
    # buys. A 2-seat group pays pricing["early"]["2"] EACH.
    pricing: Mapped[dict] = mapped_column(JSONB, nullable=False)

    # First N PAID seats get the "early" ladder; everyone after pays "standard".
    early_bird_seat_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    # Denormalized count of paid seats. Incremented under `SELECT … FOR UPDATE`
    # in apply_workshop_payment_success so concurrent payments can't both read a
    # stale count. Cheaper (and lock-friendlier) than SUM-ing registrations.
    seats_sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_seats_per_registration: Mapped[int] = mapped_column(Integer, nullable=False, default=3)

    form_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Optional extra questions for a future form version. Null = the v1 form.
    form_schema: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # draft → open → closed. Only `open` accepts registrations; the frontend
    # banner hides itself for anything else, so closing a workshop is one UPDATE.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    @property
    def early_seats_remaining(self) -> int:
        return max(0, self.early_bird_seat_limit - self.seats_sold)

    # Eager-loaded: every read of a workshop (the form, the banner) renders the
    # batch list, and a lazy load inside async code raises MissingGreenlet.
    batches: Mapped[list["WorkshopBatch"]] = relationship(
        back_populates="workshop",
        cascade="all, delete-orphan",
        order_by="WorkshopBatch.position",
        lazy="selectin",
    )


class WorkshopBatch(Base):
    """One date window attendees can register for.

    Batches fill strictly in `position` order: exactly one is open at a time and
    the next unlocks only when the current one is full. `capacity = NULL` means
    unlimited, which is how the final batch guarantees registration never
    dead-ends — it can never be full, so nothing after it could ever open.

    Like `Workshop.seats_sold`, `seats_sold` counts PAID seats only. A pending
    checkout doesn't hold a place: abandoned forms must not block a batch.
    """

    __tablename__ = "workshop_batches"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workshop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workshops.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)   # 1-based; display AND fill order
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)   # None = unlimited
    seats_sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    workshop: Mapped["Workshop"] = relationship(back_populates="batches")

    @property
    def is_full(self) -> bool:
        return self.capacity is not None and self.seats_sold >= self.capacity

    @property
    def seats_remaining(self) -> int | None:
        """None for an uncapped batch — the caller renders that as 'open', not 0."""
        if self.capacity is None:
            return None
        return max(0, self.capacity - self.seats_sold)

    __table_args__ = (
        UniqueConstraint("workshop_id", "position", name="uq_workshop_batch_position"),
        Index("ix_workshop_batches_workshop", "workshop_id", "position"),
    )


class WorkshopRegistration(Base):
    """One checkout — 1 to `max_seats_per_registration` people paying together."""

    __tablename__ = "workshop_registrations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workshop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workshops.id", ondelete="RESTRICT"), nullable=False
    )
    # Snapshot of the workshop's form_version at submit time, so a later bump
    # doesn't retroactively change how old rows should be read.
    form_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # Which date window this group attends. Nullable: rows created before
    # batches existed have none, and RESTRICT stops a batch being deleted while
    # registrations still point at it.
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workshop_batches.id", ondelete="RESTRICT"), nullable=True
    )

    # Billing contact = participant #1. Duplicated here so ops can find an order
    # by email without joining participants.
    contact_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_phone: Mapped[str] = mapped_column(String(32), nullable=False)

    seats: Mapped[int] = mapped_column(Integer, nullable=False)

    # Server-derived at order-creation time and NEVER recomputed at verify time —
    # the price the customer was quoted is the price they pay, even if the early
    # -bird tier sells out while their checkout is open.
    price_tier: Mapped[str] = mapped_column(String(16), nullable=False)   # early | standard
    unit_amount: Mapped[int] = mapped_column(Integer, nullable=False)     # per seat, paise
    total_amount: Mapped[int] = mapped_column(Integer, nullable=False)    # unit × seats
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")

    razorpay_order_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    razorpay_signature: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # pending → paid | failed. Both transitions are terminal-ish: apply/mark
    # refuse to move a row out of paid/failed.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")

    # Attribution — "banner", "whatsapp", … from ?src= on the landing link.
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)

    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    participants: Mapped[list["WorkshopParticipant"]] = relationship(
        back_populates="registration",
        cascade="all, delete-orphan",
        order_by="WorkshopParticipant.position",
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_workshop_registrations_workshop_status", "workshop_id", "status"),
        Index("ix_workshop_registrations_contact_email", "contact_email"),
    )


class WorkshopParticipant(Base):
    """One person attending. `code` is their ticket — issued only once paid."""

    __tablename__ = "workshop_participants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    registration_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workshop_registrations.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalized from the registration so per-workshop lookups (dedupe checks,
    # attendee exports) don't need the join.
    workshop_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workshops.id", ondelete="RESTRICT"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)  # 1-based within the group

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    university: Mapped[str] = mapped_column(String(255), nullable=False)
    preferred_topic: Mapped[str | None] = mapped_column(String(255), nullable=True)
    whatsapp: Mapped[str] = mapped_column(String(32), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)  # undergraduate|masters|phd|other
    role_other: Mapped[str | None] = mapped_column(String(120), nullable=True)
    challenge: Mapped[str | None] = mapped_column(Text, nullable=True)
    mentorship_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    code: Mapped[str | None] = mapped_column(String(8), unique=True, nullable=True)
    # Answers to questions introduced after form_version 1.
    answers: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    registration: Mapped["WorkshopRegistration"] = relationship(back_populates="participants")

    __table_args__ = (
        Index("ix_workshop_participants_registration", "registration_id"),
        Index("ix_workshop_participants_workshop_email", "workshop_id", "email"),
    )
