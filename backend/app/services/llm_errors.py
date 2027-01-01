"""What to tell the user when an AI call fails.

The hosted app hides the reason: its users cannot fix it. In the local edition the
key, the credit and Ollama are the user's own, so they need to know.
"""
from __future__ import annotations

import openai

from app.config import settings

GENERIC = "Something went wrong. Please try again later."

_BY_STATUS = {
    401: "OpenRouter did not accept your key. Check it in Settings.",
    402: "Your OpenRouter account does not have enough credit for this. OpenRouter needs enough to cover the "
         "longest possible answer, so a cheaper model may still work.",
    429: "The AI provider is limiting requests right now. Wait a moment and try again.",
}


def error_text(exc: BaseException, default: str = GENERIC) -> str:
    """The reason in plain words if this is an AI failure in the local edition, else `default`."""
    if not settings.local_mode:
        return default
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, openai.APIStatusError):
            return _BY_STATUS.get(current.status_code) or _provider_message(current)
        if isinstance(current, openai.APITimeoutError):
            return "The AI model took too long to answer. Try again, or pick a faster model in Settings."
        if isinstance(current, openai.APIConnectionError):
            return "Could not reach the AI service. Restart Sagitra and try again."
        current = current.__cause__ or current.__context__
    return default


def _provider_message(exc: openai.APIStatusError) -> str:
    body = exc.body if isinstance(exc.body, dict) else {}
    inner = body.get("error", body)
    message = inner.get("message") if isinstance(inner, dict) else inner
    return str(message)[:500] if message else GENERIC
