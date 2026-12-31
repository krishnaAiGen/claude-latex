"""Loop hygiene for the editing ReAct loop.

Two guards, both ported in spirit from deepseek-harness
(`packages/guard/repeat-tool-reminder`) and opencode's `doom_loop` permission.

1. REPEAT GUARD. A model that has decided a tool is the answer will call it with
   identical arguments over and over, each time re-reading a result that has not
   changed. The run's hard ceiling (`settings.editor_recursion_limit*`) is a
   cliff rather than a nudge: nothing tells the model it is stuck until the run
   dies. Reminders fire at 3, 5 and 8 identical calls — advisory, never blocking,
   because a legitimate repeat does exist (re-reading a file after an edit) and
   refusing it outright would be worse than the loop.

2. TURN CALL CEILING. A cheap backstop that reports how much budget is left, so
   the model can wind down deliberately instead of hitting the cliff. This is the
   real pacing mechanism: the hard limit exists to stop a runaway, not to shape a
   normal turn, so the wind-down is derived from it rather than fixed.

Keyed by project and cleared at the turn boundary, like the rest of the per-turn
state in `approval`.
"""
from __future__ import annotations

import hashlib
import json
import logging

logger = logging.getLogger("agent.loop_guard")

# Identical-call counts at which a reminder is appended. dsh's base bundle uses
# exactly these.
REMINDER_AT = (3, 5, 8)

# Tools exempt from the repeat guard: repeating them is normal and the reminder
# would be noise. `remember_constraint` is idempotent; the approval-gated tools
# re-execute by design on an interrupt resume.
_EXEMPT = {"remember_constraint", "edit_file", "apply_patch", "create_file", "generate_figure", "create_diagram",
           "manage_files", "rename_symbol", "restore_version", "create_table", "create_scientific_image",
           "latex_diff", "switch_template", "build_submission_zip", "ask_user"}

# project_id -> {call_signature: count}
_calls: dict[str, dict[str, int]] = {}
# project_id -> total tool calls this turn
_totals: dict[str, int] = {}
# project_id -> names of the tools called this turn
_names: dict[str, set[str]] = {}

# Advisory soft ceiling, in TOOL CALLS. Must sit below the run's real ceiling so
# the model is warned while it still has room to finish cleanly rather than being
# cut off mid-edit. The default matches `recursion_limit: 50` (≈25 tool-calling
# turns); autonomous runs with a much higher ceiling and calls `set_ceiling()` at
# node entry so the warning tracks it — a notice fixed at 30 while the real limit
# is 80 would have the model winding down with two thirds of its budget unspent.
SOFT_CALL_CEILING = 30

# project_id -> soft ceiling for this run (absent → SOFT_CALL_CEILING)
_ceilings: dict[str, int] = {}

# Fraction of the hard step ceiling at which to start winding down. Two steps per
# tool call, so 0.75 of the tool-call budget leaves roughly a quarter of the run
# to finish the edit in hand, verify it, and write the summary.
_WIND_DOWN_FRACTION = 0.75


def set_ceiling(project_id: str | None, recursion_limit: int) -> None:
    """Derive this run's soft ceiling from its hard step limit. Called at node
    entry, so a resumed segment re-derives the same number."""
    if not project_id:
        return
    _ceilings[project_id] = max(10, int((recursion_limit / 2) * _WIND_DOWN_FRACTION))


def _signature(tool_name: str, args: dict) -> str:
    blob = json.dumps({"t": tool_name, "a": args}, sort_keys=True, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def clear(project_id: str | None) -> None:
    if project_id is not None:
        _calls.pop(project_id, None)
        _totals.pop(project_id, None)
        _names.pop(project_id, None)
        _ceilings.pop(project_id, None)


def called(project_id: str | None, *tools: str) -> bool:
    """Whether any of `tools` has been called this turn."""
    return not _names.get(project_id or "", set()).isdisjoint(tools)


def note_call(project_id: str | None, tool_name: str, args: dict) -> str:
    """Record a tool call and return an advisory note to append to its result.

    Returns "" in the common case, so a healthy loop pays nothing.
    """
    if not project_id:
        return ""
    _totals[project_id] = _totals.get(project_id, 0) + 1
    _names.setdefault(project_id, set()).add(tool_name)
    total = _totals[project_id]

    notes: list[str] = []

    if tool_name not in _EXEMPT:
        bucket = _calls.setdefault(project_id, {})
        sig = _signature(tool_name, args)
        bucket[sig] = bucket.get(sig, 0) + 1
        n = bucket[sig]
        if n in REMINDER_AT:
            logger.info("repeat guard: %s x%d project=%s", tool_name, n, project_id)
            notes.append(
                f"[LOOP NOTICE] You have now called `{tool_name}` {n} times with "
                "IDENTICAL arguments. The result has not changed and will not. "
                "Re-read what it already told you, then either change your "
                "approach or finish and report what you found."
            )

    ceiling = _ceilings.get(project_id, SOFT_CALL_CEILING)
    if total == ceiling:
        notes.append(
            f"[BUDGET NOTICE] {total} tool calls so far this turn. Start wrapping "
            "up: make the edit you have enough information for, or summarise what "
            "you found and what is still unresolved. The run is stopped "
            "automatically not far beyond this point."
        )
    # Second, sharper warning once the wind-down notice has plainly not landed.
    # The cliff stops the run outright, so the last useful thing we can do is get
    # the model to spend its remaining calls finishing rather than exploring.
    elif total == ceiling + max(3, ceiling // 6):
        notes.append(
            "[FINAL NOTICE] You are nearly at this turn's hard limit. Do not start "
            "anything new. Finish or abandon the change in hand, then write your "
            "summary — name what you completed and what you did not. If the run is "
            "cut off before you do, the user is left with applied edits and no "
            "account of them."
        )

    return ("\n\n" + "\n".join(notes)) if notes else ""


def wrap(tools: list, project_id_getter) -> list:
    """Return `tools` with the loop guard attached to each.

    Wrapping the tool objects rather than editing every tool body keeps the
    guard in one place and means a newly added tool is covered automatically.
    `StructuredTool` is a pydantic model, so `model_copy` gives us a clone with
    a replaced coroutine while name, description and args_schema — everything
    the model actually sees — stay identical.

    `project_id_getter` is a callable rather than a value because the tools are
    built once per node entry but the guard's state is keyed per project.
    """
    out = []
    for t in tools:
        orig = getattr(t, "coroutine", None)
        if orig is None:  # sync-only tool; nothing to wrap
            out.append(t)
            continue
        out.append(t.model_copy(update={"coroutine": _guarded(t.name, orig, project_id_getter)}))
    return out


def _guarded(name: str, orig, project_id_getter):
    async def wrapped(*args, **kwargs):
        result = await orig(*args, **kwargs)
        try:
            note = note_call(project_id_getter(), name, kwargs)
        except Exception:  # a guard must never break a tool
            logger.warning("loop guard failed for %s", name, exc_info=True)
            note = ""
        if not note:
            return result
        return f"{result}{note}" if isinstance(result, str) else result

    # Keep the coroutine's identity readable in tracebacks and logs.
    wrapped.__name__ = getattr(orig, "__name__", name)
    wrapped.__doc__ = getattr(orig, "__doc__", None)
    return wrapped


def stats(project_id: str | None) -> dict:
    if not project_id:
        return {"total": 0, "distinct": 0, "max_repeat": 0}
    bucket = _calls.get(project_id) or {}
    return {
        "total": _totals.get(project_id, 0),
        "distinct": len(bucket),
        "max_repeat": max(bucket.values(), default=0),
    }
