"""Provider prompt-caching markers for the static prefix of a request.

Why
---
The editor loop re-sends a large, byte-identical prefix on every LLM call: the
system prompt (base + mode note + depth note + figure rules + skill), plus the
tool JSON schemas. A ReAct turn makes many calls, and an interrupt resume replays
the loop, so that prefix is uploaded and re-billed over and over.

Anthropic's API caches the request prefix up to an explicit `cache_control`
breakpoint, and OpenRouter passes the marker through to it. Marking the end of
the system block therefore caches `tools + system` — the whole static region —
leaving only the conversation and tool results as fresh tokens.

Scope, deliberately narrow
--------------------------
Only Anthropic models get a marker. DeepSeek and Gemini do their own automatic /
implicit context caching over OpenRouter and need no marker; sending them an
unrecognised `cache_control` key is a request-shape risk with no upside. So this
returns a plain string for everything that is not Anthropic, which means the
request is byte-identical to what we sent before for those models.
"""
from __future__ import annotations

from app.config import settings

# Anthropic's minimum cacheable prefix is 1024 tokens on Sonnet-class models
# (2048 on Haiku). Below that the breakpoint is ignored, so there is no point
# restructuring the message. ~4 chars/token, with headroom.
_MIN_CACHEABLE_CHARS = 4_500


def _supports_explicit_cache_control(model: str) -> bool:
    ml = (model or "").lower()
    return "claude" in ml or ml.startswith("anthropic/")


def cacheable_system(text: str, model: str) -> str | list[dict]:
    """The system-prompt payload for `model`.

    Returns the text unchanged unless the model takes explicit cache breakpoints
    and the prefix is long enough to be worth caching, in which case it returns a
    single content block carrying `cache_control`.
    """
    if not settings.prompt_caching:
        return text
    if not text or len(text) < _MIN_CACHEABLE_CHARS:
        return text
    if not _supports_explicit_cache_control(model):
        return text
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def cache_stats(response) -> dict:
    """Cache counters off a provider response, for the metrics line.

    Providers disagree on where these live and on spelling, so every shape we
    might see is checked and missing keys are simply zero.
    """
    meta = getattr(response, "usage_metadata", None) or {}
    details = meta.get("input_token_details") or {}
    read = (
        details.get("cache_read")
        or details.get("cache_read_input_tokens")
        or meta.get("cache_read_input_tokens")
        or 0
    )
    write = (
        details.get("cache_creation")
        or details.get("cache_creation_input_tokens")
        or meta.get("cache_creation_input_tokens")
        or 0
    )
    return {"cache_read": int(read or 0), "cache_write": int(write or 0)}
