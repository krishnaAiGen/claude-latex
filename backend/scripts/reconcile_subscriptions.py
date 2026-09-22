"""Reconcile local subscription state against Razorpay (source of truth).

Context: the Razorpay webhook was never subscribed to `subscription.*` events,
so failed renewals (card declines → pending → halted at Razorpay) never reached
us. Local rows stayed `active` and users kept paid plans indefinitely. This
script repairs that drift; it is idempotent and safe to re-run.

Usage (on a host with prod env vars — DB + RAZORPAY_KEY_ID/SECRET):
    cd backend
    python -m scripts.reconcile_subscriptions              # dry-run: prints actions, commits nothing
    python -m scripts.reconcile_subscriptions --apply      # perform the writes
    python -m scripts.reconcile_subscriptions --email x@y.com   # limit to one user
    python -m scripts.reconcile_subscriptions --sub-id sub_xxx  # limit to one subscription

For each non-terminal local subscription it fetches GET /v1/subscriptions/{id}
and applies:
  - remote active/authenticated  → sync local status + current_period_end
  - remote pending               → local status "pending" (Razorpay mid-retry;
                                   plan untouched — lazy expiry enforces later)
  - remote halted/cancelled/completed/expired
        → user's paid period already lapsed: end_subscription (plan=free)
        → user's paid period still in the future (e.g. separately comped/paid):
          sync the sub status only and leave the plan for lazy expiry
  - remote created               → abandoned checkout, no action

Dry-run applies mutations in the session and rolls back, so its output is
exactly what --apply would do.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from app.config import settings
from app.db import AsyncSessionLocal
from app.models.subscription import Subscription
from app.models.user import User
from app.services.payments import end_subscription

_RAZORPAY_SUB_URL = "https://api.razorpay.com/v1/subscriptions/{}"

# Local statuses worth reconciling. Terminal rows (halted/cancelled/completed)
# already downgraded the user via end_subscription — nothing to repair.
NON_TERMINAL = ("created", "authenticated", "active", "pending", "pending_cancel")

REMOTE_TERMINAL = ("halted", "cancelled", "completed", "expired")


def _utc(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None


async def _fetch_remote(client: httpx.AsyncClient, sub_id: str) -> dict:
    res = await client.get(
        _RAZORPAY_SUB_URL.format(sub_id),
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
    )
    res.raise_for_status()
    return res.json()


async def _reconcile_one(db, client: httpx.AsyncClient, sub: Subscription) -> str:
    """Apply one subscription's remote state to the session (no commit).
    Returns a one-word action label for the summary."""
    user = await db.get(User, sub.user_id)
    email = user.email if user else f"<missing user {sub.user_id}>"
    now = datetime.now(timezone.utc)

    try:
        remote = await _fetch_remote(client, sub.razorpay_subscription_id)
    except httpx.HTTPError as e:
        print(f"ERROR  {email:40s} {sub.razorpay_subscription_id}  API call failed: {e}")
        return "error"

    remote_status = remote.get("status")
    remote_end = _utc(remote.get("current_end"))
    line = (
        f"{email:40s} {sub.razorpay_subscription_id}  "
        f"local={sub.status:14s} remote={remote_status:14s} remote_end={remote_end}"
    )

    if remote_status == sub.status and remote_status not in REMOTE_TERMINAL:
        # Still refresh the period end if Razorpay knows a newer one.
        if remote_end and remote_end != sub.current_period_end:
            sub.current_period_end = remote_end
            print(f"SYNC   {line}  → updated current_period_end")
            return "sync"
        print(f"OK     {line}")
        return "ok"

    if remote_status in ("active", "authenticated"):
        sub.status = remote_status
        if remote_end:
            sub.current_period_end = remote_end
        if remote_end and remote_end > now and user and user.billing_period_end and user.billing_period_end < now:
            # A renewal charge succeeded at Razorpay but subscription.charged
            # never reached us — credits were never granted. Don't guess here:
            # flag it so the charge can be replayed via the webhook/manually.
            print(f"WARN   {line}  → remote is paid-up but local period lapsed; "
                  f"replay subscription.charged for this sub (credits not granted)")
            return "needs-charge-replay"
        print(f"SYNC   {line}  → status/period synced")
        return "sync"

    if remote_status == "pending":
        sub.status = "pending"
        print(f"SYNC   {line}  → marked pending (Razorpay retrying; plan untouched)")
        return "sync"

    if remote_status in REMOTE_TERMINAL:
        if user and user.billing_period_end and user.billing_period_end > now:
            # e.g. a stale sub under a user whose current access was granted
            # separately (comp/one-time). Fix the row; let expiry handle the plan.
            sub.status = remote_status
            print(f"DEFER  {line}  → sub marked {remote_status}; plan kept until "
                  f"{user.billing_period_end} (separately granted)")
            return "defer"
        await end_subscription(
            db,
            razorpay_subscription_id=sub.razorpay_subscription_id,
            status=remote_status,
        )
        print(f"DOWN   {line}  → plan=free, allowance=0")
        return "downgrade"

    if remote_status == "created":
        print(f"SKIP   {line}  → abandoned checkout")
        return "skip"

    print(f"SKIP   {line}  → unhandled remote status")
    return "skip"


async def _run(apply: bool, email: str | None, sub_id: str | None) -> int:
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        print("ERROR: RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET not set in this environment.")
        return 1

    async with AsyncSessionLocal() as db:
        stmt = select(Subscription).where(Subscription.status.in_(NON_TERMINAL))
        if sub_id:
            stmt = select(Subscription).where(Subscription.razorpay_subscription_id == sub_id)
        if email:
            user_row = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
            if user_row is None:
                print(f"ERROR: no user with email {email!r}")
                return 1
            stmt = stmt.where(Subscription.user_id == user_row.id)
        subs = (await db.execute(stmt.order_by(Subscription.created_at))).scalars().all()

        if not subs:
            print("Nothing to reconcile.")
            return 0

        mode = "APPLY" if apply else "DRY-RUN"
        print(f"[{mode}] reconciling {len(subs)} subscription(s) against Razorpay\n")

        counts: dict[str, int] = {}
        async with httpx.AsyncClient(timeout=15.0) as client:
            for sub in subs:
                action = await _reconcile_one(db, client, sub)
                counts[action] = counts.get(action, 0) + 1

        print(f"\nSummary: {counts}")
        if counts.get("error"):
            await db.rollback()
            print("Razorpay API errors occurred — nothing was committed. Fix and re-run.")
            return 2
        if apply:
            await db.commit()
            print("Committed.")
        else:
            await db.rollback()
            print("Dry-run — rolled back. Re-run with --apply to commit.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile subscriptions with Razorpay.")
    parser.add_argument("--apply", action="store_true", help="Commit changes (default: dry-run).")
    parser.add_argument("--email", help="Limit to one user's subscription.")
    parser.add_argument("--sub-id", help="Limit to one razorpay_subscription_id (any status).")
    args = parser.parse_args()
    sys.exit(asyncio.run(_run(args.apply, args.email, args.sub_id)))


if __name__ == "__main__":
    main()
