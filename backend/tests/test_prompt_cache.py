"""S0.4 — the static system prefix is marked cacheable.

A ReAct turn makes many LLM calls and re-uploads a byte-identical prefix (tool
schemas + system prompt) every time; an interrupt resume replays the whole loop
and does it again. Anthropic caches the request prefix up to an explicit
`cache_control` breakpoint and OpenRouter forwards the marker.

Scope is deliberately narrow: non-Anthropic models keep the exact prior request
shape, because they do implicit caching and an unknown key is pure risk.
"""
import unittest

from langchain_core.messages import SystemMessage
from langchain_openai.chat_models.base import _convert_message_to_dict

from app.config import settings
from app.services.prompt_cache import (
    _MIN_CACHEABLE_CHARS,
    cache_stats,
    cacheable_system,
)

LONG = "You are an expert LaTeX editing agent. " * 300  # ≫ min


class TestGating(unittest.TestCase):
    def test_anthropic_model_gets_a_cache_breakpoint(self):
        out = cacheable_system(LONG, "anthropic/claude-sonnet-5")
        self.assertIsInstance(out, list)
        self.assertEqual(out[0]["cache_control"], {"type": "ephemeral"})
        self.assertEqual(out[0]["text"], LONG)

    def test_bare_claude_id_also_matches(self):
        self.assertIsInstance(cacheable_system(LONG, "claude-sonnet-5"), list)

    def test_deepseek_is_left_completely_alone(self):
        out = cacheable_system(LONG, "deepseek/deepseek-v4-flash-0731")
        self.assertIsInstance(out, str)
        self.assertEqual(out, LONG)

    def test_gemini_is_left_completely_alone(self):
        self.assertIsInstance(cacheable_system(LONG, "google/gemini-3-flash-preview"), str)

    def test_short_prefix_is_not_restructured(self):
        """Below the provider minimum the breakpoint is ignored, so adding it only
        changes the request shape for nothing."""
        short = "x" * (_MIN_CACHEABLE_CHARS - 1)
        self.assertIsInstance(cacheable_system(short, "anthropic/claude-sonnet-5"), str)

    def test_at_the_threshold_it_engages(self):
        at = "x" * _MIN_CACHEABLE_CHARS
        self.assertIsInstance(cacheable_system(at, "anthropic/claude-sonnet-5"), list)

    def test_empty_and_none_are_safe(self):
        self.assertEqual(cacheable_system("", "anthropic/claude-sonnet-5"), "")
        self.assertIsInstance(cacheable_system(None, "anthropic/claude-sonnet-5"), type(None))

    def test_unknown_model_string_defaults_to_no_marker(self):
        self.assertIsInstance(cacheable_system(LONG, "some/new-model"), str)

    def test_settings_flag_disables_it(self):
        original = settings.prompt_caching
        try:
            settings.prompt_caching = False
            self.assertIsInstance(cacheable_system(LONG, "anthropic/claude-sonnet-5"), str)
        finally:
            settings.prompt_caching = original


class TestWireFormat(unittest.TestCase):
    def test_marker_survives_langchain_serialization(self):
        """The whole feature depends on this key reaching the provider."""
        msg = SystemMessage(content=cacheable_system(LONG, "anthropic/claude-sonnet-5"))
        wire = _convert_message_to_dict(msg)
        self.assertEqual(wire["role"], "system")
        self.assertEqual(wire["content"][0]["cache_control"], {"type": "ephemeral"})

    def test_uncached_path_serializes_as_a_plain_string(self):
        msg = SystemMessage(content=cacheable_system(LONG, "deepseek/deepseek-v4-flash-0731"))
        wire = _convert_message_to_dict(msg)
        self.assertIsInstance(wire["content"], str)

    def test_prompt_text_is_not_altered(self):
        out = cacheable_system(LONG, "anthropic/claude-sonnet-5")
        self.assertEqual("".join(b["text"] for b in out), LONG)


class TestCacheStats(unittest.TestCase):
    class _Resp:
        def __init__(self, meta):
            self.usage_metadata = meta

    def test_reads_nested_input_token_details(self):
        r = self._Resp({"input_token_details": {"cache_read": 5000, "cache_creation": 120}})
        self.assertEqual(cache_stats(r), {"cache_read": 5000, "cache_write": 120})

    def test_reads_flat_anthropic_spelling(self):
        r = self._Resp({"cache_read_input_tokens": 42, "cache_creation_input_tokens": 7})
        self.assertEqual(cache_stats(r), {"cache_read": 42, "cache_write": 7})

    def test_missing_counters_are_zero_not_an_error(self):
        self.assertEqual(cache_stats(self._Resp({})), {"cache_read": 0, "cache_write": 0})

    def test_response_without_usage_metadata(self):
        self.assertEqual(cache_stats(object()), {"cache_read": 0, "cache_write": 0})

    def test_none_values_coerce_to_zero(self):
        r = self._Resp({"input_token_details": {"cache_read": None}})
        self.assertEqual(cache_stats(r)["cache_read"], 0)


class TestEditorAgentUsesIt(unittest.TestCase):
    def test_editor_system_prompt_is_long_enough_to_benefit(self):
        """If the prompt ever shrinks below the provider minimum the marker stops
        engaging silently — this is the canary."""
        from app.agent.nodes.editor_agent import (
            _ANTIHALLUCINATION,
            EDITOR_SYSTEM,
        )

        realistic = f"{EDITOR_SYSTEM}\n\n{_ANTIHALLUCINATION}"
        self.assertGreater(len(realistic), _MIN_CACHEABLE_CHARS)


if __name__ == "__main__":
    unittest.main()
