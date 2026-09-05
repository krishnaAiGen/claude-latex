"""Public workshop registration + Razorpay checkout.

No authentication anywhere in this router — the form is a shareable link and
attendees don't need a Sagitra account. Identity is (email, attendee code).

Flow:

1. GET  /api/workshops/{code}            — form config + the live price table.
2. POST /api/workshops/{code}/register   — validates the group, prices it
   SERVER-SIDE, writes a `pending` registration + participants, creates a
   Razorpay order on the WORKSHOP merchant account, returns the checkout params.
3. POST /api/workshops/verify-payment    — checkout callback. Verifies the HMAC,
   confirms the registration, returns each attendee's code.
4. POST /api/workshops/webhook           — Razorpay → us. Safety net for the
   customer who closes the tab right after paying. Same state machine, so
   receiving both is fine (idempotent).

The workshop account is a DIFFERENT Razorpay account from the subscription one
(different bank account), configured via RAZORPAY_WORKSHOP_*. There is no
fallback to the main keys — money must not silently land in the wrong account.
"""

import logging
import secrets

import sentry_sdk
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.rate_limit import limiter
from app.models.workshop import (
    Workshop,
    WorkshopBatch,
    WorkshopParticipant,
    WorkshopRegistration,
)
from app.services.email_workshop import send_registration_emails
from app.services.razorpay_client import (
    create_order,
    verify_checkout_signature,
    verify_webhook_signature,
)
from app.services.workshops import (
    apply_workshop_payment_success,
    batch_is_closed,
    batch_table,
    mark_workshop_payment_failed,
    price_table,
    resolve_open_batch,
    resolve_pricing,
)
from app.utils.net import client_ip

logger = logging.getLogger(__name__)
router = APIRouter()

_ROLES = {"undergraduate", "masters", "phd", "other"}


# ─── Schemas ──────────────────────────────────────────────────────────────────


class ParticipantInput(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    university: str = Field(min_length=1, max_length=255)
    whatsapp: str = Field(min_length=6, max_length=32)
    role: str = Field(min_length=1, max_length=32)
    # Optional questions.
    preferred_topic: str | None = Field(default=None, max_length=255)
    role_other: str | None = Field(default=None, max_length=120)
    challenge: str | None = Field(default=None, max_length=2000)
    # "Why do you want personal mentorship?" — optional, capped at 500 chars to
    # match the counter the form shows.
    mentorship_reason: str | None = Field(default=None, max_length=500)

    @field_validator("role")
    @classmethod
    def _known_role(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in _ROLES:
            raise ValueError(f"role must be one of {sorted(_ROLES)}")
        return v

    @field_validator("whatsapp")
    @classmethod
    def _plausible_number(cls, v: str) -> str:
        v = v.strip()
        digits = sum(c.isdigit() for c in v)
        # Deliberately loose — enough to reject junk, permissive enough for the
        # many ways people write an international number.
        if digits < 7 or digits > 15:
            raise ValueError("Enter a valid WhatsApp number with country code")
        return v


class RegisterRequest(BaseModel):
    seats: int = Field(ge=1, le=3)
    participants: list[ParticipantInput] = Field(min_length=1, max_length=3)
    # Which batch the group is joining. The server re-resolves the open batch
    # and rejects a mismatch, so this is a concurrency check ("is the batch I
    # was shown still the open one?"), never the authority on which batch it is.
    batch_id: str | None = Field(default=None, max_length=64)
    # Attribution from ?src= on the inbound link (banner, whatsapp, …).
    source: str | None = Field(default=None, max_length=32)


class RegisterResponse(BaseModel):
    registration_id: str
    order_id: str
    key_id: str
    amount: int          # total, smallest currency unit
    unit_amount: int     # per seat
    currency: str
    price_tier: str
    seats: int
    workshop_title: str
    # Echo the batch the server actually assigned, so the checkout summary can
    # name the dates the customer is paying for.
    batch_label: str | None = None
    batch_dates: str | None = None


class VerifyRequest(BaseModel):
    razorpay_order_id: str = Field(min_length=1)
    razorpay_payment_id: str = Field(min_length=1)
    razorpay_signature: str = Field(min_length=1)


class AttendeeCode(BaseModel):
    name: str
    email: str
    code: str


class VerifyResponse(BaseModel):
    status: str
    order_id: str
    workshop_title: str
    seats: int
    attendees: list[AttendeeCode]
    batch_label: str | None = None
    batch_dates: str | None = None


class PriceRow(BaseModel):
    seats: int
    tier: str
    unit_amount: int
    total_amount: int


class BatchRow(BaseModel):
    id: str
    position: int
    label: str
    # full | open | locked | closed — only `open` is selectable. All are shown
    # so the visitor can see the whole schedule and where the queue has reached.
    # `closed` = the batch's start date is within the pre-start buffer (or past).
    status: str
    capacity: int | None          # None = uncapped (the final batch)
    seats_remaining: int | None   # None = uncapped
    starts_on: str | None
    ends_on: str | None


class WorkshopResponse(BaseModel):
    code: str
    title: str
    subtitle: str | None
    status: str
    currency: str
    symbol: str
    form_version: int
    max_seats_per_registration: int
    starts_at: str | None
    prices: list[PriceRow]
    early_seats_remaining: int
    early_bird_seat_limit: int
    batches: list[BatchRow]


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _require_workshop_razorpay() -> tuple[str, str]:
    key_id = settings.razorpay_workshop_key_id
    key_secret = settings.razorpay_workshop_key_secret
    if not key_id or not key_secret:
        logger.error(
            "Workshop Razorpay credentials missing — set RAZORPAY_WORKSHOP_KEY_ID "
            "and RAZORPAY_WORKSHOP_KEY_SECRET in .env"
        )
        raise HTTPException(status_code=500, detail="Payment provider not configured")
    return key_id, key_secret


async def _load_workshop(db: AsyncSession, code: str) -> Workshop:
    workshop = (await db.execute(
        select(Workshop).where(Workshop.code == code)
    )).scalar_one_or_none()
    if workshop is None or workshop.status == "draft":
        # Draft workshops are invisible to the public, same as missing.
        raise HTTPException(status_code=404, detail="Workshop not found")
    return workshop


def _symbol(currency: str) -> str:
    return "₹" if currency == "INR" else "$"


# Sessions run 2–3 PM IST on every batch day. Shown wherever batch dates are
# (summary, confirmation, emails); the frontend picker repeats it, so keep the
# two in sync (BATCH_TIME in frontend/src/app/workshop/[code]/page.tsx).
BATCH_TIME = "2–3 PM IST"


def _batch_dates(batch) -> str | None:
    """"1–3 September 2026, 2–3 PM IST" / "13 September – 2 October 2026, …".
    Collapses the month and year when both ends share them, the common case."""
    if batch is None or batch.starts_on is None:
        return None
    start, end = batch.starts_on, batch.ends_on
    if end is None or end == start:
        dates = start.strftime("%-d %B %Y")
    elif (start.year, start.month) == (end.year, end.month):
        dates = f"{start.strftime('%-d')}–{end.strftime('%-d %B %Y')}"
    elif start.year == end.year:
        dates = f"{start.strftime('%-d %B')} – {end.strftime('%-d %B %Y')}"
    else:
        dates = f"{start.strftime('%-d %B %Y')} – {end.strftime('%-d %B %Y')}"
    return f"{dates}, {BATCH_TIME}"


def _is_ours(entity: dict) -> bool:
    """True if this Razorpay payment belongs to a workshop order of ours.

    Razorpay delivers every event on an account to every webhook URL registered
    on it, so if this account also sells something else, those payments land
    here too. `notes.workshop_code` is stamped by create-order (see register),
    which makes it a reliable, forgery-proof marker: the notes come back from
    Razorpay inside a signature-verified payload, not from the caller.

    Deliberately does NOT hit the database — an unknown order_id is ambiguous
    (someone else's payment vs. our own webhook racing the create-order commit)
    and those two need opposite handling.
    """
    notes = entity.get("notes") or {}
    return bool(isinstance(notes, dict) and notes.get("workshop_code"))


def _attendee_payload(participants: list[WorkshopParticipant]) -> list[dict]:
    return [
        {
            "name": p.name,
            "email": p.email,
            "university": p.university,
            "role": p.role,
            "code": p.code,
        }
        for p in participants
    ]


# ─── Endpoints ────────────────────────────────────────────────────────────────


@router.get("/workshops/{code}", response_model=WorkshopResponse)
async def get_workshop(code: str, db: AsyncSession = Depends(get_db)) -> WorkshopResponse:
    """Public form/banner config. Prices come from the DB row at the CURRENT
    tier, so repricing or closing a workshop needs no deploy."""
    workshop = await _load_workshop(db, code)
    return WorkshopResponse(
        code=workshop.code,
        title=workshop.title,
        subtitle=workshop.subtitle,
        status=workshop.status,
        currency=workshop.currency,
        symbol=_symbol(workshop.currency),
        form_version=workshop.form_version,
        max_seats_per_registration=workshop.max_seats_per_registration,
        starts_at=workshop.starts_at.isoformat() if workshop.starts_at else None,
        prices=[PriceRow(**row) for row in price_table(workshop)],
        early_seats_remaining=workshop.early_seats_remaining,
        early_bird_seat_limit=workshop.early_bird_seat_limit,
        batches=[BatchRow(**row) for row in batch_table(workshop)],
    )


@router.post("/workshops/{code}/register", response_model=RegisterResponse)
@limiter.limit(settings.rate_limit_workshop_register)
async def register(
    code: str,
    body: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RegisterResponse:
    key_id, key_secret = _require_workshop_razorpay()
    workshop = await _load_workshop(db, code)

    if workshop.status != "open":
        raise HTTPException(status_code=409, detail="Registration for this workshop is closed")

    if len(body.participants) != body.seats:
        raise HTTPException(
            status_code=400,
            detail=f"Provide details for all {body.seats} participant(s)",
        )
    if body.seats > workshop.max_seats_per_registration:
        raise HTTPException(
            status_code=400,
            detail=f"At most {workshop.max_seats_per_registration} people per registration",
        )

    emails = [p.email.lower().strip() for p in body.participants]
    if len(set(emails)) != len(emails):
        raise HTTPException(status_code=400, detail="Each participant needs a different email")

    # Already paid for this workshop? Block the duplicate rather than take money
    # twice. Pending rows are ignored — abandoned checkouts must not lock anyone out.
    already = (await db.execute(
        select(WorkshopParticipant.email)
        .join(WorkshopRegistration, WorkshopParticipant.registration_id == WorkshopRegistration.id)
        .where(WorkshopParticipant.workshop_id == workshop.id)
        .where(func.lower(WorkshopParticipant.email).in_(emails))
        .where(WorkshopRegistration.status == "paid")
    )).scalars().first()
    if already:
        raise HTTPException(
            status_code=409,
            detail=f"{already} is already registered for this workshop",
        )

    # Which batch this group joins is decided HERE, not by the client — the
    # client's `batch_id` is only checked for staleness. Without that check, a
    # form left open while the batch filled would silently register the group
    # into a closed batch.
    open_batch = resolve_open_batch(workshop)
    if workshop.batches and open_batch is None:
        if all(batch_is_closed(b) or b.is_full for b in workshop.batches) and any(
            batch_is_closed(b) for b in workshop.batches
        ):
            # The final batch's start date drew within the buffer — the natural
            # end of registration, not an error.
            raise HTTPException(
                status_code=409,
                detail="Registration for this workshop has closed.",
            )
        # Every batch is capped and full — a misconfiguration, since the last
        # batch is meant to be uncapped.
        logger.error("workshop %s has no open batch — all batches are full", workshop.code)
        raise HTTPException(status_code=409, detail="All batches are full")
    if open_batch is not None and body.batch_id and body.batch_id != str(open_batch.id):
        raise HTTPException(
            status_code=409,
            detail=f"That batch is no longer available. {open_batch.label} is now open — please review and resubmit.",
        )

    # SECURITY: the price comes from the workshop row and the CURRENT tier. The
    # client sends only a seat count — never an amount.
    try:
        pricing = resolve_pricing(workshop, body.seats)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    lead = body.participants[0]
    reg = WorkshopRegistration(
        workshop_id=workshop.id,
        batch_id=open_batch.id if open_batch is not None else None,
        form_version=workshop.form_version,
        contact_name=lead.name.strip(),
        contact_email=emails[0],
        contact_phone=lead.whatsapp.strip(),
        seats=body.seats,
        price_tier=pricing.tier,
        unit_amount=pricing.unit_amount,
        total_amount=pricing.total_amount,
        currency=pricing.currency,
        status="pending",
        source=(body.source or "").strip() or None,
        client_ip=client_ip(request),
    )
    db.add(reg)
    await db.flush()   # need reg.id for the participant rows

    for i, p in enumerate(body.participants, start=1):
        db.add(WorkshopParticipant(
            registration_id=reg.id,
            workshop_id=workshop.id,
            position=i,
            name=p.name.strip(),
            email=emails[i - 1],
            university=p.university.strip(),
            preferred_topic=(p.preferred_topic or "").strip() or None,
            whatsapp=p.whatsapp.strip(),
            role=p.role,
            role_other=(p.role_other or "").strip() or None,
            challenge=(p.challenge or "").strip() or None,
            mentorship_reason=(p.mentorship_reason or "").strip() or None,
        ))

    receipt = f"ws_{workshop.code[:10]}_{secrets.token_hex(6)}"
    order_id = await create_order(
        amount=pricing.total_amount,
        currency=pricing.currency,
        receipt=receipt,
        notes={
            "workshop_code": workshop.code,
            "registration_id": str(reg.id),
            "seats": str(body.seats),
            "price_tier": pricing.tier,
            "contact_email": emails[0],
        },
        key_id=key_id,
        key_secret=key_secret,
    )
    reg.razorpay_order_id = order_id

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        logger.exception("Duplicate workshop registration row for order %s", order_id)
        raise HTTPException(status_code=500, detail="Could not save your registration")

    logger.info(
        "workshop.order workshop=%s order=%s seats=%d tier=%s amount=%d src=%s",
        workshop.code, order_id, body.seats, pricing.tier, pricing.total_amount, reg.source,
    )

    return RegisterResponse(
        registration_id=str(reg.id),
        order_id=order_id,
        key_id=key_id,
        amount=pricing.total_amount,
        unit_amount=pricing.unit_amount,
        currency=pricing.currency,
        price_tier=pricing.tier,
        seats=body.seats,
        workshop_title=workshop.title,
        batch_label=open_batch.label if open_batch else None,
        batch_dates=_batch_dates(open_batch),
    )


@router.post("/workshops/verify-payment", response_model=VerifyResponse)
async def verify_payment(
    body: VerifyRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> VerifyResponse:
    """Checkout callback. The signature is the ONLY authority here — this route
    is unauthenticated, so a caller who can't produce a valid Razorpay HMAC over
    (order_id|payment_id) cannot confirm anything."""
    _, key_secret = _require_workshop_razorpay()

    if not verify_checkout_signature(
        body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature, key_secret
    ):
        logger.warning(
            "Workshop signature mismatch order=%s payment=%s",
            body.razorpay_order_id, body.razorpay_payment_id,
        )
        raise HTTPException(status_code=400, detail="Invalid payment signature")

    try:
        reg, confirmed_now = await apply_workshop_payment_success(
            db,
            razorpay_order_id=body.razorpay_order_id,
            razorpay_payment_id=body.razorpay_payment_id,
            razorpay_signature=body.razorpay_signature,
        )
    except ValueError as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=400, detail=str(e))

    workshop = await db.get(Workshop, reg.workshop_id)
    participants = (await db.execute(
        select(WorkshopParticipant)
        .where(WorkshopParticipant.registration_id == reg.id)
        .order_by(WorkshopParticipant.position)
    )).scalars().all()
    attendees = _attendee_payload(list(participants))
    seats_sold = workshop.seats_sold if workshop else 0
    title = workshop.title if workshop else "Workshop"
    # The batch dates are what the attendee actually shows up for, so they beat
    # the workshop-level starts_at in the confirmation email.
    batch = await db.get(WorkshopBatch, reg.batch_id) if reg.batch_id else None
    batch_dates = _batch_dates(batch)
    when = batch_dates or (
        workshop.starts_at.strftime("%A, %d %B %Y") if workshop and workshop.starts_at else None
    )
    w_code = workshop.code if workshop else ""

    await db.commit()

    # Only the call that actually performed the transition mails anyone, so a
    # webhook arriving after this doesn't send a second copy.
    if confirmed_now:
        background_tasks.add_task(
            send_registration_emails,
            workshop_title=title,
            workshop_code=w_code,
            when=when,
            seats=reg.seats,
            total_amount=reg.total_amount,
            currency=reg.currency,
            price_tier=reg.price_tier,
            seats_sold=seats_sold,
            contact_email=reg.contact_email,
            participants=attendees,
        )

    return VerifyResponse(
        status="paid",
        order_id=body.razorpay_order_id,
        workshop_title=title,
        batch_label=batch.label if batch else None,
        batch_dates=batch_dates,
        seats=reg.seats,
        attendees=[
            AttendeeCode(name=a["name"], email=a["email"], code=a["code"])
            for a in attendees if a.get("code")
        ],
    )


@router.post("/workshops/webhook")
async def webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Razorpay → us. Safety net when the customer closes the tab mid-redirect.

    Dashboard setup (workshop account): Settings → Webhooks → Add new webhook,
    URL https://<host>/api/workshops/webhook, secret = RAZORPAY_WORKSHOP_WEBHOOK_
    SECRET, active events payment.captured + payment.failed.

    Razorpay webhooks are ACCOUNT-wide, not per-order: every URL registered on an
    account receives every event on it. So if this account also sells something
    else (another site, another product), that traffic arrives here too. We
    identify our own payments by the `workshop_code` note stamped at order
    creation and quietly ignore everything else — see _is_ours below.
    """
    webhook_secret = settings.razorpay_workshop_webhook_secret
    if not webhook_secret:
        # Refuse rather than trust unverified events — a 503 makes Razorpay retry
        # once the secret is configured.
        logger.error("RAZORPAY_WORKSHOP_WEBHOOK_SECRET not set — refusing webhook")
        raise HTTPException(status_code=503, detail="Webhook not configured")

    raw = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not signature or not verify_webhook_signature(raw, signature, webhook_secret):
        logger.warning("Workshop webhook signature verification failed")
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    payload = await request.json()
    event = payload.get("event")
    entity = (
        payload.get("payload", {}).get("payment", {}).get("entity", {})
    )
    order_id = entity.get("order_id")
    payment_id = entity.get("id")

    if not order_id:
        # Not an order-backed payment event we care about (subscription events,
        # etc.). 200 so Razorpay stops retrying.
        return {"status": "ignored", "event": event}

    if not _is_ours(entity):
        # Another product on the same Razorpay account. Not an error, and NOT a
        # retry candidate — 200 so Razorpay stops delivering it. Without this,
        # every unrelated payment on the account would 400 here and be retried
        # for hours.
        return {"status": "ignored", "reason": "not a workshop order", "event": event}

    if event == "payment.captured":
        try:
            reg, confirmed_now = await apply_workshop_payment_success(
                db,
                razorpay_order_id=order_id,
                razorpay_payment_id=payment_id,
                razorpay_signature=None,
            )
        except ValueError as e:
            # Unknown order — possibly racing create-order's commit. 400 makes
            # Razorpay retry; silently 200-ing would lose the registration.
            sentry_sdk.capture_exception(e)
            logger.warning("Workshop webhook for unknown order %s", order_id)
            raise HTTPException(status_code=400, detail="Unknown order")

        workshop = await db.get(Workshop, reg.workshop_id)
        participants = (await db.execute(
            select(WorkshopParticipant)
            .where(WorkshopParticipant.registration_id == reg.id)
            .order_by(WorkshopParticipant.position)
        )).scalars().all()
        attendees = _attendee_payload(list(participants))
        title = workshop.title if workshop else "Workshop"
        batch = await db.get(WorkshopBatch, reg.batch_id) if reg.batch_id else None
        when = _batch_dates(batch) or (
            workshop.starts_at.strftime("%A, %d %B %Y") if workshop and workshop.starts_at else None
        )
        w_code = workshop.code if workshop else ""
        seats_sold = workshop.seats_sold if workshop else 0

        await db.commit()

        if confirmed_now:
            background_tasks.add_task(
                send_registration_emails,
                workshop_title=title,
                workshop_code=w_code,
                when=when,
                seats=reg.seats,
                total_amount=reg.total_amount,
                currency=reg.currency,
                price_tier=reg.price_tier,
                seats_sold=seats_sold,
                contact_email=reg.contact_email,
                participants=attendees,
            )
        return {"status": "ok", "confirmed_now": confirmed_now}

    if event == "payment.failed":
        await mark_workshop_payment_failed(
            db, razorpay_order_id=order_id, razorpay_payment_id=payment_id
        )
        await db.commit()
        return {"status": "ok"}

    return {"status": "ignored", "event": event}


# ─── View submitted applications ─────────────────────────────────────────────
# Public, like the rest of this router. Note this returns applicant PII
# (names, emails, phone numbers) to anyone who knows the workshop code.


class AdminParticipantRow(BaseModel):
    id: str
    position: int
    name: str
    email: str
    university: str
    preferred_topic: str | None
    whatsapp: str
    role: str
    role_other: str | None
    challenge: str | None
    mentorship_reason: str | None
    code: str | None
    answers: dict | None


class AdminRegistrationRow(BaseModel):
    id: str
    status: str                    # pending | paid | failed
    seats: int
    contact_name: str
    contact_email: str
    contact_phone: str
    batch_label: str | None
    price_tier: str
    unit_amount: int
    total_amount: int
    currency: str
    symbol: str
    source: str | None
    created_at: str
    paid_at: str | None
    participants: list[AdminParticipantRow]


class AdminRegistrationList(BaseModel):
    workshop_code: str
    workshop_title: str
    total: int
    status_counts: dict[str, int]
    registrations: list[AdminRegistrationRow]


@router.get("/workshops/{code}/registrations", response_model=AdminRegistrationList)
async def list_registrations(
    code: str,
    status: str | None = None,
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> AdminRegistrationList:
    """Every registration for a workshop, participants (= the submitted form)
    inline. Unlike the public loader, drafts are visible here."""
    workshop = (await db.execute(
        select(Workshop).where(Workshop.code == code)
    )).scalar_one_or_none()
    if workshop is None:
        raise HTTPException(status_code=404, detail="Workshop not found")

    counts_q = (
        select(WorkshopRegistration.status, func.count())
        .where(WorkshopRegistration.workshop_id == workshop.id)
        .group_by(WorkshopRegistration.status)
    )
    status_counts = {row[0]: row[1] for row in (await db.execute(counts_q)).all()}

    regs_q = (
        select(WorkshopRegistration)
        .where(WorkshopRegistration.workshop_id == workshop.id)
        .order_by(WorkshopRegistration.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    if status:
        regs_q = regs_q.where(WorkshopRegistration.status == status)
    regs = (await db.execute(regs_q)).scalars().all()

    batch_labels = {b.id: b.label for b in workshop.batches}
    return AdminRegistrationList(
        workshop_code=workshop.code,
        workshop_title=workshop.title,
        total=sum(status_counts.values()),
        status_counts=status_counts,
        registrations=[
            AdminRegistrationRow(
                id=str(r.id),
                status=r.status,
                seats=r.seats,
                contact_name=r.contact_name,
                contact_email=r.contact_email,
                contact_phone=r.contact_phone,
                batch_label=batch_labels.get(r.batch_id),
                price_tier=r.price_tier,
                unit_amount=r.unit_amount,
                total_amount=r.total_amount,
                currency=r.currency,
                symbol=_symbol(r.currency),
                source=r.source,
                created_at=r.created_at.isoformat(),
                paid_at=r.paid_at.isoformat() if r.paid_at else None,
                participants=[
                    AdminParticipantRow(
                        id=str(p.id),
                        position=p.position,
                        name=p.name,
                        email=p.email,
                        university=p.university,
                        preferred_topic=p.preferred_topic,
                        whatsapp=p.whatsapp,
                        role=p.role,
                        role_other=p.role_other,
                        challenge=p.challenge,
                        mentorship_reason=p.mentorship_reason,
                        code=p.code,
                        answers=p.answers,
                    )
                    for p in r.participants
                ],
            )
            for r in regs
        ],
    )
