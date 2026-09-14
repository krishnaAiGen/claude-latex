"""S5.1 — plan mode: investigate and propose, change nothing.

The guarantee is enforced by BINDING no mutating tool, not by asking the prompt
nicely. A read-only mode whose safety depends on the model choosing not to call
a bound edit tool is not a read-only mode.
"""
import unittest

from app.agent.graph import route_after_analyze
from app.agent.tools import approval
from app.config import settings


class TestReadOnlyToolset(unittest.TestCase):
    def test_no_mutating_tool_is_in_the_read_only_set(self):
        names = {t.name for t in approval.READ_ONLY_FILE_TOOLS}
        self.assertEqual(names & approval.MUTATING_TOOLS, set())

    def test_every_read_only_tool_is_classified_read_only(self):
        for t in approval.READ_ONLY_FILE_TOOLS:
            self.assertIn(t.name, approval.READ_ONLY_TOOLS, t.name)

    def test_full_set_is_the_read_only_set_plus_the_editors(self):
        """The extras must be exactly the tools that WRITE — create_diagram saves
        a .tex, so it belongs here and must stay out of the read-only set."""
        full = [t.name for t in approval.FILE_TOOLS]
        ro = [t.name for t in approval.READ_ONLY_FILE_TOOLS]
        self.assertEqual(full[: len(ro)], ro)
        self.assertEqual(
            set(full) - set(ro),
            {"edit_file", "apply_patch", "create_file", "create_diagram"},
        )

    def test_investigation_tools_are_available_in_plan_mode(self):
        """A plan written without looking is a guess, so the read-only set must
        include everything needed to investigate."""
        names = {t.name for t in approval.READ_ONLY_FILE_TOOLS}
        for needed in ("grep", "read_file", "read_section", "list_project_files",
                       "check_references", "compile_check"):
            self.assertIn(needed, names)


class TestPlanPrompt(unittest.TestCase):
    def setUp(self):
        from app.agent.nodes.editor_agent import _PLAN_MODE_SYSTEM

        self.prompt = _PLAN_MODE_SYSTEM

    def test_states_it_cannot_change_anything(self):
        self.assertIn("PLAN MODE", self.prompt)
        self.assertIn("may NOT change anything", self.prompt)
        self.assertIn("no edit tool is bound", self.prompt)

    def test_requires_investigation_before_planning(self):
        self.assertIn("INVESTIGATE FIRST", self.prompt)
        self.assertIn("plan written without looking is a guess", self.prompt)

    def test_prescribes_a_concrete_output_shape(self):
        for heading in ("## What I found", "## Plan", "## Risks and choices"):
            self.assertIn(heading, self.prompt)

    def test_demands_specificity(self):
        self.assertIn("is not a plan", self.prompt)

    def test_forbids_drafting_the_prose(self):
        self.assertIn("Do NOT write the actual prose", self.prompt)

    def test_does_not_invent_work_or_risks(self):
        self.assertIn("instead of inventing work", self.prompt)
        self.assertIn("do not invent risks", self.prompt)


class TestRouting(unittest.TestCase):
    def setUp(self):
        self._orig = settings.unified_agent
        settings.unified_agent = True

    def tearDown(self):
        settings.unified_agent = self._orig

    def _state(self, **over):
        base = {
            "user_instruction": "the intro feels weak",
            "effort": "medium",
            "collection_refs": [],
            "tool_shortcut": "",
            "edit_mode": "manual",
            "plan_mode": False,
        }
        base.update(over)
        return base

    def test_plan_mode_skips_the_classifier(self):
        """It always needs the read-only toolset whatever the phrasing, so the
        classifier's verdict cannot change the destination."""
        self.assertEqual(
            route_after_analyze(self._state(plan_mode=True)), "editor_agent"
        )

    def test_plan_mode_beats_ambiguous_phrasing(self):
        for text in ("the intro feels weak", "what should I do here", "hmm"):
            self.assertEqual(
                route_after_analyze(self._state(plan_mode=True, user_instruction=text)),
                "editor_agent",
                text,
            )

    def test_without_plan_mode_ambiguity_still_reaches_the_classifier(self):
        self.assertEqual(route_after_analyze(self._state()), "parse_instruction")

    def test_min_effort_still_wins(self):
        """Min routes on depth, not on plan mode — both land on the same node, and
        min's empty cite_tools still applies there (see test_min_effort.py)."""
        self.assertEqual(
            route_after_analyze(self._state(plan_mode=True, effort="min")),
            "editor_agent",
        )


class TestNodeBinding(unittest.TestCase):
    def test_plan_mode_is_ignored_in_autonomous_mode(self):
        """The two are contradictory — autonomous exists to apply edits without
        per-edit approval — so one must win explicitly rather than by accident."""
        import inspect

        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn('state.get("plan_mode")) and state.get("edit_mode") != "autonomous"', src)

    def test_node_binds_the_read_only_set_in_plan_mode(self):
        import inspect

        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn("approval.READ_ONLY_FILE_TOOLS", src)

    def test_figure_rules_are_suppressed_in_plan_mode(self):
        """Advertising a tool that is not bound is worse than no tool at all."""
        import inspect

        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn("can_images and not plan_mode", src)


class TestStateThreading(unittest.TestCase):
    def test_state_declares_plan_mode(self):
        from app.agent.state import AgentState

        self.assertIn("plan_mode", AgentState.__annotations__)

    def test_both_transports_pass_it(self):
        """Both transports must put plan_mode into the graph's initial state.

        This used to assert only that the string appeared SOMEWHERE in each
        module — which it did, in chat_stream's request model, while the client
        never sent the field and the server's False default won. Plan mode was
        inert on the live transport and this test was green. Assert on the state
        the graph actually reads; the client half is covered in
        tests/test_transport_parity.py.
        """
        import inspect

        from app.routers import chat_stream, ws

        for mod in (ws, chat_stream):
            src = " ".join(inspect.getsource(mod).split())
            self.assertIn(
                '"plan_mode": bool(', src,
                f"{mod.__name__} must set plan_mode in initial_state",
            )


if __name__ == "__main__":
    unittest.main()
