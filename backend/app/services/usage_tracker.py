"""Credit-based usage tracking for all LLM calls.

1000 credits = $1.  Formula:
    credits = (input_tokens × input_price + output_tokens × output_price) / 1_000_000 × 1000

Concurrency / overdraft safety:
    check_quota() holds a per-user Postgres advisory lock while reading the running total
    AND inserting a pending "reservation" row. Concurrent calls from the same user serialize
    at that point, so two parallel tabs cannot both pass the gate when only one has credits.
    The reservation is voided when the real usage lands (or when the agent exits).
    A background sweeper promotes any pending row older than STALE_RESERVATION_SECONDS to
    'committed', so a process crash that skipped void_reservation cannot leak free quota.

Cancellation / partial billing:
    stream_with_tracking() consumes an LLM stream and writes a usage row in finally — so
    a CancelledError or WebSocketDisconnect mid-stream still produces a billable record
    against the tokens we have already paid the provider for.
"""

import asyncio
import contextvars
import logging
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from sqlalchemy import select, func, text, delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AsyncSessionLocal
from app.models.usage import TokenUsage
from app.models.user import User

logger = logging.getLogger(__name__)

# Per-million-token pricing (OpenRouter) — shared with review TokenTracker
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "deepseek/deepseek-v3.2": (0.25, 0.38),
    "deepseek/deepseek-v4-pro": (1.521, 3.042),
    "deepseek/deepseek-v4.0-pro": (1.521, 3.042),  # alias
    "anthropic/claude-sonnet-4-6": (3.0, 15.0),
    "anthropic/claude-sonnet-4.6": (3.0, 15.0),  # alias
    "anthropic/claude-opus-4.6": (6.0, 30.0),
    "anthropic/claude-opus-4-6": (6.0, 30.0),  # alias
    "google/gemini-3-flash-preview": (0.10, 0.40),
    "moonshotai/kimi-k2": (0.75, 3.50),
    "moonshotai/kimi-k2.6": (0.75, 3.50),  # placeholder — confirm at OpenRouter before relying on cost telemetry
}

CREDITS_PER_DOLLAR = 1000

# Worst-case credits held during an in-flight call. Sized to roughly cover one
# medium Sonnet response (≈ 1500 output tokens × $15/M ≈ 22.5 credits).
RESERVATION_CREDITS = 25.0

# Pending rows older than this are promoted to committed by the sweeper. The
# committed-at-reservation-cost outcome prevents an indefinite quota lock if a
# request never reaches void_reservation (worker crash, OS kill, etc.).
STALE_RESERVATION_SECONDS = 300

# Context vars to pass user/project/reservation through the agent graph
usage_user_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_user_id", default=None)
usage_project_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_project_id", default=None)
usage_reservation_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_reservation_id", default=None)


def compute_credits(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute credits for a single LLM call.

    Falls back to Sonnet pricing for unknown models, but logs a WARNING so the
    silent overcharge surfaces in observability instead of hiding in production.
    """
    pricing = MODEL_PRICING.get(model)
    if not pricing:
        # Fallback: try partial match
        for key, val in MODEL_PRICING.items():
            if key in model or model in key:
                pricing = val
                break
    if not pricing:
        logger.warning(
            "Unknown model '%s' — falling back to Claude Sonnet pricing (3.0/15.0). "
            "Add an explicit entry to MODEL_PRICING.",
            model,
        )
        pricing = (3.0, 15.0)
    cost_dollars = (input_tokens * pricing[0] + output_tokens * pricing[1]) / 1_000_000
    return cost_dollars * CREDITS_PER_DOLLAR


async def record_usage(
    user_id: str,
    project_id: str | None,
    category: str,
    source: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Record a single LLM call's token usage. Returns credits consumed."""
    credits = compute_credits(model, input_tokens, output_tokens)
    if credits <= 0 and input_tokens == 0 and output_tokens == 0:
        return 0.0

    async with AsyncSessionLocal() as db:
        row = TokenUsage(
            id=uuid4(),
            user_id=user_id,
            project_id=project_id,
            category=category,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            credits_used=credits,
            source=source,
            status="committed",
        )
        db.add(row)
        await db.commit()

    print(f"[USAGE] {source}: {input_tokens}in + {output_tokens}out = {credits:.2f} credits ({model})")
    return credits


def _extract_usage(response: object) -> tuple[int, int]:
    """Pull (input_tokens, output_tokens) from a LangChain response/chunk.

    Handles both `usage_metadata` (preferred) and `response_metadata.token_usage`
    fallbacks. Adds reasoning tokens for models that report them separately
    (e.g. Kimi K2, DeepSeek V4 Pro).
    """
    usage = getattr(response, "usage_metadata", None) or {}
    if isinstance(usage, dict):
        input_tokens = usage.get("input_tokens", 0) or 0
        output_tokens = usage.get("output_tokens", 0) or 0
    else:
        input_tokens = getattr(usage, "input_tokens", 0) or 0
        output_tokens = getattr(usage, "output_tokens", 0) or 0

    if input_tokens == 0 and output_tokens == 0:
        meta = getattr(response, "response_metadata", {}) or {}
        token_usage = meta.get("token_usage") or meta.get("usage") or {}
        input_tokens = token_usage.get("prompt_tokens", 0) or 0
        output_tokens = token_usage.get("completion_tokens", 0) or 0
    else:
        # Reasoning tokens (Kimi K2 / DeepSeek V4 Pro) are billed but reported separately.
        meta = getattr(response, "response_metadata", {}) or {}
        token_usage = meta.get("token_usage") or meta.get("usage") or {}
        details = token_usage.get("completion_tokens_details") or {}
        reasoning_tokens = details.get("reasoning_tokens", 0) or 0
        output_tokens += reasoning_tokens

    return input_tokens, output_tokens


async def track_llm_response(
    category: str,
    source: str,
    model: str,
    response: object,
    user_id: str | None = None,
    project_id: str | None = None,
) -> float:
    """Extract tokens from a LangChain response and record usage.

    Falls back to context vars for user_id/project_id if not provided.
    """
    uid = user_id or usage_user_id_ctx.get()
    pid = project_id or usage_project_id_ctx.get()
    if not uid:
        return 0.0

    input_tokens, output_tokens = _extract_usage(response)
    return await record_usage(uid, pid, category, source, model, input_tokens, output_tokens)


async def stream_with_tracking(
    llm,
    msgs,
    category: str,
    source: str,
    model: str,
):
    """Stream an LLM response, accumulating chunks, and always record usage in finally.

    Returns the accumulated AIMessageChunk on clean completion. On CancelledError
    (client disconnected, stop button) the partial accumulation is billed and the
    cancellation propagates so callers can react normally.

    Token-count source of truth:
      1. accumulated.usage_metadata if the provider streamed it (preferred).
      2. response_metadata.token_usage fallback (older LangChain shapes).
      3. Char/4 estimate from prompt and accumulated content if neither is present —
         worst case, we still bill something proportional to what was generated.
    """
    accumulated = None
    try:
        async for chunk in llm.astream(msgs):
            accumulated = chunk if accumulated is None else accumulated + chunk
        return accumulated
    finally:
        try:
            await _flush_stream_usage(category, source, model, accumulated, msgs)
        except Exception as e:
            logger.warning("stream_with_tracking flush failed: %s", e)


async def _flush_stream_usage(category, source, model, accumulated, msgs) -> None:
    if accumulated is None:
        return

    input_tokens, output_tokens = _extract_usage(accumulated)

    if input_tokens == 0 and output_tokens == 0:
        # Estimation fallback — used when the stream was cancelled before the
        # provider sent its usage event (common for OpenAI-compatible streams).
        # Per-char heuristic of 4 chars/token is the standard rough estimate.
        prompt_chars = 0
        for m in msgs or []:
            c = getattr(m, "content", "")
            if isinstance(c, str):
                prompt_chars += len(c)
            elif isinstance(c, list):
                for part in c:
                    if isinstance(part, dict):
                        t = part.get("text") or ""
                        prompt_chars += len(t) if isinstance(t, str) else 0
        if prompt_chars:
            input_tokens = max(1, prompt_chars // 4)
        content = getattr(accumulated, "content", "") or ""
        if isinstance(content, str) and content:
            output_tokens = max(1, len(content) // 4)
        if input_tokens == 0 and output_tokens == 0:
            return

    uid = usage_user_id_ctx.get()
    pid = usage_project_id_ctx.get()
    if not uid:
        return
    await record_usage(uid, pid, category, source, model, input_tokens, output_tokens)


# ─── Quota / reservations ──────────────────────────────────────────────────

async def check_quota(user_id: str) -> tuple[bool, float, str, str | None]:
    """Check quota and atomically reserve credits for an in-flight call.

    Returns (allowed, remaining, reason, reservation_id). `reservation_id` is
    set when allowed=True and is the id of a pending TokenUsage row holding
    RESERVATION_CREDITS against this user's balance. The caller MUST eventually
    call void_reservation(reservation_id) (or let the sweeper commit it as a
    fallback) to release the hold.

    Reasons when allowed=False: "no_coupon" (user has never redeemed any credits)
    or "exhausted" (sum of committed + pending usage ≥ credits_limit).

    Concurrency: acquires pg_advisory_xact_lock on hashtext(user_id) so two
    concurrent quota checks for the same user serialize through this section.
    Lock auto-releases at commit; no orphan-lock risk.
    """
    async with AsyncSessionLocal() as db:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:uid))").bindparams(uid=user_id)
        )

        user = await db.get(User, user_id)
        if not user:
            await db.commit()
            return True, 0.0, "", None

        if user.plan == "unlimited":
            await db.commit()
            return True, float("inf"), "", None

        if user.credits_limit == 0:
            await db.commit()
            return False, 0.0, "no_coupon", None

        # Count BOTH committed usage AND outstanding pending reservations.
        total_row = await db.execute(
            select(func.coalesce(func.sum(TokenUsage.credits_used), 0.0))
            .where(TokenUsage.user_id == user_id)
            .where(TokenUsage.status.in_(("committed", "pending")))
        )
        used = float(total_row.scalar() or 0.0)
        remaining = user.credits_limit - used

        if remaining <= 0:
            await db.commit()
            return False, 0.0, "exhausted", None

        # Hold a worst-case slice so a parallel call from the same user sees
        # it counted and is gated correctly.
        reservation = TokenUsage(
            id=uuid4(),
            user_id=user_id,
            project_id=None,
            category="reservation",
            model="reservation",
            input_tokens=0,
            output_tokens=0,
            credits_used=min(RESERVATION_CREDITS, max(remaining, 0.0)),
            source="reservation",
            status="pending",
        )
        db.add(reservation)
        await db.commit()
        return True, round(remaining, 2), "", str(reservation.id)


async def void_reservation(reservation_id: str | None) -> None:
    """Delete a pending reservation row. Safe to call repeatedly or with None.

    Called by request handlers in finally blocks once the real usage row has
    been written (or the request bailed before any LLM call).
    """
    if not reservation_id:
        return
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(
                delete(TokenUsage).where(
                    TokenUsage.id == reservation_id,
                    TokenUsage.status == "pending",
                )
            )
            await db.commit()
    except Exception as e:
        logger.warning("void_reservation(%s) failed: %s", reservation_id, e)


async def sweep_stale_reservations() -> int:
    """Promote pending rows older than STALE_RESERVATION_SECONDS to committed.

    The 'committed' transition keeps RESERVATION_CREDITS as a held charge so a
    worker crash mid-call can't be exploited for free quota. Idempotent;
    returns the number of rows promoted.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=STALE_RESERVATION_SECONDS)
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            update(TokenUsage)
            .where(TokenUsage.status == "pending")
            .where(TokenUsage.created_at < cutoff)
            .values(status="committed")
        )
        await db.commit()
        return int(result.rowcount or 0)


async def run_reservation_sweeper(interval_seconds: int = 60) -> None:
    """Background task — sweeps stale reservations on a loop. Launched on app startup."""
    while True:
        try:
            n = await sweep_stale_reservations()
            if n:
                print(f"[USAGE] Swept {n} stale reservation(s) → committed")
        except Exception as e:
            logger.warning("Reservation sweeper iteration failed: %s", e)
        try:
            await asyncio.sleep(interval_seconds)
        except asyncio.CancelledError:
            return


# ─── User-facing summary ───────────────────────────────────────────────────

async def get_usage_summary(user_id: str) -> dict:
    """Get usage summary for a user. Excludes pending reservations from the
    visible total so transient holds don't flash into the credits-used UI."""
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        if not user:
            return {"error": "User not found"}

        credits_limit = user.credits_limit
        is_unlimited = user.plan == "unlimited"

        rows = (
            await db.execute(
                select(
                    TokenUsage.category,
                    func.sum(TokenUsage.credits_used).label("total"),
                )
                .where(TokenUsage.user_id == user_id)
                .where(TokenUsage.status == "committed")
                .group_by(TokenUsage.category)
            )
        ).all()

        by_category = {"writing": 0.0, "research": 0.0, "review": 0.0}
        for cat, total in rows:
            if cat in by_category:
                by_category[cat] = round(float(total or 0.0), 2)

        total_used = round(sum(by_category.values()), 2)

        return {
            "credits_used": total_used,
            "credits_limit": credits_limit,
            "by_category": by_category,
            "plan": user.plan,
            "is_unlimited": is_unlimited,
            "has_credits": is_unlimited or credits_limit > 0,
        }
