"""S0.8 — per-turn measurement.

Without this there is no way to tell whether the harness work helped. The one
counter that matters most is `node_runs`: the editor_agent node re-executes from
its top on every Accept, replaying the ReAct loop, so node_runs > 1 IS the replay
multiplier. Sprint 2 is supposed to drive it to 1.

A turn spans every Accept/Reject resume, so the counters live at module level
keyed by project — not in a SessionLogger, of which there is one per resume.
"""
import unittest

from app.agent import turn_metrics as tm


class TestLifecycle(unittest.TestCase):
    def setUp(self):
        tm.clear("p1")

    def test_start_creates_a_turn(self):
        tm.start("p1")
        self.assertIsNotNone(tm.get("p1"))

    def test_counters_are_noops_before_start(self):
        """A metrics call must never be the thing that breaks a run."""
        tm.node_run("never-started")
        tm.llm_call("never-started", tokens_in=5)
        tm.tool_call("never-started", "grep")
        tm.decision("never-started", "accept")
        tm.review_card("never-started")
        self.assertIsNone(tm.get("never-started"))

    def test_none_project_id_is_safe(self):
        tm.start(None)
        tm.node_run(None)
        self.assertIsNone(tm.get(None))

    def test_start_discards_a_stale_turn(self):
        tm.start("p1")
        tm.node_run("p1")
        tm.start("p1")
        self.assertEqual(tm.get("p1").node_runs, 0)

    def test_clear_removes_the_turn(self):
        tm.start("p1")
        tm.clear("p1")
        self.assertIsNone(tm.get("p1"))

    def test_projects_are_independent(self):
        tm.start("p1")
        tm.start("p2")
        tm.node_run("p1")
        self.assertEqual(tm.get("p1").node_runs, 1)
        self.assertEqual(tm.get("p2").node_runs, 0)
        tm.clear("p2")


class TestCounters(unittest.TestCase):
    def setUp(self):
        tm.clear("p1")
        tm.start("p1")

    def test_node_runs_accumulate_across_resumes(self):
        """Three node executions for one turn = the replay multiplier is 3."""
        for _ in range(3):
            tm.node_run("p1")
        self.assertEqual(tm.get("p1").node_runs, 3)

    def test_llm_call_accumulates_tokens_and_cache(self):
        tm.llm_call("p1", tokens_in=100, tokens_out=20, cache_read=90)
        tm.llm_call("p1", tokens_in=110, tokens_out=30, cache_read=95, cache_write=5)
        m = tm.get("p1")
        self.assertEqual((m.llm_calls, m.tokens_in, m.tokens_out), (2, 210, 50))
        self.assertEqual((m.cache_read, m.cache_write), (185, 5))

    def test_tool_calls_are_counted_per_name(self):
        tm.tool_call("p1", "grep")
        tm.tool_call("p1", "grep")
        tm.tool_call("p1", "edit_file")
        self.assertEqual(tm.get("p1").tool_calls, {"grep": 2, "edit_file": 1})

    def test_decisions_split_accept_and_reject(self):
        tm.decision("p1", "accept")
        tm.decision("p1", "accept")
        tm.decision("p1", "reject")
        tm.decision("p1", "garbage")  # unknown kinds are ignored, not counted
        m = tm.get("p1")
        self.assertEqual((m.accepts, m.rejects), (2, 1))

    def test_only_the_first_review_card_sets_the_latency(self):
        tm.review_card("p1")
        first = tm.get("p1").first_card_at
        tm.review_card("p1")
        self.assertEqual(tm.get("p1").first_card_at, first)

    def test_first_card_s_is_none_until_a_card_appears(self):
        self.assertIsNone(tm.get("p1").first_card_s)
        tm.review_card("p1")
        self.assertIsNotNone(tm.get("p1").first_card_s)

    def test_turn_cache_hits_are_counted(self):
        tm.turn_cache_hit("p1")
        tm.turn_cache_hit("p1")
        self.assertEqual(tm.get("p1").cache_hits, 2)


class TestSummaryLine(unittest.TestCase):
    def setUp(self):
        tm.clear("p1")
        tm.start("p1")

    def test_summary_is_parseable_key_value(self):
        tm.node_run("p1")
        tm.llm_call("p1", tokens_in=1000, tokens_out=200, cache_read=900)
        tm.tool_call("p1", "grep")
        tm.decision("p1", "accept")
        out = tm.get("p1").summary()

        pairs = {}
        for token in out.split():
            if "=" in token:
                k, v = token.split("=", 1)
                pairs[k] = v
        self.assertEqual(pairs["node_runs"], "1")
        self.assertEqual(pairs["llm_calls"], "1")
        self.assertEqual(pairs["tok_in"], "1000")
        self.assertEqual(pairs["cache_read"], "900")
        self.assertEqual(pairs["accepts"], "1")

    def test_tools_are_listed_sorted(self):
        tm.tool_call("p1", "read_file")
        tm.tool_call("p1", "edit_file")
        self.assertIn("tools=[edit_file:1,read_file:1]", tm.get("p1").summary())

    def test_empty_tool_list_renders_a_dash(self):
        self.assertIn("tools=[-]", tm.get("p1").summary())

    def test_missing_first_card_renders_a_dash(self):
        self.assertIn("first_card=-s", tm.get("p1").summary())

    def test_summary_is_a_single_line(self):
        tm.node_run("p1")
        self.assertNotIn("\n", tm.get("p1").summary())


class TestTurnCacheIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_a_cache_hit_is_reflected_in_metrics(self):
        from app.agent.tools import turn_cache

        tm.clear("pX")
        tm.start("pX")
        turn_cache.clear("pX")

        async def compute():
            return "value"

        await turn_cache.cached("pX", "deep_read", {"task": "t"}, compute)
        self.assertEqual(tm.get("pX").cache_hits, 0, "first call is a miss")
        await turn_cache.cached("pX", "deep_read", {"task": "t"}, compute)
        self.assertEqual(tm.get("pX").cache_hits, 1)
        tm.clear("pX")


class TestBoundaryOwnership(unittest.TestCase):
    def test_clear_resolved_does_not_wipe_metrics(self):
        """clear_resolved runs at the end of the NODE, before the transport reads
        the counters. If it cleared them the METRICS line would always be blank."""
        from app.agent.tools import approval

        tm.clear("pB")
        tm.start("pB")
        tm.node_run("pB")
        approval.clear_resolved("pB")
        self.assertIsNotNone(tm.get("pB"), "metrics must survive the node teardown")
        self.assertEqual(tm.get("pB").node_runs, 1)
        tm.clear("pB")


if __name__ == "__main__":
    unittest.main()
