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

from langchain_core.callbacks import AsyncCallbackHandler
from sqlalchemy import select, func, text, delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AsyncSessionLocal
from app.models.usage import TokenUsage
from app.models.user import User, Project

logger = logging.getLogger(__name__)

# Per-million-token pricing (OpenRouter) — shared with review TokenTracker
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "deepseek/deepseek-v3.2": (0.25, 0.38),
    "deepseek/deepseek-v4-flash-0731": (0.20, 0.80),
    # Retired ids — kept so historical usage rows still price correctly.
    "deepseek/deepseek-v4-pro": (1.521, 3.042),
    "deepseek/deepseek-v4.0-pro": (1.521, 3.042),  # alias
    "deepseek/deepseek-v4-flash": (0.15, 0.30),
    "openai/gpt-4.1-nano": (0.10, 0.40),
    "anthropic/claude-sonnet-5": (2.0, 10.0),
    "anthropic/claude-opus-4.6": (6.0, 30.0),
    "anthropic/claude-opus-4-6": (6.0, 30.0),  # alias
    "google/gemini-3-flash-preview": (0.50, 3.00),
    "google/gemini-3.5-flash": (1.50, 9.00),
    "xiaomi/mimo-v2.5": (0.14, 0.28),
    "moonshotai/kimi-k2": (0.75, 3.50),
    "moonshotai/kimi-k2.6": (0.75, 3.50),  # placeholder — confirm at OpenRouter before relying on cost telemetry
    "z-ai/glm-5.2": (0.60, 2.20),  # placeholder — confirm at OpenRouter before relying on cost telemetry
    "z-ai/glm-5.3-flash": (0.15, 0.50),  # code-mode default; verified at OpenRouter 2026-09-23
    # Image generation. Output tokens ARE the picture: a 1024×1024 render bills
    # 1290 completion tokens ≈ $0.039. Rates derived from an observed response's
    # cost_details (0.0387/1290 → $30/M out; 3.9e-06/13 → $0.30/M in), so the
    # token-based path below prices a render correctly with no per-image branch.
    "google/gemini-2.5-flash-image": (0.30, 30.0),
}

# Tiered pricing — rate changes at a per-request input-token threshold.
# Each entry: {threshold, below: (in_price, out_price), above: (in_price, out_price)} — all per million.
# When input_tokens <= threshold use `below` rates; else `above` rates apply to BOTH input and output.
# Matches how Google bills Gemini Pro models (high-context tier kicks in on the request's input size).
MODEL_PRICING_TIERED: dict[str, dict] = {
    "google/gemini-3.1-pro-preview": {
        "threshold": 200_000,
        "below": (2.0, 12.0),
        "above": (4.0, 18.0),
    },
}

CREDITS_PER_DOLLAR = 1000

# Credits held during an in-flight call to gate concurrent same-user requests.
# Real cost is committed post-hoc by record_usage / stream_with_tracking, so this
# is a concurrency/crash placeholder, NOT the actual charge. Kept deliberately
# small relative to the 250-credit free grant: an orphaned hold (worker crash →
# promoted to committed by the sweeper, or any path that fails to flush) only
# burns this much, so a single leak can't falsely lock a user out. The trade-off
# is slightly looser concurrency gating, which the post-hoc commit corrects.
RESERVATION_CREDITS = 50.0

# Pending rows older than this are promoted to committed by the sweeper. The
# committed-at-reservation-cost outcome prevents an indefinite quota lock if a
# request never reaches void_reservation (worker crash, OS kill, etc.).
# Must sit comfortably above the longest legitimate agent run: a research /
# multi-step writing call can stream for many minutes, and promoting its hold
# mid-flight makes it count as committed against concurrent same-user gating.
# void_reservation deletes the hold regardless of status, so a promoted hold no
# longer leaks — but a longer fuse keeps in-flight holds out of the committed
# total for normal long calls while still catching genuine crashes.
STALE_RESERVATION_SECONDS = 1800

# Far-past anchor for users whose cycle_anchor is NULL (shouldn't happen after
# migration 028, but keeps the math total-spend-based rather than crashing).
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _spendable_remaining(grant: float, cycle_used: float, bonus: float) -> float:
    """Two-bucket remaining = monthly allowance left + bonus left after overflow.

        allowance_remaining = max(0, grant - cycle_used)
        overflow            = max(0, cycle_used - grant)   # spilled past allowance
        bonus_remaining     = max(0, bonus - overflow)

    For free users (grant=0) this degrades to a pure bonus ledger
    (remaining = bonus - cycle_used), matching the pre-two-bucket behavior.
    """
    allowance_remaining = max(0.0, grant - cycle_used)
    overflow = max(0.0, cycle_used - grant)
    bonus_remaining = max(0.0, bonus - overflow)
    return allowance_remaining + bonus_remaining


async def _cycle_usage(db: AsyncSession, billed_user_id: str, anchor: datetime) -> float:
    """Sum committed + pending credits the billed user has spent since `anchor`."""
    row = await db.execute(
        select(func.coalesce(func.sum(TokenUsage.credits_used), 0.0))
        .where(TokenUsage.billed_user_id == billed_user_id)
        .where(TokenUsage.status.in_(("committed", "pending")))
        .where(TokenUsage.created_at >= anchor)
    )
    return float(row.scalar() or 0.0)


async def settle_and_reset_cycle(
    db: AsyncSession,
    user: User,
    *,
    new_grant: int,
    period_end: datetime | None,
) -> None:
    """Bank the just-ended cycle's bonus overflow, then start a fresh cycle.

    Called when a new billing cycle begins (a successful subscription charge).
    The ending cycle may have spilled past its allowance into bonus_credits; we
    deduct that overflow from the stored bonus balance BEFORE moving the anchor,
    so the next cycle's _spendable_remaining math starts clean. Then reset the
    allowance: grant=new_grant, anchor=now, billing_period_end=period_end.

    Does NOT commit — caller owns the transaction.
    """
    anchor = user.cycle_anchor or _EPOCH
    cycle_used = await _cycle_usage(db, str(user.id), anchor)
    overflow = max(0.0, cycle_used - user.monthly_credit_grant)
    user.bonus_credits = max(0, int(round(user.bonus_credits - overflow)))
    user.monthly_credit_grant = new_grant
    user.cycle_anchor = datetime.now(timezone.utc)
    user.billing_period_end = period_end


# Context vars to pass user/project/reservation through the agent graph.
# `billed_user_id` is set by check_quota — usually the project owner, equal to
# `user_id` when there's no project context (solo AI calls outside a project).
usage_user_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_user_id", default=None)
usage_project_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_project_id", default=None)
usage_billed_user_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_billed_user_id", default=None)
usage_reservation_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_reservation_id", default=None)


def compute_credits(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute credits for a single LLM call.

    Falls back to Sonnet pricing for unknown models, but logs a WARNING so the
    silent overcharge surfaces in observability instead of hiding in production.
    """
    # Tiered models (e.g. Gemini 3.1 Pro at 200K input-tokens threshold).
    # If the request's input_tokens crosses the threshold, BOTH input and output
    # are billed at the higher rate for that request.
    tiered = MODEL_PRICING_TIERED.get(model)
    if not tiered:
        for key, val in MODEL_PRICING_TIERED.items():
            if key in model or model in key:
                tiered = val
                break
    if tiered:
        rates = tiered["below"] if input_tokens <= tiered["threshold"] else tiered["above"]
        cost_dollars = (input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000
        return cost_dollars * CREDITS_PER_DOLLAR

    pricing = MODEL_PRICING.get(model)
    if not pricing:
        # Fallback: try partial match
        for key, val in MODEL_PRICING.items():
            if key in model or model in key:
                pricing = val
                break
    if not pricing:
        logger.warning(
            "Unknown model '%s' — falling back to Claude Sonnet pricing (2.0/10.0). "
            "Add an explicit entry to MODEL_PRICING.",
            model,
        )
        pricing = (2.0, 10.0)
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
    billed_user_id: str | None = None,
) -> float:
    """Record a single LLM call's token usage. Returns credits consumed.

    `billed_user_id` is the user whose credit balance pays for this call.
    For project AI it's the project owner; for non-project AI it's the caller.
    If omitted, falls back to caller (legacy callers that don't yet pass it).
    """
    credits = compute_credits(model, input_tokens, output_tokens)
    if credits <= 0 and input_tokens == 0 and output_tokens == 0:
        return 0.0

    async with AsyncSessionLocal() as db:
        row = TokenUsage(
            id=uuid4(),
            user_id=user_id,
            billed_user_id=billed_user_id or user_id,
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

    print(f"[USAGE] {source}: {input_tokens}in + {output_tokens}out = {credits:.2f} credits ({model}) [billed={billed_user_id or user_id}]")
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
    bid = usage_billed_user_id_ctx.get()
    if not uid:
        return 0.0

    input_tokens, output_tokens = _extract_usage(response)
    return await record_usage(uid, pid, category, source, model, input_tokens, output_tokens, billed_user_id=bid)


_billing_tasks: set[asyncio.Task] = set()


class CallCollector(AsyncCallbackHandler):
    """Remembers every completed call of the model it is attached to, for billing.

    Agents used to bill from the message list they held at the end. A run that was
    stopped, stalled or parked on an edit card never got that far, so the calls it
    had already paid the provider for were recorded for nobody.
    """

    def __init__(self) -> None:
        self._calls: list[object] = []

    async def on_llm_end(self, response, **kwargs) -> None:
        for batch in response.generations:
            for gen in batch:
                message = getattr(gen, "message", None)
                if message is not None:
                    self._calls.append(message)

    async def bill(self, category: str, source: str, model: str) -> None:
        """Record the calls not yet billed. Safe at every exit: each is billed once,
        and a cancelled caller cannot interrupt the write."""
        calls, self._calls = self._calls, []
        if not calls:
            return

        async def write() -> None:
            for message in calls:
                try:
                    await track_llm_response(category, source, model, message)
                except Exception:
                    logger.warning("could not bill a %s call", source, exc_info=True)

        task = asyncio.create_task(write())
        _billing_tasks.add(task)
        task.add_done_callback(_billing_tasks.discard)
        await asyncio.shield(task)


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
    bid = usage_billed_user_id_ctx.get()
    if not uid:
        return
    await record_usage(uid, pid, category, source, model, input_tokens, output_tokens, billed_user_id=bid)


# ─── Quota / reservations ──────────────────────────────────────────────────

async def check_quota(
    user_id: str,
    project_id: str | None = None,
) -> tuple[bool, float, str, str | None, str]:
    """Check quota and atomically reserve credits for an in-flight call.

    Returns (allowed, remaining, reason, reservation_id, billed_user_id).

    `billed_user_id` is who pays for the call — usually the project owner when
    `project_id` is supplied, else the caller. The caller MUST stash this in
    `usage_billed_user_id_ctx` so record_usage / stream_with_tracking write
    the correct attribution on the final usage row.

    Reasons when allowed=False:
      - "no_coupon": billing user has 0 credits and no recurring grant
      - "exhausted": billing user has used all their credits this period
      - "owner_not_paid": the project owner is on the free plan (no recurring
        credits) AND has 0 balance — collaborators see "owner needs to top up"

    Concurrency: acquires pg_advisory_xact_lock on hashtext(billed_user_id),
    NOT the caller. Two collaborators both compiling AI calls against the same
    owner's project will serialize through the owner's lock, so they can't
    both pass when only one budget slot remains.
    """
    # Resolve who pays. project_id → project owner; else caller.
    async with AsyncSessionLocal() as db_lookup:
        billed_user_id = user_id
        if project_id:
            project = await db_lookup.get(Project, project_id)
            if project is not None:
                billed_user_id = str(project.user_id)

    async with AsyncSessionLocal() as db:
        # Lock against the BILLING user — that's whose balance is at risk.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:uid))").bindparams(uid=billed_user_id)
        )

        biller = await db.get(User, billed_user_id)
        if not biller:
            await db.commit()
            return True, 0.0, "", None, billed_user_id

        # Lazily expire a lapsed paid period (no renewing subscription) so the
        # allowance below is zeroed and the plan is current. Mutates biller in
        # place; persisted by whichever return-branch commit runs below.
        from app.services.payments import maybe_expire_paid_access
        await maybe_expire_paid_access(db, biller)

        if biller.plan == "unlimited":
            await db.commit()
            return True, float("inf"), "", None, billed_user_id

        # Two-bucket balance: monthly allowance (usage since cycle_anchor counted
        # against monthly_credit_grant) + persistent bonus_credits. Counts BOTH
        # committed usage AND outstanding pending reservations, against the BILLED
        # user (so a collaborator's spend counts against the owner's allowance).
        anchor = biller.cycle_anchor or _EPOCH
        cycle_used = await _cycle_usage(db, billed_user_id, anchor)
        remaining = _spendable_remaining(
            biller.monthly_credit_grant, cycle_used, biller.bonus_credits
        )

        if remaining <= 0:
            await db.commit()
            # No allowance AND no bonus. Distinguish a free user who needs a plan/
            # coupon from a paid user who's burned through this cycle, so the
            # frontend shows the right message (collaborators on a broke owner's
            # project get "owner needs to top up").
            no_allowance = biller.monthly_credit_grant == 0 and biller.bonus_credits == 0
            if no_allowance and biller.plan == "free":
                reason = "owner_not_paid" if billed_user_id != user_id else "no_coupon"
            else:
                reason = "exhausted"
            return False, 0.0, reason, None, billed_user_id

        # Hold a worst-case slice. The reservation is recorded with both
        # `user_id` (the caller) and `billed_user_id` (the owner) so the next
        # parallel quota check sees it counted under the owner's balance.
        reservation = TokenUsage(
            id=uuid4(),
            user_id=user_id,
            billed_user_id=billed_user_id,
            project_id=project_id,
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
        return True, round(remaining, 2), "", str(reservation.id), billed_user_id


async def payer_with_credit(user_id: str, project_id: str) -> str | None:
    """Who pays for a call on this project, or None if they are out of credits.

    Reserves nothing, so it is only for calls costing a fraction of a credit,
    made often. check_quota's hold would, for someone nearly out, refuse the
    agent's next step because they happened to be typing.
    """
    async with AsyncSessionLocal() as db:
        project = await db.get(Project, project_id)
        payer = await db.get(User, project.user_id if project else user_id)
        if payer is None:
            return None
        if payer.plan == "unlimited":
            return str(payer.id)
        used = await _cycle_usage(db, str(payer.id), payer.cycle_anchor or _EPOCH)
        left = _spendable_remaining(payer.monthly_credit_grant, used, payer.bonus_credits)
        return str(payer.id) if left > 0 else None


async def void_reservation(reservation_id: str | None) -> None:
    """Delete a reservation row by id. Safe to call repeatedly or with None.

    Called by request handlers in finally blocks once the real usage row has
    been written (or the request bailed before any LLM call).

    Deletes by id REGARDLESS of status. A long call (> STALE_RESERVATION_SECONDS)
    can have its still-in-flight hold promoted from 'pending' to 'committed' by
    sweep_stale_reservations() before the handler reaches this finally. Filtering
    on status='pending' (as we used to) left that promoted hold undeleted, so the
    call was double-billed: the full RESERVATION_CREDITS hold PLUS its real usage
    row, leaking up to ~300 phantom credits per long call.
    `reservation_id` is the unique id of the reservation row only — real usage
    rows have distinct ids — so deleting by id alone never touches real usage.

    This does NOT reopen the free-quota exploit the sweeper guards: that case is
    a worker crash where void_reservation is never called at all, so nothing
    deletes the promoted-to-committed hold. This change only affects the normal
    completion path, where the hold must always be released.
    """
    if not reservation_id:
        return
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(
                delete(TokenUsage).where(TokenUsage.id == reservation_id)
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
    """Get usage summary for a user — i.e. what was charged to THEIR balance.

    Counts rows where `billed_user_id == user_id`, so AI calls collaborators
    made inside this user's projects show up here (and AI calls this user made
    inside someone else's project do NOT). Excludes pending reservations from
    the visible total so transient holds don't flash into the credits-used UI.
    """
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        if not user:
            return {"error": "User not found"}

        is_unlimited = user.plan == "unlimited"

        # Two-bucket spendable balance (allowance left this cycle + bonus).
        anchor = user.cycle_anchor or _EPOCH
        cycle_used = await _cycle_usage(db, user_id, anchor)
        remaining = _spendable_remaining(
            user.monthly_credit_grant, cycle_used, user.bonus_credits
        )

        rows = (
            await db.execute(
                select(
                    TokenUsage.category,
                    func.sum(TokenUsage.credits_used).label("total"),
                )
                .where(TokenUsage.billed_user_id == user_id)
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
            "credits_remaining": round(remaining, 2),
            "monthly_allowance": user.monthly_credit_grant,
            "bonus_credits": user.bonus_credits,
            # Back-compat: this cycle's total budget (allowance + bonus).
            "credits_limit": user.monthly_credit_grant + user.bonus_credits,
            "by_category": by_category,
            "plan": user.plan,
            "is_unlimited": is_unlimited,
            "has_credits": is_unlimited or remaining > 0,
        }
