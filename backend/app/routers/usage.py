"""Usage tracking & coupon redemption API."""

from datetime import datetime, timezone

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
        else:
            db_user.credits_limit += credits_added

        # Record redemption
        redemption = CouponRedemption(
            user_id=user_id,
            coupon_id=coupon.id,
            credits_added=credits_added,
        )
        db.add(redemption)
        coupon.times_redeemed += 1
        await db.commit()

        new_balance = db_user.credits_limit
        plan = db_user.plan

    print(f"[COUPON] User {str(user_id)[:8]} redeemed {code}: +{credits_added} credits (balance: {new_balance}, plan: {plan})")

    return {
        "success": True,
        "credits_added": credits_added,
        "new_balance": new_balance,
        "is_unlimited": plan == "unlimited",
        "message": "Unlimited access activated!" if plan == "unlimited" else f"Added {credits_added} credits. New balance: {new_balance}",
    }
