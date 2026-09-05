"""Min effort tier: pure chat, no tools.

"min" makes a chat turn behave like a plain claude.ai/deepseek.com conversation:
no classifier, no ReAct loop, no collection, no retrieval — one streamed
completion from model knowledge alone.

The two properties worth pinning:

1. Routing happens BEFORE anything expensive. Writing mode decides at
   `route_after_analyze` (skipping the classifier LLM call); research mode
   returns before the collection SELECT. Losing either short-circuit silently
   turns "min" back into a medium turn that pays for tools it must not use.
2. The min answer path must produce an EMPTY citations map. The client resolves
   [n] clicks against it, so a min branch that leaks the loop's citation
   machinery (or a "prune" key) produces dead links.

Run:
    pytest backend/tests/test_min_effort.py
"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.agent.nodes.research_agent as ra  # noqa: E402
from app.agent.graph import route_after_analyze  # noqa: E402


class TestRouteAfterAnalyze:
    def test_min_goes_straight_to_answer(self):
        assert route_after_analyze({"effort": "min"}) == "answer_question"

    def test_min_is_case_insensitive(self):
        assert route_after_analyze({"effort": "MIN"}) == "answer_question"

    @pytest.mark.parametrize("effort", ["medium", "max", "high", None, ""])
    def test_everything_else_takes_the_classifier(self, effort):
        assert route_after_analyze({"effort": effort}) == "parse_instruction"

    def test_missing_key_takes_the_classifier(self):
        assert route_after_analyze({}) == "parse_instruction"


class _DBTouched(RuntimeError):
    """Sentinel: the run reached the collection SELECT (i.e. NOT the min path)."""


class _NoDB:
    """AsyncSessionLocal stand-in that fails loudly if the min branch leaks past
    its early return — the SELECT is the first thing after the branch."""

    def __call__(self):
        return self

    async def __aenter__(self):
        raise _DBTouched()

    async def __aexit__(self, *a):
        return False


@pytest.fixture()
def patched(monkeypatch):
    """Patch everything the min branch is ALLOWED to touch, and booby-trap what
    it must not (DB, ReAct loop)."""
    calls: dict = {}

    async def fake_stream(model_name, system_content, user_content, ws, rlog, *, bill_source="research_agent", image_parts=None):
        calls["model"] = model_name
        calls["system"] = system_content
        calls["user"] = user_content
        calls["bill_source"] = bill_source
        calls["image_parts"] = image_parts
        return "a knowledge-only answer"

    async def fake_status(*a, **k):
        pass

    monkeypatch.setattr(ra, "_stream_synthesis", fake_stream)
    monkeypatch.setattr(ra, "_send_status", fake_status)
    monkeypatch.setattr(ra, "AsyncSessionLocal", _NoDB())
    monkeypatch.setattr(
        ra, "create_react_agent",
        mock.Mock(side_effect=AssertionError("ReAct loop must not run at min effort")),
    )
    return calls


class TestResearchMinBranch:
    async def test_min_streams_one_toolless_completion(self, patched):
        result = await ra.run_research_agent(
            "p1", "explain the transformer architecture",
            model="deepseek/deepseek-v4-flash-0731", effort="min",
            chat_history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
            editor_content="\\section{Intro}",
        )
        assert patched["model"] == "deepseek/deepseek-v4-flash-0731"
        assert patched["system"] == ra.MIN_CHAT_SYSTEM_PROMPT
        assert patched["bill_source"] == "research_agent_min"
        # Conversation context and user-provided editor content ARE included —
        # min is claude.ai-style chat, not amnesia.
        assert "explain the transformer architecture" in patched["user"]
        assert "Previous conversation:" in patched["user"]
        assert "\\section{Intro}" in patched["user"]
        assert result["response_message"] == "a knowledge-only answer"
        assert result["citations"] == []
        assert result["images"] == []
        assert result["sources"] == []
        assert "prune" not in result

    async def test_min_is_case_insensitive(self, patched):
        result = await ra.run_research_agent("p1", "q", model="m", effort="MIN")
        assert result["response_message"] == "a knowledge-only answer"

    async def test_hybrid_virtual_id_substitutes_synth_model(self, patched):
        """The hybrid id has no pricing row and is not directly callable — the
        min branch must bill/call the real synthesis model instead."""
        await ra.run_research_agent("p1", "q", model=ra.HYBRID_MODEL_ID, effort="min")
        assert patched["model"] == ra.SYNTH_MODEL

    @pytest.mark.parametrize("effort", ["medium", "max", "high", None])
    async def test_other_tiers_still_take_the_loop_path(self, patched, effort):
        """Regression net for the normalization above the branch: every non-min
        tier (including retired "high") must proceed to the collection SELECT,
        not the min shortcut."""
        with pytest.raises(_DBTouched):
            await ra.run_research_agent("p1", "q", model="m", effort=effort)
        assert "system" not in patched  # _stream_synthesis never called


class TestMinAttachments:
    """Attachments at min effort — user-provided context, like uploading a file
    to claude.ai chat. PDFs inject text blocks; images swap to the vision model."""

    async def test_pdf_attachment_text_reaches_the_prompt(self, patched):
        result = await ra.run_research_agent(
            "p1", "summarize this paper", model="m", effort="min",
            attachments=[{"file_type": "pdf", "filename": "paper.pdf", "content": "novel findings about transformers"}],
        )
        assert "novel findings about transformers" in patched["user"]
        assert "Attached PDF (paper.pdf)" in patched["user"]
        # Chat-flavored guidance, not the writing-mode one (no bibkey/slides talk).
        assert "bibkey" not in patched["user"]
        assert result["citations"] == []

    async def test_image_attachment_swaps_to_vision_model(self, patched):
        from app.config import settings
        await ra.run_research_agent(
            "p1", "what is in this figure", model="deepseek/deepseek-v4-flash-0731", effort="min",
            attachments=[{"file_type": "image", "filename": "fig.png", "content": "data:image/png;base64,abc"}],
        )
        assert patched["model"] == settings.vision_model
        assert patched["image_parts"] == [{"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}]

    async def test_no_attachments_prompt_unchanged(self, patched):
        """Regression pin: an attachment-free min turn must produce the exact
        prompt shape it did before attachments existed."""
        await ra.run_research_agent("p1", "just a question", model="m", effort="min")
        assert patched["user"] == "User question: just a question"
        assert patched["image_parts"] == []
