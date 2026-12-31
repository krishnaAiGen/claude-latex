"""Per-turn mode flags must mean the same thing on BOTH transports.

Writing-mode chat runs over the WebSocket (legacy) or HTTP+SSE (the hybrid
rollout, `settings.chat_sse`). The SSE path was built by reusing ws.py's driver
through a shim — the right call, except that the reuse stopped at the function
body. Three per-turn flags never made it across, and each failed SILENTLY in the
direction that matters:

* AUTONOMOUS. `_run_segment` called `_drive_run` without `auto_accept`, which
  defaults to False. The agent still got the autonomous PROMPT — "nothing pauses,
  your edits are applied as you make them", batching edits accordingly — while
  the driver suspended on every one of them. Autonomous mode asked for approval,
  which is the single thing it exists not to do.
* ACCEPT-ALL. The decision endpoint downgraded "accept_all" to "accept" with a
  note calling auto-accept "a frontend concern", and the client downgraded it too
  before sending. No frontend can implement it: whether the driver re-suspends is
  decided server-side. The user was re-asked after asking not to be.
* PLAN MODE. The client never sent `plan_mode` at all, so the server's `False`
  default won and the agent was handed the full mutating toolset in a mode whose
  entire guarantee is that no mutating tool is bound.

The lesson these tests encode: a default is not a safe value for a flag whose
absence means the opposite of what the user chose. Assert on the CALL, not on the
presence of a word in the source — the test that was supposed to cover plan mode
grepped chat_stream.py for "plan_mode", found it in the request model, and passed
while the flag was never sent.

Run:
    pytest backend/tests/test_transport_parity.py
"""
import ast
import inspect
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.routers import chat_stream, ws  # noqa: E402


def _auto_apply(edit_mode: str | None, auto_accept: bool = False, plan_mode: bool = False) -> bool:
    """The rule both transports must implement."""
    return (auto_accept or (edit_mode or "manual") == "autonomous") and not plan_mode


class TestTheRuleItself:
    @pytest.mark.parametrize(
        "edit_mode,auto_accept,plan_mode,expected",
        [
            ("autonomous", False, False, True),    # the reported bug
            ("manual", False, False, False),       # per-edit review, unchanged
            ("manual", True, False, True),         # explicit override
            ("autonomous", False, True, False),    # plan mode binds no edit tool
            (None, False, False, False),           # legacy client → manual
            ("", False, False, False),
        ],
    )
    def test_expected_truth_table(self, edit_mode, auto_accept, plan_mode, expected):
        assert _auto_apply(edit_mode, auto_accept, plan_mode) is expected


def _source(fn) -> str:
    return inspect.getsource(fn)


class TestSSEPassesAutoAccept:
    """The defect was one missing keyword argument, so assert on the argument."""

    def test_run_segment_forwards_auto_accept_to_the_driver(self):
        src = _source(chat_stream._run_segment)
        assert "auto_accept=auto_accept" in src, (
            "_run_segment must forward auto_accept to _drive_run — without it "
            "autonomous mode suspends on every edit"
        )

    def test_run_segment_accepts_the_parameter(self):
        assert "auto_accept" in inspect.signature(chat_stream._run_segment).parameters

    def test_the_driver_still_defaults_to_asking(self):
        """The default must stay False: a transport that forgets to pass it should
        degrade to ASKING, never to silently applying edits."""
        assert inspect.signature(ws._drive_run).parameters["auto_accept"].default is False

    def test_both_spawn_sites_pass_it(self):
        """Both the initial run and the resume spawn a segment; a flag threaded
        through only one of them breaks on the second edit of a turn."""
        for fn in (chat_stream._launch_run, chat_stream.chat_decision):
            src = _source(fn)
            assert "_run_segment(" in src
            assert "auto_accept=" in src, f"{fn.__name__} spawns a segment without auto_accept"

    def test_sse_computes_auto_apply_like_the_websocket(self):
        """Both transports derive it from edit_mode, an explicit override, and
        plan mode. Divergence here means the same toggle does different things
        depending on a rollout flag the user cannot see."""
        sse = " ".join(_source(chat_stream._launch_run).split())
        assert '_auto_apply = ( bool(body.auto_accept) or (body.edit_mode or "manual") == "autonomous" ) and not bool(body.plan_mode)' in sse

    def test_the_request_model_carries_every_flag(self):
        fields = chat_stream.ChatRunBody.model_fields
        for name in ("edit_mode", "plan_mode", "auto_accept"):
            assert name in fields, name


class TestAcceptAll:
    def test_accept_all_turns_on_auto_accept_for_the_rest_of_the_turn(self):
        src = " ".join(_source(chat_stream.chat_decision).split())
        assert 'auto_accept = decision == "accept_all"' in src
        assert "auto_accept=auto_accept" in src

    def test_it_is_not_silently_downgraded_to_a_single_accept(self):
        """The old code collapsed accept_all to accept UNCONDITIONALLY, so "accept
        all" accepted exactly one edit. Checked structurally: every `decision =
        "accept"` must sit inside the branch that also turns auto_accept on —
        a textual check here matches the comment explaining the bug."""
        tree = ast.parse(inspect.getsource(chat_stream).replace("\t", "    "))
        fn = next(
            n for n in ast.walk(tree)
            if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef))
            and n.name == "chat_decision"
        )

        def _downgrades(node) -> bool:
            return (
                isinstance(node, ast.Assign)
                and any(getattr(t, "id", None) == "decision" for t in node.targets)
                and isinstance(node.value, ast.Constant)
                and node.value.value == "accept"
            )

        guarded = [
            n for n in ast.walk(fn)
            if isinstance(n, ast.If)
            and getattr(n.test, "id", None) == "auto_accept"
            and any(_downgrades(b) for b in n.body)
        ]
        top_level = [n for n in fn.body if _downgrades(n)]

        assert not top_level, "accept_all is collapsed to accept unconditionally"
        assert guarded, "the accept_all → accept downgrade must be guarded by auto_accept"

    def test_the_resumed_decision_is_still_a_plain_accept(self):
        """LangGraph resumes with accept/reject; accept_all is a DRIVER mode, not
        a decision value the graph understands."""
        src = " ".join(_source(chat_stream.chat_decision).split())
        assert 'if auto_accept: decision = "accept"' in src


class TestClientSendsTheFlags:
    """The half that no backend test could see. Parsed, not grepped: the bug was
    a word present in the file but absent from the request body."""

    ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src"))

    def _read(self, rel: str) -> str:
        with open(os.path.join(self.ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_the_run_request_body_includes_plan_mode(self):
        src = self._read("lib/api.ts")
        body = src[src.index("export async function postChatRun"):]
        body = body[:body.index("check401")]
        assert "plan_mode:" in body, (
            "postChatRun must send plan_mode — the server defaults it to false, "
            "so omitting it binds the edit tools in a read-only mode"
        )
        assert "auto_accept:" in body

    def test_the_caller_passes_plan_mode_from_the_store(self):
        src = self._read("hooks/useChatStream.ts")
        call = src[src.index("await postChatRun("):]
        call = call[:call.index(");") + 2]
        assert "store.planMode" in call

    def test_accept_all_is_forwarded_verbatim(self):
        """It used to be collapsed to "accept" before leaving the browser."""
        src = self._read("hooks/useChatStream.ts")
        fn = src[src.index("export async function decideChatSSE"):]
        fn = fn[:fn.index("\n}\n")]
        assert "postChatDecision(projectId, editId, decision, feedback)" in fn
        assert 'decision === "accept_all" ? "accept" : decision' not in fn

    def test_the_websocket_frame_still_carries_its_flags(self):
        """Parity is two-directional — don't fix SSE by regressing WS."""
        src = self._read("hooks/useWebSocket.ts")
        assert "edit_mode:" in src
        assert "plan_mode:" in src


class TestNoSilentDefaults:
    """A guard on the shape of the fix rather than on this one instance: every
    literal `_run_segment(` call site must name auto_accept."""

    def test_every_run_segment_call_is_explicit(self):
        path = inspect.getsourcefile(chat_stream)
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())

        missing = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fname = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if fname != "_run_segment":
                continue
            if not any(kw.arg == "auto_accept" for kw in node.keywords):
                missing.append(node.lineno)

        assert not missing, f"_run_segment called without auto_accept at line(s) {missing}"


if __name__ == "__main__":
    pytest.main([__file__])
