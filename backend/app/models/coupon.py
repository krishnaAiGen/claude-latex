"""Coupon models for credit distribution."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Boolean, DateTime, Integer, ForeignKey, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class Coupon(Base):
    __tablename__ = "coupons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)  # who/what this coupon was issued for
    credits: Mapped[int] = mapped_column(Integer, nullable=False, default=1000)
    is_unlimited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Grant a paid tier on redemption: None = credit-only coupon (unchanged),
    # "plus"/"pro" = also set the user's plan. `credits` becomes the monthly
    # allowance for the granted plan. `plan_days` is the validity window before
    # the plan lapses to free (defaults to 30 at redeem time when NULL).
    plan: Mapped[str | None] = mapped_column(String(20), nullable=True)
    plan_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_redemptions: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    times_redeemed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class CouponRedemption(Base):
    __tablename__ = "coupon_redemptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    coupon_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("coupons.id", ondelete="CASCADE"), nullable=False
    )
    credits_added: Mapped[int] = mapped_column(Integer, nullable=False)
    redeemed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        UniqueConstraint("user_id", "coupon_id", name="uq_user_coupon"),
        Index("ix_coupon_redemptions_user", "user_id"),
    )
