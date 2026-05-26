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
    monthly_credits: int    # credits per billing month
    cycle_days: int         # how many days until refresh

    @property
    def total_credits(self) -> int:
        # Annual buyers get 12× upfront; monthly buyers get one month's worth.
        return self.monthly_credits * (12 if self.billing_cycle == "annual" else 1)


# Source of truth for prices and credit grants. The frontend `PLANS` array in
# billing/page.tsx is presentational only — never trust the client to tell us
# the price. Keep these in sync manually if pricing changes.
PLANS: dict[tuple[str, str], PlanPricing] = {
    ("plus", "monthly"): PlanPricing("plus", "monthly", amount_usd_cents=1_200,  monthly_credits=7_000,  cycle_days=30),
    ("plus", "annual"):  PlanPricing("plus", "annual",  amount_usd_cents=12_000, monthly_credits=7_000,  cycle_days=365),
    ("pro",  "monthly"): PlanPricing("pro",  "monthly", amount_usd_cents=2_500,  monthly_credits=15_000, cycle_days=30),
    ("pro",  "annual"):  PlanPricing("pro",  "annual",  amount_usd_cents=25_000, monthly_credits=15_000, cycle_days=365),
}


def get_plan_pricing(plan_id: str, billing_cycle: str) -> PlanPricing | None:
    return PLANS.get((plan_id, billing_cycle))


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

    # Grant credits. `credits_limit` is a running balance, not a cap — adding
    # to it mirrors what the coupon redemption flow does (see usage.py).
    credits = pricing.total_credits
    user.credits_limit += credits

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
        payment.plan_id, payment.billing_cycle, credits, user.credits_limit,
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
