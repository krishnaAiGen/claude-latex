"""Per-turn memoization for expensive, side-effecting agent tools.

Why this exists
---------------
The editor_agent node re-executes from its top on every interrupt resume (see
`app/agent/tools/approval.py`), which means the inner ReAct loop replays its
whole path to reach the NEXT pending edit. Read-only tools therefore run again —
and for the retrieval tools that is not merely wasted work:

* `deep_read` re-charges the per-turn passage budget on every replay. With two or
  three approvals in a turn the budget is exhausted and the model is told
  "further reads will return nothing", so it silently drops to abstract level —
  the "it can't link the references even after two minutes" failure.
* `paper_search` re-hits Semantic Scholar, paying latency and rate limit for a
  result the loop already had.

Caching the tool's RESULT STRING (not the intermediate computation) fixes both:
a replay returns the identical bytes, charges nothing, and keeps the loop's
observations stable across resumes — which also makes the replay more likely to
follow the same path it took the first time.

Lifetime is one turn, keyed by project. Cleared from `approval.clear_resolved`,
the established writing-mode turn boundary — deliberately NOT from the node,
which re-runs on every resume and would drop the cache exactly when it is needed.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger("agent.turn_cache")

# project_id -> {call_key: result_string}
_results: dict[str, dict[str, str]] = {}

# Hard ceiling per project per turn, so a pathological loop can't grow the cache
# without bound. Far above any real turn's distinct tool calls.
_MAX_ENTRIES = 256


def call_key(tool_name: str, args: dict) -> str:
    """Stable key for a tool call. `sort_keys` so argument order can't split the
    cache, and the tool name is part of the key so two tools can't collide."""
    blob = json.dumps({"t": tool_name, "a": args}, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def clear(project_id: str | None) -> None:
    """Drop a project's cache. Called at the turn boundary."""
    if project_id is not None:
        _results.pop(project_id, None)
        _values.pop(project_id, None)


def peek(project_id: str | None, tool_name: str, args: dict) -> str | None:
    """Cached result, or None. Exposed for tests and for callers that want to
    branch before doing setup work."""
    if not project_id:
        return None
    return _results.get(project_id, {}).get(call_key(tool_name, args))


def store(project_id: str | None, tool_name: str, args: dict, result: str) -> None:
    if not project_id:
        return
    bucket = _results.setdefault(project_id, {})
    if len(bucket) >= _MAX_ENTRIES:
        return
    bucket[call_key(tool_name, args)] = result


async def cached(
    project_id: str | None,
    tool_name: str,
    args: dict,
    compute: Callable[[], Awaitable[str]],
) -> str:
    """Return the memoized result for this (tool, args) within the turn, else run
    `compute` and memoize it.

    With no `project_id` there is no turn to scope to, so this degrades to a plain
    call — never a silent no-cache bug in a real run, because both call sites
    derive the key from the run context the node binds on entry.
    """
    hit = peek(project_id, tool_name, args)
    if hit is not None:
        logger.info("turn_cache HIT %s project=%s", tool_name, project_id)
        from app.agent import turn_metrics

        turn_metrics.turn_cache_hit(project_id)
        return hit
    result = await compute()
    store(project_id, tool_name, args, result)
    return result


def stats(project_id: str | None) -> dict:
    """Entry count for the project's current turn — used by the metrics line."""
    if not project_id:
        return {"entries": 0}
    return {"entries": len(_results.get(project_id, {}))}


# ── Non-string payloads ───────────────────────────────────────────────────────
#
# The store above holds tool RESULT STRINGS. Some per-turn work produces a Python
# value instead — `_load_project_index` returns a list of dicts and runs a DB
# query. The editor_agent node re-executes from its top on every Accept (its
# Python body does; the inner ReAct loop is checkpointed by LangGraph and does
# not), so that query fires once per approval for a result that cannot change
# within the turn.

_values: dict[str, dict[str, object]] = {}


def clear_values(project_id: str | None) -> None:
    if project_id is not None:
        _values.pop(project_id, None)


async def cached_value(
    project_id: str | None,
    name: str,
    args: dict,
    compute: Callable[[], Awaitable[object]],
) -> object:
    """Memoize a non-string per-turn computation. Same turn lifetime as `cached`.

    A `None` result is cached too (via a sentinel), so a legitimately-empty
    lookup is not recomputed on every resume.
    """
    if not project_id:
        return await compute()
    bucket = _values.setdefault(project_id, {})
    key = call_key(name, args)
    if key in bucket:
        logger.info("turn_cache VALUE HIT %s project=%s", name, project_id)
        from app.agent import turn_metrics

        turn_metrics.turn_cache_hit(project_id)
        return bucket[key]
    result = await compute()
    if len(bucket) < _MAX_ENTRIES:
        bucket[key] = result
    return result
