import logging
from datetime import datetime, timezone
from typing import Literal

import sentry_sdk

logger = logging.getLogger(__name__)
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.rate_limit import limiter
from app.services.auth import (
    authenticate_user,
    create_token,
    create_user,
    create_unverified_user,
    get_user_by_email,
    get_user_by_google_id,
    create_oauth_user,
    verify_google_token,
    set_otp,
    hash_otp,
    hash_password,
    send_otp_email,
    send_welcome_email,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_COOLDOWN_SECONDS,
)
from app.middleware.auth import get_current_user, get_admin_user
from app.models.user import User


def _user_dict(user, credits_remaining: float | None = None) -> dict:
    """Standard user response dict.

    Includes plan + billing fields so the frontend `useEntitlements` hook
    can derive `isPaid` / `isPro` / `hasFeature` without an extra request.
    Don't expose stripe_customer_id / subscription_id here — those are
    internal billing handles and there's no UI reason for the client to know.

    `credits_remaining` is the precise two-bucket spendable balance (allowance
    left this cycle + bonus). Callers without a usage query (login/signup) omit
    it; we fall back to the full cycle budget (grant + bonus), which is accurate
    for a fresh session with little usage. /auth/me passes the exact value.
    """
    from app.services.entitlements import is_paid, is_pro_tier
    _budget = user.monthly_credit_grant + user.bonus_credits
    _remaining = _budget if credits_remaining is None else round(credits_remaining, 2)
    return {
        "id": str(user.id),
        "email": user.email,
        "name": user.name,
        "is_admin": user.is_admin,
        "onboarding_completed": user.onboarding_completed,
        "has_reviewed": user.has_reviewed,
        "has_seen_tour": user.has_seen_tour,
        "role": user.role,
        "organization": user.organization,
        "institution": user.institution,
        "how_heard": user.how_heard,
        "referral_detail": user.referral_detail,
        # Billing — frontend gates on these
        "plan": user.plan,
        # Two-bucket credits: spendable balance + the breakdown.
        "credits_remaining": _remaining,
        "monthly_allowance": user.monthly_credit_grant,
        "bonus_credits": user.bonus_credits,
        # Back-compat alias (this cycle's total budget = allowance + bonus).
        "credits_limit": _budget,
        "monthly_credit_grant": user.monthly_credit_grant,
        "billing_period_end": user.billing_period_end.isoformat() if user.billing_period_end else None,
        "signup_bonus_granted": user.signup_bonus_granted,
        "is_paid": is_paid(user.plan),
        "is_pro_tier": is_pro_tier(user.plan),
    }

router = APIRouter()


# ─── Sign-up with email OTP verification ─────────────────────────────────────

# "How did you hear about us?" channels. Canonical lowercase slugs, mirrored in
# the frontend signup select. `referral_detail` carries the optional free-text
# detail (e.g. the Instagram influencer's name).
HowHeard = Literal["linkedin", "twitter", "instagram", "friends", "google", "other"]


class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None
    organization: str = Field(min_length=1, max_length=255)
    role: str = Field(min_length=1, max_length=50)
    institution: str | None = Field(default=None, max_length=255)
    how_heard: HowHeard
    referral_detail: str | None = Field(default=None, max_length=255)


@router.post("/auth/signup")
@limiter.limit(settings.rate_limit_signup)
async def signup(request: Request, body: SignupRequest, db: AsyncSession = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    existing = await get_user_by_email(db, body.email)
    if existing:
        if existing.is_verified:
            raise HTTPException(status_code=409, detail="An account with this email already exists")
        # Unverified account re-submitting signup. Only email a fresh code once the
        # resend cooldown has elapsed; within the window the code we already sent is
        # still valid, so repeated signup submits can't be used to spam the inbox
        # (the dedicated /auth/resend-otp endpoint applies the same cooldown).
        now = datetime.now(timezone.utc)
        if existing.otp_last_sent_at and (
            now - existing.otp_last_sent_at
        ).total_seconds() < OTP_RESEND_COOLDOWN_SECONDS:
            return {"message": "Verification code already sent — check your inbox", "email": body.email}
        otp = await set_otp(db, existing)
        send_otp_email(body.email, otp, existing.name)
        return {"message": "Verification code resent", "email": body.email}

    user = await create_unverified_user(db, body.email, body.password, body.name)
    user.organization = body.organization
    user.role = body.role
    if body.institution:
        user.institution = body.institution
    user.how_heard = body.how_heard
    user.referral_detail = body.referral_detail
    # set_otp() below commits in the same transaction, so the profile fields land too.
    otp = await set_otp(db, user)
    send_otp_email(body.email, otp, body.name)
    return {"message": "Verification code sent", "email": body.email}


class VerifyOtpRequest(BaseModel):
    email: EmailStr
    otp: str
    # Set when the user came in via an `/invite?token=...` URL. If present:
    #   1. The pending invitation is accepted at verify time (one less click).
    #   2. NO 250-credit signup bonus is granted — invited users use the
    #      project owner's credits inside shared projects, so giving them
    #      their own bonus would be double-dipping.
    invite_token: str | None = None


@router.post("/auth/verify-otp")
@limiter.limit(settings.rate_limit_verify_otp)
async def verify_otp(request: Request, body: VerifyOtpRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    user = await get_user_by_email(db, body.email)
    if not user:
        raise HTTPException(status_code=404, detail="No account found for this email")
    if user.is_verified:
        raise HTTPException(status_code=400, detail="Email already verified — please sign in")

    now = datetime.now(timezone.utc)

    if not user.otp_code or not user.otp_expires_at:
        raise HTTPException(status_code=400, detail="No verification code found — request a new one")
    if now > user.otp_expires_at:
        raise HTTPException(status_code=400, detail="Code expired — request a new one")
    if user.otp_attempts >= OTP_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many incorrect attempts — request a new code")

    if hash_otp(body.otp.strip()) != user.otp_code:
        user.otp_attempts += 1
        await db.commit()
        remaining = OTP_MAX_ATTEMPTS - user.otp_attempts
        raise HTTPException(
            status_code=400,
            detail=f"Incorrect code — {remaining} attempt{'s' if remaining != 1 else ''} remaining",
        )

    # ✓ Valid — mark verified and clear OTP fields
    user.is_verified = True
    user.otp_code = None
    user.otp_expires_at = None
    user.otp_attempts = 0
    user.otp_last_sent_at = None
    # The signup form's step 2 already captured role + organization, so finish onboarding
    # here instead of routing through a redundant /onboarding page. Institution is
    # optional, so it's not required for the mark.
    if user.role and user.organization:
        user.onboarding_completed = True

    # Signup bonus + invite acceptance.
    # Direct signup → 250 one-time free credits to try AI before picking a plan.
    # Invite-link signup → no bonus (they'll use the owner's credits in shared
    # projects), but auto-accept the invitation so they land directly in the
    # project after this call instead of needing an extra click.
    accepted_invitation = None
    if body.invite_token:
        try:
            from app.services.collaboration import accept_invitation
            accepted_invitation = await accept_invitation(db, body.invite_token, str(user.id))
        except ValueError as e:
            # Invitation expired or invalid — proceed without it. Caller can
            # still sign in; they just won't auto-join the project. We log so
            # support can trace the dead link if the inviter follows up.
            logger.warning("Invite token rejected during verify-otp for %s: %r", body.email, e)

    if not user.signup_bonus_granted and not body.invite_token:
        from app.services.entitlements import signup_bonus_credits
        user.bonus_credits = signup_bonus_credits()
        user.signup_bonus_granted = True

    await db.commit()
    await db.refresh(user)

    # First-time signup just completed (this branch is unreachable once verified),
    # so send the one-off welcome email. Runs after the response is returned, so a
    # slow or failing send never delays or blocks signup.
    background_tasks.add_task(send_welcome_email, user.email, user.name)

    token = create_token(str(user.id))
    response: dict = {"token": token, "user": _user_dict(user)}
    if accepted_invitation is not None:
        # Frontend uses this to redirect to the project they were invited to.
        response["accepted_project_id"] = str(accepted_invitation.project_id)
    return response


class ResendOtpRequest(BaseModel):
    email: EmailStr


@router.post("/auth/resend-otp")
async def resend_otp(body: ResendOtpRequest, db: AsyncSession = Depends(get_db)):
    user = await get_user_by_email(db, body.email)
    if not user:
        raise HTTPException(status_code=404, detail="No account found for this email")
    if user.is_verified:
        raise HTTPException(status_code=400, detail="Email already verified")

    now = datetime.now(timezone.utc)
    if user.otp_last_sent_at:
        elapsed = (now - user.otp_last_sent_at).total_seconds()
        if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
            wait = int(OTP_RESEND_COOLDOWN_SECONDS - elapsed)
            raise HTTPException(status_code=429, detail=f"Please wait {wait}s before requesting a new code")

    otp = await set_otp(db, user)
    send_otp_email(body.email, otp, user.name)
    return {"message": "Verification code sent"}


# ─── Forgot / reset password (OTP-based) ─────────────────────────────────────

# Shared validation for the verify + reset steps. Returns the user on success or
# raises the same HTTP errors as /auth/verify-otp. Does NOT clear the OTP — the
# verify step is advisory and reset re-checks, so the code must survive both.
async def _validate_reset_otp(db: AsyncSession, email: str, otp: str) -> User:
    user = await get_user_by_email(db, email)
    if not user or not user.otp_code or not user.otp_expires_at:
        raise HTTPException(status_code=400, detail="Invalid or expired code — request a new one")

    now = datetime.now(timezone.utc)
    if now > user.otp_expires_at:
        raise HTTPException(status_code=400, detail="Code expired — request a new one")
    if user.otp_attempts >= OTP_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many incorrect attempts — request a new code")

    if hash_otp(otp.strip()) != user.otp_code:
        user.otp_attempts += 1
        await db.commit()
        remaining = OTP_MAX_ATTEMPTS - user.otp_attempts
        raise HTTPException(
            status_code=400,
            detail=f"Incorrect code — {remaining} attempt{'s' if remaining != 1 else ''} remaining",
        )
    return user


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


@router.post("/auth/forgot-password")
@limiter.limit(settings.rate_limit_signup)
async def forgot_password(request: Request, body: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)):
    # Generic response regardless of whether the account exists — don't leak which
    # emails are registered. Only actually send a code when we have a matching user
    # and the resend cooldown has elapsed.
    generic = {"message": "If an account exists, a reset code has been sent"}
    user = await get_user_by_email(db, body.email)
    if not user:
        return generic

    now = datetime.now(timezone.utc)
    if user.otp_last_sent_at:
        elapsed = (now - user.otp_last_sent_at).total_seconds()
        if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
            return generic

    otp = await set_otp(db, user)
    send_otp_email(body.email, otp, user.name, purpose="reset")
    return generic


class VerifyResetOtpRequest(BaseModel):
    email: EmailStr
    otp: str


@router.post("/auth/verify-reset-otp")
@limiter.limit(settings.rate_limit_verify_otp)
async def verify_reset_otp(request: Request, body: VerifyResetOtpRequest, db: AsyncSession = Depends(get_db)):
    # Validate the code without consuming it; the UI uses this to gate the
    # new-password screen behind a correct code. /auth/reset-password re-checks.
    await _validate_reset_otp(db, body.email, body.otp)
    return {"valid": True}


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    otp: str
    new_password: str


@router.post("/auth/reset-password")
@limiter.limit(settings.rate_limit_verify_otp)
async def reset_password(request: Request, body: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    user = await _validate_reset_otp(db, body.email, body.otp)

    # ✓ Valid code — set the new password, confirm the email (the emailed code
    # proves ownership), and clear the OTP so it can't be replayed.
    user.password = hash_password(body.new_password)
    user.is_verified = True
    user.otp_code = None
    user.otp_expires_at = None
    user.otp_attempts = 0
    user.otp_last_sent_at = None
    await db.commit()
    await db.refresh(user)

    token = create_token(str(user.id))
    return {"token": token, "user": _user_dict(user)}


# ─── Login ────────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/auth/login")
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await authenticate_user(db, body.email, body.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_verified:
        raise HTTPException(
            status_code=403,
            detail="Email not verified — check your inbox for the 6-digit code",
        )
    token = create_token(str(user.id))
    return {"token": token, "user": _user_dict(user)}


# ─── Google OAuth ─────────────────────────────────────────────────────────────

class GoogleAuthRequest(BaseModel):
    credential: str
    # Same purpose as VerifyOtpRequest.invite_token — if the user landed on the
    # signup screen from an `/invite?token=...` URL, pass it through so we can
    # accept the invitation server-side and skip the signup-bonus grant.
    invite_token: str | None = None


@router.post("/auth/google")
async def google_auth(body: GoogleAuthRequest, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    if not body.credential:
        raise HTTPException(status_code=400, detail="Missing credential")
    try:
        claims = verify_google_token(body.credential)
    except ValueError as e:
        sentry_sdk.capture_exception(e)
        print(f"[auth.google] Invalid Google token: {e!r}")
        raise HTTPException(status_code=401, detail="Invalid Google token")

    google_id: str = claims["sub"]
    email: str = claims.get("email", "")
    name: str | None = claims.get("name")

    if not email:
        raise HTTPException(status_code=400, detail="Google account has no email")

    # 3-path lookup: google_id → link existing email account → create new
    user = await get_user_by_google_id(db, google_id)
    is_new_account = False
    if not user:
        user = await get_user_by_email(db, email)
        if user:
            user.google_id = google_id
            user.is_verified = True  # linking confirms the email
            await db.commit()
            await db.refresh(user)
        else:
            user = await create_oauth_user(db, email=email, name=name, google_id=google_id)
            is_new_account = True

    # Same signup-bonus / invite acceptance flow as verify-otp. Idempotent via
    # `signup_bonus_granted` so re-running Google auth on an existing account
    # doesn't double-credit.
    accepted_invitation = None
    if body.invite_token:
        try:
            from app.services.collaboration import accept_invitation
            accepted_invitation = await accept_invitation(db, body.invite_token, str(user.id))
        except ValueError as e:
            logger.warning("Invite token rejected during google_auth for %s: %r", email, e)

    if is_new_account and not user.signup_bonus_granted and not body.invite_token:
        from app.services.entitlements import signup_bonus_credits
        user.bonus_credits = signup_bonus_credits()
        user.signup_bonus_granted = True
        await db.commit()
        await db.refresh(user)

    # Welcome only a genuinely new OAuth account — returning logins and existing
    # email accounts we just linked aren't new sign-ups. Dispatched after the
    # response so a slow or failing send never blocks the auth call.
    if is_new_account:
        background_tasks.add_task(send_welcome_email, user.email, user.name)

    token = create_token(str(user.id))
    response: dict = {"token": token, "user": _user_dict(user)}
    if accepted_invitation is not None:
        response["accepted_project_id"] = str(accepted_invitation.project_id)
    return response


# ─── Session ──────────────────────────────────────────────────────────────────

@router.get("/auth/me")
async def get_me(user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    db_user = await db.get(User, user["id"])
    if not db_user:
        return {"user": user}
    # Lazily downgrade if a paid period lapsed with no renewing subscription, so
    # the plan the frontend gates on is current (covers grace expiry + missed
    # cancellation webhooks).
    from app.services.payments import maybe_expire_paid_access
    if await maybe_expire_paid_access(db, db_user):
        await db.commit()
    # Compute the exact two-bucket spendable balance for the billing UI.
    from app.services.usage_tracker import _cycle_usage, _spendable_remaining, _EPOCH
    anchor = db_user.cycle_anchor or _EPOCH
    cycle_used = await _cycle_usage(db, str(db_user.id), anchor)
    remaining = _spendable_remaining(db_user.monthly_credit_grant, cycle_used, db_user.bonus_credits)
    payload = _user_dict(db_user, credits_remaining=remaining)
    # The user's LIVE Razorpay subscription, if any. The billing page uses this
    # to disable checkout only for the tier a mandate is actually paying for —
    # a plan granted by coupon/comp has no live subscription, so those users can
    # subscribe to any tier (including the one they're currently comped on).
    # "created" (abandoned checkout) and terminal/stale rows don't count.
    from app.models.subscription import Subscription
    sub = (await db.execute(
        select(Subscription).where(Subscription.user_id == db_user.id)
    )).scalar_one_or_none()
    payload["subscription"] = (
        {
            "plan_id": sub.plan_id,
            "status": sub.status,
            "billing_cycle": sub.billing_cycle,
            "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
        }
        if sub is not None and sub.status in ("authenticated", "active", "pending", "pending_cancel")
        else None
    )
    return {"user": payload}


# ─── Admin ────────────────────────────────────────────────────────────────────

class CreateUserRequest(BaseModel):
    email: str
    password: str
    name: str | None = None


@router.post("/auth/create-user")
async def admin_create_user(
    body: CreateUserRequest,
    admin: dict = Depends(get_admin_user),
    db: AsyncSession = Depends(get_db),
):
    user = await create_user(db, body.email, body.password, body.name)
    return {"user": _user_dict(user)}


# ─── Onboarding ──────────────────────────────────────────────────────────────

class OnboardingRequest(BaseModel):
    role: str = Field(min_length=1, max_length=50)
    organization: str = Field(min_length=1, max_length=255)
    institution: str | None = None
    # Optional here (unlike SignupRequest where it's required): /auth/onboarding is
    # shared by the signup org-step AND the settings profile editor. The signup UI
    # enforces "required" client-side; profile edits legitimately omit it.
    how_heard: HowHeard | None = None
    referral_detail: str | None = Field(default=None, max_length=255)


@router.post("/auth/onboarding")
async def complete_onboarding(
    body: OnboardingRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    db_user = await db.get(User, user["id"])
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")
    db_user.role = body.role
    db_user.organization = body.organization
    db_user.institution = body.institution
    # Only set on the signup/onboarding path (which sends how_heard). A settings
    # profile edit omits it — don't overwrite the captured value with None.
    if body.how_heard is not None:
        db_user.how_heard = body.how_heard
        db_user.referral_detail = body.referral_detail
    db_user.onboarding_completed = True
    await db.commit()
    await db.refresh(db_user)
    return {"user": _user_dict(db_user)}


# ─── First-run product tour ──────────────────────────────────────────────────

@router.post("/auth/tour-seen")
async def mark_tour_seen(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Mark the first-run dashboard tour as seen for the current user.

    Called once when the user dismisses or completes the tour. Same pattern as
    the has_reviewed flag toggle in usage.py.
    """
    db_user = await db.get(User, user["id"])
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")
    db_user.has_seen_tour = True
    await db.commit()
    await db.refresh(db_user)
    return {"user": _user_dict(db_user)}
