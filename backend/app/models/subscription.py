"""Razorpay recurring subscription records.

One row per user's active/most-recent subscription. The recurring credit grant
+ plan upgrade happens on each `subscription.charged` webhook (see
routers/payments.py); this table tracks the Razorpay handle + lifecycle status
so we can cancel, detect lapses, and avoid double-subscribing.

Distinct from `Payment`, which is per-charge (one row per order / subscription
charge). The Subscription is the long-lived mandate; Payments are the
individual debits against it.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, DateTime, ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # One active subscription per user. We upsert on (re)subscribe.
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )

    # Razorpay subscription id (sub_***) — the idempotency/handle key.
    razorpay_subscription_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    razorpay_plan_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    plan_id: Mapped[str] = mapped_column(String(20), nullable=False)        # plus | pro
    billing_cycle: Mapped[str] = mapped_column(String(20), nullable=False)  # monthly | annual

    # Currency the mandate was created in (INR | USD), chosen by GeoIP at
    # subscribe time. Fixed for the mandate's lifetime — Razorpay charges the
    # Plan's currency on every renewal regardless of where the user later is.
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="INR")

    # created → authenticated → active → (halted | cancelled | completed).
    # Mirrors Razorpay's subscription.status values.
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="created")

    # End of the current billing cycle / next charge date, from Razorpay
    # `current_end`. Mirrored onto User.billing_period_end for fast gating.
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_subscriptions_user_status", "user_id", "status"),
    )
