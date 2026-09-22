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
4. Active events: payment.captured, payment.failed, subscription.authenticated,
   subscription.activated, subscription.charged, subscription.pending,
   subscription.halted, subscription.cancelled, subscription.completed.

   The subscription.* events are REQUIRED, not optional: renewals grant credits
   via subscription.charged, and failed-card downgrades happen via
   subscription.halted. Without them, subscriptions activate once (through the
   synchronous verify-subscription call) and then drift — users keep their paid
   plan forever after their card starts declining.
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
from app.services.geo import currency_for_request
from app.services.payments import (
    PLANS,
    CREDIT_PACKS,
    apply_payment_success,
    get_plan_pricing,
    get_credit_pack,
    mark_payment_failed,
    record_subscription_payment_failure,
    razorpay_plan_id_for,
    offer_id_for,
    apply_subscription_charge,
    set_subscription_status,
    end_subscription,
)
from app.services.discount import validate_influencer_code

# Razorpay minimum charge per currency, in the smallest unit (paise / cents).
_MIN_AMOUNT = {"INR": 100, "USD": 50}

logger = logging.getLogger(__name__)
router = APIRouter()


_RAZORPAY_ORDERS_URL = "https://api.razorpay.com/v1/orders"
_RAZORPAY_SUBSCRIPTIONS_URL = "https://api.razorpay.com/v1/subscriptions"


# ─── Schemas ──────────────────────────────────────────────────────────────────


class CreateOrderRequest(BaseModel):
    # Client picks WHICH plan. Server alone decides the price. Anything else
    # the client sends about amount / currency is ignored on purpose — see the
    # locked-down server-side price lookup in create_order.
    plan_id: str = Field(min_length=1, max_length=20)
    billing_cycle: str = Field(min_length=1, max_length=20)


class CreateOrderResponse(BaseModel):
    order_id: str
    amount: int                  # smallest unit actually charged (paise / USD cents)
    currency: str                # INR | USD, decided server-side by GeoIP
    key_id: str
    plan_id: str
    billing_cycle: str
    # The advertised USD price + the reference FX rate at order time. For INR
    # orders the charged amount is a fixed INR price (not fx-derived); fx_rate is
    # kept only so the UI can show "$12 ≈ ₹…" and for audit. None for USD orders.
    amount_usd_cents: int
    fx_rate: float | None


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


class CreateSubscriptionRequest(BaseModel):
    plan_id: str = Field(min_length=1, max_length=20)
    billing_cycle: str = Field(min_length=1, max_length=20)
    # Optional influencer discount code (e.g. POORVA20). When valid, a Razorpay
    # first-charge Offer is attached so month 1 is discounted; renewals are full
    # price. An invalid/ineligible code is ignored (full price), never an error.
    discount_code: str | None = Field(default=None, max_length=32)
    # Payment method the customer chose ("card" | "upi"). Razorpay subscription
    # offers are method-specific, so this selects which offer to attach; the
    # frontend locks the checkout to this method so the offer always applies.
    payment_method: str | None = Field(default=None, max_length=8)


class CreateSubscriptionResponse(BaseModel):
    subscription_id: str
    key_id: str
    plan_id: str
    billing_cycle: str
    # Echo back whether the discount was applied so the UI can confirm it.
    discount_applied: bool = False
    discount_percent: int | None = None


class ValidateDiscountResponse(BaseModel):
    valid: bool
    reason: str | None = None
    percent_off: int | None = None
    currency: str | None = None
    # First-month amounts in the smallest unit (paise / cents), for UI display.
    original_amount: int | None = None
    discounted_amount: int | None = None


class VerifySubscriptionRequest(BaseModel):
    razorpay_payment_id: str = Field(min_length=1)
    razorpay_subscription_id: str = Field(min_length=1)
    razorpay_signature: str = Field(min_length=1)


class VerifySubscriptionResponse(BaseModel):
    status: str
    subscription_id: str
    plan: str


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


def _verify_subscription_signature(payment_id: str, subscription_id: str, signature: str, key_secret: str) -> bool:
    """Razorpay's SUBSCRIPTION checkout-callback signature:
    HMAC-SHA256(payment_id|subscription_id, key_secret).

    NOTE the operand order is payment_id|subscription_id — the OPPOSITE of the
    one-time order formula (order_id|payment_id). Getting this backwards silently
    rejects every legitimate subscription.
    """
    expected = hmac.new(
        key=key_secret.encode("utf-8"),
        msg=f"{payment_id}|{subscription_id}".encode("utf-8"),
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


# ─── Endpoints ────────────────────────────────────────────────────────────────


class PricingItem(BaseModel):
    id: str                 # plan_id (plus|pro) or pack_id
    billing_cycle: str      # monthly | annual | once
    amount: float           # in major units of `currency` (₹ or $)
    credits: int


class PricingResponse(BaseModel):
    currency: str           # INR | USD (GeoIP-decided)
    symbol: str             # ₹ | $
    plans: list[PricingItem]
    packs: list[PricingItem]


@router.get("/payments/pricing", response_model=PricingResponse)
async def get_pricing(request: Request) -> PricingResponse:
    """Prices in the currency this user will actually be charged (GeoIP-decided),
    so the billing page shows the same currency checkout uses. Server-authoritative
    — the client never supplies prices. Public (no auth) so it can load pre-login."""
    currency = await currency_for_request(request)
    symbol = "₹" if currency == "INR" else "$"
    plans = [
        PricingItem(
            id=p.plan_id,
            billing_cycle=p.billing_cycle,
            amount=p.amount_for(currency) / 100,
            credits=p.monthly_credits,
        )
        for p in PLANS.values()
    ]
    packs = [
        PricingItem(
            id=pack.pack_id,
            billing_cycle="once",
            amount=pack.amount_for(currency) / 100,
            credits=pack.credits,
        )
        for pack in CREDIT_PACKS.values()
    ]
    return PricingResponse(currency=currency, symbol=symbol, plans=plans, packs=packs)


@router.post("/payments/create-order", response_model=CreateOrderResponse)
async def create_order(
    body: CreateOrderRequest,
    request: Request,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CreateOrderResponse:
    key_id, key_secret = _require_razorpay_configured()

    # GeoIP decides the billing currency: INR for Indian users (so UPI /
    # Netbanking / Indian cards work), USD for everyone else.
    currency = await currency_for_request(request)

    # SECURITY: price is derived from a server-side map. The client cannot
    # influence the amount — they only pick which SKU. A SKU is either a plan
    # (plan_id + cycle) or a one-time credit pack (pack id in plan_id; cycle
    # ignored, stored as "once"). Unknown SKUs are rejected.
    pack = get_credit_pack(body.plan_id)
    if pack is not None:
        order_plan_id, order_cycle = pack.pack_id, "once"
        amount_usd_cents, amount_inr_paise = pack.amount_usd_cents, pack.amount_inr_paise
    else:
        pricing = get_plan_pricing(body.plan_id, body.billing_cycle)
        if pricing is None:
            raise HTTPException(status_code=400, detail="Unknown plan or billing cycle")
        order_plan_id, order_cycle = pricing.plan_id, pricing.billing_cycle
        amount_usd_cents, amount_inr_paise = pricing.amount_usd_cents, pricing.amount_inr_paise

    # INR is charged at a fixed price (no FX drift); USD is the advertised price
    # directly. We still fetch the live rate for the audit/reference column so
    # an INR charge records the rate it was implicitly priced against.
    fx_rate: float | None = await get_usd_to_inr_rate()
    if currency == "INR":
        amount = amount_inr_paise
    else:
        amount = amount_usd_cents
        fx_rate = None

    if amount < _MIN_AMOUNT[currency]:
        # Razorpay's per-currency minimum. Should never trigger with our
        # advertised prices, but guard against a future mispriced SKU.
        logger.error(
            "Computed amount=%d %s below Razorpay minimum for sku=%s/%s",
            amount, currency, order_plan_id, order_cycle,
        )
        raise HTTPException(status_code=500, detail="Computed amount below Razorpay minimum")

    receipt = f"u_{str(user['id'])[:8]}_{secrets.token_hex(8)}"

    payload = {
        "amount": amount,
        "currency": currency,
        "receipt": receipt,
        # `notes` is echoed back in the webhook payload — handy for ops to
        # correlate orders to users without joining tables.
        "notes": {
            "user_id": str(user["id"]),
            "plan_id": order_plan_id,
            "billing_cycle": order_cycle,
            "amount_usd_cents": str(amount_usd_cents),
            "fx_rate": f"{fx_rate:.4f}" if fx_rate is not None else "",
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
        kind="order",
        razorpay_order_id=razorpay_order_id,
        amount=amount,
        currency=currency,
        plan_id=order_plan_id,
        billing_cycle=order_cycle,
        status="pending",
        amount_usd_cents=amount_usd_cents,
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
        amount=amount,
        currency=currency,
        key_id=key_id,
        plan_id=order_plan_id,
        billing_cycle=order_cycle,
        amount_usd_cents=amount_usd_cents,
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
        new_balance=refreshed.bonus_credits if refreshed else 0,
    )


@router.get("/payments/validate-discount", response_model=ValidateDiscountResponse)
async def validate_discount(
    code: str,
    plan_id: str,
    billing_cycle: str,
    request: Request,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ValidateDiscountResponse:
    """Pre-checkout check so the UI can show "20% off first month" before opening
    Razorpay. Same eligibility rules as create-subscription; read-only."""
    currency = await currency_for_request(request)
    row, reason = await validate_influencer_code(
        db,
        code=code,
        plan_id=plan_id,
        billing_cycle=billing_cycle,
        currency=currency,
        user_id=user["id"],
    )
    if row is None:
        return ValidateDiscountResponse(valid=False, reason=reason, currency=currency)

    pricing = get_plan_pricing(plan_id, billing_cycle)
    original = pricing.amount_for(currency) if pricing else None
    discounted = original - (original * row.percent_off // 100) if original is not None else None
    return ValidateDiscountResponse(
        valid=True,
        percent_off=row.percent_off,
        currency=currency,
        original_amount=original,
        discounted_amount=discounted,
    )


@router.post("/payments/create-subscription", response_model=CreateSubscriptionResponse)
async def create_subscription(
    body: CreateSubscriptionRequest,
    request: Request,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CreateSubscriptionResponse:
    """Create a Razorpay recurring subscription for the chosen (plan, cycle).

    The client opens checkout with the returned subscription_id; the customer
    authorizes an autopay mandate. Credits + plan are granted on the resulting
    `subscription.charged` (webhook) and optimistically on verify-subscription.

    Currency is chosen by GeoIP (INR for India, USD otherwise) and selects a
    currency-specific Razorpay Plan — a Plan is a fixed-currency object, so INR
    and USD are distinct Plans. The mandate currency is fixed for its lifetime.
    """
    key_id, key_secret = _require_razorpay_configured()

    currency = await currency_for_request(request)

    pricing = get_plan_pricing(body.plan_id, body.billing_cycle)
    if pricing is None:
        raise HTTPException(status_code=400, detail="Unknown plan or billing cycle")
    razorpay_plan_id = razorpay_plan_id_for(body.plan_id, body.billing_cycle, currency)
    if not razorpay_plan_id:
        logger.error("No Razorpay plan id configured for %s/%s/%s", body.plan_id, body.billing_cycle, currency)
        raise HTTPException(status_code=500, detail="Subscription plan not configured")

    # Influencer discount: validate the code before creating the subscription so
    # we can attach the Razorpay first-charge Offer. An invalid/ineligible code
    # is silently ignored (full price) — it never blocks the subscription.
    discount_code = None
    offer_id = None
    if body.discount_code:
        discount_code, reason = await validate_influencer_code(
            db,
            code=body.discount_code,
            plan_id=body.plan_id,
            billing_cycle=body.billing_cycle,
            currency=currency,
            user_id=user["id"],
        )
        if discount_code is not None:
            # Pick the offer matching the chosen payment method. Default to a
            # sensible method per currency if the client didn't send one (UPI is
            # India's dominant recurring method; USD is card-only).
            method = (body.payment_method or "").lower()
            if method not in ("card", "upi"):
                method = "upi" if currency == "INR" else "card"
            offer_id = offer_id_for(currency, method)
            if offer_id is None:
                logger.info("Influencer code %r valid but no %s/%s offer configured — full price", body.discount_code, currency, method)
        else:
            logger.info("Influencer code %r not applied for user=%s: %s", body.discount_code, user["id"], reason)

    # total_count caps the number of cycles Razorpay will auto-charge. Set it far
    # out so it behaves as "ongoing until cancelled" (the user can cancel anytime).
    total_count = 120 if body.billing_cycle == "monthly" else 10

    payload = {
        "plan_id": razorpay_plan_id,
        "total_count": total_count,
        "customer_notify": 1,
        "notes": {
            "user_id": str(user["id"]),
            "plan_id": body.plan_id,
            "billing_cycle": body.billing_cycle,
        },
    }
    # Razorpay applies the Offer to the first charge only; renewals are full price.
    if offer_id and discount_code is not None:
        payload["offer_id"] = offer_id
        payload["notes"]["discount_code"] = discount_code.code
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(_RAZORPAY_SUBSCRIPTIONS_URL, json=payload, auth=(key_id, key_secret))
    except httpx.HTTPError as e:
        sentry_sdk.capture_exception(e)
        logger.exception("Razorpay subscription creation request failed")
        raise HTTPException(status_code=502, detail="Could not reach payment provider")

    if res.status_code >= 400:
        try:
            detail = res.json().get("error", {}).get("description") or "Subscription creation failed"
        except ValueError:
            detail = "Subscription creation failed"
        logger.warning("Razorpay subscription creation failed: %s %s", res.status_code, detail)
        raise HTTPException(status_code=500, detail=detail)

    data = res.json()
    razorpay_subscription_id = data["id"]

    # Upsert the local Subscription row (one per user). Replaces any prior
    # (e.g. cancelled) subscription so re-subscribing is clean.
    from app.models.subscription import Subscription
    existing = (await db.execute(
        select(Subscription).where(Subscription.user_id == user["id"])
    )).scalar_one_or_none()
    if existing is not None:
        existing.razorpay_subscription_id = razorpay_subscription_id
        existing.razorpay_plan_id = razorpay_plan_id
        existing.plan_id = body.plan_id
        existing.billing_cycle = body.billing_cycle
        existing.currency = currency
        existing.status = data.get("status", "created")
        existing.current_period_end = None
    else:
        db.add(Subscription(
            user_id=user["id"],
            razorpay_subscription_id=razorpay_subscription_id,
            razorpay_plan_id=razorpay_plan_id,
            plan_id=body.plan_id,
            billing_cycle=body.billing_cycle,
            currency=currency,
            status=data.get("status", "created"),
        ))

    # Record a PENDING attribution (status="applied"). We do NOT consume the
    # coupon here — no times_redeemed bump and it won't count as "used" — so an
    # abandoned checkout never burns a use. Consumption happens only on the first
    # successful charge (apply_subscription_charge). Upsert because a prior
    # abandoned attempt may already hold the one-per-user redemption row.
    if discount_code is not None:
        from app.models.influencer import InfluencerCodeRedemption
        existing_redemption = (await db.execute(
            select(InfluencerCodeRedemption).where(InfluencerCodeRedemption.user_id == user["id"])
        )).scalar_one_or_none()
        if existing_redemption is not None:
            existing_redemption.code_id = discount_code.id
            existing_redemption.razorpay_subscription_id = razorpay_subscription_id
            existing_redemption.plan_id = body.plan_id
            existing_redemption.billing_cycle = body.billing_cycle
            existing_redemption.currency = currency
            existing_redemption.discount_amount = None
            existing_redemption.status = "applied"
        else:
            db.add(InfluencerCodeRedemption(
                code_id=discount_code.id,
                user_id=user["id"],
                razorpay_subscription_id=razorpay_subscription_id,
                plan_id=body.plan_id,
                billing_cycle=body.billing_cycle,
                currency=currency,
                status="applied",
            ))

    await db.commit()

    return CreateSubscriptionResponse(
        subscription_id=razorpay_subscription_id,
        key_id=key_id,
        plan_id=body.plan_id,
        billing_cycle=body.billing_cycle,
        discount_applied=discount_code is not None,
        discount_percent=discount_code.percent_off if discount_code is not None else None,
    )


@router.post("/payments/verify-subscription", response_model=VerifySubscriptionResponse)
async def verify_subscription(
    body: VerifySubscriptionRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VerifySubscriptionResponse:
    """Checkout callback for a subscription. Verifies the mandate signature,
    confirms ownership, and optimistically applies the first cycle so credits
    show immediately. The `subscription.charged` webhook converges (idempotent)."""
    _, key_secret = _require_razorpay_configured()

    if not _verify_subscription_signature(
        body.razorpay_payment_id, body.razorpay_subscription_id, body.razorpay_signature, key_secret
    ):
        logger.warning(
            "Subscription signature mismatch user=%s sub=%s",
            user.get("id"), body.razorpay_subscription_id,
        )
        raise HTTPException(status_code=400, detail="Invalid subscription signature")

    from app.models.subscription import Subscription
    sub = (await db.execute(
        select(Subscription).where(Subscription.razorpay_subscription_id == body.razorpay_subscription_id)
    )).scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=400, detail="Unknown subscription")
    if str(sub.user_id) != str(user["id"]):
        raise HTTPException(status_code=403, detail="This subscription does not belong to you")

    pricing = get_plan_pricing(sub.plan_id, sub.billing_cycle)
    # Optimistic first-cycle period end; the webhook overwrites with Razorpay's
    # authoritative current_end.
    from datetime import datetime, timezone, timedelta
    period_end = datetime.now(timezone.utc) + timedelta(days=pricing.cycle_days) if pricing else None
    try:
        await apply_subscription_charge(
            db,
            razorpay_subscription_id=body.razorpay_subscription_id,
            razorpay_payment_id=body.razorpay_payment_id,
            current_period_end=period_end,
        )
    except ValueError as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=400, detail=str(e))
    await db.commit()

    return VerifySubscriptionResponse(
        status="success",
        subscription_id=body.razorpay_subscription_id,
        plan=sub.plan_id,
    )


@router.post("/payments/cancel-subscription")
async def cancel_subscription(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel the caller's subscription at the end of the current cycle — they
    keep paid access until `billing_period_end`, after which Razorpay's
    `subscription.cancelled` webhook downgrades them to free."""
    key_id, key_secret = _require_razorpay_configured()

    from app.models.subscription import Subscription
    sub = (await db.execute(
        select(Subscription).where(Subscription.user_id == user["id"])
    )).scalar_one_or_none()
    if sub is None or sub.status in ("cancelled", "completed"):
        raise HTTPException(status_code=404, detail="No active subscription")

    url = f"{_RAZORPAY_SUBSCRIPTIONS_URL}/{sub.razorpay_subscription_id}/cancel"
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(url, json={"cancel_at_cycle_end": 1}, auth=(key_id, key_secret))
    except httpx.HTTPError as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=502, detail="Could not reach payment provider")
    if res.status_code >= 400:
        try:
            detail = res.json().get("error", {}).get("description") or "Cancellation failed"
        except ValueError:
            detail = "Cancellation failed"
        raise HTTPException(status_code=500, detail=detail)

    # Soft-mark; the final downgrade happens on the subscription.cancelled webhook
    # at cycle end so the user keeps access until then.
    sub.status = "pending_cancel"
    await db.commit()
    return {"status": "cancellation_scheduled", "active_until": sub.current_period_end.isoformat() if sub.current_period_end else None}


async def _handle_subscription_event(db: AsyncSession, event_type: str, payload: dict) -> dict:
    """Route a `subscription.*` webhook. Raises ValueError if the subscription is
    unknown (caller turns that into a 503 so Razorpay retries)."""
    from datetime import datetime, timezone

    sub_entity = payload.get("subscription", {}).get("entity", {}) or {}
    subscription_id = sub_entity.get("id")
    if not subscription_id:
        logger.info("Subscription webhook %s ignored (no subscription id)", event_type)
        return {"status": "ignored"}

    current_end = sub_entity.get("current_end")
    period_end = (
        datetime.fromtimestamp(current_end, tz=timezone.utc) if current_end else None
    )

    if event_type == "subscription.charged":
        payment_entity = payload.get("payment", {}).get("entity", {}) or {}
        granted_now = await apply_subscription_charge(
            db,
            razorpay_subscription_id=subscription_id,
            razorpay_payment_id=payment_entity.get("id"),
            current_period_end=period_end,
            amount=int(payment_entity.get("amount") or 0),
        )
        await db.commit()
        logger.info("webhook subscription.charged sub=%s granted_now=%s", subscription_id, granted_now)
        return {"status": "ok", "granted_now": granted_now}

    if event_type in ("subscription.activated", "subscription.authenticated", "subscription.pending"):
        status = "active" if event_type != "subscription.pending" else "pending"
        await set_subscription_status(
            db, razorpay_subscription_id=subscription_id, status=status, current_period_end=period_end
        )
        await db.commit()
        return {"status": "ok"}

    if event_type == "subscription.cancelled":
        # cancel-subscription uses cancel_at_cycle_end=1 and promises paid
        # access until the period end. If Razorpay reports the period as still
        # running, keep the plan and let lazy expiry downgrade after it lapses;
        # only end immediately when the paid-for period is already over.
        end_ts = sub_entity.get("current_end") or sub_entity.get("ended_at")
        end_dt = datetime.fromtimestamp(end_ts, tz=timezone.utc) if end_ts else None
        if end_dt is not None and end_dt > datetime.now(timezone.utc):
            await set_subscription_status(
                db, razorpay_subscription_id=subscription_id,
                status="pending_cancel", current_period_end=end_dt,
            )
            await db.commit()
            logger.info("webhook subscription.cancelled sub=%s — paid until %s, deferring downgrade", subscription_id, end_dt)
            return {"status": "ok", "deferred_until": end_dt.isoformat()}
        await end_subscription(db, razorpay_subscription_id=subscription_id, status="cancelled")
        await db.commit()
        logger.info("webhook subscription.cancelled sub=%s — period over, downgraded to free", subscription_id)
        return {"status": "ok"}

    if event_type in ("subscription.halted", "subscription.completed"):
        # halted = retries exhausted (Razorpay's multi-day retries are the grace).
        status = event_type.split(".", 1)[1]
        await end_subscription(db, razorpay_subscription_id=subscription_id, status=status)
        await db.commit()
        logger.info("webhook %s sub=%s — downgraded to free", event_type, subscription_id)
        return {"status": "ok"}

    logger.info("Subscription webhook %s acknowledged but not handled", event_type)
    return {"status": "ignored", "event": event_type}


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
    payload = event.get("payload", {})

    # ── Subscription lifecycle events (recurring plans) ───────────────────────
    if event_type and event_type.startswith("subscription."):
        try:
            return await _handle_subscription_event(db, event_type, payload)
        except ValueError as e:
            await db.rollback()
            sentry_sdk.capture_exception(e)
            logger.warning("Subscription webhook for unknown entity — asking Razorpay to retry: %s", e)
            raise HTTPException(status_code=503, detail="Subscription not yet visible — retry")

    # ── One-time order / payment events (credit packs) ────────────────────────
    # Razorpay nests the actual entity inside `payload.payment.entity`.
    payment_entity = payload.get("payment", {}).get("entity", {}) or {}
    order_id = payment_entity.get("order_id")
    payment_id = payment_entity.get("id")

    # Recurring-subscription charges also emit payment.captured/payment.failed,
    # carrying the *invoice's* auto-created order_id — which has no local
    # Payment row. Route them here, BEFORE the order branch, or captured would
    # 503-loop ("unknown order") and failed would silently no-op.
    if payment_entity.get("invoice_id"):
        if event_type == "payment.captured":
            # Credits/period are granted by subscription.charged — nothing to do.
            logger.info(
                "webhook payment.captured for subscription invoice payment=%s — deferring to subscription.charged",
                payment_id,
            )
            return {"status": "ignored", "reason": "subscription_charge"}
        if event_type == "payment.failed":
            await record_subscription_payment_failure(db, payment_entity)
            await db.commit()
            return {"status": "ok"}
        logger.info("Webhook event %s (subscription invoice) acknowledged but not handled", event_type)
        return {"status": "ignored", "event": event_type}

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
