"""Per-turn metrics for the writing agent.

A "turn" here is one user instruction and everything that follows it, including
every Accept/Reject resume. That is deliberately wider than a `_drive_run` call:
the cost that matters to a user is what one request took end to end, and the
interrupt/resume design means a single request spans several graph invocations
and several `SessionLogger` instances.

So metrics accumulate at module level keyed by project, started on a fresh turn
and cleared at the same turn boundary as the deep-read budget and the tool cache
(`approval.clear_resolved`).

The counters exist to answer specific questions:

  node_runs      How many times did editor_agent re-execute? This is the replay
                 multiplier. 1 is the goal; anything higher means the ReAct loop
                 was regenerated from scratch to reach the next pending edit.
  llm_calls      Assistant messages produced across the whole turn.
  first_card_s   Time to the first review card — what the user actually feels.
  cache_read     Prefix tokens served from the provider cache.
  tool_calls     Which tools were used, and how often the same one repeated.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class TurnMetrics:
    project_id: str
    started_at: float = field(default_factory=time.monotonic)
    node_runs: int = 0
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    accepts: int = 0
    rejects: int = 0
    tool_calls: dict[str, int] = field(default_factory=dict)
    cache_hits: int = 0  # turn_cache hits (replayed retrieval that cost nothing)
    first_card_at: float | None = None

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started_at

    @property
    def first_card_s(self) -> float | None:
        if self.first_card_at is None:
            return None
        return self.first_card_at - self.started_at

    def summary(self) -> str:
        """One grep-able line. Stable key=value so it can be parsed out of logs."""
        tools = ",".join(f"{k}:{v}" for k, v in sorted(self.tool_calls.items())) or "-"
        card = f"{self.first_card_s:.2f}" if self.first_card_s is not None else "-"
        return (
            f"node_runs={self.node_runs} llm_calls={self.llm_calls} "
            f"wall={self.elapsed:.2f}s first_card={card}s "
            f"tok_in={self.tokens_in} tok_out={self.tokens_out} "
            f"cache_read={self.cache_read} cache_write={self.cache_write} "
            f"turn_cache_hits={self.cache_hits} "
            f"accepts={self.accepts} rejects={self.rejects} tools=[{tools}]"
        )


_turns: dict[str, TurnMetrics] = {}


def start(project_id: str | None) -> None:
    """Begin a new turn, discarding any stale one for this project."""
    if project_id:
        _turns[project_id] = TurnMetrics(project_id=project_id)


def get(project_id: str | None) -> TurnMetrics | None:
    if not project_id:
        return None
    return _turns.get(project_id)


def clear(project_id: str | None) -> None:
    if project_id:
        _turns.pop(project_id, None)


def _bump(project_id: str | None, **deltas) -> None:
    m = get(project_id)
    if m is None:
        return
    for name, delta in deltas.items():
        setattr(m, name, getattr(m, name) + delta)


def node_run(project_id: str | None) -> None:
    _bump(project_id, node_runs=1)


def llm_call(project_id: str | None, tokens_in: int = 0, tokens_out: int = 0,
             cache_read: int = 0, cache_write: int = 0) -> None:
    _bump(
        project_id, llm_calls=1, tokens_in=tokens_in, tokens_out=tokens_out,
        cache_read=cache_read, cache_write=cache_write,
    )


def tool_call(project_id: str | None, name: str) -> None:
    m = get(project_id)
    if m is None:
        return
    m.tool_calls[name] = m.tool_calls.get(name, 0) + 1


def turn_cache_hit(project_id: str | None) -> None:
    _bump(project_id, cache_hits=1)


def decision(project_id: str | None, kind: str) -> None:
    if kind == "accept":
        _bump(project_id, accepts=1)
    elif kind == "reject":
        _bump(project_id, rejects=1)


def review_card(project_id: str | None) -> None:
    """First mutating-tool proposal surfaced. Only the FIRST is recorded — that is
    the latency the user experiences before they can act."""
    m = get(project_id)
    if m is not None and m.first_card_at is None:
        m.first_card_at = time.monotonic()
