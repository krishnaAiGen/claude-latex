"""Follow-ups from the live run: stop the answer path fabricating, let it look
things up, widen the classifier bypass, and instrument both.

The live failure this closes: asked "Search the project and report every file and
line that contains a \\cite command", parse_instruction labelled it a *question*,
routed it to the tool-free answer node (which receives only the primary .tex),
and that node answered with three invented `file:line` locations — two past
end-of-file, one naming a bibkey present in no source.
"""
import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage

from app.agent import graph as g
from app.agent import turn_metrics as tm
from app.config import settings


def _state(**over):
    base = {
        "user_instruction": "",
        "effort": "medium",
        "collection_refs": [],
        "tool_shortcut": "",
        "edit_mode": "manual",
    }
    base.update(over)
    return base


# ── Fix 2: the bypass now covers lookup instructions ────────────────────────


class TestLookupDetection(unittest.TestCase):
    def test_search_verbs_are_recognised(self):
        for verb in ("search", "find", "locate", "list", "show", "count",
                     "report", "check", "verify", "confirm", "audit", "compile"):
            self.assertTrue(g._looks_like_lookup(f"{verb} the project for citations"), verb)

    def test_the_exact_live_failure_is_now_caught(self):
        self.assertTrue(g._looks_like_lookup(
            "Search the project and report every file and line number that "
            "contains a \\cite command. Do not edit anything."
        ))

    def test_make_sure_phrase_is_caught(self):
        self.assertTrue(g._looks_like_lookup("make sure every citation resolves"))

    def test_tell_me_phrase_is_caught(self):
        self.assertTrue(g._looks_like_lookup("tell me which files cite vaswani2017"))

    def test_please_prefix_is_skipped(self):
        self.assertTrue(g._looks_like_lookup("please check the bibliography"))

    def test_question_mark_defers_to_the_classifier(self):
        self.assertFalse(g._looks_like_lookup("which files cite this?"))

    def test_plain_questions_are_not_lookups(self):
        for text in ("what is this paper about", "why did you do that",
                     "explain the method", "how does this work"):
            self.assertFalse(g._looks_like_lookup(text), text)

    def test_empty_is_safe(self):
        self.assertFalse(g._looks_like_lookup(""))
        self.assertFalse(g._looks_like_lookup(None))

    def test_edit_and_lookup_sets_do_not_overlap(self):
        """An instruction must not be classified as both — the sets are disjoint
        so the routing reason stays unambiguous."""
        self.assertEqual(set(g._EDIT_IMPERATIVES) & set(g._LOOKUP_IMPERATIVES), set())


class TestLookupRouting(unittest.TestCase):
    def setUp(self):
        self._orig = settings.unified_agent
        settings.unified_agent = True

    def tearDown(self):
        settings.unified_agent = self._orig

    def test_lookup_instruction_reaches_the_editor_loop(self):
        self.assertEqual(
            g.route_after_analyze(_state(
                user_instruction="Search the project and report every \\cite command."
            )),
            "editor_agent",
        )

    def test_verify_instruction_reaches_the_editor_loop(self):
        self.assertEqual(
            g.route_after_analyze(_state(user_instruction="check that the citations resolve")),
            "editor_agent",
        )

    def test_min_effort_reaches_the_loop_without_the_classifier(self):
        """Min has file tools too, so a lookup is answerable — what it loses is
        the literature tools, which editor_agent drops at this depth."""
        self.assertEqual(
            g.route_after_analyze(_state(
                user_instruction="search the project", effort="min")),
            "editor_agent",
        )

    def test_autonomous_still_gathers_first(self):
        self.assertEqual(
            g.route_after_analyze(_state(
                user_instruction="check all citations", edit_mode="autonomous")),
            "autonomous_gather",
        )

    def test_questions_still_go_to_the_classifier(self):
        self.assertEqual(
            g.route_after_analyze(_state(user_instruction="what is this about?")),
            "parse_instruction",
        )

    def test_bypass_never_routes_to_the_tool_free_node(self):
        for text in ("search X", "check Y", "add Z", "what is Q", "make sure R",
                     "the intro feels weak", "", "?"):
            dest = g.route_after_analyze(_state(user_instruction=text))
            self.assertIn(dest, ("parse_instruction", "editor_agent", "autonomous_gather"), text)


# ── Fix 1: honesty + lookup tools on the answer path ────────────────────────


class TestVisibilityHonesty(unittest.TestCase):
    def test_visibility_note_forbids_inventing_locations(self):
        note = g._VISIBILITY_NOTE.lower()
        self.assertIn("one file", note)
        self.assertIn("never invent a file path", note)
        self.assertIn("line number", note)
        self.assertIn("citation key", note)

    def test_lookup_note_names_grep_first(self):
        self.assertIn("grep(pattern, path_glob)", g._LOOKUP_NOTE)
        self.assertIn("whole project", g._LOOKUP_NOTE.lower())

    def test_lookup_note_forbids_editing(self):
        self.assertIn("CANNOT edit", g._LOOKUP_NOTE)


class TestLookupToolset(unittest.TestCase):
    def test_toolset_is_read_only(self):
        from app.agent.tools import approval

        names = {t.name for t in g._answer_lookup_tools()}
        self.assertTrue(names <= approval.READ_ONLY_TOOLS, f"non read-only: {names}")
        self.assertFalse(names & approval.MUTATING_TOOLS)

    def test_grep_is_bound(self):
        self.assertIn("grep", {t.name for t in g._answer_lookup_tools()})

    def test_compile_check_is_bound_for_length_questions(self):
        self.assertIn("compile_check", {t.name for t in g._answer_lookup_tools()})

    def test_no_edit_tools_leak_in(self):
        names = {t.name for t in g._answer_lookup_tools()}
        for forbidden in ("edit_file", "apply_patch", "create_file", "generate_figure"):
            self.assertNotIn(forbidden, names)


class _FakeReact:
    """Stands in for create_react_agent: records the prompt/tools it was built
    with and returns a canned message list."""

    built: dict = {}

    def __init__(self, messages):
        self._messages = messages

    async def ainvoke(self, payload, config=None):
        return {"messages": [payload["messages"][0], *self._messages]}


class TestAnswerPathWiring(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tm.clear("pA")
        tm.start("pA")
        self.captured = {}

    def tearDown(self):
        tm.clear("pA")

    def _patch(self, messages):
        def fake_create(llm, tools=None, prompt=None, **kw):
            self.captured["tools"] = [t.name for t in (tools or [])]
            self.captured["prompt"] = prompt
            return _FakeReact(messages)

        return patch("langgraph.prebuilt.create_react_agent", fake_create)

    async def _run(self, state_over=None, messages=None):
        state = {
            "latex_content": "\\section{Intro}\nText.\n",
            "user_instruction": "which files cite X",
            "user_id": "u1", "project_id": "pA",
            "active_file_path": "main.tex",
            "messages": [], "effort": "medium",
        }
        state.update(state_over or {})
        msgs = messages or [AIMessage(content="Answer from lookup.")]
        with self._patch(msgs), \
             patch("app.services.usage_tracker.track_llm_response", new=_noop):
            return await g.answer_question(state)

    async def test_medium_effort_binds_lookup_tools(self):
        out = await self._run()
        self.assertIn("grep", self.captured["tools"])
        self.assertEqual(out["response_message"], "Answer from lookup.")

    async def test_prompt_carries_both_notes(self):
        await self._run()
        prompt = self.captured["prompt"]
        text = prompt.content if isinstance(prompt.content, str) else prompt.content[0]["text"]
        self.assertIn("WHAT YOU CAN SEE", text)
        self.assertIn("LOOKING THINGS UP", text)

    async def test_min_effort_stays_tool_free(self):
        """Min effort is a documented product tier; it must not grow tools."""
        called = {"react": False}

        def fake_create(*a, **k):
            called["react"] = True
            return _FakeReact([])

        class _Resp:
            content = "min answer"
            usage_metadata = {"input_tokens": 5, "output_tokens": 5}

        async def fake_stream(*a, **k):
            return _Resp()

        with patch("langgraph.prebuilt.create_react_agent", fake_create), \
             patch("app.services.usage_tracker.stream_with_tracking", new=fake_stream):
            out = await g.answer_question({
                "latex_content": "x", "user_instruction": "hi", "effort": "min",
                "messages": [], "project_id": "pA", "user_id": "u1",
            })
        self.assertFalse(called["react"], "min effort must not build a ReAct loop")
        self.assertEqual(out["response_message"], "min answer")

    async def test_min_effort_still_gets_the_visibility_note(self):
        """Honesty is not a paid feature — the fabrication guard applies at every
        tier, because every tier sees only the primary file."""
        seen = {}

        class _Resp:
            content = "ok"
            usage_metadata = {}

        async def fake_stream(llm, msgs, *a, **k):
            seen["system"] = msgs[0].content
            return _Resp()

        with patch("app.services.usage_tracker.stream_with_tracking", new=fake_stream):
            await g.answer_question({
                "latex_content": "x", "user_instruction": "hi", "effort": "min",
                "messages": [], "project_id": "pA", "user_id": "u1",
            })
        self.assertIn("WHAT YOU CAN SEE", seen["system"])
        self.assertNotIn("LOOKING THINGS UP", seen["system"])

    async def test_lookup_loop_failure_degrades_instead_of_erroring(self):
        class _Boom:
            async def ainvoke(self, *a, **k):
                raise RuntimeError("provider down")

        class _Resp:
            content = "degraded answer"
            usage_metadata = {}

        async def fake_stream(*a, **k):
            return _Resp()

        with patch("langgraph.prebuilt.create_react_agent", lambda *a, **k: _Boom()), \
             patch("app.services.usage_tracker.stream_with_tracking", new=fake_stream):
            out = await g.answer_question({
                "latex_content": "x", "user_instruction": "q", "effort": "medium",
                "messages": [], "project_id": "pA", "user_id": "u1",
            })
        self.assertEqual(out["response_message"], "degraded answer")

    async def test_tool_calls_and_llm_calls_reach_metrics(self):
        msgs = [
            AIMessage(content="", tool_calls=[{"name": "grep", "args": {}, "id": "c1"}],
                      usage_metadata={"input_tokens": 100, "output_tokens": 10,
                                      "total_tokens": 110}),
            AIMessage(content="Final.",
                      usage_metadata={"input_tokens": 120, "output_tokens": 20,
                                      "total_tokens": 140}),
        ]
        await self._run(messages=msgs)
        m = tm.get("pA")
        self.assertEqual(m.llm_calls, 2)
        self.assertEqual(m.tokens_in, 220)
        self.assertEqual(m.tool_calls.get("grep"), 1)


# ── Fix 3: the plain answer path and the classifier are instrumented ────────


class TestPlainAnswerInstrumented(unittest.IsolatedAsyncioTestCase):
    async def test_tool_free_answer_reports_its_llm_call(self):
        """It used to report llm_calls=0 for a turn that made a real call, which
        made the answer route look free in the cost table."""
        tm.clear("pB")
        tm.start("pB")

        class _Resp:
            content = "an answer"
            usage_metadata = {"input_tokens": 210, "output_tokens": 305}

        async def fake_stream(*a, **k):
            return _Resp()

        with patch("app.services.usage_tracker.stream_with_tracking", new=fake_stream):
            await g.answer_question({
                "latex_content": "x", "user_instruction": "q", "effort": "min",
                "messages": [], "project_id": "pB", "user_id": "u1",
            })
        m = tm.get("pB")
        self.assertEqual(m.llm_calls, 1)
        self.assertEqual((m.tokens_in, m.tokens_out), (210, 305))
        tm.clear("pB")


class TestClassifierInstrumented(unittest.TestCase):
    def test_record_metrics_counts_call_and_label(self):
        from app.agent.nodes.parse_instruction import _record_metrics

        tm.clear("pC")
        tm.start("pC")

        class _Resp:
            usage_metadata = {"input_tokens": 780, "output_tokens": 193}

        _record_metrics({"project_id": "pC"}, _Resp(), "parse_instruction")
        m = tm.get("pC")
        self.assertEqual(m.llm_calls, 1)
        self.assertEqual(m.tokens_in, 780)
        self.assertEqual(m.tool_calls.get("parse_instruction"), 1)
        tm.clear("pC")

    def test_fallback_is_recorded_under_its_own_label(self):
        """The 8x-cost Sonnet retry must be distinguishable from the cheap first
        attempt in the cost table."""
        from app.agent.nodes.parse_instruction import _record_metrics

        tm.clear("pD")
        tm.start("pD")

        class _Resp:
            usage_metadata = {"input_tokens": 1408, "output_tokens": 244}

        _record_metrics({"project_id": "pD"}, _Resp(), "parse_instruction_fallback")
        self.assertEqual(tm.get("pD").tool_calls.get("parse_instruction_fallback"), 1)
        tm.clear("pD")

    def test_metrics_failure_never_raises(self):
        from app.agent.nodes.parse_instruction import _record_metrics

        _record_metrics({}, object(), "parse_instruction")  # no project, no usage


async def _noop(*a, **k):
    return None


if __name__ == "__main__":
    unittest.main()
