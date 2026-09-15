"""Corpus routing, destructive-tool binding, and the turn budget.

Every assertion here traces to something a 42-run evaluation battery observed on
the live pipeline, not to a hypothesis:

  * "thanks, that's helpful"  → 197s, live web search, and a call to
    remove_papers_from_collection. Six papers were hard-deleted across the run
    before the harness started intercepting; `delete(ResearchPaper)` has no undo.
  * "put that into a table"   → 107s, three rounds of searching, and a
    17k-character survey containing no table.
  * 5 of 9 queries needing no corpus at all reached Scholar/OpenAlex.
  * Three runs in 42 never terminated usefully: 655s, a 57-minute hang killed by
    hand, and a 420s timeout that produced no answer.

The fixes are bindings, not instructions, and that is what these tests pin: a
turn with no search tool CANNOT search, and a turn that did not ask to curate
CANNOT delete. A prompt asking the model to be careful is not a control.

Run:
    pytest backend/tests/test_research_routing.py
"""
import re
import unittest

from app.agent.nodes import research_agent as ra
from app.agent.nodes import research_router as rr
from app.config import settings


class TestCurationGate(unittest.TestCase):
    """remove_* is bound only when the turn asked to change the collection."""

    def test_the_two_turns_that_actually_deleted_papers_do_not_qualify(self):
        # Verbatim from the eval. Both reached remove_papers_from_collection.
        self.assertFalse(ra._wants_curation("thanks, that's helpful"))
        self.assertFalse(ra._wants_curation("how does gradient descent work?"))

    def test_real_curation_requests_qualify(self):
        for q in (
            "clear the collection",
            "remove those three papers",
            "delete the papers about medical imaging",
            "prune the collection down to the relevant ones",
            "get rid of all of them",
            "clean up the collection",
        ):
            self.assertTrue(ra._wants_curation(q), q)

    def test_a_removal_verb_about_something_else_does_not_qualify(self):
        """The object has to be the collection, not anything the user wants gone."""
        for q in (
            "remove the noise term from that equation",
            "drop the assumption that clients are IID",
            "delete the last paragraph of my draft",
        ):
            self.assertFalse(ra._wants_curation(q), q)

    def test_questions_about_the_collection_are_not_curation(self):
        for q in ("what's in my collection so far?",
                  "which papers do I have on transformers?",
                  "compare the two most cited papers in my collection"):
            self.assertFalse(ra._wants_curation(q), q)

    def test_destructive_tools_are_not_in_the_default_toolset(self):
        """The binding IS the fix. TOOLS used to carry both remove_* tools on
        every single turn."""
        names = {t.name for t in ra.TOOLS}
        self.assertNotIn("remove_paper_from_collection", names)
        self.assertNotIn("remove_papers_from_collection", names)
        self.assertEqual(
            {t.name for t in ra.CURATION_TOOLS},
            {"remove_paper_from_collection", "remove_papers_from_collection"},
        )

    def test_read_tools_are_still_all_there(self):
        self.assertEqual(
            {t.name for t in ra.READ_TOOLS},
            {"search_and_index", "search_collection", "get_collection_summary"},
        )

    def test_the_prompt_no_longer_advertises_an_unbound_tool(self):
        """SYSTEM_PROMPT told every turn to reach for remove_papers_from_collection
        on "start fresh", including turns where it is deliberately absent."""
        self.assertNotIn("remove_", ra.SYSTEM_PROMPT)
        self.assertIn("remove_papers_from_collection", ra.CURATION_PROMPT)

    def test_the_curation_prompt_warns_that_removal_is_permanent(self):
        self.assertIn("PERMANENT", ra.CURATION_PROMPT)
        self.assertIn("no undo", ra.CURATION_PROMPT)


class TestTrivialTurns(unittest.TestCase):
    """A pleasantry must not cost a model call, let alone a web search."""

    def test_reactions_are_caught_without_a_model(self):
        for q in ("thanks", "thanks!", "thank you", "thanks, that's helpful",
                  "ok", "okay", "got it", "great", "perfect", "cool",
                  "makes sense", "appreciate it"):
            self.assertTrue(rr._trivial(q), q)

    def test_real_questions_are_not_trivial(self):
        for q in ("thanks — now compare the two RL papers",
                  "ok so what does the FedAvg paper report?",
                  "great, find me more like that",
                  "what is a p-value?"):
            self.assertFalse(rr._trivial(q), q)


class TestRouterContract(unittest.IsolatedAsyncioTestCase):
    async def test_a_pleasantry_routes_to_none_without_calling_a_model(self):
        """No API key needed — the trivial check short-circuits first."""
        out = await rr.classify_corpus("thanks, that's helpful")
        self.assertIsNotNone(out)
        self.assertEqual(out[0], rr.NONE)

    async def test_the_feature_flag_disables_it(self):
        orig = settings.research_auto_corpus
        settings.research_auto_corpus = False
        try:
            self.assertIsNone(await rr.classify_corpus("thanks"))
        finally:
            settings.research_auto_corpus = orig

    async def test_empty_input_is_safe(self):
        self.assertIsNone(await rr.classify_corpus(""))

    def test_the_prompt_covers_the_classes_that_failed(self):
        p = rr.ROUTER_PROMPT
        for phrase in ("put that in a table", "shorten that", "thanks"):
            self.assertIn(phrase, p, phrase)
        self.assertIn("Never search on a pleasantry", p)

    def test_ties_break_toward_the_cheaper_corpus(self):
        """A needless search cannot be undone; an escalation can happen next turn."""
        self.assertIn('choose "collection"', rr.ROUTER_PROMPT)

    def test_recency_still_forces_a_search(self):
        """The failure in the other direction: answering "what's recent?" from a
        stale local collection."""
        self.assertIn("recent", rr.ROUTER_PROMPT.lower())


class TestBindingWiring(unittest.TestCase):
    """Source-level checks that the route actually reaches the toolset. The
    binding is the guarantee; a prompt that merely asks is not."""

    def setUp(self):
        import inspect

        self.src = inspect.getsource(ra.run_research_agent)

    def test_collection_route_strips_the_acquisition_tool(self):
        self.assertIn(
            'loop_tools = [t for t in loop_tools if t.name != "search_and_index"]',
            self.src,
        )

    def test_curation_tools_are_bound_behind_the_gate(self):
        self.assertIn("_wants_curation(user_instruction)", self.src)
        self.assertIn("loop_tools = loop_tools + CURATION_TOOLS", self.src)

    def test_the_rule_ships_with_the_tool(self):
        i_tools = self.src.index("loop_tools = loop_tools + CURATION_TOOLS")
        i_prompt = self.src.index("loop_prompt += CURATION_PROMPT")
        self.assertLess(abs(i_prompt - i_tools), 200, "prompt and tool must bind together")

    def test_an_explicit_tier_still_wins(self):
        """A user who picked a depth gets it; the router only fills the gap."""
        self.assertIn('if not effort or effort == "auto":', self.src)

    def test_the_planner_is_skipped_on_a_collection_route(self):
        """Its whole output is a search_plan, and it cannot decline to emit one."""
        self.assertIn('if corpus == "collection":', self.src)
        self.assertIn("planner_skipped", self.src)


class TestTurnBudget(unittest.TestCase):
    def test_there_is_a_wall_clock_budget(self):
        self.assertGreater(settings.research_turn_budget_s, 0)
        self.assertLessEqual(settings.research_turn_budget_s, 600)

    def test_it_hands_off_rather_than_killing_the_run(self):
        """A turn that stops and answers beats one that dies holding its results —
        which is what the 57-minute hang and the 420s timeout both did."""
        import inspect

        src = inspect.getsource(ra.run_research_agent)
        self.assertIn("research_turn_budget_s", src)
        self.assertIn("set_answer_now_flag", src)
        self.assertIn("_budget_hit", src)

    def test_it_fires_at_most_once(self):
        import inspect

        src = inspect.getsource(ra.run_research_agent)
        self.assertIn("and not _budget_hit", src)
        self.assertIn("_budget_hit = True", src)


if __name__ == "__main__":
    unittest.main()
