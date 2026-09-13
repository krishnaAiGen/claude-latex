"""S0.5 — retrieval tools are memoized for the turn.

The editor_agent node re-runs from its top on every interrupt resume, replaying
the ReAct loop's path. Un-cached, `deep_read` re-charged the per-turn passage
budget on each approval (exhausting it by the 2nd-3rd accept, after which the
model is told reads return nothing) and `paper_search` re-hit Semantic Scholar.
"""
import unittest

from app.agent.tools import turn_cache


class TestKeying(unittest.TestCase):
    def test_argument_order_does_not_split_the_cache(self):
        self.assertEqual(
            turn_cache.call_key("t", {"a": 1, "b": 2}),
            turn_cache.call_key("t", {"b": 2, "a": 1}),
        )

    def test_different_args_are_different_keys(self):
        self.assertNotEqual(
            turn_cache.call_key("t", {"q": "transformers"}),
            turn_cache.call_key("t", {"q": "diffusion"}),
        )

    def test_same_args_different_tools_do_not_collide(self):
        self.assertNotEqual(
            turn_cache.call_key("deep_read", {"x": 1}),
            turn_cache.call_key("paper_search", {"x": 1}),
        )

    def test_unhashable_arg_values_do_not_raise(self):
        # ids arrives as a list; default=str keeps json.dumps from choking on
        # anything exotic a model passes.
        turn_cache.call_key("deep_read", {"ids": ["C1", "C2"], "task": "x"})


class TestCachedBehaviour(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        turn_cache.clear("p1")
        turn_cache.clear("p2")
        self.calls = 0

    async def _compute(self):
        self.calls += 1
        return f"result-{self.calls}"

    async def test_second_identical_call_does_not_recompute(self):
        a = await turn_cache.cached("p1", "deep_read", {"task": "t"}, self._compute)
        b = await turn_cache.cached("p1", "deep_read", {"task": "t"}, self._compute)
        self.assertEqual(a, b)
        self.assertEqual(self.calls, 1, "replay must not re-run the tool")

    async def test_replay_returns_byte_identical_result(self):
        """Stability matters beyond cost: identical observations make the replayed
        path more likely to match the original."""
        a = await turn_cache.cached("p1", "paper_search", {"query": "q"}, self._compute)
        for _ in range(5):
            self.assertEqual(
                await turn_cache.cached("p1", "paper_search", {"query": "q"}, self._compute),
                a,
            )
        self.assertEqual(self.calls, 1)

    async def test_different_args_recompute(self):
        await turn_cache.cached("p1", "deep_read", {"task": "a"}, self._compute)
        await turn_cache.cached("p1", "deep_read", {"task": "b"}, self._compute)
        self.assertEqual(self.calls, 2)

    async def test_projects_are_isolated(self):
        await turn_cache.cached("p1", "deep_read", {"task": "t"}, self._compute)
        await turn_cache.cached("p2", "deep_read", {"task": "t"}, self._compute)
        self.assertEqual(self.calls, 2, "one project must not serve another's cache")

    async def test_clear_ends_the_turn(self):
        await turn_cache.cached("p1", "deep_read", {"task": "t"}, self._compute)
        turn_cache.clear("p1")
        await turn_cache.cached("p1", "deep_read", {"task": "t"}, self._compute)
        self.assertEqual(self.calls, 2, "next turn must see fresh results")

    async def test_no_project_id_degrades_to_a_plain_call(self):
        await turn_cache.cached(None, "deep_read", {"task": "t"}, self._compute)
        await turn_cache.cached(None, "deep_read", {"task": "t"}, self._compute)
        self.assertEqual(self.calls, 2)

    async def test_empty_string_result_is_still_a_hit(self):
        """`if hit:` would have re-run on an empty result; the code tests for None."""
        calls = {"n": 0}

        async def empty():
            calls["n"] += 1
            return ""

        await turn_cache.cached("p1", "t", {}, empty)
        await turn_cache.cached("p1", "t", {}, empty)
        self.assertEqual(calls["n"], 1)

    async def test_entry_ceiling_is_enforced(self):
        for i in range(turn_cache._MAX_ENTRIES + 20):
            await turn_cache.cached("p1", "t", {"i": i}, self._compute)
        self.assertLessEqual(turn_cache.stats("p1")["entries"], turn_cache._MAX_ENTRIES)


class TestTurnBoundaryWiring(unittest.TestCase):
    def test_clear_resolved_drops_the_cache(self):
        """approval.clear_resolved is the writing-mode turn boundary; the cache
        must be cleared there and nowhere in the node."""
        from app.agent.tools import approval

        turn_cache.store("projX", "deep_read", {"task": "t"}, "cached")
        self.assertIsNotNone(turn_cache.peek("projX", "deep_read", {"task": "t"}))
        approval.clear_resolved("projX")
        self.assertIsNone(turn_cache.peek("projX", "deep_read", {"task": "t"}))


class TestToolsAreWrapped(unittest.TestCase):
    def test_uncached_implementations_exist_behind_the_wrappers(self):
        from app.agent.nodes import tool_agent as ta

        self.assertTrue(callable(ta._deep_read_uncached))
        self.assertTrue(callable(ta._paper_search_uncached))

    def test_wrapper_signature_still_matches_the_tool_schema(self):
        """The @tool schema the model sees comes from the wrapper, so its args
        must not drift from the implementation's."""
        import inspect

        from app.agent.nodes import tool_agent as ta

        impl = set(inspect.signature(ta._paper_search_uncached).parameters)
        schema = set(ta.paper_search.args_schema.model_fields)
        self.assertEqual(impl, schema)


if __name__ == "__main__":
    unittest.main()
