"""Generate coupon codes for credit distribution.

Usage:
    python -m scripts.gen_coupon --credits 2000 --name "John Doe"
    python -m scripts.gen_coupon --credits 0 --unlimited --name "Beta testers batch 1"
    python -m scripts.gen_coupon --credits 500 --max-uses 50 --name "NeurIPS 2025 attendees"
    python -m scripts.gen_coupon --plan pro --credits 4000 --name "Manjula"
    python -m scripts.gen_coupon --plan plus --plan-days 90 --name "Beta tester"
"""

from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

import argparse
import asyncio
import secrets
import string

from app.db import AsyncSessionLocal, init_db
from app.models.coupon import Coupon


def _gen_code(length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def create_coupon(
    credits: int,
    is_unlimited: bool,
    max_uses: int,
    name: str | None,
    plan: str | None,
    plan_days: int | None,
) -> str:
    await init_db()
    code = _gen_code()
    async with AsyncSessionLocal() as db:
        coupon = Coupon(
            code=code,
            credits=credits,
            is_unlimited=is_unlimited,
            max_redemptions=max_uses,
            name=name,
            plan=plan,
            plan_days=plan_days,
        )
        db.add(coupon)
        await db.commit()
    return code


def main():
    parser = argparse.ArgumentParser(description="Generate a coupon code")
    parser.add_argument("--credits", type=int, default=None, help="Credits to grant (default: 1000, or the plan's standard monthly credits when --plan is set)")
    parser.add_argument("--unlimited", action="store_true", help="Create unlimited/dev coupon")
    parser.add_argument("--plan", type=str, choices=["plus", "pro"], default=None, help="Grant a paid plan on redemption; --credits becomes its monthly allowance")
    parser.add_argument("--plan-days", type=int, default=30, help="Days the granted plan stays active before lapsing to free (default: 30; only with --plan)")
    parser.add_argument("--max-uses", type=int, default=1, help="Max redemptions (default: 1)")
    parser.add_argument("--name", type=str, default=None, help="Name or label for this coupon (who it was issued for)")
    args = parser.parse_args()

    if not args.name:
        parser.error("--name is required. E.g. --name \"John Doe\" or --name \"Conference batch 1\"")

    if args.plan and args.unlimited:
        parser.error("--plan and --unlimited are mutually exclusive.")

    # When granting a plan, default credits to the plan's standard monthly grant
    # (plus=6000, pro=13000) unless an explicit --credits was given.
    credits = args.credits
    if credits is None:
        if args.plan:
            from app.services.payments import PLANS
            credits = PLANS[(args.plan, "monthly")].monthly_credits
        else:
            credits = 1000

    plan_days = args.plan_days if args.plan else None

    code = asyncio.run(create_coupon(credits, args.unlimited, args.max_uses, args.name, args.plan, plan_days))

    if args.unlimited:
        label = "UNLIMITED"
    elif args.plan:
        label = f"{args.plan.upper()} plan · {credits:,} credits/mo · {plan_days}d"
    else:
        label = f"{credits:,} credits"
    uses = "unlimited uses" if args.max_uses > 100 else f"{args.max_uses} use(s)"
    print(f"\n  Coupon : {code}")
    print(f"  Name   : {args.name}")
    print(f"  Value  : {label}  ·  {uses}\n")


if __name__ == "__main__":
    main()
