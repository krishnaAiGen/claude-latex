"""Unit tests for app.services.figure_gen — the Figure Studio generation service.

All LLM/image calls are faked via an injected client, so these never touch the
network. Covers the planner prompt build, image decoding, the refine (image-edit)
path, and the no-image error path.

Run:
    pytest backend/tests/test_figure_gen.py
"""
import base64
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services import figure_gen  # noqa: E402
from app.services.figure_gen import (  # noqa: E402
    FigureGenError,
    generate_figure_image,
    plan_figure_prompt,
)

# A real (tiny) 1x1 PNG so decode round-trips to exact bytes.
_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)
_PNG_B64 = base64.b64encode(_PNG_BYTES).decode()


class _FakeCompletions:
    def __init__(self, response, recorder):
        self._response = response
        self._recorder = recorder

    async def create(self, **kwargs):
        self._recorder.append(kwargs)
        return self._response


class _FakeClient:
    """Stands in for AsyncOpenAI. `calls` records every create() kwargs dict."""

    def __init__(self, response):
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=_FakeCompletions(response, self.calls))


def _planner_response(text: str):
    msg = SimpleNamespace(content=text)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=200),
    )


def _image_response(b64: str | None):
    images = (
        [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}]
        if b64 is not None
        else []
    )
    msg = SimpleNamespace(images=images, content="")
    return SimpleNamespace(
        choices=[SimpleNamespace(message=msg)],
        usage=SimpleNamespace(prompt_tokens=50, completion_tokens=1290),
    )


async def test_plan_figure_prompt_builds_messages_and_uses_planner_model():
    client = _FakeClient(_planner_response("A box A -> box B pipeline."))
    prompt, usage = await plan_figure_prompt(
        context_text="We train an encoder then a decoder.",
        style="pipeline",
        user_notes="keep it minimal",
        model="deepseek/deepseek-v4-pro",
        client=client,
    )

    assert prompt == "A box A -> box B pipeline."
    assert usage.completion_tokens == 200
    # One call, on the planner model, with a system + user message.
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["model"] == "deepseek/deepseek-v4-pro"
    roles = [m["role"] for m in call["messages"]]
    assert roles == ["system", "user"]
    user_content = call["messages"][1]["content"]
    # Style paragraph + author notes + source text all get injected.
    assert "pipeline" in user_content.lower()
    assert "keep it minimal" in user_content
    assert "encoder" in user_content


async def test_plan_figure_prompt_empty_falls_back_to_context():
    client = _FakeClient(_planner_response("   "))
    prompt, _ = await plan_figure_prompt(
        context_text="Some method text.",
        style="architecture",
        client=client,
    )
    # Empty model output → falls back to raw context so the image step still works.
    assert "Some method text." in prompt


async def test_generate_figure_image_decodes_png():
    client = _FakeClient(_image_response(_PNG_B64))
    png, usage = await generate_figure_image("draw a pipeline", client=client)

    assert png == _PNG_BYTES
    assert usage.completion_tokens == 1290
    call = client.calls[0]
    assert call["model"] == figure_gen.settings.image_model
    assert call["extra_body"]["modalities"] == ["image", "text"]
    # Fresh generation: a single plain-text user message.
    assert call["messages"][0]["content"] == "draw a pipeline"


async def test_generate_figure_image_refine_attaches_previous_image():
    client = _FakeClient(_image_response(_PNG_B64))
    png, _ = await generate_figure_image(
        "original prompt",
        prev_image_base64=_PNG_B64,
        instruction="make the arrows blue",
        client=client,
    )

    assert png == _PNG_BYTES
    content = client.calls[0]["messages"][0]["content"]
    # Multimodal content: the instruction text + the previous image as a data URI.
    kinds = [part["type"] for part in content]
    assert "text" in kinds and "image_url" in kinds
    text_part = next(p for p in content if p["type"] == "text")
    assert text_part["text"] == "make the arrows blue"
    img_part = next(p for p in content if p["type"] == "image_url")
    assert img_part["image_url"]["url"].startswith("data:image/png;base64,")


async def test_generate_figure_image_no_image_raises():
    client = _FakeClient(_image_response(None))
    with pytest.raises(FigureGenError):
        await generate_figure_image("draw something", client=client)
