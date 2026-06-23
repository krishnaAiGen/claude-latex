"""Influencer discount codes (POORVA20 / MANISHA20 …).

A new customer who enters an influencer's code at checkout gets a one-time
discount (20% by default) on the FIRST charge of a monthly Plus/Pro
subscription. The actual discount is applied by Razorpay via an `offer_id`
attached at subscription creation (configured "first payment only"); these rows
exist only to gate eligibility and attribute the signup to the owning
influencer so we can measure each influencer's engagement / conversion.

Distinct from the `coupons` table — that grants free credits/plans on
`/coupons/redeem` (a comp), whereas these discount a real Razorpay charge.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Boolean, DateTime, Integer, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class InfluencerCode(Base):
    __tablename__ = "influencer_codes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    influencer_name: Mapped[str] = mapped_column(String(255), nullable=False)  # who this code belongs to
    influencer_handle: Mapped[str | None] = mapped_column(String(255), nullable=True)  # optional social handle/contact
    # Percent off the first charge. Eligible plans (plus/pro) and cycle
    # (monthly only) are enforced in code, not stored, to keep the row lean.
    percent_off: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # None = unlimited uses across all customers.
    max_redemptions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    times_redeemed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class InfluencerCodeRedemption(Base):
    __tablename__ = "influencer_code_redemptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("influencer_codes.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    razorpay_subscription_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    plan_id: Mapped[str] = mapped_column(String(20), nullable=False)        # plus | pro
    billing_cycle: Mapped[str] = mapped_column(String(20), nullable=False)  # monthly
    currency: Mapped[str] = mapped_column(String(3), nullable=False)        # INR | USD
    # Discount actually applied, in the currency's minor unit (paise / cents).
    # NULL until the first charge lands and the webhook reconciles it.
    discount_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # "applied" at checkout → "charged" once the first subscription charge
    # succeeds. Conversion rate = charged / applied per code.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="applied")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        # One influencer discount per user, ever — first paid subscription only.
        UniqueConstraint("user_id", name="uq_influencer_redemption_user"),
        Index("ix_influencer_redemptions_code", "code_id"),
    )
