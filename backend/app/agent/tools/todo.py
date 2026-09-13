"""A todo list for the editing loop.

Why a tool and not a prompt instruction
---------------------------------------
Every mature harness has one (Claude Code's TodoWrite, opencode's `todo.ts`,
dsh's `todo` package) and their system prompts push it hard. It does two things
a prompt cannot:

1. It makes the plan EXTERNAL. A multi-step request ("add a related work
   section, cite three papers, fix the bibliography") otherwise lives only in
   the model's head, and the third item is the one that gets dropped after two
   approval round-trips.
2. It makes progress VISIBLE. The user watching a 60-second turn currently sees
   a spinner and some tool chatter. A checklist that ticks over is most of why
   Claude Code *feels* competent on long work — the substance is the same, but
   the user can see it is on track.

State is per-turn and in-memory, keyed by project, cleared at the turn boundary
with the rest of the per-turn state. It is deliberately NOT persisted: a todo
list that outlives its turn becomes stale advice, and the durable equivalent is
`CONSTRAINTS.md`.
"""
from __future__ import annotations

import json
import logging

logger = logging.getLogger("agent.todo")

STATUSES = ("pending", "in_progress", "completed")

# project_id -> [{"id": int, "task": str, "status": str}]
_lists: dict[str, list[dict]] = {}

MAX_ITEMS = 20


def clear(project_id: str | None) -> None:
    if project_id is not None:
        _lists.pop(project_id, None)


def get(project_id: str | None) -> list[dict]:
    if not project_id:
        return []
    return list(_lists.get(project_id) or [])


def render(items: list[dict]) -> str:
    """The checklist as the model (and the log) sees it."""
    if not items:
        return "(no todos)"
    glyph = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}
    return "\n".join(
        f"{glyph.get(i['status'], '[ ]')} {i['id']}. {i['task']}" for i in items
    )


def set_items(project_id: str | None, tasks: list[dict]) -> tuple[list[dict], str]:
    """Replace the list. Returns (items, error_message).

    Replace rather than mutate-in-place: the model finds it far easier to resend
    the whole list with one status changed than to address items by id, and it
    removes any question of what happens to an item it forgot to mention.
    """
    if not project_id:
        return [], "No project context; the todo list is unavailable."
    if not isinstance(tasks, list):
        return [], "todos must be a list of {task, status} objects."
    if len(tasks) > MAX_ITEMS:
        return [], f"Too many todos ({len(tasks)}); keep it to {MAX_ITEMS} or fewer."

    items: list[dict] = []
    for n, raw in enumerate(tasks, 1):
        if isinstance(raw, str):
            raw = {"task": raw}
        if not isinstance(raw, dict):
            return [], f"Item {n} is not an object with a `task`."
        task = str(raw.get("task") or raw.get("content") or "").strip()
        if not task:
            return [], f"Item {n} has an empty `task`."
        status = str(raw.get("status") or "pending").strip().lower()
        if status not in STATUSES:
            return [], (
                f"Item {n} has status {status!r}; must be one of "
                f"{', '.join(STATUSES)}."
            )
        items.append({"id": n, "task": task[:200], "status": status})

    in_progress = [i for i in items if i["status"] == "in_progress"]
    if len(in_progress) > 1:
        return [], (
            "Only ONE todo may be in_progress at a time — mark the others pending "
            "or completed so the user can see what you are actually doing now."
        )

    _lists[project_id] = items
    return items, ""


async def emit(project_id: str | None, items: list[dict]) -> None:
    """Push the list to the chat so the user sees progress tick over.

    Best-effort: the same no-socket tolerance as `approval._emit_status`, so
    tests and out-of-band callers are unaffected.
    """
    try:
        from app.routers.ws import ws_ctx

        ws = ws_ctx.get()
        if ws is not None:
            await ws.send_text(json.dumps({
                "type": "todo_update",
                "todos": items,
                "rendered": render(items),
            }))
    except Exception:
        pass
