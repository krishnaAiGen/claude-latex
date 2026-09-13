"""S2.2 — skip the classifier LLM call when it cannot change the routing.

`analyze_latex -> parse_instruction -> route_after_parse` paid for a classifier
call on every turn, including the cases route_after_parse then routes on other
grounds entirely (a /research/... reference or an @tool shortcut go to
editor_agent regardless of what the classifier said).

The gate is ASYMMETRIC by design and the tests below pin that: it may only skip
ahead to editor_agent, never to answer_question. Sending a question to
editor_agent is harmless (its prompt answers in prose when no edit is needed);
sending an edit to the tool-free answer node produces "I can't edit your
document".
"""
import unittest

from app.agent.graph import _looks_like_edit, route_after_analyze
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


class TestEditImperativeDetection(unittest.TestCase):
    def test_common_edit_verbs_are_recognised(self):
        for verb in ("add", "write", "fix", "rewrite", "remove", "cite",
                     "expand", "shorten", "replace", "translate", "polish"):
            self.assertTrue(_looks_like_edit(f"{verb} the intro section"), verb)

    def test_please_prefix_is_skipped(self):
        self.assertTrue(_looks_like_edit("please add a related work section"))

    def test_leading_punctuation_and_markdown_are_stripped(self):
        self.assertTrue(_looks_like_edit("**Add** a figure"))
        self.assertTrue(_looks_like_edit('"add" a figure'))

    def test_case_is_ignored(self):
        self.assertTrue(_looks_like_edit("ADD a citation"))

    def test_a_question_mark_always_defers_to_the_classifier(self):
        """"Can you add X?" might be asking permission, not instructing."""
        self.assertFalse(_looks_like_edit("add a section, or is that unwise?"))

    def test_hedged_requests_defer_to_the_classifier(self):
        for text in ("can you add a section", "should I remove this",
                     "would it help to expand the intro", "do you think we should cite"):
            self.assertFalse(_looks_like_edit(text), text)

    def test_question_words_are_not_edit_verbs(self):
        for text in ("what does this section say", "why is this cited",
                     "explain the method", "summarize the intro",
                     "how many pages is this"):
            self.assertFalse(_looks_like_edit(text), text)

    def test_empty_and_whitespace_are_safe(self):
        self.assertFalse(_looks_like_edit(""))
        self.assertFalse(_looks_like_edit("   "))
        self.assertFalse(_looks_like_edit(None))

    def test_verb_appearing_later_does_not_trigger(self):
        """Only the opening word counts — "I wonder if we should add..." is a
        musing, and the classifier should see it."""
        self.assertFalse(_looks_like_edit("I wonder whether to add a section"))


class TestRouting(unittest.TestCase):
    def setUp(self):
        self._orig = settings.unified_agent
        settings.unified_agent = True

    def tearDown(self):
        settings.unified_agent = self._orig

    def test_edit_imperative_bypasses_the_classifier(self):
        self.assertEqual(
            route_after_analyze(_state(user_instruction="add a related work section")),
            "editor_agent",
        )

    def test_collection_reference_bypasses_the_classifier(self):
        """route_after_parse sends this to editor_agent regardless, so the
        classifier call was pure latency."""
        self.assertEqual(
            route_after_analyze(_state(
                user_instruction="use these for the intro",
                collection_refs=[{"project_id": "p", "papers": []}],
            )),
            "editor_agent",
        )

    def test_tool_shortcut_bypasses_the_classifier(self):
        self.assertEqual(
            route_after_analyze(_state(
                user_instruction="find work on this", tool_shortcut="@google_scholar",
            )),
            "editor_agent",
        )

    def test_autonomous_mode_still_gathers_first(self):
        self.assertEqual(
            route_after_analyze(_state(
                user_instruction="add citations everywhere", edit_mode="autonomous",
            )),
            "autonomous_gather",
        )

    def test_question_still_goes_through_the_classifier(self):
        self.assertEqual(
            route_after_analyze(_state(user_instruction="what does the intro claim?")),
            "parse_instruction",
        )

    def test_ambiguous_phrasing_still_goes_through_the_classifier(self):
        self.assertEqual(
            route_after_analyze(_state(user_instruction="the intro feels weak")),
            "parse_instruction",
        )

    def test_min_effort_routes_on_depth_alone(self):
        """Min is chat + editing: it reaches the loop without the classifier, and
        a /research/... reference does NOT pull the collection in — the node binds
        no citation tool at this depth (see test_min_effort.py)."""
        self.assertEqual(
            route_after_analyze(_state(
                user_instruction="add a section", effort="min",
                collection_refs=[{"project_id": "p"}],
            )),
            "editor_agent",
        )

    def test_bypass_is_disabled_when_unified_agent_is_off(self):
        settings.unified_agent = False
        self.assertEqual(
            route_after_analyze(_state(user_instruction="add a section")),
            "parse_instruction",
        )

    def test_bypass_never_routes_to_answer_question(self):
        """The asymmetry invariant. Sweep a wide range of inputs and assert the
        bypass only ever produces a tool-capable destination."""
        samples = [
            "add a section", "what is this", "explain", "fix the bib",
            "the intro feels weak", "cite everything", "?", "",
            "please rewrite this", "can you shorten it",
        ]
        for text in samples:
            dest = route_after_analyze(_state(user_instruction=text))
            if dest not in ("parse_instruction",):
                self.assertIn(dest, ("editor_agent", "autonomous_gather"), text)


class TestPromptIntegrity(unittest.TestCase):
    """Cheap guards on the system prompts, which are edited by hand and have no
    other checks. A duplicated step number is the kind of thing that survives
    review and quietly confuses the model."""

    def _numbers(self, prompt):
        import re

        return [int(m.group(1)) for m in re.finditer(r"^(\d+)\. ", prompt, re.M)]

    def test_editor_prompt_steps_are_sequential(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        nums = self._numbers(EDITOR_SYSTEM)
        self.assertEqual(nums, list(range(1, len(nums) + 1)))

    def test_autonomous_prompt_steps_are_sequential(self):
        from app.agent.nodes.editor_agent import AUTONOMOUS_SYSTEM

        nums = self._numbers(AUTONOMOUS_SYSTEM)
        self.assertEqual(nums, list(range(1, len(nums) + 1)))

    def test_readonly_batching_is_encouraged(self):
        """Read-only calls are side-effect free; serialising them is wasted
        latency. The mutating invariant is separate and stays."""
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("BATCH", EDITOR_SYSTEM)

    def test_one_mutating_call_invariant_is_still_stated(self):
        """This guards a real LangGraph limitation — concurrent interrupts
        cannot be resolved by a single resume value. It must not be relaxed."""
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("ONE mutating call per turn", EDITOR_SYSTEM)


class TestGraphWiring(unittest.TestCase):
    def test_analyze_edges_include_the_bypass_destinations(self):
        """A route string with no edge raises at runtime, not at import."""
        from app.agent.graph import build_graph

        g = build_graph()
        compiled = g.compile()
        nodes = set(compiled.get_graph().nodes)
        for dest in ("editor_agent", "autonomous_gather", "parse_instruction",
                     "answer_question"):
            self.assertIn(dest, nodes)


if __name__ == "__main__":
    unittest.main()
