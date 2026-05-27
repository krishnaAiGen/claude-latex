"""Razorpay Standard Checkout — production-ready.

Three endpoints:

- POST /api/payments/create-order — authenticated. Client supplies plan_id +
  billing_cycle. Server looks up the price from a hard-coded map; client
  cannot specify amount. A Payment row is created in `pending` status before
  the order is returned so the verify endpoint / webhook have something to
  lock on.
- POST /api/payments/verify-payment — authenticated. Verifies the HMAC
  signature Razorpay sends in the checkout callback. On match, delegates to
  `apply_payment_success` which performs the credit grant under a row lock
  (idempotent).
- POST /api/payments/webhook — UNauthenticated (Razorpay calls it directly).
  Verifies the webhook signature using RAZORPAY_WEBHOOK_SECRET, then routes
  `payment.captured` → grant credits, `payment.failed` → mark failed.

Why both verify-payment and webhook?

- verify-payment is fast — happens while the user is still on the page, so we
  can show them "Plan activated" immediately.
- The webhook is the safety net — if the user closes the tab right after
  paying, Razorpay's webhook still fires (with retries) and credits are still
  granted. Both paths converge on `apply_payment_success`, which is idempotent
  via SELECT FOR UPDATE + status check, so receiving both is fine.

Dashboard setup checklist for webhooks (one-time, per environment):

1. Razorpay Dashboard → Settings → Webhooks → Add new webhook.
2. URL: https://<your-host>/api/payments/webhook
3. Secret: generate a strong random string. Set as RAZORPAY_WEBHOOK_SECRET in .env.
4. Active events: payment.captured, payment.failed.
"""

import hmac
import hashlib
import logging
import secrets

import httpx
import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.payment import Payment
from app.services.fx import get_usd_to_inr_rate
from app.services.payments import (
    apply_payment_success,
    get_plan_pricing,
    mark_payment_failed,
)

logger = logging.getLogger(__name__)
router = APIRouter()


_RAZORPAY_ORDERS_URL = "https://api.razorpay.com/v1/orders"


# ─── Schemas ──────────────────────────────────────────────────────────────────


class CreateOrderRequest(BaseModel):
    # Client picks WHICH plan. Server alone decides the price. Anything else
    # the client sends about amount / currency is ignored on purpose — see the
    # locked-down server-side price lookup in create_order.
    plan_id: str = Field(min_length=1, max_length=20)
    billing_cycle: str = Field(min_length=1, max_length=20)


class CreateOrderResponse(BaseModel):
    order_id: str
    amount: int                  # paise actually charged
    currency: str
    key_id: str
    plan_id: str
    billing_cycle: str
    # Surface the FX details so the UI can show "$12 ≈ ₹1,003 at $1=₹83.6"
    # if it wants. Optional fields — older clients can ignore them.
    amount_usd_cents: int
    fx_rate: float


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str = Field(min_length=1)
    razorpay_payment_id: str = Field(min_length=1)
    razorpay_signature: str = Field(min_length=1)


class VerifyPaymentResponse(BaseModel):
    status: str
    order_id: str
    payment_id: str
    plan: str
    credits_granted: int
    new_balance: int


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _require_razorpay_configured() -> tuple[str, str]:
    key_id = settings.razorpay_key_id
    key_secret = settings.razorpay_key_secret
    if not key_id or not key_secret:
        logger.error("Razorpay credentials missing — set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET in .env")
        raise HTTPException(status_code=500, detail="Payment provider not configured")
    return key_id, key_secret


def _verify_checkout_signature(order_id: str, payment_id: str, signature: str, key_secret: str) -> bool:
    """Razorpay's checkout-callback signature: HMAC-SHA256(order_id|payment_id, key_secret)."""
    expected = hmac.new(
        key=key_secret.encode("utf-8"),
        msg=f"{order_id}|{payment_id}".encode("utf-8"),
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def _verify_webhook_signature(raw_body: bytes, signature: str, webhook_secret: str) -> bool:
    """Razorpay webhook signature: HMAC-SHA256(raw_request_body, webhook_secret)."""
    expected = hmac.new(
        key=webhook_secret.encode("utf-8"),
        msg=raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


# ─── Endpoints ────────────────────────────────────────────────────────────────


@router.post("/payments/create-order", response_model=CreateOrderResponse)
async def create_order(
    body: CreateOrderRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CreateOrderResponse:
    key_id, key_secret = _require_razorpay_configured()

    # SECURITY: price is derived from a server-side map. The client cannot
    # influence the amount — they can only pick which (plan, cycle) row to
    # use, and unknown combinations are rejected.
    pricing = get_plan_pricing(body.plan_id, body.billing_cycle)
    if pricing is None:
        raise HTTPException(status_code=400, detail="Unknown plan or billing cycle")

    # We advertise USD but charge INR (so UPI / Netbanking / Indian cards all
    # work). Lock the live FX rate at order-creation time; the same paise
    # amount is what Razorpay charges and what we persist for audit/refunds.
    fx_rate = await get_usd_to_inr_rate()
    amount_paise = round(pricing.amount_usd_cents * fx_rate)
    if amount_paise < 100:
        # Razorpay's minimum. Should never trigger with our advertised prices,
        # but guard against a future tier that's mispriced (e.g. $0.50).
        logger.error(
            "Computed amount_paise=%d below Razorpay minimum for plan=%s/%s usd_cents=%d rate=%.4f",
            amount_paise, pricing.plan_id, pricing.billing_cycle, pricing.amount_usd_cents, fx_rate,
        )
        raise HTTPException(status_code=500, detail="Computed amount below Razorpay minimum")

    receipt = f"u_{str(user['id'])[:8]}_{secrets.token_hex(8)}"

    payload = {
        "amount": amount_paise,
        "currency": "INR",
        "receipt": receipt,
        # `notes` is echoed back in the webhook payload — handy for ops to
        # correlate orders to users without joining tables.
        "notes": {
            "user_id": str(user["id"]),
            "plan_id": pricing.plan_id,
            "billing_cycle": pricing.billing_cycle,
            "amount_usd_cents": str(pricing.amount_usd_cents),
            "fx_rate": f"{fx_rate:.4f}",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(
                _RAZORPAY_ORDERS_URL,
                json=payload,
                auth=(key_id, key_secret),
            )
    except httpx.HTTPError as e:
        sentry_sdk.capture_exception(e)
        logger.exception("Razorpay order creation request failed")
        raise HTTPException(status_code=502, detail="Could not reach payment provider")

    if res.status_code == 401:
        logger.error("Razorpay rejected our credentials (401)")
        raise HTTPException(status_code=500, detail="Payment provider authentication failed")
    if res.status_code >= 400:
        try:
            detail = res.json().get("error", {}).get("description") or "Order creation failed"
        except ValueError:
            detail = "Order creation failed"
        logger.warning("Razorpay order creation failed: %s %s", res.status_code, detail)
        raise HTTPException(status_code=500, detail=detail)

    data = res.json()
    razorpay_order_id = data["id"]

    # Persist the order *before* returning. This row is what verify-payment and
    # the webhook will lock on later — without it both paths would have to
    # trust client-supplied plan info, defeating the price-lockdown above.
    payment = Payment(
        user_id=user["id"],
        razorpay_order_id=razorpay_order_id,
        amount=amount_paise,
        currency="INR",
        plan_id=pricing.plan_id,
        billing_cycle=pricing.billing_cycle,
        status="pending",
        amount_usd_cents=pricing.amount_usd_cents,
        fx_rate=fx_rate,
    )
    db.add(payment)
    try:
        await db.commit()
    except IntegrityError:
        # Extremely unlikely (would require Razorpay to reuse an order_id),
        # but the UNIQUE constraint guarantees we don't get duplicate rows.
        await db.rollback()
        logger.exception("Duplicate Payment row for order %s", razorpay_order_id)
        raise HTTPException(status_code=500, detail="Order persistence failed")

    return CreateOrderResponse(
        order_id=razorpay_order_id,
        amount=amount_paise,
        currency="INR",
        key_id=key_id,
        plan_id=pricing.plan_id,
        billing_cycle=pricing.billing_cycle,
        amount_usd_cents=pricing.amount_usd_cents,
        fx_rate=fx_rate,
    )


@router.post("/payments/verify-payment", response_model=VerifyPaymentResponse)
async def verify_payment(
    body: VerifyPaymentRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VerifyPaymentResponse:
    _, key_secret = _require_razorpay_configured()

    if not _verify_checkout_signature(
        body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature, key_secret
    ):
        logger.warning(
            "Razorpay signature mismatch user=%s order=%s payment=%s",
            user.get("id"), body.razorpay_order_id, body.razorpay_payment_id,
        )
        raise HTTPException(status_code=400, detail="Invalid payment signature")

    # Defense-in-depth: even with a valid signature, refuse to credit a user
    # for someone else's order. The signature alone proves Razorpay sent it,
    # not that the calling user is the rightful owner.
    owner_id = await db.scalar(
        select(Payment.user_id).where(Payment.razorpay_order_id == body.razorpay_order_id)
    )
    if owner_id is None:
        raise HTTPException(status_code=400, detail="Unknown order")
    if str(owner_id) != str(user["id"]):
        logger.warning(
            "User %s tried to verify payment %s belonging to %s",
            user["id"], body.razorpay_order_id, owner_id,
        )
        raise HTTPException(status_code=403, detail="This order does not belong to you")

    try:
        payment_obj, granted_now = await apply_payment_success(
            db,
            razorpay_order_id=body.razorpay_order_id,
            razorpay_payment_id=body.razorpay_payment_id,
            razorpay_signature=body.razorpay_signature,
        )
    except ValueError as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=400, detail=str(e))

    await db.commit()

    # Refresh user balance for the response. We do a fresh fetch instead of
    # passing the row from apply_payment_success because that row is from the
    # transaction we just committed.
    from app.models.user import User  # local import to avoid circulars
    refreshed = await db.get(User, payment_obj.user_id)

    return VerifyPaymentResponse(
        status="success",
        order_id=body.razorpay_order_id,
        payment_id=body.razorpay_payment_id,
        plan=refreshed.plan if refreshed else payment_obj.plan_id,
        credits_granted=payment_obj.credits_granted or 0,
        new_balance=refreshed.credits_limit if refreshed else 0,
    )


@router.post("/payments/webhook")
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Async callback from Razorpay. Authenticated by HMAC, not JWT."""
    webhook_secret = settings.razorpay_webhook_secret
    if not webhook_secret:
        # Don't 200 — that would tell Razorpay to stop retrying and we'd
        # silently lose events. 503 makes them retry until we configure it.
        logger.error("Webhook hit but RAZORPAY_WEBHOOK_SECRET not set — refusing")
        raise HTTPException(status_code=503, detail="Webhook not configured")

    signature = request.headers.get("X-Razorpay-Signature", "")
    raw_body = await request.body()

    if not signature or not _verify_webhook_signature(raw_body, signature, webhook_secret):
        logger.warning("Webhook signature verification failed")
        raise HTTPException(status_code=400, detail="Invalid signature")

    try:
        event = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    event_type = event.get("event")
    # Razorpay nests the actual entity inside `payload.payment.entity`.
    payload = event.get("payload", {})
    payment_entity = payload.get("payment", {}).get("entity", {}) or {}
    order_id = payment_entity.get("order_id")
    payment_id = payment_entity.get("id")

    if not order_id:
        # Some event types (refund, settlement) don't carry an order_id we care
        # about. Acknowledge so Razorpay stops retrying; we just ignore them.
        logger.info("Webhook event %s ignored (no order_id)", event_type)
        return {"status": "ignored"}

    try:
        if event_type == "payment.captured":
            # `signature` is not part of the webhook payload — only of the
            # checkout callback. Leave as-is if verify-payment already filled it.
            _, granted_now = await apply_payment_success(
                db,
                razorpay_order_id=order_id,
                razorpay_payment_id=payment_id or "",
                razorpay_signature=None,
            )
            await db.commit()
            logger.info(
                "webhook payment.captured order=%s payment=%s granted_now=%s",
                order_id, payment_id, granted_now,
            )
            return {"status": "ok", "granted_now": granted_now}

        if event_type == "payment.failed":
            await mark_payment_failed(db, razorpay_order_id=order_id, razorpay_payment_id=payment_id)
            await db.commit()
            return {"status": "ok"}

        # Any other event type (refund, dispute, settlement, …) — acknowledge
        # without action. We'll add handlers as needs arise.
        logger.info("Webhook event %s acknowledged but not handled", event_type)
        return {"status": "ignored", "event": event_type}

    except ValueError as e:
        # Unknown order — likely a race where the webhook beat our commit of
        # the create-order row. Return 5xx so Razorpay retries (it backs off
        # for ~24h, plenty for our commit to land).
        await db.rollback()
        sentry_sdk.capture_exception(e)
        logger.warning("Webhook for unknown order %s — asking Razorpay to retry", order_id)
        raise HTTPException(status_code=503, detail="Order not yet visible — retry")
