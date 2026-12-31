"""What a chat run has done so far, so a client that (re)connects can catch up.

The SSE broker is a live tail: `_publish` fans out to whoever is subscribed right
now and keeps nothing. A client whose connection dropped while a run finished would
therefore never see the terminal event, and its spinner never cleared. Each run
records itself here, and /chat/stream opens with a snapshot.

In-process, like the broker it complements: a restart loses it, and the client treats
"no such run" as "it's over, reload the transcript", which is the right answer then too.
"""
from __future__ import annotations

import asyncio
import contextlib

_TERMINAL = {
    "agent_response": "answered",
    "edit_review": "review",
    "research_chat_response": "answered",
    "research_paused": "answered",
    "research_stopped": "stopped",
    "error": "failed",
}
_MAX_STEPS = 60


class LiveRun:
    """Accumulates the events a late joiner would have missed."""

    __slots__ = ("text", "thinking", "worked", "steps", "ended", "user_id")

    def __init__(self, user_id: str = "") -> None:
        self.user_id = user_id  # whose stream this run's events go to
        self.text = ""
        self.thinking = ""
        self.worked = False  # has called a tool
        self.steps: list[dict] = []
        self.ended: str | None = None

    def record(self, event: dict) -> None:
        kind = event.get("type")
        if self.ended is not None:
            return  # post-answer housekeeping (prune notices) isn't part of the run
        if kind == "agent_message_delta":
            self.text += event.get("content") or ""
        elif kind == "agent_reasoning_delta":
            self.thinking += event.get("content") or ""
        elif kind == "agent_working":  # the text so far led to a tool call
            self.thinking = "\n\n".join(t for t in (self.thinking.strip(), self.text.strip()) if t)
            if self.thinking:
                self.thinking += "\n\n"
            self.text, self.worked = "", True
        elif kind == "tool_status":
            self.steps.append(
                {k: event.get(k) for k in ("step", "message", "color", "is_sub_item")}
            )
            del self.steps[:-_MAX_STEPS]
        elif kind in _TERMINAL:
            self.finish(_TERMINAL[kind])

    def finish(self, how: str) -> None:
        """Keep only how it ended; a finished run's text is in the transcript."""
        if self.ended is None:
            self.ended = how
        self.text, self.thinking, self.steps = "", "", []

    def snapshot(self) -> dict:
        return {"partial": self.text, "thinking": self.thinking, "worked": self.worked, "steps": list(self.steps)}


class RunStalled(Exception):
    """A run produced no event at all for longer than the stall limit."""


async def with_stall_limit(events, limit_s: float):
    """Re-yield `events`, raising RunStalled if the gap between two exceeds `limit_s`.

    A step ceiling bounds how much a run does, not how long it waits: one provider
    connection that stays open without producing anything holds the turn forever.
    `limit_s <= 0` disables the check.
    """
    it = events.__aiter__()
    try:
        while True:
            try:
                async with asyncio.timeout(limit_s if limit_s > 0 else None) as cm:
                    event = await it.__anext__()
            except StopAsyncIteration:
                return
            except TimeoutError:
                if cm.expired():
                    raise RunStalled(f"no progress for {limit_s:.0f}s") from None
                raise  # a timeout from inside the run, not ours
            yield event
    finally:
        with contextlib.suppress(Exception):
            await it.aclose()
