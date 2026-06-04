"""Integration test for the unified editor_agent interrupt/resume loop.

Drives the real `editor_agent` node (with a fake LLM) through a parent graph and
a real pycrdt CollabSession, asserting the Claude-Code-style contract:

* a mutating tool (`edit_file`) SUSPENDS the run with an `edit_review` payload,
* NOTHING is applied to the live doc until the user accepts (review-then-apply),
* on accept the edit lands as minimal CRDT splices, and a concurrent human edit
  made during the review window survives (not clobbered),
* a reject leaves the document untouched.

Run:
    python -m unittest backend/tests/test_editor_agent.py
"""
import asyncio
import os
import sys
import unittest
from typing import Annotated, TypedDict

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage  # noqa: E402
from langchain_core.language_models import BaseChatModel  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from langgraph.graph import StateGraph, START, END  # noqa: E402
from langgraph.graph.message import add_messages  # noqa: E402
from langgraph.types import Command  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from pycrdt import Doc, Map, Text  # noqa: E402

import app.agent.nodes.editor_agent as ea  # noqa: E402
import app.agent.nodes.tool_agent as ta  # noqa: E402
import app.services.collab_session as cs  # noqa: E402


_UDIFF = """--- main.tex
+++ main.tex
@@ @@
 \\section{Intro}
-Transformers are good.
+Transformers are powerful sequence models \\cite{vaswani2017}."""


class _ScriptedModel(BaseChatModel):
    """Content-based fake: proposes the edit until it sees a tool result, then
    summarizes. Deterministic regardless of how often it's re-instantiated, so it
    survives the node re-running on resume (unlike an iterator-based fake)."""

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, *a, **k):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        has_tool_result = any(isinstance(m, ToolMessage) for m in messages)
        if has_tool_result:
            msg = AIMessage(content="Added a citation to the intro.")
        else:
            msg = AIMessage(
                content="I will cite the intro.",
                tool_calls=[{"name": "edit_file", "args": {"path": "main.tex", "udiff": _UDIFF}, "id": "c1"}],
            )
        return ChatResult(generations=[ChatGeneration(message=msg)])


class _ParentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    user_id: str
    project_id: str
    user_instruction: str
    active_file_path: str
    mentioned_file_path: str
    collection_refs: list
    tool_shortcut: str
    model: str
    selected_text: str
    selection_context: str
    comment_line: int
    comment_text: str
    conversation_summary: str


def _fake_llm_factory():
    def fake_llm(model, max_tokens=32768):
        return _ScriptedModel()
    return fake_llm


class TestEditorAgentInterrupt(unittest.TestCase):
    def setUp(self):
        # Stub the project-index DB lookup and the LLM builder.
        self._orig_index = ta._load_project_index
        self._orig_llm = ea._build_llm

        async def _no_index(project_id, limit=200):
            return []

        ta._load_project_index = _no_index
        ea._build_llm = _fake_llm_factory()

        from app.agent.tools import approval as _approval
        _approval._resolved_edits.clear()  # module-level guard — isolate tests

        # Real collab session with main.tex open in the live Y.Map.
        self.doc = Doc()
        files = self.doc.get("files", type=Map)
        files["main.tex"] = Text("\\section{Intro}\nTransformers are good.\n")
        self.sess = cs.CollabSession(project_id="proj1", owner_id="u1", ydoc=self.doc, kind="latex")
        cs._sessions[("proj1", "latex")] = self.sess

        g = StateGraph(_ParentState)
        g.add_node("editor_agent", ea.editor_agent)
        g.add_edge(START, "editor_agent")
        g.add_edge("editor_agent", END)
        self.parent = g.compile(checkpointer=MemorySaver())

    def tearDown(self):
        ta._load_project_index = self._orig_index
        ea._build_llm = self._orig_llm
        cs._sessions.pop(("proj1", "latex"), None)

    def _init_state(self):
        return {
            "messages": [],
            "user_id": "u1",
            "project_id": "proj1",
            "user_instruction": "cite the intro",
            "active_file_path": "main.tex",
            "mentioned_file_path": "",
            "collection_refs": [],
            "tool_shortcut": "",
            "model": "x",
            "selected_text": "",
            "selection_context": "",
            "comment_line": 0,
            "comment_text": "",
            "conversation_summary": "",
        }

    def _files(self):
        return self.doc.get("files", type=Map)

    def test_suspends_then_accept_applies_crdt_safe(self):
        cfg = {"configurable": {"thread_id": "proj1"}}

        async def run():
            await self.parent.ainvoke(self._init_state(), cfg)
            st = await self.parent.aget_state(cfg)
            # Suspended with a review payload, nothing applied yet.
            self.assertTrue(st.interrupts)
            self.assertEqual(st.next, ("editor_agent",))
            iv = st.interrupts[0].value
            self.assertEqual(iv["tool"], "edit_file")
            self.assertEqual(iv["file_path"], "main.tex")
            self.assertFalse(iv["is_new"])
            self.assertNotIn("cite{vaswani2017}", str(self._files()["main.tex"]))

            # Concurrent human edit during the review window.
            t = self._files()["main.tex"]
            with self.doc.transaction():
                t.insert(len(str(t)), "Human note.\n")

            # Accept → applies live.
            await self.parent.ainvoke(
                Command(resume={"decision": "accept", "edit_id": iv["edit_id"]}), cfg
            )
            st2 = await self.parent.aget_state(cfg)
            self.assertEqual(st2.next, ())
            final = str(self._files()["main.tex"])
            self.assertIn("cite{vaswani2017}", final)   # AI edit landed
            self.assertIn("Human note.", final)          # concurrent edit survived

        asyncio.run(run())

    def test_reject_leaves_document_untouched(self):
        cfg = {"configurable": {"thread_id": "proj2"}}

        async def run():
            await self.parent.ainvoke(self._init_state() | {"project_id": "proj1"}, cfg)
            st = await self.parent.aget_state(cfg)
            iv = st.interrupts[0].value
            before = str(self._files()["main.tex"])
            await self.parent.ainvoke(
                Command(resume={"decision": "reject", "edit_id": iv["edit_id"]}), cfg
            )
            st2 = await self.parent.aget_state(cfg)
            self.assertEqual(st2.next, ())
            self.assertEqual(str(self._files()["main.tex"]), before)  # unchanged
            self.assertNotIn("cite{vaswani2017}", str(self._files()["main.tex"]))

        asyncio.run(run())


class _MultiEditModel(BaseChatModel):
    """Proposes TWO sequential edits (edit A, then edit B after seeing A's result),
    then summarizes — the exact multi-edit-per-turn shape that broke the resume."""

    @property
    def _llm_type(self) -> str:
        return "multi"

    def bind_tools(self, *a, **k):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        n_tool = sum(1 for m in messages if isinstance(m, ToolMessage))
        if n_tool == 0:
            udiff = "--- main.tex\n+++ main.tex\n@@ @@\n \\section{Intro}\n-Line A original.\n+Line A edited."
            msg = AIMessage(content="Editing A.", tool_calls=[{"name": "edit_file", "args": {"path": "main.tex", "udiff": udiff}, "id": "a"}])
        elif n_tool == 1:
            udiff = "--- main.tex\n+++ main.tex\n@@ @@\n+Line B edited.\n-Line B original.\n \\end{document}"
            msg = AIMessage(content="Editing B.", tool_calls=[{"name": "edit_file", "args": {"path": "main.tex", "udiff": udiff}, "id": "b"}])
        else:
            msg = AIMessage(content="Done: edited A and B.")
        return ChatResult(generations=[ChatGeneration(message=msg)])


class _BatchedEditModel(BaseChatModel):
    """Returns TWO edit_file tool_calls in ONE AIMessage (the parallel/batched case
    that produces two simultaneous interrupts) — must still resolve each exactly
    once via the durable guard, with no double-apply."""

    @property
    def _llm_type(self) -> str:
        return "batched"

    def bind_tools(self, *a, **k):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        n_tool = sum(1 for m in messages if isinstance(m, ToolMessage))
        if n_tool == 0:
            # Distinct replacement text from _MultiEditModel so the edit_ids never
            # collide across tests (edit_id = hash(path, udiff)).
            ua = "--- main.tex\n+++ main.tex\n@@ @@\n \\section{Intro}\n-Line A original.\n+Line A batched-edit."
            ub = "--- main.tex\n+++ main.tex\n@@ @@\n+Line B batched-edit.\n-Line B original.\n \\end{document}"
            msg = AIMessage(content="Editing both.", tool_calls=[
                {"name": "edit_file", "args": {"path": "main.tex", "udiff": ua}, "id": "a"},
                {"name": "edit_file", "args": {"path": "main.tex", "udiff": ub}, "id": "b"},
            ])
        else:
            msg = AIMessage(content="Done both.")
        return ChatResult(generations=[ChatGeneration(message=msg)])


class TestMultiEditResume(unittest.TestCase):
    """Regression: a turn with MORE THAN ONE mutating edit must resolve each edit
    exactly once and then COMPLETE — not get stuck re-proposing/​re-applying an
    already-accepted edit (the durable resolved-guard)."""

    def setUp(self):
        from pycrdt import Doc, Map, Text
        import app.agent.nodes.editor_agent as ea
        import app.agent.nodes.tool_agent as ta
        import app.services.collab_session as cs
        from app.agent.tools import approval

        self.cs = cs
        self._orig_index = ta._load_project_index
        self._orig_llm = ea._build_llm

        async def _no_index(project_id, limit=200):
            return []

        ta._load_project_index = _no_index
        ea._build_llm = lambda model, max_tokens=32768: _MultiEditModel()
        approval._resolved_edits.clear()

        self.doc = Doc()
        files = self.doc.get("files", type=Map)
        files["main.tex"] = Text("\\section{Intro}\nLine A original.\nLine B original.\n\\end{document}\n")
        cs._sessions[("proj1", "latex")] = cs.CollabSession(project_id="proj1", owner_id="u1", ydoc=self.doc, kind="latex")

        g = StateGraph(_ParentState)
        g.add_node("editor_agent", ea.editor_agent)
        g.add_edge(START, "editor_agent")
        g.add_edge("editor_agent", END)
        self.parent = g.compile(checkpointer=MemorySaver())

    def tearDown(self):
        import app.agent.nodes.editor_agent as ea
        import app.agent.nodes.tool_agent as ta
        from app.agent.tools import approval
        ta._load_project_index = self._orig_index
        ea._build_llm = self._orig_llm
        approval._resolved_edits.clear()  # module-level guard keyed by project — isolate
        self.cs._sessions.pop(("proj1", "latex"), None)

    def _init_state(self):
        return {
            "messages": [], "user_id": "u1", "project_id": "proj1",
            "user_instruction": "edit A and B", "active_file_path": "main.tex",
            "mentioned_file_path": "", "collection_refs": [], "tool_shortcut": "",
            "model": "x", "selected_text": "", "selection_context": "",
            "comment_line": 0, "comment_text": "", "conversation_summary": "",
        }

    def test_two_edits_each_approved_then_completes(self):
        import app.routers.ws as ws
        from langgraph.types import Command

        fws = _FakeWS()
        cfg = {"configurable": {"thread_id": "multi"}}

        async def run():
            s1, _ = await ws._drive_run(fws, self.parent, self._init_state(), cfg, "proj1")
            self.assertIsNotNone(s1, "first edit should suspend")
            self.assertEqual(s1["file_path"], "main.tex")

            s2, _ = await ws._drive_run(
                fws, self.parent, Command(resume={"decision": "accept", "edit_id": s1["edit_id"]}), cfg, "proj1"
            )
            self.assertIsNotNone(s2, "second edit should suspend (not re-propose the first)")
            self.assertNotEqual(s2["edit_id"], s1["edit_id"], "must be a DIFFERENT edit, not edit #1 again")

            s3, final = await ws._drive_run(
                fws, self.parent, Command(resume={"decision": "accept", "edit_id": s2["edit_id"]}), cfg, "proj1"
            )
            self.assertIsNone(s3, "after both accepted the run must COMPLETE, not loop")

        asyncio.run(run())
        final_doc = str(self.doc.get("files", type=__import__("pycrdt").Map)["main.tex"])
        self.assertIn("Line A edited.", final_doc)   # first edit applied
        self.assertIn("Line B edited.", final_doc)   # second edit applied
        self.assertNotIn("Line A original.", final_doc)

    def test_batched_two_edits_in_one_message_no_double_apply(self):
        # The model returns BOTH edits in ONE AIMessage → two simultaneous
        # interrupts. The durable guard must still apply each exactly once.
        import app.routers.ws as ws
        import app.agent.nodes.editor_agent as ea
        from langgraph.types import Command

        ea._build_llm = lambda model, max_tokens=32768: _BatchedEditModel()
        fws = _FakeWS()
        cfg = {"configurable": {"thread_id": "batched"}}

        async def run():
            s1, _ = await ws._drive_run(fws, self.parent, self._init_state(), cfg, "proj1")
            self.assertIsNotNone(s1, "first of the batched edits should suspend")
            s2, _ = await ws._drive_run(
                fws, self.parent, Command(resume={"decision": "accept", "edit_id": s1["edit_id"]}), cfg, "proj1"
            )
            self.assertIsNotNone(s2, "second batched edit should suspend after the first accept")
            self.assertNotEqual(s2["edit_id"], s1["edit_id"])
            s3, _ = await ws._drive_run(
                fws, self.parent, Command(resume={"decision": "accept", "edit_id": s2["edit_id"]}), cfg, "proj1"
            )
            self.assertIsNone(s3, "run completes, no double-apply loop")

        asyncio.run(run())
        final_doc = str(self.doc.get("files", type=__import__("pycrdt").Map)["main.tex"])
        self.assertEqual(final_doc.count("Line A batched-edit."), 1, "no double-apply of edit A")
        self.assertEqual(final_doc.count("Line B batched-edit."), 1, "no double-apply of edit B")


class _FakeWS:
    """Collects JSON frames the ws helpers send, so we can assert on the protocol."""

    def __init__(self):
        import json as _json
        self._json = _json
        self.sent = []

    async def send_text(self, s):
        self.sent.append(self._json.loads(s))


class TestWsUnifiedFlow(TestEditorAgentInterrupt):
    """Exercise the real ws.py drive/finalize helpers over the unified loop:
    chat → edit_review → accept → agent_response, with the edit applied live."""

    def test_drive_run_suspend_accept_finalize(self):
        import app.routers.ws as ws
        import app.agent.nodes.summarize_memory as sm
        from langgraph.types import Command

        orig_sm = sm.summarize_memory

        async def _no_sm(state):
            return {}

        sm.summarize_memory = _no_sm
        fws = _FakeWS()
        cfg = {"configurable": {"thread_id": "wsproj"}}

        async def run():
            suspended, _ = await ws._drive_run(
                fws, self.parent, self._init_state(), cfg, "proj1"
            )
            self.assertIsNotNone(suspended)
            self.assertEqual(suspended["file_path"], "main.tex")
            await ws._send_edit_review(fws, suspended)

            suspended2, final2 = await ws._drive_run(
                fws, self.parent,
                Command(resume={"decision": "accept", "edit_id": suspended["edit_id"]}),
                cfg, "proj1",
            )
            self.assertIsNone(suspended2)
            await ws._finalize_unified(fws, self.parent, "proj1", "u1", cfg, final2)

        try:
            asyncio.run(run())
        finally:
            sm.summarize_memory = orig_sm

        types = [m["type"] for m in fws.sent]
        self.assertIn("edit_review", types)
        self.assertIn("agent_response", types)
        self.assertIn("cite{vaswani2017}", str(self._files()["main.tex"]))


class TestReadSection(unittest.TestCase):
    """read_section returns the raw (udiff-anchorable) text of one section, and a
    helpful hint on a miss — the token-saving alternative to read_file."""

    _DOC = (
        "\\documentclass{article}\n\\begin{document}\n"
        "\\section{Introduction}\nIntro text about LLMs.\n"
        "\\section{Methods}\nMethods text here.\n"
        "\\end{document}\n"
    )

    def setUp(self):
        from pycrdt import Doc, Map, Text
        import app.services.collab_session as cs
        from app.agent.tools import approval

        self.cs = cs
        self.approval = approval
        doc = Doc()
        files = doc.get("files", type=Map)
        files["main.tex"] = Text(self._DOC)
        cs._sessions[("rsproj", "latex")] = cs.CollabSession(
            project_id="rsproj", owner_id="o", ydoc=doc, kind="latex"
        )
        approval.set_run_context("o", "rsproj", "main.tex")

    def tearDown(self):
        self.cs._sessions.pop(("rsproj", "latex"), None)

    def _read(self, title):
        return asyncio.run(
            self.approval.read_section.ainvoke({"path": "main.tex", "section_title": title})
        )

    def test_reads_only_the_named_section_raw(self):
        out = self._read("Introduction")
        self.assertIn("Intro text about LLMs.", out)
        self.assertNotIn("Methods text here.", out)   # other sections excluded
        self.assertNotIn(" | ", out)                   # raw text, no line-number prefix

    def test_partial_case_insensitive_match(self):
        out = self._read("method")
        self.assertIn("Methods text here.", out)

    def test_not_found_lists_available_sections(self):
        out = self._read("Conclusion")
        self.assertIn("not found", out)
        self.assertIn("Introduction", out)
        self.assertIn("Methods", out)
        self.assertIn("read_file", out)


if __name__ == "__main__":
    unittest.main()
