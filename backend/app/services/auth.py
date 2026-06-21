from datetime import datetime, timedelta, timezone
import hashlib
import logging
import random
import string

import bcrypt
from jose import jwt, JWTError
from google.oauth2 import id_token
from google.auth.transport import requests as google_requests
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.user import User

logger = logging.getLogger(__name__)

OTP_EXPIRY_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 60


def generate_otp() -> str:
    return "".join(random.choices(string.digits, k=6))


def hash_otp(otp: str) -> str:
    return hashlib.sha256(otp.encode()).hexdigest()


def send_otp_email(email: str, otp: str, name: str | None = None, purpose: str = "signup") -> None:
    if not settings.resend_api_key:
        logger.warning("RESEND_API_KEY not set — OTP email not sent (otp=%s)", otp)
        return
    try:
        import resend
        resend.api_key = settings.resend_api_key
        display = name or email.split("@")[0]
        if purpose == "reset":
            subject = "Reset your password"
            heading = f"Hi {display} — reset your password"
            intro = f"Use the code below to reset your password. It expires in {OTP_EXPIRY_MINUTES} minutes."
        else:
            subject = "Your verification code"
            heading = f"Hi {display} — verify your email"
            intro = f"Use the code below to complete sign-up. It expires in {OTP_EXPIRY_MINUTES} minutes."
        resend.Emails.send({
            "from": "noreply@thesailab.com",
            "to": email,
            "subject": subject,
            "html": f"""<!DOCTYPE html>
<html>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f8f8f8;margin:0;padding:40px 20px;">
  <div style="max-width:480px;margin:0 auto;background:#fff;border-radius:12px;padding:40px;box-shadow:0 2px 8px rgba(0,0,0,0.08);">
    <h1 style="font-size:22px;color:#111;margin:0 0 8px;">{heading}</h1>
    <p style="color:#666;font-size:14px;margin:0 0 28px;">{intro}</p>
    <div style="background:#f3f0ff;border:2px solid #7c3aed;border-radius:10px;padding:24px;text-align:center;letter-spacing:14px;font-size:40px;font-weight:700;font-family:monospace;color:#5b21b6;">
      {otp}
    </div>
    <p style="color:#999;font-size:12px;line-height:1.6;margin:28px 0 0;padding-top:20px;border-top:1px solid #eee;">
      Built by Krishna Yadav — a researcher with 11 peer-reviewed papers (AAAI, INFOCOM, Computer &amp; Security)
      and 550+ citations. Sagitra is the tool I wish I&rsquo;d had while writing them. Reply to this email
      anytime — I read every message.<br>
      <a href="https://scholar.google.com/citations?user=y6-LtiIAAAAJ&amp;hl=en" style="color:#5b21b6;text-decoration:none;">Google Scholar</a>
      &nbsp;·&nbsp;
      <a href="https://www.linkedin.com/in/krishna-yadav-434324192/" style="color:#5b21b6;text-decoration:none;">LinkedIn</a>
    </p>
    <p style="color:#aaa;font-size:12px;margin:16px 0 0;text-align:center;">
      If you didn&rsquo;t create an account, you can ignore this email.
    </p>
  </div>
</body>
</html>""",
        })
    except Exception as exc:
        logger.error("Failed to send OTP email to %s: %s", email, exc)


def send_welcome_email(email: str, name: str | None = None) -> None:
    """Send a one-time welcome email once a user has completed sign-up.

    Fire-and-forget: any failure is logged but never raised, so a flaky send
    can't break the signup/verify response. No-op (logs a warning) when
    RESEND_API_KEY is unset — mirrors send_otp_email.
    """
    if not settings.resend_api_key:
        logger.warning("RESEND_API_KEY not set — welcome email not sent to %s", email)
        return
    try:
        import resend
        resend.api_key = settings.resend_api_key
        display = name or email.split("@")[0]
        dashboard_url = f"{settings.app_url}/dashboard"
        resend.Emails.send({
            "from": "Sagitra <noreply@thesailab.com>",
            "to": email,
            "subject": "Welcome to Sagitra 🎉",
            "html": f"""<!DOCTYPE html>
<html>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f8f8f8;margin:0;padding:40px 20px;">
  <div style="max-width:520px;margin:0 auto;background:#fff;border-radius:12px;padding:40px;box-shadow:0 2px 8px rgba(0,0,0,0.08);">
    <h1 style="font-size:24px;color:#111;margin:0 0 12px;">Welcome to Sagitra, {display} 👋</h1>
    <p style="color:#555;font-size:15px;line-height:1.6;margin:0 0 24px;">
      You're all set. Sagitra is your AI research workspace — discover papers, draft
      publication-ready LaTeX, and get a venue-calibrated review, all in one place.
    </p>
    <p style="color:#444;font-size:14px;line-height:1.6;margin:0 0 10px;">
      <strong style="color:#111;">🔍 Research</strong> — ask any question and index hundreds of papers into one shared library.
    </p>
    <p style="color:#444;font-size:14px;line-height:1.6;margin:0 0 10px;">
      <strong style="color:#111;">✍️ Writing</strong> — draft LaTeX with citations baked in and review every AI edit as a clean diff.
    </p>
    <p style="color:#444;font-size:14px;line-height:1.6;margin:0 0 28px;">
      <strong style="color:#111;">🧪 Review</strong> — four specialist agents grade your draft before the reviewers do.
    </p>
    <a href="{dashboard_url}" style="display:inline-block;background:#5b21b6;color:#fff;text-decoration:none;font-size:15px;font-weight:600;padding:13px 26px;border-radius:10px;">
      Open your workspace →
    </a>
    <p style="color:#777;font-size:13px;margin:18px 0 0;">Your first paper is on us — no card required.</p>
    <p style="color:#999;font-size:12px;line-height:1.6;margin:28px 0 0;padding-top:20px;border-top:1px solid #eee;">
      Built by Krishna Yadav — a researcher with 11 peer-reviewed papers (AAAI, INFOCOM, Computer &amp; Security)
      and 550+ citations. Sagitra is the tool I wish I&rsquo;d had while writing them. Reply to this email
      anytime — I read every message.<br>
      <a href="https://scholar.google.com/citations?user=y6-LtiIAAAAJ&amp;hl=en" style="color:#5b21b6;text-decoration:none;">Google Scholar</a>
      &nbsp;·&nbsp;
      <a href="https://www.linkedin.com/in/krishna-yadav-434324192/" style="color:#5b21b6;text-decoration:none;">LinkedIn</a>
    </p>
  </div>
</body>
</html>""",
        })
    except Exception as exc:
        logger.error("Failed to send welcome email to %s: %s", email, exc)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_token(user_id: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=settings.jwt_expire_hours)
    payload = {"sub": user_id, "exp": expire}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> dict | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        return payload
    except JWTError:
        return None


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


async def get_user_by_id(db: AsyncSession, user_id: str) -> User | None:
    result = await db.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()


async def create_user(db: AsyncSession, email: str, password: str, name: str | None = None, is_admin: bool = False) -> User:
    """Create a pre-verified user (admin-created or seed accounts)."""
    user = User(
        email=email,
        password=hash_password(password),
        name=name,
        is_admin=is_admin,
        is_verified=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def create_unverified_user(db: AsyncSession, email: str, password: str, name: str | None = None) -> User:
    """Create a user pending email OTP verification."""
    user = User(
        email=email,
        password=hash_password(password),
        name=name,
        is_verified=False,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def set_otp(db: AsyncSession, user: User) -> str:
    """Generate a fresh OTP, store its hash, and return the plaintext code."""
    otp = generate_otp()
    user.otp_code = hash_otp(otp)
    user.otp_expires_at = datetime.now(timezone.utc) + timedelta(minutes=OTP_EXPIRY_MINUTES)
    user.otp_attempts = 0
    user.otp_last_sent_at = datetime.now(timezone.utc)
    await db.commit()
    return otp


async def authenticate_user(db: AsyncSession, email: str, password: str) -> User | None:
    user = await get_user_by_email(db, email)
    if not user or not user.password:
        return None
    if not verify_password(password, user.password):
        return None
    return user


async def get_user_by_google_id(db: AsyncSession, google_id: str) -> User | None:
    result = await db.execute(select(User).where(User.google_id == google_id))
    return result.scalar_one_or_none()


async def create_oauth_user(db: AsyncSession, email: str, name: str | None, google_id: str) -> User:
    # OAuth users are auto-verified — Google already confirmed their email.
    user = User(email=email, password=None, name=name, google_id=google_id, is_admin=False, is_verified=True)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


def verify_google_token(credential: str) -> dict:
    """Verify a Google ID token and return its claims. Raises ValueError on failure."""
    return id_token.verify_oauth2_token(
        credential,
        google_requests.Request(),
        settings.google_client_id,
    )


# NOTE: `ensure_admin_exists` was deliberately removed (audit C5). The old
# implementation auto-provisioned an admin user with whatever credentials
# happened to be in settings.admin_email / settings.admin_password, which
# defaulted to the public-known `admin@example.com` / `admin123`. A forgotten
# env override meant any deployment shipped with a known-good admin login.
#
# To create an admin user now, run the one-shot bootstrap script:
#   python -m scripts.bootstrap_admin --email you@example.com
# It prompts for a strong password interactively and refuses to run if a user
# with that email already exists.
