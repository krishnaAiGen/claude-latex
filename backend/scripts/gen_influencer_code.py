"""Create an influencer discount code (e.g. POORVA20).

A code gives a NEW customer 20% off the first month of a monthly Plus/Pro
subscription (the discount itself is applied by a Razorpay first-charge Offer —
configure RAZORPAY_OFFER_FIRST_MONTH_INR/_USD separately). This just registers
the code + influencer so the signup can be attributed for engagement tracking.

Usage:
    python -m scripts.gen_influencer_code --name "Poorva" --code POORVA20
    python -m scripts.gen_influencer_code --name "Manisha" --code MANISHA20 --percent 20
    python -m scripts.gen_influencer_code --name "Poorva"                 # code auto-derived → POORVA20
    python -m scripts.gen_influencer_code --name "Poorva" --max-uses 500  # cap total redemptions
"""

from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

import argparse
import asyncio
import re

from app.db import AsyncSessionLocal, init_db
from app.models.influencer import InfluencerCode


def _derive_code(name: str, percent: int) -> str:
    # First name, uppercased, alnum only, suffixed with the percent (POORVA20).
    base = re.sub(r"[^A-Za-z0-9]", "", name.split()[0]).upper() if name.split() else "INFLUENCER"
    return f"{base}{percent}"


async def create_code(
    code: str,
    influencer_name: str,
    influencer_handle: str | None,
    percent: int,
    max_uses: int | None,
) -> str:
    await init_db()
    async with AsyncSessionLocal() as db:
        db.add(InfluencerCode(
            code=code,
            influencer_name=influencer_name,
            influencer_handle=influencer_handle,
            percent_off=percent,
            max_redemptions=max_uses,
        ))
        await db.commit()
    return code


def main():
    parser = argparse.ArgumentParser(description="Create an influencer discount code")
    parser.add_argument("--name", type=str, required=True, help="Influencer name, e.g. \"Poorva\"")
    parser.add_argument("--code", type=str, default=None, help="Code to issue (default: derived, e.g. POORVA20)")
    parser.add_argument("--handle", type=str, default=None, help="Optional social handle / contact")
    parser.add_argument("--percent", type=int, default=20, help="Percent off the first month (default: 20)")
    parser.add_argument("--max-uses", type=int, default=None, help="Max total redemptions (default: unlimited)")
    args = parser.parse_args()

    code = (args.code or _derive_code(args.name, args.percent)).strip().upper()

    asyncio.run(create_code(code, args.name, args.handle, args.percent, args.max_uses))

    uses = "unlimited uses" if args.max_uses is None else f"{args.max_uses} use(s)"
    print(f"\n  Code       : {code}")
    print(f"  Influencer : {args.name}")
    print(f"  Discount   : {args.percent}% off first month (monthly Plus/Pro, new subscribers)  ·  {uses}\n")
    print("  Reminder: ensure RAZORPAY_OFFER_FIRST_MONTH_INR/_USD point at a")
    print("  Razorpay 'first payment only' Offer of the same percent.\n")


if __name__ == "__main__":
    main()
