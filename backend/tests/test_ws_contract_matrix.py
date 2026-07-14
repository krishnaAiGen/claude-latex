"""WS contract coverage: role×mode capability matrix + dispatch-shape guards
(editor-mode Areas E, F, G).

Two things the WebSocket editor contract must always hold, swept exhaustively so
the *unhit combinations* are covered too — not just the ones someone tried:

1. ROLE GATING (Area F). Every (role, mode) cell resolves to the exact capability
   flags the ws.py handlers gate on. The load-bearing invariant: no viewer or
   commenter can ever mutate text, compile, or use AI. A regression here = a
   collaborator burning the owner's credits or editing a read-only doc.

2. DISPATCH SHAPE (Areas E/G). The reported "AI stops compiling after Collaborate"
   bug is a receive-loop starvation class: if a handler blocks the loop, later
   frames (compile_request, awareness) go unread. We guard the concrete property
   that keeps compiles alive during an agent run — compile_request is dispatched
   non-blocking (asyncio.create_task), never awaited inline.

Run:
    pytest backend/tests/test_ws_contract_matrix.py
"""
import inspect
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.entitlements import capabilities, normalize_role_for_mode  # noqa: E402

ROLES = ["owner", "editor", "commenter", "viewer", "banana"]  # incl. unknown role
MODES = ["writing", "review", "research"]


# ── 1. Exhaustive role×mode capability table ─────────────────────────────────

# (role, mode) -> (edit, comment, compile, ai, new_review)
EXPECTED = {
    ("owner", "writing"): (True, True, True, True, True),
    ("owner", "review"): (True, True, True, True, True),
    ("owner", "research"): (True, True, True, True, True),
    ("editor", "writing"): (True, True, True, True, False),
    ("editor", "review"): (False, False, False, True, False),
    ("editor", "research"): (True, False, False, True, False),
    ("commenter", "writing"): (False, True, False, False, False),
    # commenter degrades to viewer outside writing
    ("commenter", "review"): (False, False, False, False, False),
    ("commenter", "research"): (False, False, False, False, False),
    ("viewer", "writing"): (False, False, False, False, False),
    ("viewer", "review"): (False, False, False, False, False),
    ("viewer", "research"): (False, False, False, False, False),
    ("banana", "writing"): (False, False, False, False, False),
    ("banana", "review"): (False, False, False, False, False),
    ("banana", "research"): (False, False, False, False, False),
}


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("mode", MODES)
def test_capability_matrix_exact(role, mode):
    caps = capabilities(role, mode)
    actual = (
        caps.can_edit_text,
        caps.can_comment,
        caps.can_compile,
        caps.can_use_ai,
        caps.can_run_new_review,
    )
    assert actual == EXPECTED[(role, mode)]


# ── Invariants (hold for EVERY cell, including any added later) ───────────────

@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("mode", MODES)
def test_only_owner_or_editor_can_mutate_or_compile(role, mode):
    caps = capabilities(role, mode)
    if role not in ("owner", "editor"):
        assert not caps.can_edit_text
        assert not caps.can_compile
        assert not caps.can_use_ai


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("mode", MODES)
def test_commenter_never_uses_ai_or_compiles(role, mode):
    caps = capabilities(role, mode)
    if role == "commenter":
        assert not caps.can_use_ai
        assert not caps.can_compile


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("mode", MODES)
def test_new_review_is_owner_only(role, mode):
    caps = capabilities(role, mode)
    if role != "owner":
        assert not caps.can_run_new_review


def test_commenter_degrades_outside_writing():
    assert normalize_role_for_mode("commenter", "writing") == "commenter"
    assert normalize_role_for_mode("commenter", "review") == "viewer"
    assert normalize_role_for_mode("commenter", "research") == "viewer"
    # non-commenter roles pass through unchanged
    for r in ("owner", "editor", "viewer"):
        for m in MODES:
            assert normalize_role_for_mode(r, m) == r


# ── 2. Dispatch-shape guards (bug #1 class: keep the receive loop responsive) ─

def _handler_source():
    import app.routers.ws as ws
    return inspect.getsource(ws)


def _branch(src: str, msg_type: str) -> str:
    """Return the body of the `if msg_type == "<msg_type>":` branch."""
    idx = src.find(f'msg_type == "{msg_type}"')
    assert idx != -1, f'{msg_type} handler not found — test needs updating'
    rest = src[idx + 1 :]
    nxt = re.search(r'if msg_type == "', rest)
    return rest[: nxt.start()] if nxt else rest


def test_compile_request_dispatched_non_blocking():
    """compile_request must run via asyncio.create_task so a compile issued while
    an agent run / collab sync is active is not starved behind an inline await.
    This is the direct guard for 'AI stops compiling after Collaborate'."""
    branch = _branch(_handler_source(), "compile_request")
    assert "asyncio.create_task" in branch, (
        "compile_request must be dispatched with asyncio.create_task (non-blocking), "
        "or compiles get starved while the receive loop is busy."
    )
    assert "run_collab_compile" in branch


def test_role_gate_present_on_compile_request():
    """Viewers/commenters must be rejected in the compile_request handler itself,
    not just hidden in the UI (a hand-crafted frame must not compile)."""
    branch = _branch(_handler_source(), "compile_request")
    assert 'in ("viewer", "commenter")' in branch
