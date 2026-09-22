"""Razorpay plan / pricing config + credit-grant state machine.

Two reasons this lives in services/ rather than the router:

1. Both the synchronous verify-payment endpoint AND the async webhook need to
   grant credits, and they MUST converge on the same code path. Anything else
   risks the two paths diverging — e.g. one updates `billing_period_end` and
   the other doesn't.

2. The state transition (pending → paid + add credits + bump plan) needs row
   locking. That's a transactional concern; keeping it out of the router lets
   us reason about it in one place.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import Payment
from app.models.user import User

logger = logging.getLogger(__name__)


PlanId = Literal["plus", "pro"]
BillingCycle = Literal["monthly", "annual"]


@dataclass(frozen=True)
class PlanPricing:
    plan_id: PlanId
    billing_cycle: BillingCycle
    # Price the customer sees on the marketing page, in USD cents. We charge
    # the INR equivalent at the live FX rate at order-creation time (see
    # app/services/fx.py). Keeping the source price in USD cents avoids
    # hardcoded ₹ values drifting against the displayed $ price.
    amount_usd_cents: int
    # Fixed INR price in paise. NOT FX-derived: a Razorpay subscription Plan is a
    # fixed-amount object, so the INR Plan in the dashboard must equal this value
    # exactly. Indian users are charged this; we never live-convert for INR.
    amount_inr_paise: int
    monthly_credits: int    # credits per billing month
    cycle_days: int         # how many days until refresh

    @property
    def total_credits(self) -> int:
        # Annual buyers get 12× upfront; monthly buyers get one month's worth.
        return self.monthly_credits * (12 if self.billing_cycle == "annual" else 1)

    def amount_for(self, currency: str) -> int:
        """Charge amount in the smallest unit of `currency` (paise / USD cents)."""
        return self.amount_inr_paise if currency == "INR" else self.amount_usd_cents


# Source of truth for prices and credit grants. The frontend pricing is fetched
# from the server (GET /payments/pricing) — never trust the client for the price.
# `amount_inr_paise` MUST match the INR Razorpay Plan amounts; keep both in sync
# manually if pricing changes.
# INR amounts = USD price × ₹95/$ (e.g. $12 → ₹1,140 → 114_000 paise). Keep this
# rate in sync if you re-baseline INR pricing.
PLANS: dict[tuple[str, str], PlanPricing] = {
    ("plus", "monthly"): PlanPricing("plus", "monthly", amount_usd_cents=1_200,  amount_inr_paise=114_000,   monthly_credits=6_000,  cycle_days=30),
    ("plus", "annual"):  PlanPricing("plus", "annual",  amount_usd_cents=12_000, amount_inr_paise=1_140_000, monthly_credits=6_000,  cycle_days=365),
    ("pro",  "monthly"): PlanPricing("pro",  "monthly", amount_usd_cents=2_500,  amount_inr_paise=237_500,   monthly_credits=13_000, cycle_days=30),
    ("pro",  "annual"):  PlanPricing("pro",  "annual",  amount_usd_cents=25_000, amount_inr_paise=2_375_000, monthly_credits=13_000, cycle_days=365),
}


def get_plan_pricing(plan_id: str, billing_cycle: str) -> PlanPricing | None:
    return PLANS.get((plan_id, billing_cycle))


@dataclass(frozen=True)
class CreditPack:
    """A one-time credit top-up purchased via the Order flow. Unlike a plan, a
    pack grants persistent BONUS credits and does NOT change the user's tier —
    so a subscriber who runs dry mid-cycle can buy more without re-subscribing,
    and the credits survive the monthly allowance reset."""
    pack_id: str
    amount_usd_cents: int
    # Fixed INR price in paise — same rationale as PlanPricing: keep INR amounts
    # clean and free of FX drift rather than live-converting per purchase.
    amount_inr_paise: int
    credits: int

    def amount_for(self, currency: str) -> int:
        return self.amount_inr_paise if currency == "INR" else self.amount_usd_cents


# Source of truth for credit-pack prices. Keyed by pack_id (sent as `plan_id`
# in the order request). The frontend list is fetched from /payments/pricing.
# INR amounts = USD price × ₹95/$ (same baseline as PLANS).
CREDIT_PACKS: dict[str, CreditPack] = {
    "pack_1k": CreditPack("pack_1k", amount_usd_cents=200, amount_inr_paise=19_000, credits=1_000),
    "pack_3k": CreditPack("pack_3k", amount_usd_cents=600, amount_inr_paise=57_000, credits=3_000),
    "pack_5k": CreditPack("pack_5k", amount_usd_cents=900, amount_inr_paise=85_500, credits=5_000),
    "pack_15k": CreditPack("pack_15k", amount_usd_cents=2_500, amount_inr_paise=237_500, credits=15_000),
}


def get_credit_pack(pack_id: str) -> CreditPack | None:
    return CREDIT_PACKS.get(pack_id)


def razorpay_plan_id_for(plan_id: str, billing_cycle: str, currency: str) -> str | None:
    """The Razorpay Plan id (created once in the dashboard) for a
    (plan, cycle, currency). INR and USD are distinct Razorpay Plans because a
    Plan is a fixed-currency object.

    Returns None if the combo is unknown or its env var is unset — the
    create-subscription endpoint refuses to proceed in that case.
    """
    from app.config import settings
    cur = "inr" if currency == "INR" else "usd"
    mapping = {
        ("plus", "monthly", "inr"): settings.razorpay_plan_plus_monthly_inr,
        ("plus", "annual", "inr"): settings.razorpay_plan_plus_annual_inr,
        ("pro", "monthly", "inr"): settings.razorpay_plan_pro_monthly_inr,
        ("pro", "annual", "inr"): settings.razorpay_plan_pro_annual_inr,
        ("plus", "monthly", "usd"): settings.razorpay_plan_plus_monthly_usd,
        ("plus", "annual", "usd"): settings.razorpay_plan_plus_annual_usd,
        ("pro", "monthly", "usd"): settings.razorpay_plan_pro_monthly_usd,
        ("pro", "annual", "usd"): settings.razorpay_plan_pro_annual_usd,
    }
    return mapping.get((plan_id, billing_cycle, cur)) or None


def offer_id_for(currency: str, method: str) -> str | None:
    """The Razorpay Offer id (20% first-charge discount) for a (currency, method),
    or None if not configured. Razorpay subscription offers are method-specific
    and a subscription carries only one offer_id, so the caller passes the method
    the customer chose at checkout and we attach the matching offer. UPI is
    India-only, so (USD, upi) is intentionally unmapped.
    """
    from app.config import settings
    m = (method or "").lower()
    table = {
        ("INR", "card"): settings.razorpay_offer_first_month_inr_card,
        ("INR", "upi"): settings.razorpay_offer_first_month_inr_upi,
        ("USD", "card"): settings.razorpay_offer_first_month_usd_card,
    }
    return table.get((currency, m)) or None


def any_offer_for_currency(currency: str) -> bool:
    """True if at least one method offer is configured for the currency — used at
    pre-checkout validation time, before the customer has picked a method."""
    return any(offer_id_for(currency, m) for m in ("card", "upi"))


def _plan_rank(plan: str) -> int:
    return {"free": 0, "plus": 1, "pro": 2, "unlimited": 3}.get(plan, 0)


async def grant_subscription_cycle(
    db: AsyncSession,
    user: User,
    pricing: PlanPricing,
    *,
    period_end: datetime | None,
) -> None:
    """Apply one subscription cycle: reset the monthly allowance + upgrade plan.

    Resets the allowance bucket to this plan's grant (via settle_and_reset_cycle,
    which banks any prior-cycle overflow into bonus first), and upgrades the plan
    (never downgrades — an unlimited comp who subscribes stays unlimited). Bonus
    credits (top-ups + coupons) are untouched. Does NOT commit — caller owns the
    transaction. Idempotency is enforced one level up via the unique per-charge
    razorpay_payment_id, so this only runs once per charge.
    """
    from app.services.usage_tracker import settle_and_reset_cycle
    await settle_and_reset_cycle(
        db, user, new_grant=pricing.monthly_credits, period_end=period_end
    )
    if _plan_rank(pricing.plan_id) > _plan_rank(user.plan):
        user.plan = pricing.plan_id


# Buffer past billing_period_end before we treat paid access as lapsed. Covers
# webhook lag + Razorpay's multi-day failed-charge retries so we don't downgrade
# a user whose renewal is merely in flight.
EXPIRY_GRACE_DAYS = 3


async def maybe_expire_paid_access(db: AsyncSession, user: User) -> bool:
    """Lazily downgrade a paid user whose billing period has lapsed with no
    active subscription to renew it. Makes `user.plan` authoritative everywhere
    (feature gates read it directly) without a cron — called on hot read paths
    (/auth/me, check_quota). Returns True if it downgraded (caller should commit).

    Safe / cheap: returns immediately for free/unlimited users and for anyone
    whose period hasn't passed (the common case — no subscription query runs).
    Bonus credits + cycle_anchor are left intact so any purchased/comped credits
    remain spendable on free-tier features.
    """
    if user.plan in ("free", "unlimited"):
        return False
    if user.billing_period_end is None:
        return False
    cutoff = user.billing_period_end + timedelta(days=EXPIRY_GRACE_DAYS)
    if datetime.now(timezone.utc) <= cutoff:
        return False

    # Period lapsed past grace. If a live subscription exists, a charge is due/
    # in-flight — leave them be; the charge/halt webhook will resolve it. But
    # only trust "active" while its own period end is plausibly current: a row
    # whose current_period_end is long past is webhook drift (e.g. halted at
    # Razorpay but the event never reached us), not a paying subscriber.
    from app.models.subscription import Subscription
    now = datetime.now(timezone.utc)
    sub = (await db.execute(
        select(Subscription).where(Subscription.user_id == user.id)
    )).scalar_one_or_none()
    if sub is not None and sub.status == "active":
        if (
            sub.current_period_end is not None
            and now <= sub.current_period_end + timedelta(days=EXPIRY_GRACE_DAYS)
        ):
            return False
        # Stale "active": mark it so triage queries are honest. A late real
        # subscription.charged still resurrects it — apply_subscription_charge
        # overwrites status unconditionally and re-grants the cycle.
        sub.status = "stale"
        logger.warning(
            "lazy-expire user=%s sub=%s — status was 'active' but period ended %s; marking stale",
            user.id, sub.razorpay_subscription_id, sub.current_period_end,
        )

    user.plan = "free"
    user.monthly_credit_grant = 0
    user.billing_period_end = None
    logger.info("lazy-expire user=%s — paid period lapsed, downgraded to free", user.id)
    return True


async def apply_subscription_charge(
    db: AsyncSession,
    *,
    razorpay_subscription_id: str,
    razorpay_payment_id: str | None,
    current_period_end: datetime | None,
    amount: int = 0,
) -> bool:
    """Idempotently apply one subscription charge: reset the monthly allowance,
    upgrade the plan, record a per-charge Payment, mark the subscription active.

    Returns `granted_now` — False if this `razorpay_payment_id` was already
    processed (duplicate webhook / verify+webhook race). Does NOT commit.
    """
    from app.models.subscription import Subscription

    # Idempotency: per-charge payment_id is UNIQUE — if we've seen it, no-op.
    if razorpay_payment_id:
        seen = (await db.execute(
            select(Payment).where(Payment.razorpay_payment_id == razorpay_payment_id)
        )).scalar_one_or_none()
        if seen is not None:
            return False

    sub = (await db.execute(
        select(Subscription)
        .where(Subscription.razorpay_subscription_id == razorpay_subscription_id)
        .with_for_update()
    )).scalar_one_or_none()
    if sub is None:
        raise ValueError(f"No subscription row for {razorpay_subscription_id}")

    pricing = get_plan_pricing(sub.plan_id, sub.billing_cycle)
    if pricing is None:
        raise ValueError(f"Subscription {sub.id} references unknown plan {sub.plan_id}/{sub.billing_cycle}")

    user = await db.get(User, sub.user_id, with_for_update=True)
    if user is None:
        raise ValueError(f"Subscription {sub.id} references missing user {sub.user_id}")

    # On this subscription's FIRST charge, bank the outgoing cycle's unspent
    # allowance into bonus_credits so a coupon/comp holder who converts to a
    # paying plan keeps what they hadn't used — the new plan's allowance would
    # otherwise silently replace it. First charge only: renewals must not roll
    # allowance over month to month.
    prior_charge = (await db.execute(
        select(Payment.id)
        .where(Payment.razorpay_subscription_id == razorpay_subscription_id)
        .where(Payment.kind == "subscription_charge")
        .where(Payment.status == "paid")
        .limit(1)
    )).scalar_one_or_none()
    if prior_charge is None and user.monthly_credit_grant > 0:
        from app.services.usage_tracker import _cycle_usage, _EPOCH
        cycle_used = await _cycle_usage(db, str(user.id), user.cycle_anchor or _EPOCH)
        unspent = max(0, int(user.monthly_credit_grant - cycle_used))
        if unspent > 0:
            user.bonus_credits += unspent
            logger.info(
                "first-charge banking user=%s sub=%s — %d unspent allowance credits moved to bonus",
                user.id, razorpay_subscription_id, unspent,
            )

    await grant_subscription_cycle(db, user, pricing, period_end=current_period_end)
    sub.status = "active"
    if current_period_end is not None:
        sub.current_period_end = current_period_end

    db.add(Payment(
        user_id=user.id,
        kind="subscription_charge",
        razorpay_order_id=None,
        razorpay_subscription_id=razorpay_subscription_id,
        razorpay_payment_id=razorpay_payment_id,
        razorpay_signature=None,
        amount=amount,
        currency=sub.currency or "INR",
        plan_id=sub.plan_id,
        billing_cycle=sub.billing_cycle,
        amount_usd_cents=pricing.amount_usd_cents,
        fx_rate=None,
        status="paid",
        credits_granted=pricing.monthly_credits,
    ))

    # Reconcile any influencer discount on the FIRST charge: flip the redemption
    # to "charged" and record the discount value. Matching status="applied" means
    # this fires once (Razorpay's Offer only discounts the first charge anyway).
    # We derive the amount from the code's percent rather than the charged
    # `amount` — the verify-subscription path passes amount=0, and whichever of
    # verify/webhook wins the idempotency race must record the same value.
    from app.models.influencer import InfluencerCode, InfluencerCodeRedemption
    redemption = (await db.execute(
        select(InfluencerCodeRedemption)
        .where(InfluencerCodeRedemption.razorpay_subscription_id == razorpay_subscription_id)
        .where(InfluencerCodeRedemption.status == "applied")
        .with_for_update()
    )).scalar_one_or_none()
    if redemption is not None:
        code = (await db.execute(
            select(InfluencerCode).where(InfluencerCode.id == redemption.code_id).with_for_update()
        )).scalar_one_or_none()
        percent = code.percent_off if code is not None else 0
        redemption.discount_amount = pricing.amount_for(sub.currency or "INR") * percent // 100
        redemption.status = "charged"
        # Consume the coupon ONLY now that the first charge actually succeeded —
        # never at create-subscription time, so abandoned checkouts don't burn a use.
        if code is not None:
            code.times_redeemed += 1

    await db.flush()
    logger.info(
        "subscription.charged user=%s sub=%s payment=%s plan=%s allowance_reset=%d",
        user.id, razorpay_subscription_id, razorpay_payment_id, sub.plan_id, pricing.monthly_credits,
    )
    return True


async def set_subscription_status(
    db: AsyncSession,
    *,
    razorpay_subscription_id: str,
    status: str,
    current_period_end: datetime | None = None,
) -> None:
    """Update a subscription's lifecycle status (activated / authenticated /
    pending). Does NOT change credits or plan. No-op if the sub is unknown."""
    from app.models.subscription import Subscription
    sub = (await db.execute(
        select(Subscription)
        .where(Subscription.razorpay_subscription_id == razorpay_subscription_id)
        .with_for_update()
    )).scalar_one_or_none()
    if sub is None:
        return
    sub.status = status
    if current_period_end is not None:
        sub.current_period_end = current_period_end


async def end_subscription(
    db: AsyncSession,
    *,
    razorpay_subscription_id: str,
    status: str,
) -> None:
    """Terminate a subscription (cancelled / halted / completed) and downgrade
    the user to free. Bonus credits + cycle_anchor are LEFT INTACT so the user
    can still spend any purchased/comped credits on free-tier features.
    `unlimited` comps are never downgraded. Does NOT commit."""
    from app.models.subscription import Subscription
    sub = (await db.execute(
        select(Subscription)
        .where(Subscription.razorpay_subscription_id == razorpay_subscription_id)
        .with_for_update()
    )).scalar_one_or_none()
    if sub is None:
        return
    sub.status = status
    user = await db.get(User, sub.user_id, with_for_update=True)
    if user is not None and user.plan != "unlimited":
        user.plan = "free"
        user.monthly_credit_grant = 0
        user.billing_period_end = None


async def apply_payment_success(
    db: AsyncSession,
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str | None,
) -> tuple[Payment, bool]:
    """Idempotently transition a Payment from pending → paid and grant credits.

    Returns (payment, granted_now). `granted_now` is True if this call was the
    one that actually flipped status and added credits — False if the payment
    was already paid (duplicate webhook, double-clicked verify, etc.).

    Both verify-payment and the webhook route through this function. The
    `SELECT … FOR UPDATE` makes the read-modify-write atomic across concurrent
    callers; the `if status == "paid"` short-circuit makes it idempotent.

    Callers MUST have already verified the Razorpay signature before invoking
    this — the function trusts that the order/payment ids correspond to a real,
    Razorpay-signed event.
    """
    # Row-lock the Payment so two concurrent webhook deliveries (or webhook +
    # verify racing) serialize. Without FOR UPDATE we could double-credit.
    stmt = (
        select(Payment)
        .where(Payment.razorpay_order_id == razorpay_order_id)
        .with_for_update()
    )
    payment = (await db.execute(stmt)).scalar_one_or_none()

    if payment is None:
        # Unknown order. This happens only if the webhook fires for an order we
        # never created (shouldn't happen in normal flow). Refuse to grant
        # credits — the caller will return 4xx so Razorpay retries, and the row
        # will appear once the create-order request finishes if it was just
        # racing. Telling Razorpay 200 here would silently lose payments.
        raise ValueError(f"No Payment row for order {razorpay_order_id}")

    if payment.status == "paid":
        # Duplicate event — credits already granted. Idempotent no-op.
        return payment, False

    if payment.status == "failed":
        # Terminal failure already recorded; don't resurrect. This guards
        # against a delayed `payment.captured` webhook arriving after a
        # `payment.failed` was processed (unusual but possible).
        return payment, False

    # status == "pending" — this call performs the transition.

    # Credit-pack top-up: grant persistent BONUS credits, NO plan/allowance
    # change. Lets a subscriber who ran dry mid-cycle buy more without
    # re-subscribing; the credits survive the monthly reset.
    pack = get_credit_pack(payment.plan_id)
    if pack is not None:
        user = await db.get(User, payment.user_id, with_for_update=True)
        if user is None:
            raise ValueError(f"Payment {payment.id} references missing user {payment.user_id}")
        user.bonus_credits += pack.credits
        payment.razorpay_payment_id = razorpay_payment_id
        payment.razorpay_signature = razorpay_signature
        payment.status = "paid"
        payment.credits_granted = pack.credits
        await db.flush()
        logger.info(
            "credit-pack %s user=%s order=%s credits=+%d bonus_now=%d",
            pack.pack_id, user.id, razorpay_order_id, pack.credits, user.bonus_credits,
        )
        return payment, True

    pricing = get_plan_pricing(payment.plan_id, payment.billing_cycle)
    if pricing is None:
        # The plan was removed between order creation and payment. Don't grant
        # — operator must reconcile manually. Still record the payment ids.
        payment.razorpay_payment_id = razorpay_payment_id
        payment.razorpay_signature = razorpay_signature
        payment.status = "failed"
        logger.error(
            "Payment %s references unknown plan %s/%s — refusing to grant credits",
            payment.id, payment.plan_id, payment.billing_cycle,
        )
        await db.flush()
        return payment, False

    user = await db.get(User, payment.user_id, with_for_update=True)
    if user is None:
        # Should never happen — FK guarantees the user existed at order time.
        raise ValueError(f"Payment {payment.id} references missing user {payment.user_id}")

    # Grant credits to the persistent BONUS bucket (survives monthly resets).
    # NOTE: one-time Orders are being repurposed as credit-pack top-ups; the
    # recurring monthly allowance is granted separately by the subscription
    # charge path (settle_and_reset_cycle). See the two-bucket model.
    credits = pricing.total_credits
    user.bonus_credits += credits

    # Upgrade plan. Don't downgrade — if a Pro user buys Plus for some reason,
    # leave them on Pro. (Rare but worth being safe.)
    plan_rank = {"free": 0, "plus": 1, "pro": 2, "unlimited": 3}
    if plan_rank.get(payment.plan_id, 0) > plan_rank.get(user.plan, 0):
        user.plan = payment.plan_id

    # Set monthly refill rate + cycle end. If the user already has a
    # billing_period_end further out (e.g. annual still running), keep the
    # later date so we don't shorten their cycle.
    user.monthly_credit_grant = max(user.monthly_credit_grant, pricing.monthly_credits)
    new_end = datetime.now(timezone.utc) + timedelta(days=pricing.cycle_days)
    if user.billing_period_end is None or new_end > user.billing_period_end:
        user.billing_period_end = new_end

    payment.razorpay_payment_id = razorpay_payment_id
    payment.razorpay_signature = razorpay_signature
    payment.status = "paid"
    payment.credits_granted = credits

    await db.flush()

    logger.info(
        "payment.success user=%s order=%s payment=%s plan=%s cycle=%s credits=+%d new_balance=%d",
        user.id, razorpay_order_id, razorpay_payment_id,
        payment.plan_id, payment.billing_cycle, credits, user.bonus_credits,
    )
    return payment, True


async def mark_payment_failed(
    db: AsyncSession,
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str | None = None,
) -> Payment | None:
    """Flip a pending payment to `failed`. Idempotent."""
    stmt = (
        select(Payment)
        .where(Payment.razorpay_order_id == razorpay_order_id)
        .with_for_update()
    )
    payment = (await db.execute(stmt)).scalar_one_or_none()
    if payment is None:
        return None
    if payment.status in ("paid", "failed"):
        # Don't overwrite a terminal state.
        return payment
    payment.status = "failed"
    if razorpay_payment_id:
        payment.razorpay_payment_id = razorpay_payment_id
    await db.flush()
    return payment


async def record_subscription_payment_failure(
    db: AsyncSession,
    payment_entity: dict,
) -> Payment | None:
    """Record a failed recurring-subscription charge (webhook `payment.failed`
    with an invoice_id). Renewal charges have no local pending row to flip —
    subscription_charge rows are only written on success — so we insert a
    `failed` row as the dunning/audit trail. No plan change here: Razorpay keeps
    retrying, and lazy expiry downgrades if the sub never recovers. Idempotent
    via the UNIQUE razorpay_payment_id. Does NOT commit.

    Returns the Payment row, or None if the event couldn't be attributed (we
    ack anyway — Razorpay retrying an unattributable event helps nobody).
    """
    payment_id = payment_entity.get("id")
    if not payment_id:
        logger.warning("subscription payment.failed without a payment id — ignoring")
        return None

    existing = (await db.execute(
        select(Payment).where(Payment.razorpay_payment_id == payment_id)
    )).scalar_one_or_none()
    if existing is not None:
        return existing

    # create-subscription stores user_id/plan_id/billing_cycle in the
    # subscription's notes; Razorpay copies notes onto each invoice payment.
    notes = payment_entity.get("notes") or {}
    user_id = notes.get("user_id")
    plan_id = notes.get("plan_id")
    billing_cycle = notes.get("billing_cycle")
    if not (user_id and plan_id and billing_cycle):
        logger.warning(
            "subscription payment.failed %s not attributable (notes=%r, error=%s) — acked without a row",
            payment_id, notes, payment_entity.get("error_description"),
        )
        return None

    import uuid
    try:
        user_uuid = uuid.UUID(str(user_id))
    except ValueError:
        logger.warning("subscription payment.failed %s carries malformed user_id %r", payment_id, user_id)
        return None
    user = await db.get(User, user_uuid)
    if user is None:
        logger.warning("subscription payment.failed %s references unknown user %s", payment_id, user_id)
        return None

    payment = Payment(
        user_id=user.id,
        kind="subscription_charge",
        razorpay_order_id=None,
        razorpay_subscription_id=None,
        razorpay_payment_id=payment_id,
        razorpay_signature=None,
        amount=int(payment_entity.get("amount") or 0),
        currency=payment_entity.get("currency") or "INR",
        plan_id=plan_id,
        billing_cycle=billing_cycle,
        amount_usd_cents=None,
        fx_rate=None,
        status="failed",
        credits_granted=None,
    )
    db.add(payment)
    await db.flush()
    logger.warning(
        "subscription charge FAILED user=%s payment=%s plan=%s/%s amount=%s %s error=%s",
        user.id, payment_id, plan_id, billing_cycle,
        payment.amount, payment.currency, payment_entity.get("error_description"),
    )
    return payment
