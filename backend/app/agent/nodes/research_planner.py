"""Dynamic per-query "response spec" (loop engineering) for research mode.

A static meta-prompt M runs a planner model on the (possibly vague) user request
to produce a STRUCTURED response specification: a refined objective + how the final
review should be structured (outline, grouping, optional comparison table, depth).

This AUGMENTS — never replaces — the static loop/synthesis prompts, which keep the
non-negotiable rules (citations, paper budget, tool mechanics, math delimiters).
The spec is rendered into clearly-delimited ADVISORY blocks. On ANY failure
``generate_response_spec`` returns None and callers fall back to today's static
behavior — zero regression. Gated behind ``settings.research_planner_enabled``.
"""
from __future__ import annotations

import json
import logging

from openai import AsyncOpenAI

from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body
# NOTE: app.services.usage_tracker is imported lazily inside generate_response_spec
# so this module (and its pure helpers) load without the DB engine.

logger = logging.getLogger("agent.research.planner")

_ALLOWED_FORMATS = {"narrative_review", "grouped_summary", "comparison_table", "annotated_list"}
_ALLOWED_GROUPING = {"by_method", "by_attack_type", "by_defense", "chronological", "by_venue", "thematic"}
_ALLOWED_DEPTH = {"brief", "standard", "comprehensive"}

_GROUPING_LABEL = {
    "by_method": "by method / technique",
    "by_attack_type": "by attack type",
    "by_defense": "by defense / mitigation",
    "chronological": "chronologically (by year)",
    "by_venue": "by venue",
    "thematic": "by theme",
}

# The static meta-prompt M. It decides STRUCTURE + SCOPE only — never citations,
# tool usage, or paper counts (those live in the static loop/synthesis prompts).
META_PROMPT = """You are a PhD-level literature-review methodologist. Given a user's (often vague) request for a literature review, produce a STRUCTURED PLAN for how the final written answer should be shaped. You decide STRUCTURE and SCOPE only — never citation rules, tool usage, or how many papers to fetch.

Output ONLY a single JSON object (no prose, no markdown, no code fences) with these keys:
- refined_objective: string — restate the request as a concrete, disambiguated objective. If it's already specific, keep it close to the original.
- domain: string — the field/subfield (e.g. "Federated Learning security").
- assumptions: array of strings — anything you inferred to fill gaps in a vague request (≤6).
- response_format: one of "narrative_review", "grouped_summary", "comparison_table", "annotated_list".
- outline: array of section titles for the review, in order (≤8).
- grouping_strategy: one of "by_method", "by_attack_type", "by_defense", "chronological", "by_venue", "thematic".
- grouping_rationale: string — one sentence on why that grouping fits this topic.
- include_table: boolean — whether a comparison table genuinely helps this request.
- table_columns: array of column names for that table (≤6, only meaningful if include_table is true).
- depth: one of "brief", "standard", "comprehensive".
- search_hints: array of short search query strings the gathering step could start from (≤5).

Pick a grouping and outline that actually fit the topic. Only set include_table when a comparison is the point (methods/attacks/defenses to compare across dimensions); otherwise false."""


def _strlist(v, cap: int) -> list[str]:
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if str(x).strip()][:cap]


def _coerce_spec(raw: dict) -> dict | None:
    """Validate + clamp the model's JSON into a safe spec, or None if unusable."""
    if not isinstance(raw, dict):
        return None
    objective = str(raw.get("refined_objective") or "").strip()
    if not objective:
        return None  # the one field we can't do without

    fmt = raw.get("response_format")
    if fmt not in _ALLOWED_FORMATS:
        fmt = "narrative_review"
    grouping = raw.get("grouping_strategy")
    if grouping not in _ALLOWED_GROUPING:
        grouping = "thematic"
    depth = raw.get("depth")
    if depth not in _ALLOWED_DEPTH:
        depth = "standard"

    include_table = bool(raw.get("include_table"))
    table_columns = _strlist(raw.get("table_columns"), 6) if include_table else []
    if include_table and not table_columns:
        include_table = False  # a table with no columns is noise

    return {
        "refined_objective": objective[:600],
        "domain": str(raw.get("domain") or "").strip()[:200],
        "assumptions": _strlist(raw.get("assumptions"), 6),
        "response_format": fmt,
        "outline": _strlist(raw.get("outline"), 8),
        "grouping_strategy": grouping,
        "grouping_rationale": str(raw.get("grouping_rationale") or "").strip()[:300],
        "include_table": include_table,
        "table_columns": table_columns,
        "depth": depth,
        "search_hints": _strlist(raw.get("search_hints"), 5),
    }


def _parse_json(text: str | None) -> dict | None:
    """Parse the model output as JSON, tolerating code fences / surrounding prose."""
    t = (text or "").strip()
    if not t:
        return None
    if t.startswith("```"):
        t = t.strip("`")
        if t[:4].lower() == "json":
            t = t[4:]
        t = t.strip()
    try:
        return json.loads(t)
    except Exception:
        i, j = t.find("{"), t.rfind("}")
        if 0 <= i < j:
            try:
                return json.loads(t[i : j + 1])
            except Exception:
                return None
        return None


async def generate_response_spec(
    user_query: str,
    chat_history: list | None = None,
    collection_hint: str | None = None,
) -> dict | None:
    """Run the planner model to produce a validated response spec, or None.

    Best-effort: any error (disabled flag, API failure, bad JSON, empty objective)
    returns None so the caller keeps today's static behavior. Bills against the
    planner model under source="research_planner" when usage context is present.
    """
    if not settings.research_planner_enabled:
        return None
    if not (user_query and user_query.strip()):
        return None

    model = settings.research_planner_model or "deepseek/deepseek-v4-flash"

    user_parts: list[str] = []
    if chat_history:
        hist = []
        for m in chat_history[-6:]:
            role = "User" if m.get("role") == "user" else "Assistant"
            hist.append(f"{role}: {(m.get('content') or '')[:300]}")
        if hist:
            user_parts.append("Conversation so far:\n" + "\n".join(hist))
    if collection_hint:
        user_parts.append(collection_hint)
    user_parts.append(f"User request:\n{user_query.strip()}")

    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    create_kwargs: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": META_PROMPT},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ],
        "max_tokens": 1000,
        "temperature": 0.2,
    }
    extras = openrouter_extra_body(model)
    if extras:
        create_kwargs["extra_body"] = extras

    # Two attempts — the planner occasionally returns a transient error or
    # unparseable JSON; a single retry keeps us from spuriously falling back to
    # the static prompt. Any final miss returns None (graceful fallback).
    for attempt in (1, 2):
        try:
            resp = await client.chat.completions.create(**create_kwargs)
        except Exception as e:
            logger.warning("[research-planner] attempt %d API call failed: %s", attempt, e)
            continue

        await _bill_planner(resp, model)

        try:
            content = resp.choices[0].message.content
        except Exception:
            content = None
        spec = _coerce_spec(_parse_json(content) or {})
        if spec:
            return spec
        logger.warning("[research-planner] attempt %d produced no usable spec", attempt)

    return None


async def _bill_planner(resp, model: str) -> None:
    """Best-effort usage record. Imported lazily so this module loads without the
    DB engine (keeps the pure helpers testable); never lets billing drop a spec."""
    try:
        from app.services.usage_tracker import (
            record_usage,
            usage_user_id_ctx,
            usage_project_id_ctx,
            usage_billed_user_id_ctx,
        )
        usage = getattr(resp, "usage", None)
        uid = usage_user_id_ctx.get()
        if usage and uid:
            await record_usage(
                uid, usage_project_id_ctx.get(), "research", "research_planner",
                model,
                getattr(usage, "prompt_tokens", 0) or 0,
                getattr(usage, "completion_tokens", 0) or 0,
                billed_user_id=usage_billed_user_id_ctx.get(),
            )
    except Exception:
        logger.warning("[research-planner] billing failed", exc_info=True)


def render_objective_for_loop(spec: dict) -> str:
    """Advisory block for the SEARCH loop — refined objective + optional seed queries."""
    parts = [
        "\n\n---",
        f"Refined objective (use this to guide what you search for): {spec['refined_objective']}",
    ]
    if spec.get("search_hints"):
        parts.append(
            "Suggested starting searches (adapt as needed):\n"
            + "\n".join(f"  - {h}" for h in spec["search_hints"])
        )
    return "\n".join(parts)


def render_spec_for_synthesis(spec: dict) -> str:
    """Advisory block for the WRITING step — how to structure the final answer.

    The static synthesis prompt's citation/grounding rules always take precedence;
    this only shapes structure.
    """
    lines = [
        "How to structure this answer (advisory — the citation and grounding rules in the system prompt take precedence):",
        f"- Objective: {spec['refined_objective']}",
        f"- Format: {spec['response_format'].replace('_', ' ')}; depth: {spec['depth']}.",
        f"- Group the papers {_GROUPING_LABEL.get(spec['grouping_strategy'], 'by theme')}.",
    ]
    if spec.get("outline"):
        lines.append(
            "- Use these sections, in order:\n"
            + "\n".join(f"    {i + 1}. {s}" for i, s in enumerate(spec["outline"]))
        )
    if spec.get("include_table") and spec.get("table_columns"):
        lines.append(
            "- Include a markdown comparison table with columns: "
            + ", ".join(spec["table_columns"]) + "."
        )
    return "\n".join(lines)
