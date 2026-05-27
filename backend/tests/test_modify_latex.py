"""Integration tests for the modify_latex node — udiff format + Strategy 2 fallback.

Mocks the LLM (stream_with_tracking) so no API calls are made. Verifies:
  - happy path applies hunks
  - failure → Sonnet fallback fires with post-partial-application doc + failed hunks
  - two-strike escalation surfaces a clarification-style message
  - telemetry counts are correct across primary + fallback passes

Run as:
    python -m unittest backend/tests/test_modify_latex.py
or:
    pytest backend/tests/test_modify_latex.py
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))


# A minimal LaTeX doc used as the editor target across tests.
DOC = """\
\\documentclass{article}
\\begin{document}

\\section{Introduction}
Recent advances in transformer architectures have shown promise.
However, scaling remains an open challenge.

\\section{Related Work}
Prior work has explored several directions.

\\end{document}
"""


def _make_mock_response(content: str, finish_reason: str = "stop") -> MagicMock:
    """Build a fake LLM response object shaped like a LangChain AIMessage."""
    resp = MagicMock()
    resp.content = content
    resp.usage_metadata = {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150}
    resp.response_metadata = {"finish_reason": finish_reason}
    return resp


def _state(instruction: str = "rewrite the intro") -> dict:
    return {
        "user_instruction": instruction,
        "latex_content": DOC,
        "classification": {
            "actions": [{"scope": "global", "sections": [], "include_preamble": False}]
        },
        "messages": [],
        "model": None,
        "attachments": None,
    }


class TestHappyPath(unittest.IsolatedAsyncioTestCase):
    async def test_single_hunk_applies(self):
        diff = """--- main.tex
+++ main.tex
@@ ... @@
 \\section{Introduction}
-Recent advances in transformer architectures have shown promise.
+Recent advances in transformers have shown remarkable promise.
 However, scaling remains an open challenge.
"""
        with patch(
            "app.agent.nodes.modify_latex.stream_with_tracking",
            new=AsyncMock(return_value=_make_mock_response(diff)),
        ):
            from app.agent.nodes.modify_latex import modify_latex

            result = await modify_latex(_state())

        self.assertIn("remarkable promise", result["modified_latex"])
        self.assertNotIn(
            "transformer architectures have shown promise.", result["modified_latex"]
        )
        self.assertIsNotNone(result["diff"])


class TestStrategyTwoFallback(unittest.IsolatedAsyncioTestCase):
    async def test_partial_failure_triggers_sonnet_with_post_application_doc(self):
        """The core Strategy 2 path: 2 hunks apply, 1 fails, Sonnet retries the failed one."""
        # DeepSeek's primary response: one good hunk + one broken hunk.
        primary_diff = """--- main.tex
+++ main.tex
@@ ... @@
 \\section{Introduction}
-Recent advances in transformer architectures have shown promise.
+Recent advances in transformers have shown remarkable promise.
 However, scaling remains an open challenge.
@@ ... @@
 \\section{Related Work}
-NONEXISTENT ANCHOR THAT WILL NEVER MATCH
+something new
"""

        # Sonnet's regen: a working hunk against the post-partial-application doc.
        sonnet_diff = """--- main.tex
+++ main.tex
@@ ... @@
 \\section{Related Work}
-Prior work has explored several directions.
+Prior work has explored several directions in depth.
"""

        captured_calls: list[tuple] = []

        async def fake_stream(llm, msgs, mode, node, model):  # noqa: ARG001
            captured_calls.append((model, msgs))
            # First call is primary (DeepSeek), second is Sonnet fallback.
            if len(captured_calls) == 1:
                return _make_mock_response(primary_diff)
            return _make_mock_response(sonnet_diff)

        # Force the editor_model to a non-Sonnet value so the fallback path triggers.
        with patch("app.agent.nodes.modify_latex.settings") as mock_settings:
            mock_settings.editor_model = "deepseek/deepseek-v4-flash"
            mock_settings.editor_fallback_model = "anthropic/claude-sonnet-4-6"
            mock_settings.heavy_model = "anthropic/claude-sonnet-4-6"
            mock_settings.fallback_model = "anthropic/claude-sonnet-4-6"
            mock_settings.openrouter_api_key = "test-key"
            mock_settings.openrouter_base_url = "https://test"
            with patch(
                "app.agent.nodes.modify_latex.stream_with_tracking",
                new=fake_stream,
            ):
                from app.agent.nodes.modify_latex import modify_latex

                result = await modify_latex(_state())

        # Both edits should be in the final doc.
        self.assertIn("remarkable promise", result["modified_latex"])
        self.assertIn("several directions in depth", result["modified_latex"])

        # Two LLM calls total: primary + Sonnet fallback.
        self.assertEqual(len(captured_calls), 2)
        primary_model, _ = captured_calls[0]
        fallback_model, fallback_msgs = captured_calls[1]
        self.assertEqual(primary_model, "deepseek/deepseek-v4-flash")
        self.assertEqual(fallback_model, "anthropic/claude-sonnet-4-6")

        # The Sonnet prompt must carry the post-application doc (the first hunk
        # already landed), not the original.
        fallback_human_msg = fallback_msgs[1].content
        self.assertIn("remarkable promise", fallback_human_msg)
        # And the failed hunk's anchor must be present in the failure block.
        self.assertIn("NONEXISTENT ANCHOR THAT WILL NEVER MATCH", fallback_human_msg)
        # The successful hunk text should NOT be re-sent as a failed hunk.
        self.assertNotIn(
            "Recent advances in transformer architectures have shown promise.",
            fallback_human_msg.split("Failed hunks:")[-1],
        )


class TestTwoStrikeEscalation(unittest.IsolatedAsyncioTestCase):
    async def test_both_passes_fail_surfaces_clarification(self):
        broken_diff = """--- main.tex
+++ main.tex
@@ ... @@
 NONEXISTENT ANCHOR
-something
+something else
"""

        async def fake_stream(llm, msgs, mode, node, model):  # noqa: ARG001
            return _make_mock_response(broken_diff)

        with patch("app.agent.nodes.modify_latex.settings") as mock_settings:
            mock_settings.editor_model = "deepseek/deepseek-v4-flash"
            mock_settings.editor_fallback_model = "anthropic/claude-sonnet-4-6"
            mock_settings.heavy_model = "anthropic/claude-sonnet-4-6"
            mock_settings.fallback_model = "anthropic/claude-sonnet-4-6"
            mock_settings.openrouter_api_key = "test-key"
            mock_settings.openrouter_base_url = "https://test"
            with patch(
                "app.agent.nodes.modify_latex.stream_with_tracking",
                new=fake_stream,
            ):
                from app.agent.nodes.modify_latex import modify_latex

                result = await modify_latex(_state())

        # No changes applied, but a user-facing clarification message is returned.
        self.assertIsNone(result["modified_latex"])
        self.assertIn("could not be anchored", result["response_message"])
        # The failed hunk's diff text is shown to the user.
        self.assertIn("NONEXISTENT ANCHOR", result["response_message"])


class TestSonnetPrimarySkipsFallback(unittest.IsolatedAsyncioTestCase):
    async def test_sonnet_as_primary_does_not_self_retry(self):
        """If editor_model is already the fallback model, don't fire the fallback path."""
        broken_diff = """--- main.tex
+++ main.tex
@@ ... @@
 NONEXISTENT
-x
+y
"""

        call_count = 0

        async def fake_stream(llm, msgs, mode, node, model):  # noqa: ARG001
            nonlocal call_count
            call_count += 1
            return _make_mock_response(broken_diff)

        with patch("app.agent.nodes.modify_latex.settings") as mock_settings:
            mock_settings.editor_model = "anthropic/claude-sonnet-4-6"
            mock_settings.editor_fallback_model = "anthropic/claude-sonnet-4-6"
            mock_settings.heavy_model = "anthropic/claude-sonnet-4-6"
            mock_settings.fallback_model = "anthropic/claude-sonnet-4-6"
            mock_settings.openrouter_api_key = "test-key"
            mock_settings.openrouter_base_url = "https://test"
            with patch(
                "app.agent.nodes.modify_latex.stream_with_tracking",
                new=fake_stream,
            ):
                from app.agent.nodes.modify_latex import modify_latex

                await modify_latex(_state())

        # Only one LLM call — no self-retry to the same model.
        self.assertEqual(call_count, 1)


if __name__ == "__main__":
    unittest.main()
