"""Create or update a workshop — the row that drives /workshop/<code>.

A future workshop is a NEW ROW here, never new schema: prices, seat limits, the
early-bird threshold and open/closed status all live in the `workshops` table.
Closing registration (and hiding the site banner) is `--status closed`.

Prices are given in RUPEES per seat, per group size, and stored in paise.

Usage:
    # inspect what's configured
    python -m scripts.create_workshop --list

    # a new workshop (early ladder 99/79/69, standard 149/129/119, 100 early seats)
    python -m scripts.create_workshop --code AWS-2026-02 \
        --title "Academic Writing & Literature Review Workshop" \
        --early 99,79,69 --standard 149,129,119 --limit 100 \
        --starts-at 2026-09-12T18:30 --status open

    # retitle / reschedule / reprice an existing one
    python -m scripts.create_workshop --code AWS-2026-01 --update \
        --title "New title" --starts-at 2026-09-12T18:30

    # stop taking registrations (page + banner go away)
    python -m scripts.create_workshop --code AWS-2026-01 --update --status closed
"""

from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

import argparse
import asyncio
from datetime import datetime

from sqlalchemy import select

from app.db import AsyncSessionLocal, init_db
from app.models.workshop import Workshop


def _ladder(arg: str) -> dict[str, int]:
    """"99,79,69" → {"1": 9900, "2": 7900, "3": 6900} (rupees → paise)."""
    parts = [p.strip() for p in arg.split(",") if p.strip()]
    if not parts:
        raise argparse.ArgumentTypeError("expected comma-separated per-seat prices, e.g. 99,79,69")
    out: dict[str, int] = {}
    for i, p in enumerate(parts, start=1):
        try:
            out[str(i)] = int(round(float(p) * 100))
        except ValueError:
            raise argparse.ArgumentTypeError(f"{p!r} is not a number")
    return out


async def _list() -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Workshop).order_by(Workshop.created_at))).scalars().all()
        if not rows:
            print("No workshops configured.")
            return
        for w in rows:
            print(
                f"{w.code:<16} {w.status:<8} {w.title}\n"
                f"{'':<16} seats sold {w.seats_sold}/{w.early_bird_seat_limit} at the early price"
                f" · max {w.max_seats_per_registration}/registration · form v{w.form_version}\n"
                f"{'':<16} pricing {w.pricing}\n"
            )


async def _upsert(args: argparse.Namespace) -> None:
    await init_db()
    starts_at = datetime.fromisoformat(args.starts_at) if args.starts_at else None

    async with AsyncSessionLocal() as db:
        existing = (await db.execute(
            select(Workshop).where(Workshop.code == args.code)
        )).scalar_one_or_none()

        if existing is not None and not args.update:
            raise SystemExit(
                f"Workshop {args.code} already exists. Pass --update to modify it "
                f"(status={existing.status}, seats_sold={existing.seats_sold})."
            )

        if existing is None:
            if not args.title:
                raise SystemExit("--title is required when creating a workshop")
            pricing = {
                "early": args.early or {"1": 9900, "2": 7900, "3": 6900},
                "standard": args.standard or {"1": 14900, "2": 12900, "3": 11900},
            }
            w = Workshop(
                code=args.code,
                title=args.title,
                subtitle=args.subtitle,
                currency=args.currency,
                pricing=pricing,
                early_bird_seat_limit=args.limit,
                max_seats_per_registration=args.max_seats,
                form_version=args.form_version,
                status=args.status,
                starts_at=starts_at,
            )
            db.add(w)
            await db.commit()
            print(f"Created {w.code} ({w.status}) — /workshop/{w.code}")
            return

        # --update: only touch what was passed. seats_sold is deliberately NOT
        # editable here — it's payment-derived state, not configuration.
        if args.title:
            existing.title = args.title
        if args.subtitle is not None:
            existing.subtitle = args.subtitle
        if args.early or args.standard:
            pricing = dict(existing.pricing or {})
            if args.early:
                pricing["early"] = args.early
            if args.standard:
                pricing["standard"] = args.standard
            existing.pricing = pricing
        if args.limit is not None:
            existing.early_bird_seat_limit = args.limit
        if args.max_seats is not None:
            existing.max_seats_per_registration = args.max_seats
        if args.form_version is not None:
            existing.form_version = args.form_version
        if args.status:
            existing.status = args.status
        if starts_at:
            existing.starts_at = starts_at
        await db.commit()
        print(f"Updated {existing.code} ({existing.status}) — /workshop/{existing.code}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Create or update a workshop")
    ap.add_argument("--list", action="store_true", help="show configured workshops and exit")
    ap.add_argument("--code", help="public slug, e.g. AWS-2026-02")
    ap.add_argument("--update", action="store_true", help="modify an existing workshop")
    ap.add_argument("--title")
    ap.add_argument("--subtitle")
    ap.add_argument("--currency", default="INR")
    ap.add_argument("--early", type=_ladder, help="per-seat early prices in rupees, e.g. 99,79,69")
    ap.add_argument("--standard", type=_ladder, help="per-seat standard prices, e.g. 149,129,119")
    ap.add_argument("--limit", type=int, default=None, help="paid seats sold at the early price (default 100)")
    ap.add_argument("--max-seats", dest="max_seats", type=int, default=None, help="people per registration (default 3)")
    ap.add_argument("--form-version", dest="form_version", type=int, default=None)
    ap.add_argument("--status", choices=["draft", "open", "closed"])
    ap.add_argument("--starts-at", dest="starts_at", help="ISO datetime, e.g. 2026-09-12T18:30")
    args = ap.parse_args()

    if args.list:
        asyncio.run(_list())
        return
    if not args.code:
        ap.error("--code is required (or use --list)")

    # Defaults only apply on create; on --update, None means "leave alone".
    if not args.update:
        if args.limit is None:
            args.limit = 100
        if args.max_seats is None:
            args.max_seats = 3
        if args.form_version is None:
            args.form_version = 1
        if not args.status:
            args.status = "draft"

    asyncio.run(_upsert(args))


if __name__ == "__main__":
    main()
