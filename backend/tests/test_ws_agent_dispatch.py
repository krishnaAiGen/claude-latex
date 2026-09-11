"""Regression guard: agent runs must be DISPATCHED, not awaited inline.

The WS receive loop used to await the whole agent turn inline, so
compile_request / awareness / Yjs frames sat unread for the duration of every
AI run ("compile does nothing while the AI is typing"). These tests pin the
structural contract of app/routers/ws.py:

- chat_message and edit_decision handling run via asyncio.create_task
  (the `agent_task` handle), never inline in the receive loop;
- a busy guard rejects a second concurrent run (preserves serial semantics);
- the connection teardown cancels an in-flight run.

Source-level checks are deliberate: the handlers are nested closures inside
websocket_endpoint (they capture per-connection state), so they can't be
imported and driven directly without standing up auth + DB. The e2e suite
covers the behavioral half.
"""

import ast
import inspect

import app.routers.ws as ws_mod


def _endpoint_source() -> str:
    return inspect.getsource(ws_mod.websocket_endpoint)


def _endpoint_ast() -> ast.AsyncFunctionDef:
    tree = ast.parse(inspect.getsource(ws_mod.websocket_endpoint))
    fn = tree.body[0]
    assert isinstance(fn, ast.AsyncFunctionDef)
    return fn


def _find_nested(fn: ast.AsyncFunctionDef, name: str) -> list[ast.AsyncFunctionDef]:
    return [
        node for node in ast.walk(fn)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name
    ]


class TestAgentDispatch:
    def test_chat_turn_is_dispatched_as_task(self):
        src = _endpoint_source()
        assert "agent_task = asyncio.create_task(_run_chat_turn())" in src
        assert _find_nested(_endpoint_ast(), "_run_chat_turn"), \
            "_run_chat_turn closure missing from websocket_endpoint"

    def test_edit_decision_is_dispatched_as_task(self):
        src = _endpoint_source()
        assert "agent_task = asyncio.create_task(_run_edit_decision())" in src
        assert _find_nested(_endpoint_ast(), "_run_edit_decision")

    def test_busy_guard_present(self):
        src = _endpoint_source()
        assert src.count("agent_busy") >= 2, \
            "both chat_message and edit_decision need the agent_busy guard"

    def test_teardown_cancels_agent_task(self):
        src = _endpoint_source()
        assert "agent_task.cancel()" in src

    def test_no_inline_drive_run_in_receive_loop(self):
        """_drive_run may only be awaited inside the two dispatched closures —
        an await at receive-loop level would reintroduce the starvation."""
        fn = _endpoint_ast()
        nested = _find_nested(fn, "_run_chat_turn") + _find_nested(fn, "_run_edit_decision")
        nested_nodes = {id(n) for closure in nested for n in ast.walk(closure)}

        for node in ast.walk(fn):
            if id(node) in nested_nodes:
                continue
            if isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "id", getattr(func, "attr", ""))
                assert name != "_drive_run", \
                    "_drive_run called inline in the receive loop (starves compile_request)"

    def test_nested_handlers_have_no_loop_continue(self):
        """`continue` inside the closures (outside their own loops) was valid
        when the code ran inline in the receive loop; inside a task it is a
        syntax/semantics bug. Ensure every `continue` sits within a for/while
        loop that itself belongs to the closure."""
        for name in ("_run_chat_turn", "_run_edit_decision"):
            for closure in _find_nested(_endpoint_ast(), name):
                loops_nodes: set[int] = set()
                for node in ast.walk(closure):
                    if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                        for sub in ast.walk(node):
                            loops_nodes.add(id(sub))
                for node in ast.walk(closure):
                    if isinstance(node, ast.Continue):
                        assert id(node) in loops_nodes, \
                            f"loose `continue` in {name} — should be `return`"
