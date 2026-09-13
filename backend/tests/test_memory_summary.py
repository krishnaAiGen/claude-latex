"""S0.2 — the rolling-memory counter actually advances.

`summarize_memory` returns `{"turn_count": n+1}` while below the trigger and
`{"conversation_summary": ..., "turn_count": 0}` when it fires. Both ws.py call
sites used to gate the checkpoint write on `conversation_summary`, so the
increment was thrown away: turn_count stayed 0, the trigger never fired, and
`conversation_summary` was permanently None.

These tests drive the node the way the background task does — feeding its output
back into the state each turn — so the regression can only reappear if the
accumulate step is broken again.
"""
import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage

from app.agent.nodes import summarize_memory as sm


class _FakeResponse:
    def __init__(self, content):
        self.content = content
        self.usage_metadata = {"input_tokens": 10, "output_tokens": 20}


class _FakeLLM:
    def __init__(self, *a, **k):
        self.calls = 0

    async def ainvoke(self, msgs):
        self.calls += 1
        return _FakeResponse("User wants a 6-page IEEE paper; intro drafted.")


def _turn(i):
    return [HumanMessage(content=f"instruction {i}"), AIMessage(content=f"done {i}")]


class TestCounterAdvances(unittest.IsolatedAsyncioTestCase):
    async def test_below_trigger_returns_truthy_increment(self):
        """The bug in one assertion: the return value must be truthy so the
        caller's `if res:` persists it."""
        out = await sm.summarize_memory({"turn_count": 0, "messages": []})
        self.assertTrue(out, "falsy return would be dropped by the caller")
        self.assertEqual(out["turn_count"], 1)
        self.assertNotIn("conversation_summary", out)

    async def test_counter_reaches_trigger_when_output_is_fed_back(self):
        state = {"messages": [], "turn_count": 0}
        for i in range(sm.SUMMARY_TRIGGER):
            state["messages"] = state["messages"] + _turn(i)
            out = await sm.summarize_memory(state)
            state.update(out)  # what the fixed ws.py call site now does
        self.assertEqual(state["turn_count"], sm.SUMMARY_TRIGGER)

    async def test_summary_fires_on_the_next_turn_and_resets(self):
        fake = _FakeLLM()
        state = {"messages": [], "turn_count": 0}
        with patch.object(sm, "ChatOpenAI", lambda *a, **k: fake), \
             patch("app.services.usage_tracker.track_llm_response", new=_noop):
            for i in range(sm.SUMMARY_TRIGGER + 1):
                state["messages"] = state["messages"] + _turn(i)
                state.update(await sm.summarize_memory(state))

        self.assertEqual(fake.calls, 1, "summary should fire exactly once")
        self.assertIn("6-page", state["conversation_summary"])
        self.assertEqual(state["turn_count"], 0, "counter resets after summarizing")

    async def test_dropping_the_output_reproduces_the_old_bug(self):
        """Guard on the guard: if a future caller filters on conversation_summary
        again, the counter is pinned and this is what that looks like."""
        state = {"messages": [], "turn_count": 0}
        for i in range(sm.SUMMARY_TRIGGER * 3):
            state["messages"] = state["messages"] + _turn(i)
            out = await sm.summarize_memory(state)
            if out.get("conversation_summary"):  # the old, broken gate
                state.update(out)
        self.assertEqual(state["turn_count"], 0)
        self.assertIsNone(state.get("conversation_summary"))


class TestSummaryContent(unittest.IsolatedAsyncioTestCase):
    async def test_existing_summary_is_carried_into_the_prompt(self):
        seen = {}

        class _Capturing(_FakeLLM):
            async def ainvoke(self, msgs):
                seen["text"] = msgs[-1].content
                return _FakeResponse("updated summary")

        with patch.object(sm, "ChatOpenAI", lambda *a, **k: _Capturing()), \
             patch("app.services.usage_tracker.track_llm_response", new=_noop):
            await sm.summarize_memory({
                "turn_count": sm.SUMMARY_TRIGGER,
                "messages": _turn(1) + _turn(2),
                "conversation_summary": "PRIOR: venue is NeurIPS",
            })
        self.assertIn("PRIOR: venue is NeurIPS", seen["text"])

    async def test_llm_failure_keeps_the_previous_summary(self):
        class _Boom(_FakeLLM):
            async def ainvoke(self, msgs):
                raise RuntimeError("provider down")

        with patch.object(sm, "ChatOpenAI", lambda *a, **k: _Boom()):
            out = await sm.summarize_memory({
                "turn_count": sm.SUMMARY_TRIGGER,
                "messages": _turn(1),
                "conversation_summary": "KEEP ME",
            })
        self.assertEqual(out["conversation_summary"], "KEEP ME")


async def _noop(*a, **k):
    return None


if __name__ == "__main__":
    unittest.main()
