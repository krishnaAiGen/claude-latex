"""Review-chat attachments: injection, vision swap, classifier hint.

The properties worth pinning:

1. Attachment blocks are appended to THIS turn's human message only — history
   messages stay byte-identical (attachments are transient, never persisted).
2. An image swaps the answer model to the vision model (chat_answer_model is
   DeepSeek and 404s on image input) and billing follows the model that ran.
3. The classifier sees attachment FILENAMES (an attachment-heavy message with
   thin text must not misclassify as "general" and skip KB retrieval), while
   the stored message and final prompt text stay filename-line-free.

Run:
    pytest backend/tests/test_review_chat_attachments.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.review.chat_agent as ca  # noqa: E402
from app.config import settings  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

PDF = {"file_type": "pdf", "filename": "extra.pdf", "content": "an auxiliary experiment"}
IMG = {"file_type": "image", "filename": "eq.png", "content": "data:image/png;base64,abc"}


class _Chunk:
    def __init__(self, content):
        self.content = content


class _FakeLLM:
    """Captures the constructor kwargs and the messages passed to astream."""

    captured: dict = {}

    def __init__(self, **kwargs):
        _FakeLLM.captured["init"] = kwargs

    async def astream(self, messages):
        _FakeLLM.captured["messages"] = messages
        yield _Chunk("fake ")
        yield _Chunk("answer")


@pytest.fixture()
def patched(monkeypatch):
    _FakeLLM.captured = {}
    calls: dict = {}

    async def fake_classify(query):
        calls["classify_input"] = query
        return "general"  # skips KB retrieval — no DB in these tests

    async def fake_record_usage(*a, **k):
        calls["usage_model"] = a[4] if len(a) > 4 else k.get("model")

    monkeypatch.setattr(ca, "ChatOpenAI", _FakeLLM)
    monkeypatch.setattr(ca, "_classify_query", fake_classify)
    import app.services.usage_tracker as ut
    monkeypatch.setattr(ut, "record_usage", fake_record_usage)
    return calls


async def _run(attachments=None, history=None):
    return await ca.run_review_chat_stream(
        review_id="r1",
        user_id="u1",
        user_message="does F2 apply here?",
        knowledge_base={},
        review_data={},
        review_summary="",
        history=history,
        attachments=attachments,
    )


class TestInjection:
    async def test_pdf_blocks_appended_to_human_message_only(self, patched):
        history = [HumanMessage(content="earlier question"), AIMessage(content="earlier answer")]
        await _run(attachments=[PDF], history=history)
        msgs = _FakeLLM.captured["messages"]
        # history untouched
        assert msgs[1].content == "earlier question"
        assert msgs[2].content == "earlier answer"
        final = msgs[-1].content
        assert final.startswith("does F2 apply here?")
        assert "an auxiliary experiment" in final
        assert "Attached PDF (extra.pdf)" in final
        assert "bibkey" not in final  # chat flavor, not writing flavor

    async def test_no_attachments_message_assembly_unchanged(self, patched):
        await _run()
        final = _FakeLLM.captured["messages"][-1]
        assert final.content == "does F2 apply here?"
        assert patched["usage_model"] == settings.chat_answer_model


class TestVisionSwap:
    async def test_image_swaps_model_and_bills_it(self, patched):
        await _run(attachments=[IMG])
        assert _FakeLLM.captured["init"]["model"] == settings.vision_model
        assert patched["usage_model"] == settings.vision_model
        parts = _FakeLLM.captured["messages"][-1].content
        assert isinstance(parts, list)
        assert parts[0]["type"] == "text"
        assert parts[1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}}

    async def test_pdf_only_keeps_answer_model(self, patched):
        await _run(attachments=[PDF])
        assert _FakeLLM.captured["init"]["model"] == settings.chat_answer_model


class TestClassifierHint:
    async def test_classifier_sees_filenames(self, patched):
        await _run(attachments=[PDF, IMG])
        assert "(User attached files: extra.pdf, eq.png)" in patched["classify_input"]
        # ...but the final prompt text does NOT carry the filename line.
        final = _FakeLLM.captured["messages"][-1].content
        text = final if isinstance(final, str) else final[0]["text"]
        assert "User attached files" not in text

    async def test_no_attachments_classifier_input_bare(self, patched):
        await _run()
        assert patched["classify_input"] == "does F2 apply here?"
