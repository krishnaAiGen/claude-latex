"""Mid-run steering — the inbox that replaces `agent_busy`.

The gap
-------
Typing while the agent works currently returns
`{"type": "error", "code": "agent_busy"}`. In Claude Code you type a correction
mid-run and it is picked up at the next tool boundary; deepseek-harness's
agent-loop has a literal inbox for this. Without it the only way to redirect a
turn that has gone the wrong way is Stop and retype everything, and that single
interaction accounts for a lot of the "doesn't feel as good" gap — it was
confirmed live, where firing a second turn produced a rejection the caller then
waited on forever.

The design
----------
A per-project queue. A message that arrives mid-run is queued instead of
refused, and the loop drains it at its next TOOL BOUNDARY — not mid-tool, which
would mean interrupting a pending approval or a compile.

Delivered as a `HumanMessage` appended to the loop's message list by the same
`pre_model_hook` that does compaction, so the model sees it as the user
speaking, at a point where it can actually change course.

Deliberately NOT a way to cancel: Stop still exists and is the right tool for
"abandon this". Steering is for "while you're at it, also..." and "no, the other
section".
"""
from __future__ import annotations

import logging

logger = logging.getLogger("agent.steering")

# project_id -> [pending user messages]
_inbox: dict[str, list[str]] = {}

# A steering message is a redirection, not an essay. Bounded so the queue cannot
# be used to smuggle a large payload past the normal turn accounting.
MAX_MESSAGE_CHARS = 2_000
MAX_QUEUED = 5


def clear(project_id: str | None) -> None:
    if project_id is not None:
        _inbox.pop(project_id, None)


def queue(project_id: str | None, message: str) -> tuple[bool, str]:
    """Queue a mid-run message. Returns (queued, reply_to_the_user)."""
    if not project_id:
        return False, "No project context for steering."
    text = (message or "").strip()
    if not text:
        return False, "Nothing to add."
    if len(text) > MAX_MESSAGE_CHARS:
        return False, (
            "That message is too long to add mid-run — press Stop and send it as "
            "a new request instead."
        )
    box = _inbox.setdefault(project_id, [])
    if len(box) >= MAX_QUEUED:
        return False, (
            "There are already several queued messages. Wait for the AI to pick "
            "them up, or press Stop."
        )
    box.append(text)
    logger.info("steering queued for %s (%d pending)", project_id, len(box))
    return True, "Added — the AI will pick this up at its next step."


def pending(project_id: str | None) -> int:
    if not project_id:
        return 0
    return len(_inbox.get(project_id) or [])


def drain(project_id: str | None) -> list[str]:
    """Take everything queued. Called at a tool boundary."""
    if not project_id:
        return []
    box = _inbox.pop(project_id, None) or []
    if box:
        logger.info("steering drained %d message(s) for %s", len(box), project_id)
    return box


def format_injection(messages: list[str]) -> str:
    """How a steered message is presented to the loop.

    Marked as arriving mid-run so the model understands the ordering: this was
    said AFTER the work it has already done, and it may contradict the original
    instruction. Later instructions win — that is what steering means.
    """
    if not messages:
        return ""
    body = "\n".join(f"- {m}" for m in messages)
    return (
        "[THE USER SENT THIS WHILE YOU WERE WORKING — read it before your next "
        "step. It arrived AFTER your earlier instructions, so where it "
        "contradicts them it WINS. Acknowledge it in one short sentence and "
        "adjust; do not silently continue with the old plan.]\n"
        f"{body}"
    )
