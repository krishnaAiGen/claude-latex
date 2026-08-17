"""Figure Studio — AI diagram/figure generation (Paper Banana–style).

Two-stage pipeline, both stages via OpenRouter (the same gateway every other LLM
call uses):

  1. plan_figure_prompt()   — a cheap text model turns paper/section text + a
     style preset into a precise, structured image-generation prompt (a mini
     Planner + Stylist). Skipped for the "freeform" scope where the user's own
     prompt is used verbatim.
  2. generate_figure_image() — the image model (Nano Banana = Gemini 2.5 Flash
     Image) renders the prompt to a PNG. Supports multi-turn refinement: pass the
     previous image + an instruction and Nano Banana edits it.

Both functions accept an optional `client` so tests can inject a fake and never
touch the network. This module has NO dependency on the LangGraph agent — it is
callable and testable in isolation.
"""
from __future__ import annotations

import base64
import logging
import re

from openai import AsyncOpenAI

from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body

logger = logging.getLogger(__name__)

# Each generated image bills as ~1290 output tokens on OpenRouter. When the image
# response omits a usage object, callers synthesize this so credits are charged
# correctly instead of falling through to the unknown-model warning path.
IMAGE_TOKENS_PER_IMAGE = 1290

# Style presets → a "Stylist" paragraph appended to the planner instructions.
# All are conceptual diagram styles (image generation's strength); statistical
# plots are intentionally out of scope for v1.
STYLE_PRESETS: dict[str, str] = {
    "architecture": (
        "Style: a clean system/architecture diagram — labeled boxes for components "
        "connected by directional arrows, clear left-to-right or top-down data flow, "
        "logical grouping of related modules."
    ),
    "flowchart": (
        "Style: a flowchart — process steps as rounded rectangles, decisions as "
        "diamonds, directional arrows for control flow, a clear start and end."
    ),
    "pipeline": (
        "Style: a pipeline/stage diagram — sequential stages as blocks left-to-right, "
        "arrows showing the data transformation between stages, inputs and outputs labeled."
    ),
    "concept_map": (
        "Style: a concept map — key concepts as nodes with labeled relationships "
        "between them, showing how ideas connect."
    ),
    "schematic": (
        "Style: a technical schematic — precise, minimal, labeled parts with connecting "
        "lines, engineering-drawing feel."
    ),
    "graphical_abstract": (
        "Style: a graphical abstract — a single cohesive figure summarizing the whole "
        "method at a glance, visually balanced for the top of a paper."
    ),
}
DEFAULT_STYLE = "architecture"

# Applied to every generation so output reads as a publication figure, not clip-art.
_BASE_AESTHETIC = (
    "Render as a flat, publication-grade academic figure: pure white background, "
    "clean legible sans-serif labels, thin consistent line weights, a restrained "
    "professional color palette, generous spacing, no photorealism, no gradients, "
    "no drop shadows, no 3D. The figure must be self-explanatory and print-ready."
)

_PLANNER_SYSTEM = (
    "You are a scientific illustrator's planner. You are given (an excerpt of) a "
    "specific research paper, usually in LaTeX. Produce a single precise prompt for "
    "an image-generation model that draws ONE figure depicting THAT paper's method, "
    "system, or pipeline.\n"
    "Requirements:\n"
    "- Ground the figure in the paper: use the ACTUAL component, model, module, "
    "dataset, and step names that appear in the text. Never invent a generic or "
    "placeholder diagram.\n"
    "- Enumerate the concrete components/nodes, the connections and arrows between "
    "them (with direction), the data-flow order, grouping/hierarchy, and spatial layout.\n"
    "- Name every box and every edge label explicitly (real names from the paper).\n"
    "- Ignore LaTeX markup, citations, and packages — describe the underlying ideas.\n"
    "Output ONLY the image prompt text, no commentary."
)

_DATA_URI_RE = re.compile(r"^data:(?P<mime>[^;]+);base64,(?P<data>.+)$", re.DOTALL)


class FigureGenError(Exception):
    """Raised when the image model returns no usable image. The router maps this
    to a 502 so the client can show a retry affordance rather than a generic 500."""


def _client(client: AsyncOpenAI | None) -> AsyncOpenAI:
    return client or AsyncOpenAI(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
    )


def _style_paragraph(style: str) -> str:
    return STYLE_PRESETS.get(style, STYLE_PRESETS[DEFAULT_STYLE])


def compose_freeform_prompt(user_prompt: str, style: str) -> str:
    """Build an image prompt from a user's own description (freeform scope) —
    the planner is skipped, but the style + base aesthetic are still applied so
    output matches the other scopes."""
    return f"{user_prompt.strip()}\n\n{_style_paragraph(style)}\n\n{_BASE_AESTHETIC}"


async def plan_figure_prompt(
    context_text: str,
    style: str,
    user_notes: str = "",
    model: str | None = None,
    client: AsyncOpenAI | None = None,
) -> tuple[str, object | None]:
    """Turn method text + a style into a rich image-generation prompt.

    Returns (prompt_text, usage) where usage is the OpenRouter usage object (or
    None). Billed by the caller against `model` (defaults to image_planner_model).
    """
    model = model or settings.image_planner_model
    style_para = _style_paragraph(style)

    user_parts = [
        "Design ONE figure that depicts the specific method/system in the paper below. "
        "Use the actual names of its components, models, and steps — not generic labels.",
        "--- PAPER (LaTeX excerpt) ---",
        context_text.strip(),
        "--- END PAPER ---",
    ]
    if user_notes.strip():
        user_parts.append(f"Additional instructions from the author: {user_notes.strip()}")
    user_parts.append(style_para)
    user_parts.append(_BASE_AESTHETIC)

    messages = [
        {"role": "system", "content": _PLANNER_SYSTEM},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]

    cli = _client(client)
    extras = openrouter_extra_body(model)
    create_kwargs: dict = {"model": model, "messages": messages, "max_tokens": 1200}
    if extras:
        create_kwargs["extra_body"] = extras

    resp = await cli.chat.completions.create(**create_kwargs)
    prompt_text = (resp.choices[0].message.content or "").strip()
    if not prompt_text:
        # Degrade gracefully rather than failing the whole request: fall back to
        # the raw context so the image step still has something to render.
        logger.warning("[figure] planner returned empty prompt; using raw context")
        prompt_text = f"{context_text.strip()}\n\n{style_para}\n\n{_BASE_AESTHETIC}"
    return prompt_text, getattr(resp, "usage", None)


def _extract_png_bytes(resp: object) -> bytes:
    """Pull the first generated image off an OpenRouter chat-completions response.

    OpenRouter returns generated images on `choices[0].message.images`, each a
    `{"type": "image_url", "image_url": {"url": "data:image/...;base64,..."}}`.
    Parses defensively — a shape/emptiness mismatch raises FigureGenError.
    """
    try:
        message = resp.choices[0].message
    except (AttributeError, IndexError) as e:  # pragma: no cover - defensive
        raise FigureGenError(f"image response missing choices/message: {e!r}") from e

    images = getattr(message, "images", None)
    if not images:
        # Some SDK shapes expose it inside a dict.
        images = (message.get("images") if isinstance(message, dict) else None)
    if not images:
        raise FigureGenError("image model returned no images")

    first = images[0]
    image_url = (
        first.get("image_url") if isinstance(first, dict) else getattr(first, "image_url", None)
    )
    url = (
        image_url.get("url") if isinstance(image_url, dict) else getattr(image_url, "url", None)
    )
    if not url:
        raise FigureGenError("image entry missing image_url.url")

    m = _DATA_URI_RE.match(url)
    if not m:
        raise FigureGenError("image url is not a base64 data URI")
    try:
        return base64.b64decode(m.group("data"))
    except Exception as e:  # pragma: no cover - defensive
        raise FigureGenError(f"failed to decode image data: {e!r}") from e


async def generate_figure_image(
    prompt: str,
    prev_image_base64: str | None = None,
    instruction: str | None = None,
    model: str | None = None,
    client: AsyncOpenAI | None = None,
) -> tuple[bytes, object | None]:
    """Render `prompt` to a PNG via the image model. Returns (png_bytes, usage).

    Refine path: when `prev_image_base64` (+ optional `instruction`) is given, the
    previous image is attached as an image_url content part so Nano Banana edits
    it rather than starting from scratch.
    """
    model = model or settings.image_model

    if prev_image_base64:
        text = instruction.strip() if instruction and instruction.strip() else prompt
        data_uri = (
            prev_image_base64
            if prev_image_base64.startswith("data:")
            else f"data:image/png;base64,{prev_image_base64}"
        )
        content = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]
    else:
        content = prompt

    messages = [{"role": "user", "content": content}]
    cli = _client(client)
    resp = await cli.chat.completions.create(
        model=model,
        messages=messages,
        extra_body={"modalities": ["image", "text"]},
    )
    png_bytes = _extract_png_bytes(resp)
    return png_bytes, getattr(resp, "usage", None)
