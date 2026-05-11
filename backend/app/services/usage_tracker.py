"""Credit-based usage tracking for all LLM calls.

1000 credits = $1.  Formula:
    credits = (input_tokens × input_price + output_tokens × output_price) / 1_000_000 × 1000
"""

import contextvars
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AsyncSessionLocal
from app.models.usage import TokenUsage
from app.models.user import User

# Per-million-token pricing (OpenRouter) — shared with review TokenTracker
MODEL_PRICING: dict[str, tuple[float, float]] = {
    "deepseek/deepseek-v3.2": (0.25, 0.38),
    "anthropic/claude-sonnet-4-6": (3.0, 15.0),
    "anthropic/claude-sonnet-4.6": (3.0, 15.0),  # alias
    "anthropic/claude-opus-4.6": (6.0, 30.0),
    "anthropic/claude-opus-4-6": (6.0, 30.0),  # alias
    "google/gemini-3-flash-preview": (0.10, 0.40),
    "moonshotai/kimi-k2": (0.75, 3.50),
}

CREDITS_PER_DOLLAR = 1000

# Context vars to pass user/project through the agent graph
usage_user_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_user_id", default=None)
usage_project_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar("usage_project_id", default=None)


def compute_credits(model: str, input_tokens: int, output_tokens: int) -> float:
    """Compute credits for a single LLM call."""
    pricing = MODEL_PRICING.get(model)
    if not pricing:
        # Fallback: try partial match
        for key, val in MODEL_PRICING.items():
            if key in model or model in key:
                pricing = val
                break
    if not pricing:
        # Unknown model — use Sonnet pricing as conservative default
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
        )
        db.add(row)
        await db.commit()

    print(f"[USAGE] {source}: {input_tokens}in + {output_tokens}out = {credits:.2f} credits ({model})")
    return credits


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

    # Extract token counts from response
    usage = getattr(response, "usage_metadata", None) or {}
    if isinstance(usage, dict):
        input_tokens = usage.get("input_tokens", 0)
        output_tokens = usage.get("output_tokens", 0)
    else:
        input_tokens = getattr(usage, "input_tokens", 0)
        output_tokens = getattr(usage, "output_tokens", 0)

    if input_tokens == 0 and output_tokens == 0:
        # Try response_metadata fallback (some LangChain versions)
        meta = getattr(response, "response_metadata", {}) or {}
        token_usage = meta.get("token_usage") or meta.get("usage") or {}
        input_tokens = token_usage.get("prompt_tokens", 0)
        output_tokens = token_usage.get("completion_tokens", 0)
    else:
        # For reasoning models (e.g. Kimi K2), usage_metadata.output_tokens only
        # covers completion tokens. Reasoning tokens are billed separately and sit
        # in response_metadata under completion_tokens_details.reasoning_tokens.
        meta = getattr(response, "response_metadata", {}) or {}
        token_usage = meta.get("token_usage") or meta.get("usage") or {}
        details = token_usage.get("completion_tokens_details") or {}
        reasoning_tokens = details.get("reasoning_tokens", 0)
        output_tokens += reasoning_tokens

    return await record_usage(uid, pid, category, source, model, input_tokens, output_tokens)


async def get_usage_summary(user_id: str) -> dict:
    """Get usage summary for a user (coupon-based, no monthly reset)."""
    async with AsyncSessionLocal() as db:
        user = await db.get(User, user_id)
        if not user:
            return {"error": "User not found"}

        credits_limit = user.credits_limit
        is_unlimited = user.plan == "unlimited"

        # Sum ALL credits used (no period filter — coupons don't reset)
        rows = (
            await db.execute(
                select(
                    TokenUsage.category,
                    func.sum(TokenUsage.credits_used).label("total"),
                )
                .where(TokenUsage.user_id == user_id)
                .group_by(TokenUsage.category)
            )
        ).all()

        by_category = {"writing": 0.0, "research": 0.0, "review": 0.0}
        for cat, total in rows:
            if cat in by_category:
                by_category[cat] = round(total, 2)

        total_used = round(sum(by_category.values()), 2)

        return {
            "credits_used": total_used,
            "credits_limit": credits_limit,
            "by_category": by_category,
            "plan": user.plan,
            "is_unlimited": is_unlimited,
            "has_credits": is_unlimited or credits_limit > 0,
        }


async def check_quota(user_id: str) -> tuple[bool, float, str]:
    """Check if user has remaining credits. Returns (allowed, remaining, reason)."""
    summary = await get_usage_summary(user_id)
    if "error" in summary:
        return True, 0.0, ""

    if summary["is_unlimited"]:
        return True, float("inf"), ""

    if not summary["has_credits"]:
        return False, 0.0, "no_coupon"

    remaining = summary["credits_limit"] - summary["credits_used"]
    if remaining <= 0:
        return False, 0.0, "exhausted"

    return True, round(remaining, 2), ""
