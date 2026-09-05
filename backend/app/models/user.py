import uuid
from datetime import datetime, timezone

from sqlalchemy import String, Boolean, DateTime, Text, ForeignKey, JSON, Integer, Float
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import UUID

from app.db import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True, index=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    plan: Mapped[str] = mapped_column(String(20), nullable=False, default="free")  # free | plus | pro | unlimited
    # LEGACY ceiling from the old cumulative-ledger model. Superseded by the
    # two-bucket model (monthly allowance + bonus_credits); kept for audit/
    # backfill. New spend math lives in usage_tracker._spendable_remaining.
    credits_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # ── Two-bucket credit model ──────────────────────────────────────────────
    # Monthly ALLOWANCE size for the current cycle. 0 for free (no recurring),
    # 6000 for plus, 13000 for pro, 0 for unlimited (quota bypassed). The
    # allowance resets to this each cycle; usage since `cycle_anchor` consumes it.
    monthly_credit_grant: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Start of the current billing cycle. Usage with created_at >= this counts
    # against the monthly allowance; spend beyond the allowance draws from
    # bonus_credits. Reset to now() on each successful subscription charge.
    cycle_anchor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Persistent BONUS credits — from one-time top-up packs and coupon
    # redemptions. NEVER reset at cycle rollover. Spendable balance =
    # (allowance remaining this cycle) + bonus_credits.
    bonus_credits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # When the current billing cycle's allowance expires / next charge is due.
    # Null = no recurring grant (free, or unlimited). Set from Razorpay's
    # subscription current_end on each charge.
    billing_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # One-time 250-credit signup bonus has been issued — prevents double-claim.
    signup_bonus_granted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # Onboarding
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    role: Mapped[str | None] = mapped_column(String(50), nullable=True)
    organization: Mapped[str | None] = mapped_column(String(255), nullable=True)
    institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Signup attribution — "how did you hear about us?" channel + an optional
    # free-text detail (e.g. the Instagram influencer's name). Required at the
    # API/UI layer; nullable here for legacy rows. See migration 034.
    how_heard: Mapped[str | None] = mapped_column(String(50), nullable=True)
    referral_detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Review
    has_reviewed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # First-run product tour (set true once the user dismisses or completes it)
    has_seen_tour: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # Writing-mode Skills: the currently-active skill for this user (account-wide).
    # Holds a global id ("global:…") or a Skill row UUID (as string); null = no skill
    # selected (default — zero-overhead, today's behaviour). See migration 036.
    active_skill_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Research-mode Skills: same shape, independent pointer — selecting a research
    # skill must not clobber the writing one (and vice versa). See migration 045.
    active_research_skill_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Email verification
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    otp_code: Mapped[str | None] = mapped_column(String(64), nullable=True)        # SHA-256 of the 6-digit code
    otp_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    otp_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # failed verify attempts
    otp_last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    projects: Mapped[list["Project"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    chat_messages: Mapped[list["ChatMessage"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Monotonically increasing counter — incremented on each push-to-main
    doc_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Link-based access control: "none" | "viewer" | "commenter" | "editor"
    link_access: Mapped[str] = mapped_column(String(20), nullable=False, default="none")
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="writing")
    # What the project produces: "paper" (article class) or "ppt" (beamer deck).
    # Orthogonal to `source` — a deck is still source="writing". Research/review
    # projects keep the default and ignore it.
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="paper", server_default="paper")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc)
    )

    user: Mapped["User"] = relationship(back_populates="projects")
    chat_messages: Mapped[list["ChatMessage"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    user: Mapped["User"] = relationship(back_populates="chat_messages")
    project: Mapped["Project"] = relationship(back_populates="chat_messages")
