"""Influencer discount-code validation + redemption tracking.

A code (e.g. POORVA20) grants a 20% discount on the FIRST charge of a *new*
customer's monthly Plus/Pro subscription. The discount itself is applied by
Razorpay via an `offer_id` (see offer_id_for); this module decides
whether a code is eligible and records the attribution for engagement tracking.

Eligibility (all must hold):
  * code exists and is active, and hasn't hit max_redemptions
  * plan is plus/pro and the cycle is monthly (annual excluded by product call)
  * an Offer is configured for the charge currency
  * the user is a NEW subscriber — no prior influencer redemption, no existing
    subscription mandate, and not currently on a paid plan
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.influencer import InfluencerCode, InfluencerCodeRedemption
from app.models.subscription import Subscription
from app.models.user import User
from app.services.payments import any_offer_for_currency

logger = logging.getLogger(__name__)

ELIGIBLE_PLANS = ("plus", "pro")
ELIGIBLE_CYCLE = "monthly"


async def validate_influencer_code(
    db: AsyncSession,
    *,
    code: str | None,
    plan_id: str,
    billing_cycle: str,
    currency: str,
    user_id,
) -> tuple[InfluencerCode | None, str | None]:
    """Returns (code_row, None) when the code grants a first-month discount for
    this (plan, cycle, currency, user); otherwise (None, reason). Read-only — the
    caller increments times_redeemed / inserts the redemption inside its own txn.
    """
    if not code or not code.strip():
        return None, "no_code"

    norm = code.strip().upper()
    row = (await db.execute(
        select(InfluencerCode).where(InfluencerCode.code == norm)
    )).scalar_one_or_none()
    if row is None or not row.active:
        return None, "invalid_code"

    if plan_id not in ELIGIBLE_PLANS:
        return None, "plan_not_eligible"
    if billing_cycle != ELIGIBLE_CYCLE:
        return None, "cycle_not_eligible"
    if not any_offer_for_currency(currency):
        return None, "no_offer_configured"
    if row.max_redemptions is not None and row.times_redeemed >= row.max_redemptions:
        return None, "code_exhausted"

    # New-subscriber gate — one influencer discount per user, first paid sub only.
    # IMPORTANT: only a *charged* redemption counts as "used". An abandoned
    # checkout leaves an "applied" (pending) row that must NOT block a retry.
    prior = (await db.execute(
        select(InfluencerCodeRedemption.id)
        .where(InfluencerCodeRedemption.user_id == user_id)
        .where(InfluencerCodeRedemption.status == "charged")
    )).scalar_one_or_none()
    if prior is not None:
        return None, "already_used"

    # Likewise only an *active* subscription means "already a subscriber" — a
    # "created" row from an abandoned attempt shouldn't disqualify them.
    sub = (await db.execute(
        select(Subscription.id)
        .where(Subscription.user_id == user_id)
        .where(Subscription.status == "active")
    )).scalar_one_or_none()
    if sub is not None:
        return None, "not_new_subscriber"

    plan = (await db.execute(
        select(User.plan).where(User.id == user_id)
    )).scalar_one_or_none()
    if plan in ("plus", "pro", "unlimited"):
        return None, "not_new_subscriber"

    return row, None
