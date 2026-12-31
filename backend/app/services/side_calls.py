"""One-shot model calls made by a TOOL, outside the agent's own loop.

Billed to the running turn through the usage ContextVars, like every other call.
"""
from __future__ import annotations

import json
import logging
import re

from langchain_core.messages import HumanMessage, SystemMessage

from app.config import settings
from app.services.llm import build_chat_llm

logger = logging.getLogger("side_calls")


async def _invoke(model: str, messages: list, source: str, max_tokens: int) -> str:
    from app.services.usage_tracker import track_llm_response

    resp = await build_chat_llm(model, max_tokens=max_tokens).ainvoke(messages)
    try:
        await track_llm_response("writing", source, model, resp)
    except Exception:  # billing must never lose the user a result
        logger.warning("could not bill %s", source, exc_info=True)
    content = getattr(resp, "content", "") or ""
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content.strip()


async def ask_model(
    system: str, user: str, *, source: str, model: str = "", max_tokens: int = 8192
) -> str:
    return await _invoke(
        model or settings.heavy_model,
        [SystemMessage(content=system), HumanMessage(content=user)], source, max_tokens,
    )


async def ask_vision(
    system: str, user: str, image_urls: list[str], *, source: str, max_tokens: int = 4096
) -> str:
    """`image_urls` are data: URLs. Always the vision model: the default editing
    models reject image input."""
    parts: list[dict] = [{"type": "text", "text": user}]
    parts += [{"type": "image_url", "image_url": {"url": u}} for u in image_urls]
    return await _invoke(
        settings.vision_model,
        [SystemMessage(content=system), HumanMessage(content=parts)], source, max_tokens,
    )


def strip_fence(text: str) -> str:
    t = re.sub(r"^```[a-zA-Z]*\s*", "", (text or "").strip())
    return re.sub(r"\s*```$", "", t).strip()


def parse_json(text: str) -> dict | None:
    """The JSON object in a model reply, or None. Models fence it, or add a line of
    prose around it, even when told not to."""
    t = strip_fence(text)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(t[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
