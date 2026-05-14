from datetime import datetime, timezone

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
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
    send_otp_email,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_COOLDOWN_SECONDS,
)
from app.middleware.auth import get_current_user, get_admin_user
from app.models.user import User


def _user_dict(user) -> dict:
    """Standard user response dict."""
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
    }

router = APIRouter()


# ─── Sign-up with email OTP verification ─────────────────────────────────────

class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None
    organization: str = Field(min_length=1, max_length=255)
    role: str = Field(min_length=1, max_length=50)
    institution: str | None = Field(default=None, max_length=255)


@router.post("/auth/signup")
async def signup(body: SignupRequest, db: AsyncSession = Depends(get_db)):
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    existing = await get_user_by_email(db, body.email)
    if existing:
        if existing.is_verified:
            raise HTTPException(status_code=409, detail="An account with this email already exists")
        # Unverified account exists — resend OTP (treat as resend flow)
        otp = await set_otp(db, existing)
        send_otp_email(body.email, otp, existing.name)
        return {"message": "Verification code resent", "email": body.email}

    user = await create_unverified_user(db, body.email, body.password, body.name)
    user.organization = body.organization
    user.role = body.role
    if body.institution:
        user.institution = body.institution
    # set_otp() below commits in the same transaction, so the profile fields land too.
    otp = await set_otp(db, user)
    send_otp_email(body.email, otp, body.name)
    return {"message": "Verification code sent", "email": body.email}


class VerifyOtpRequest(BaseModel):
    email: EmailStr
    otp: str


@router.post("/auth/verify-otp")
async def verify_otp(body: VerifyOtpRequest, db: AsyncSession = Depends(get_db)):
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
    await db.commit()
    await db.refresh(user)

    token = create_token(str(user.id))
    return {"token": token, "user": _user_dict(user)}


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


@router.post("/auth/google")
async def google_auth(body: GoogleAuthRequest, db: AsyncSession = Depends(get_db)):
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
    if not user:
        user = await get_user_by_email(db, email)
        if user:
            user.google_id = google_id
            user.is_verified = True  # linking confirms the email
            await db.commit()
            await db.refresh(user)
        else:
            user = await create_oauth_user(db, email=email, name=name, google_id=google_id)

    token = create_token(str(user.id))
    return {"token": token, "user": _user_dict(user)}


# ─── Session ──────────────────────────────────────────────────────────────────

@router.get("/auth/me")
async def get_me(user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    db_user = await db.get(User, user["id"])
    if not db_user:
        return {"user": user}
    return {"user": _user_dict(db_user)}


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
