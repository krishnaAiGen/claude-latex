"""Generate coupon codes for credit distribution.

Usage:
    python -m scripts.gen_coupon --credits 1000
    python -m scripts.gen_coupon --credits 0 --unlimited
    python -m scripts.gen_coupon --credits 500 --max-uses 50
"""

import argparse
import asyncio
import secrets
import string

from app.db import AsyncSessionLocal, init_db
from app.models.coupon import Coupon


def _gen_code(length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


async def create_coupon(credits: int, is_unlimited: bool, max_uses: int) -> str:
    await init_db()
    code = _gen_code()
    async with AsyncSessionLocal() as db:
        coupon = Coupon(
            code=code,
            credits=credits,
            is_unlimited=is_unlimited,
            max_redemptions=max_uses,
        )
        db.add(coupon)
        await db.commit()
    return code


def main():
    parser = argparse.ArgumentParser(description="Generate a coupon code")
    parser.add_argument("--credits", type=int, default=1000, help="Credits to grant (default: 1000)")
    parser.add_argument("--unlimited", action="store_true", help="Create unlimited/dev coupon")
    parser.add_argument("--max-uses", type=int, default=1, help="Max redemptions (default: 1)")
    args = parser.parse_args()

    code = asyncio.run(create_coupon(args.credits, args.unlimited, args.max_uses))

    label = "UNLIMITED" if args.unlimited else f"{args.credits} credits"
    uses = "unlimited uses" if args.max_uses > 100 else f"{args.max_uses} use(s)"
    print(f"\nCoupon created: {code}  ({label}, {uses})\n")


if __name__ == "__main__":
    main()
