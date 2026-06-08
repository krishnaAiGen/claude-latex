"""Payment records for Razorpay-backed plan upgrades.

One row per `order_id`. The UNIQUE constraint on `razorpay_order_id` is what
makes credit-granting idempotent: both the synchronous verify-payment endpoint
and the async webhook converge on the same row, take a row-level lock
(`SELECT … FOR UPDATE`), and short-circuit if status is already `paid`.

We persist the *server-derived* plan_id / billing_cycle / amount at create
time — never trust the client to tell us at verify time. This is what stops a
malicious user from creating an order for ₹1 and trying to claim a Pro plan.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Integer, DateTime, ForeignKey, Index, Float
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )

    # What this row records: "order" (one-time order / credit pack) or
    # "subscription_charge" (one cycle debit of a recurring subscription).
    kind: Mapped[str] = mapped_column(String(24), nullable=False, default="order", server_default="order")

    # Razorpay identifiers. For one-time orders, order_id is the idempotency key
    # (UNIQUE). For subscription charges there is no order_id, so it's nullable
    # and razorpay_payment_id (UNIQUE) becomes the per-charge idempotency key.
    razorpay_order_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    razorpay_subscription_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    razorpay_payment_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    razorpay_signature: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Server-derived at order-creation time. Never overwritten by client input.
    amount: Mapped[int] = mapped_column(Integer, nullable=False)            # paise actually charged
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(20), nullable=False)        # plus | pro
    billing_cycle: Mapped[str] = mapped_column(String(20), nullable=False)  # monthly | annual

    # FX audit trail — the USD price we advertised and the rate we locked at
    # order time. Nullable for forward-compatibility (rows pre-FX were INR-fixed).
    amount_usd_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fx_rate: Mapped[float | None] = mapped_column(Float, nullable=True)

    # pending → paid | failed. State transitions are one-way (pending → paid is
    # the credit-granting transition; pending → failed is terminal).
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")

    # Set when status flips to paid — what we actually added to user.credits_limit.
    credits_granted: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_payments_user_status", "user_id", "status"),
    )
