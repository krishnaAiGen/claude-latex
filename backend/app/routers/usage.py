"""Usage tracking & coupon redemption API."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.middleware.auth import get_current_user
from app.models.coupon import Coupon, CouponRedemption
from app.models.user import User
from app.services.usage_tracker import get_usage_summary

router = APIRouter()


@router.get("/usage")
async def usage_summary(user: dict = Depends(get_current_user)):
    """Return the current user's token usage and credit balance."""
    return await get_usage_summary(user["id"])


class RedeemRequest(BaseModel):
    code: str


@router.post("/coupons/redeem")
async def redeem_coupon(body: RedeemRequest, user: dict = Depends(get_current_user)):
    """Redeem a coupon code to add credits to the user's balance."""
    code = body.code.strip().upper()
    user_id = user["id"]

    async with AsyncSessionLocal() as db:
        # Find coupon
        result = await db.execute(select(Coupon).where(Coupon.code == code))
        coupon = result.scalar_one_or_none()

        if not coupon:
            raise HTTPException(status_code=400, detail="Invalid coupon code.")

        # Check expiry
        if coupon.expires_at and coupon.expires_at < datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="This coupon has expired.")

        # Check max redemptions
        if coupon.times_redeemed >= coupon.max_redemptions:
            raise HTTPException(status_code=400, detail="This coupon has already been fully redeemed.")

        # Check if user already redeemed this coupon
        existing = await db.execute(
            select(CouponRedemption).where(
                CouponRedemption.user_id == user_id,
                CouponRedemption.coupon_id == coupon.id,
            )
        )
        if existing.scalar_one_or_none():
            raise HTTPException(status_code=400, detail="You have already redeemed this coupon.")

        # Apply coupon
        db_user = await db.get(User, user_id)
        if not db_user:
            raise HTTPException(status_code=404, detail="User not found.")

        credits_added = coupon.credits

        if coupon.is_unlimited:
            db_user.plan = "unlimited"
            credits_added = 0  # unlimited doesn't need numeric credits
        elif coupon.plan in ("plus", "pro"):
            # Grant a paid tier the same way a real subscription charge does:
            # the coupon's credits become this cycle's monthly allowance, and a
            # future billing_period_end keeps maybe_expire_paid_access from
            # immediately downgrading it. Upgrade-only — never demote a higher plan.
            from app.services.usage_tracker import settle_and_reset_cycle
            from app.services.payments import _plan_rank
            period_end = datetime.now(timezone.utc) + timedelta(days=coupon.plan_days or 30)
            await settle_and_reset_cycle(db, db_user, new_grant=coupon.credits, period_end=period_end)
            if _plan_rank(coupon.plan) > _plan_rank(db_user.plan):
                db_user.plan = coupon.plan
        else:
            db_user.bonus_credits += credits_added  # persists across cycle resets

        # Record redemption
        redemption = CouponRedemption(
            user_id=user_id,
            coupon_id=coupon.id,
            credits_added=credits_added,
        )
        db.add(redemption)
        coupon.times_redeemed += 1
        await db.commit()

        new_balance = db_user.bonus_credits
        plan = db_user.plan
        granted_plan = coupon.plan if coupon.plan in ("plus", "pro") else None
        plan_days = coupon.plan_days or 30

    print(f"[COUPON] User {str(user_id)[:8]} redeemed {code}: +{credits_added} credits (balance: {new_balance}, plan: {plan})")

    if plan == "unlimited":
        message = "Unlimited access activated!"
    elif granted_plan:
        message = f"Activated {granted_plan.capitalize()} plan: {credits_added:,} monthly credits, valid {plan_days} days."
    else:
        message = f"Added {credits_added} credits. New balance: {new_balance}"

    return {
        "success": True,
        "credits_added": credits_added,
        "new_balance": new_balance,
        "is_unlimited": plan == "unlimited",
        "plan": plan,
        "message": message,
    }


# ─── User Reviews ────────────────────────────────────────────────────────────

from app.models.user_review import UserReview


class ReviewRequest(BaseModel):
    rating: int
    text: str | None = None


@router.post("/reviews/user-review")
async def submit_review(body: ReviewRequest, user: dict = Depends(get_current_user)):
    if not 1 <= body.rating <= 5:
        raise HTTPException(status_code=400, detail="Rating must be 1-5")

    async with AsyncSessionLocal() as db:
        # Upsert — one review per user
        existing = await db.execute(
            select(UserReview).where(UserReview.user_id == user["id"])
        )
        review = existing.scalar_one_or_none()

        if review:
            review.rating = body.rating
            review.text = body.text
        else:
            review = UserReview(user_id=user["id"], rating=body.rating, text=body.text)
            db.add(review)

        # Set has_reviewed flag on user
        db_user = await db.get(User, user["id"])
        if db_user:
            db_user.has_reviewed = True

        await db.commit()

    return {"success": True, "message": "Thank you for your review!"}


@router.get("/reviews/user-review")
async def get_my_review(user: dict = Depends(get_current_user)):
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserReview).where(UserReview.user_id == user["id"])
        )
        review = result.scalar_one_or_none()
        if not review:
            return {"review": None}
        return {
            "review": {
                "rating": review.rating,
                "text": review.text,
                "created_at": review.created_at.isoformat() if review.created_at else None,
            }
        }


@router.get("/reviews/approved")
async def get_approved_reviews():
    """Public endpoint — returns approved reviews for landing page."""
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(UserReview, User)
            .join(User, UserReview.user_id == User.id)
            .where(UserReview.approved == True)
            .order_by(UserReview.created_at.desc())
            .limit(20)
        )
        rows = result.all()
        return {
            "reviews": [
                {
                    "rating": review.rating,
                    "text": review.text,
                    "name": u.name or "Anonymous",
                    "role": u.role,
                    "institution": u.institution,
                }
                for review, u in rows
            ]
        }
