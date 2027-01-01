"""Code suggestions while typing in coding mode: one short, fast model call."""
from __future__ import annotations

import re

import httpx

from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body

MAX_BEFORE, MAX_AFTER = 4000, 1000
_CLOSERS = {")": "(", "]": "[", "}": "{"}
_MAX_LINES = 12
_MAX_TOKENS = 160
_TIMEOUT = httpx.Timeout(8.0, connect=3.0)
# Kept open between calls: a fresh TLS connection would cost more than it saves.
_client: httpx.AsyncClient | None = None

_SYSTEM = (
    "You are the autocomplete engine of a code editor. The user's file is given with "
    "<CURSOR> where they are typing. Reply with only the exact text to insert at <CURSOR>: "
    "no explanation, no code fence, and nothing that is already in the file. Keep the file's "
    "style and indentation. Finish the current line or the small block being written, "
    "at most 8 lines. If nothing useful should be inserted, reply with nothing."
)


async def suggest(path: str, before: str, after: str) -> tuple[str, dict]:
    """(text to insert at the cursor, token usage). The text may be empty."""
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=_TIMEOUT)
    before, after = before[-MAX_BEFORE:], after[:MAX_AFTER]
    model = settings.code_complete_model
    resp = await _client.post(
        f"{settings.openrouter_base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": f"File: {path}\n\n{before}<CURSOR>{after}"},
            ],
            "max_tokens": _MAX_TOKENS,
            "temperature": 0,
            # Thinking first would take longer than the user's pause.
            **openrouter_extra_body(model, reasoning=False),
        },
    )
    resp.raise_for_status()
    body = resp.json()
    choice = (body.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    cut_off = choice.get("finish_reason") == "length"
    return tidy(text, before, after, cut_off=cut_off), body.get("usage") or {}


def _up_to_unopened(text: str) -> str:
    """`names):` typed inside `enumerate(|)` must stop before the bracket."""
    opened: list[str] = []
    for i, char in enumerate(text):
        if char in _CLOSERS.values():
            opened.append(char)
        elif char in _CLOSERS:
            if not opened or opened.pop() != _CLOSERS[char]:
                return text[:i]
    return text


def tidy(text: str, before: str, after: str, *, cut_off: bool = False) -> str:
    """The model's reply as text that can go in at the cursor as it is."""
    text = text.replace("\r\n", "\n").replace("<CURSOR>", "")
    if fenced := re.match(r"\s*```[^\n]*\n(.*?)(?:\n?```.*)?$", text, re.S):
        text = fenced[1]
    if cut_off and "\n" in text:
        text = text.rsplit("\n", 1)[0]  # the last line stops in the middle

    # Models like to repeat the line being typed before continuing it.
    line = before.rsplit("\n", 1)[-1]
    if line.strip():
        if text.startswith(line):
            text = text[len(line):]
        elif text.startswith(line.lstrip()):
            text = text[len(line.lstrip()):]
    elif line and text.startswith(line):
        text = text[len(line):]  # the indentation is there already

    text = "\n".join(text.split("\n")[:_MAX_LINES]).rstrip()

    # ...and to run on into what already follows the cursor.
    rest = after.split("\n", 1)[0].rstrip()
    if rest[:1] in _CLOSERS:
        text = _up_to_unopened(text)
    elif rest and text.endswith(rest):
        text = text[: -len(rest)]
    following = [x.strip() for x in after.split("\n")[1:] if x.strip()][:1]
    lines = text.split("\n")
    if following:
        for i, candidate in enumerate(lines[1:], 1):
            # A lone bracket or "pass" repeats naturally; a real line doesn't.
            if candidate.strip() == following[0] and len(following[0]) > 6:
                lines = lines[:i]
                break
    text = "\n".join(lines).rstrip()
    return text if text.strip() else ""
