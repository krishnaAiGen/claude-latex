"""Text→image generation via OpenRouter.

The mirror image of the vision path. `settings.vision_model` reads pictures and
writes text; this reads text and writes pictures. They are different models and
the distinction matters: Gemini 3 Flash Preview (the vision model) cannot produce
an image no matter how it is prompted.

Transport: the ordinary `/chat/completions` endpoint everything else already
talks to, plus `modalities: ["image", "text"]`. The render does NOT arrive in
`message.content` — that field comes back null — but on a non-standard
`message.images[]` array, each entry `{"type": "image_url", "image_url":
{"url": "data:image/png;base64,..."}}`. Verified against
google/gemini-2.5-flash-image: 1024×1024 PNG, ~256KB, 1290 completion tokens.

We speak raw httpx rather than going through the OpenAI SDK precisely because of
that non-standard field — the SDK's response model would drop `images`, and the
`usage` block we need for billing carries extra keys too.

`_extract_image` also accepts the shape of OpenRouter's dedicated
`POST /api/v1/images` endpoint (`data[].b64_json`). That endpoint is documented
while the chat-completions image output is not, so either could be the one that
survives; handling both is a dozen lines and removes the guess.

Design rules (same split as services/firecrawl):
  * Account-level problems — no key, rejected key, no credits — raise
    ``ImageGenUnavailable``. Retrying is pointless and the user must fix it.
  * A model that answers in TEXT instead of returning an image also raises, with
    the model's own words as the message. Image models refuse this way, and that
    refusal is the only useful thing to show the user.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from dataclasses import dataclass, field

import httpx

from app.config import settings

logger = logging.getLogger("image_gen")

# Bound parallel renders: each one costs ~$0.04 and providers rate-limit image
# models harder than text. Constructed at import (no loop bound in 3.10+, same
# convention as firecrawl/paper_search).
_render_gate = asyncio.Semaphore(max(1, settings.image_gen_max_concurrency))

# Extension per MIME, for naming the file we save. Anything unrecognised is
# treated as PNG — every provider we route to returns PNG today.
_EXT_BY_MIME = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}


class ImageGenUnavailable(RuntimeError):
    """Generation could not produce an image.

    Covers both account-level failure (no key, rejected key, exhausted credits)
    and a model that declined the prompt. Either way the caller should surface
    the message rather than retry.
    """


@dataclass
class GeneratedImage:
    data: bytes
    mime: str
    ext: str
    model: str
    usage: dict = field(default_factory=dict)


def is_configured() -> bool:
    return bool(settings.openrouter_api_key)


def _decode_data_url(url: str) -> tuple[bytes, str] | None:
    """Bytes + MIME from a `data:` URL, or from a bare base64 payload.

    Providers have been inconsistent about the prefix, so a naked base64 string
    is accepted too and assumed to be PNG.
    """
    if not url:
        return None
    mime = "image/png"
    payload = url
    if url.startswith("data:"):
        header, _, payload = url.partition(",")
        if not payload:
            return None
        mime = header[5:].split(";")[0] or "image/png"
    try:
        raw = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError):
        return None
    return (raw, mime) if raw else None


def _extract_image(payload: dict) -> tuple[bytes, str] | None:
    """Bytes + MIME out of either OpenRouter image response shape.

    Shape A (chat/completions with modalities) — what we actually observe:
        choices[0].message.images[].image_url.url  →  data: URL
    Shape B (the documented POST /api/v1/images endpoint):
        data[].b64_json  (+ optional media_type)
    """
    for choice in payload.get("choices") or []:
        message = choice.get("message") or {}
        for img in message.get("images") or []:
            # Entries are normally {"type": "image_url", "image_url": {"url": ...}},
            # but tolerate a plain string in that slot.
            slot = img.get("image_url") if isinstance(img, dict) else img
            url = slot.get("url") if isinstance(slot, dict) else slot
            decoded = _decode_data_url(url if isinstance(url, str) else "")
            if decoded:
                return decoded

    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        b64 = item.get("b64_json") or item.get("image") or ""
        decoded = _decode_data_url(b64 if isinstance(b64, str) else "")
        if decoded:
            # An explicit media_type wins over the data-URL guess.
            return (decoded[0], item.get("media_type") or decoded[1])

    return None


def _refusal_text(payload: dict) -> str:
    """The model's own explanation when it returned prose instead of a picture."""
    for choice in payload.get("choices") or []:
        message = choice.get("message") or {}
        text = (message.get("content") or message.get("refusal") or "").strip()
        if text:
            return text[:400]
    return ""


async def generate(
    prompt: str,
    *,
    model: str | None = None,
    client: httpx.AsyncClient | None = None,
    reference: str | None = None,
) -> GeneratedImage:
    """Render `prompt` into an image. Raises ImageGenUnavailable on any failure.

    `reference` is a data: URL of an image to revise or to match in style.

    Deliberately raises rather than returning None: unlike a scrape, there is no
    "carry on with what we had" fallback — the caller asked for a picture and
    either gets one or must tell the user why not.
    """
    if not settings.openrouter_api_key:
        raise ImageGenUnavailable(
            "Image generation is not configured — set OPENROUTER_API_KEY in .env"
        )
    prompt = (prompt or "").strip()
    if not prompt:
        raise ImageGenUnavailable("No prompt was given for the image.")

    model = model or settings.image_model
    content: str | list = prompt if not reference else [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": reference}},
    ]
    body = {
        "model": model,
        "modalities": ["image", "text"],
        "messages": [{"role": "user", "content": content}],
    }
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    url = f"{settings.openrouter_base_url.rstrip('/')}/chat/completions"

    async def _post(c: httpx.AsyncClient) -> httpx.Response:
        return await c.post(
            url, json=body, headers=headers,
            timeout=settings.image_gen_timeout_seconds,
        )

    async with _render_gate:
        try:
            if client is not None:
                resp = await _post(client)
            else:
                async with httpx.AsyncClient() as c:
                    resp = await _post(c)
        except httpx.TimeoutException as e:
            raise ImageGenUnavailable(
                f"The image model did not respond within "
                f"{settings.image_gen_timeout_seconds}s."
            ) from e
        except httpx.HTTPError as e:
            raise ImageGenUnavailable(f"Could not reach the image model: {e}") from e

    if resp.status_code in (401, 402, 403):
        raise ImageGenUnavailable({
            401: "OpenRouter rejected the API key (401) — check OPENROUTER_API_KEY",
            402: "The OpenRouter account is out of credits (402)",
            403: "OpenRouter denied this image request (403)",
        }[resp.status_code])
    if resp.status_code >= 400:
        # The body usually names the real problem (unknown model, bad modality).
        detail = resp.text[:200].replace("\n", " ")
        raise ImageGenUnavailable(f"Image generation failed (HTTP {resp.status_code}): {detail}")

    try:
        payload = resp.json()
    except ValueError as e:
        raise ImageGenUnavailable("The image model returned a non-JSON response.") from e

    found = _extract_image(payload)
    if not found:
        refusal = _refusal_text(payload)
        raise ImageGenUnavailable(
            f"The image model returned no image. It said: {refusal}" if refusal
            else "The image model returned no image."
        )

    data, mime = found
    if len(data) > settings.image_gen_max_bytes:
        raise ImageGenUnavailable(
            f"The generated image is {len(data) // (1024 * 1024)}MB, over the "
            f"{settings.image_gen_max_bytes // (1024 * 1024)}MB limit."
        )

    logger.info(
        "generated image: model=%s bytes=%d mime=%s cost=%s",
        model, len(data), mime, (payload.get("usage") or {}).get("cost"),
    )
    return GeneratedImage(
        data=data,
        mime=mime,
        ext=_EXT_BY_MIME.get(mime, ".png"),
        model=payload.get("model") or model,
        usage=payload.get("usage") or {},
    )
