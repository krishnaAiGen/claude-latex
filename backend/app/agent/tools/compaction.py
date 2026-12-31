"""In-turn compaction for the editing loop's message list.

The problem
-----------
A ReAct turn re-sends its ENTIRE message list on every call. A turn that reads
three files, greps twice, compiles and makes two edits is re-uploading every one
of those results on call nine. The loop's only ceiling is
`recursion_limit: 50` — a cliff, not a budget — so a long turn either fits or
dies.

What to prune
-------------
TOOL RESULTS, never user messages, and never the assistant's own reasoning.
deepseek-harness names this explicitly (`compaction-tool-result-pruner`) and it
is the right asymmetry: a stale `read_file` result is fully recoverable (read it
again) whereas a pruned instruction is gone for good. That asymmetry is the
whole design — the earlier bug in this codebase was a window that dropped USER
messages, which is exactly what must not happen here.

What is protected
-----------------
* the most recent `KEEP_RECENT` tool results — the loop is usually working from
  those right now;
* every result from a MUTATING tool — "Applied the accepted edit" plus its
  diagnostics is a record of what actually happened to the document, and the
  model must not lose track of an edit it already made;
* anything already short enough that pruning would not pay.

A pruned result is REPLACED, not removed, by a stub naming the tool and how to
get it back. Removing it would leave a tool_call with no matching result, which
most providers reject outright.
"""
from __future__ import annotations

import logging

logger = logging.getLogger("agent.compaction")

# Character budget for the whole message list before pruning starts. ~4 chars
# per token, so ~30k tokens — comfortably inside every model we run while still
# catching the turns that would otherwise balloon.
CHAR_BUDGET = 120_000

# Tool results this recent are never pruned, regardless of size.
KEEP_RECENT = 4

# Results shorter than this are left alone: the stub would not save enough to
# justify the loss.
MIN_PRUNE_CHARS = 2_000

# Results from these tools are never pruned — they record what happened to the
# document rather than what the document contains.
_PROTECTED_TOOLS = {
    "edit_file", "apply_patch", "create_file", "generate_figure",
    "remember_constraint", "todo_write", "create_diagram",
    "manage_files", "rename_symbol", "restore_version", "create_table", "run_python",
    "create_scientific_image", "latex_diff", "switch_template", "build_submission_zip", "ask_user",
}


def _text_len(content) -> int:
    if isinstance(content, str):
        return len(content)
    try:
        return len(str(content))
    except Exception:  # pragma: no cover - defensive
        return 0


def total_chars(messages: list) -> int:
    return sum(_text_len(getattr(m, "content", "")) for m in messages)


def _stub(tool_name: str, size: int) -> str:
    return (
        f"[PRUNED: a {size:,}-character `{tool_name}` result was removed from "
        "this transcript to stay within the context budget. Its content is NOT "
        "lost from the project — call the tool again if you still need it. Do "
        "not assume it was empty.]"
    )


def make_pre_model_hook(project_id_getter=None):
    """Build the `create_react_agent(pre_model_hook=...)` callable.

    This runs immediately before every model call, which is exactly the TOOL
    BOUNDARY — the only safe point to change the loop's course. Two jobs share
    it because they share that timing:

    1. compaction — prune oversized tool results (this module);
    2. steering — deliver anything the user typed mid-run (`steering`).

    Draining steering mid-tool would mean interrupting a pending approval or a
    compile; here the loop is between steps and can actually adjust.
    """

    def hook(state: dict) -> dict:
        messages = state.get("messages") or []
        update: dict = {}

        compacted, saved = compact(messages)
        if saved:
            # The reducer is `add_messages`, which merges by id — returning the
            # modified messages with their original ids REPLACES them.
            update["messages"] = compacted

        if project_id_getter is not None:
            try:
                from app.agent.tools import steering

                queued = steering.drain(project_id_getter())
            except Exception:  # steering must never break the loop
                logger.warning("steering drain failed", exc_info=True)
                queued = []
            if queued:
                from langchain_core.messages import HumanMessage

                injection = HumanMessage(content=steering.format_injection(queued))
                base = update.get("messages", list(messages))
                update["messages"] = [*base, injection]

        return update

    return hook


def pre_model_hook(state: dict) -> dict:
    """Compaction-only hook, for callers with no project context."""
    return make_pre_model_hook()(state)


def compact(messages: list, budget: int = CHAR_BUDGET) -> tuple[list, int]:
    """Prune oversized tool results until the list fits `budget`.

    Returns (messages, chars_saved). The list is returned as a NEW list with
    replaced message objects; inputs are not mutated.

    Oldest-first, largest-first within that: an old 40k `read_file` dump is the
    cheapest thing to lose and the most expensive thing to keep re-sending.
    """
    if total_chars(messages) <= budget:
        return list(messages), 0

    # Index every prunable tool message.
    candidates: list[tuple[int, int, str]] = []  # (index, size, tool_name)
    tool_positions = [
        i for i, m in enumerate(messages) if getattr(m, "type", None) == "tool"
    ]
    protected_tail = set(tool_positions[-KEEP_RECENT:]) if tool_positions else set()

    for i in tool_positions:
        if i in protected_tail:
            continue
        m = messages[i]
        name = getattr(m, "name", "") or ""
        if name in _PROTECTED_TOOLS:
            continue
        size = _text_len(getattr(m, "content", ""))
        if size < MIN_PRUNE_CHARS:
            continue
        candidates.append((i, size, name))

    if not candidates:
        return list(messages), 0

    # Oldest first, but prefer the biggest among equally old ones.
    candidates.sort(key=lambda c: (c[0], -c[1]))

    out = list(messages)
    saved = 0
    current = total_chars(messages)
    for i, size, name in candidates:
        if current <= budget:
            break
        stub = _stub(name or "tool", size)
        # Replace rather than remove: an orphaned tool_call with no result is
        # rejected by most providers.
        try:
            out[i] = out[i].model_copy(update={"content": stub})
        except Exception:  # pragma: no cover - non-pydantic message
            continue
        delta = size - len(stub)
        saved += max(0, delta)
        current -= max(0, delta)

    if saved:
        logger.info("in-turn compaction pruned %d chars across %d tool result(s)",
                    saved, len(candidates))
    return out, saved
