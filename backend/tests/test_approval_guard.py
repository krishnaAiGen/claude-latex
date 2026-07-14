"""Tests for the mutating-tool approval gate + its resolved-edits guard lifecycle
(editor-mode Area C — AI edit lifecycle).

The `_resolved_edits` guard makes multi-edit turns safe: because `edit_file`
re-runs from the top on every interrupt resume, an already-accepted/rejected edit
must not re-fire its Accept card. The guard is a MODULE-LEVEL dict, cleared by
`clear_resolved(project_id)` when a run completes.

The hazard (and a likely locus of the reported bug "AI writes the right thing,
but deleting that and adding in its place becomes a problem"): if a turn is
ABANDONED via Stop, and the guard is NOT cleared, then re-proposing the SAME edit
in a later turn derives the SAME `edit_id` and is silently suppressed as "already
handled" — the user never sees a card and the edit never applies.

Run:
    pytest backend/tests/test_approval_guard.py
"""
import inspect
import os
import re
import sys
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.agent.tools.approval as approval  # noqa: E402


def _review(edit_id: str, fp: str = "main.tex") -> dict:
    return {"edit_id": edit_id, "file_path": fp}


def setup_function():
    # Fresh guard state + bound project context for every test.
    approval._resolved_edits.clear()
    approval._paraphrased_udiffs.clear()
    approval.set_run_context("owner1", "projX")


# ── Mechanism: the guard behaves as designed WITHIN a turn ───────────────────

async def test_accept_applies_once():
    calls = []

    async def apply_fn():
        calls.append(1)
        return "applied"

    with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}):
        out = await approval._gated(_review("edit-1"), apply_fn)

    assert out == "applied"
    assert calls == [1]
    assert "edit-1" in approval._resolved_edits["projX"]


async def test_reject_does_not_apply():
    calls = []

    async def apply_fn():
        calls.append(1)
        return "applied"

    with mock.patch.object(approval, "interrupt", return_value={"decision": "reject"}):
        out = await approval._gated(_review("edit-2"), apply_fn)

    assert "REJECTED" in out
    assert calls == []                       # nothing applied on reject
    assert "edit-2" in approval._resolved_edits["projX"]  # still marked resolved


async def test_duplicate_within_turn_is_suppressed():
    """The intended safety: the same edit re-firing on a resume within one turn
    short-circuits without a second card and without double-applying."""
    calls = []

    async def apply_fn():
        calls.append(1)
        return "applied"

    with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}) as intr:
        await approval._gated(_review("edit-3"), apply_fn)
        second = await approval._gated(_review("edit-3"), apply_fn)

    assert "already handled" in second
    assert calls == [1]        # applied exactly once
    assert intr.call_count == 1  # the second call never re-suspended


# ── The bug: after Stop, the guard must NOT suppress a genuine re-proposal ────

async def test_clear_resolved_reenables_proposal():
    """After clear_resolved(project), re-proposing the same edit fires a fresh
    card and applies again — i.e. clearing the guard is what makes a NEW turn
    (or a post-Stop retry) able to redo an edit."""
    calls = []

    async def apply_fn():
        calls.append(1)
        return "applied"

    with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}):
        await approval._gated(_review("edit-4"), apply_fn)
        approval.clear_resolved("projX")          # simulate run boundary
        again = await approval._gated(_review("edit-4"), apply_fn)

    assert again == "applied"
    assert calls == [1, 1]      # applied both times — the guard was reset


def test_stop_handler_clears_resolved_guard():
    """REGRESSION GUARD for the Stop-leak bug.

    The cancel_chat (Stop) branch of the WS handler must clear the resolved-edits
    guard for the project, or a re-proposed identical edit in the next turn is
    silently dropped. This can't be exercised without the full graph/checkpoint
    stack, so we assert the wiring directly: the cancel_chat handling in ws.py
    calls approval.clear_resolved(...).
    """
    import app.routers.ws as ws

    src = inspect.getsource(ws)
    # Isolate the cancel_chat branch so we don't match a clear_resolved that
    # belongs to some other handler.
    idx = src.find('msg_type == "cancel_chat"')
    assert idx != -1, "cancel_chat handler not found — test needs updating"
    # The branch runs until the next `if msg_type ==` handler.
    rest = src[idx + 1 :]
    nxt = re.search(r'if msg_type == "', rest)
    branch = rest[: nxt.start()] if nxt else rest

    assert "clear_resolved" in branch, (
        "cancel_chat (Stop) must call approval.clear_resolved(project_id) — "
        "otherwise the resolved-edits guard leaks and a re-proposed identical "
        "edit is silently suppressed as 'already handled'."
    )
