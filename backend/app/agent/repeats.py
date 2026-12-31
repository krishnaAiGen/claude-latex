"""Notice when the user is asking for the same thing again.

After two failed attempts a third identical one is not help. The user gets TeX to
paste themself instead (see `manual_fix`).
"""
from __future__ import annotations

import difflib
import re

ASKS_BEFORE_MANUAL = 3

_COMPLAINT = re.compile(
    r"\b(?:not|isn'?t|didn'?t|doesn'?t|don'?t|wasn'?t|never|can'?t|cannot)\s+(?:\w+\s+){0,3}"
    r"(?:fix\w*|work\w*|chang\w*|solv\w*|resolv\w*|correct\w*|appl(?:y|ied)|updat\w*|right)\b"
    r"|\bstill\b.{0,60}\b(?:not|wrong|broken|same|error\w*|garbled|scrambled|corrupt\w*|issue|problem|there|fail\w*|bad)\b"
    r"|\bsame (?:error|problem|issue|thing|mistake)\b"
    r"|\b(?:fix|do|try) (?:it|this|that) again\b|\bagain (?:wrong|broken|the same)\b",
    re.IGNORECASE | re.DOTALL,
)
_WANTS_TEX = re.compile(
    r"\b(?:give|send|show|provide|write|tell)\s+(?:me|us)\b.{0,30}\b(?:la)?tex\b"
    r"|\bpaste (?:it|this|that)?\s*(?:my|our)self\b|\b(?:manually|myself)\b.{0,30}\bpaste\b|\bpaste\b.{0,30}\b(?:manually|myself)\b",
    re.IGNORECASE | re.DOTALL,
)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _same(a: str, b: str) -> bool:
    a, b = _words(a), _words(b)
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) > 12 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.75)


def times_asked(requests: list[str]) -> int:
    """How often the last request has been made in a row, counting itself. A bare
    "still not fixed" is a repeat of whatever came before it."""
    n = 1
    for i in range(len(requests) - 1, 0, -1):
        if not (_COMPLAINT.search(requests[i]) or _same(requests[i], requests[i - 1])):
            break
        n += 1
    return n


def wants_tex(instruction: str) -> bool:
    return bool(_WANTS_TEX.search(instruction or ""))


def note(state: dict) -> str:
    """What to tell the agent this turn, or ""."""
    from app.agent.graph import _message_text

    asks = [_message_text(m) for m in state.get("messages") or [] if getattr(m, "type", "") == "human"]
    now = state.get("user_instruction") or ""
    if not asks or _words(now) not in _words(asks[-1]):
        asks.append(now)
    n = times_asked(asks)
    if n >= ASKS_BEFORE_MANUAL:
        return (
            f"THE USER HAS NOW ASKED FOR THIS {n} TIMES AND IT IS STILL NOT FIXED. Do not try another edit. First "
            "call screenshot_pdf on the passage to SEE what the user sees, then read the affected lines as they are NOW. "
            "Work out the correct TeX and call manual_fix with it so the user can paste it in. Then say in one or two sentences what was wrong and where to paste."
        )
    if wants_tex(now):
        return (
            "The user wants TeX to paste in themself. Read the affected lines as they are now and deliver it with "
            "manual_fix. Do not edit the file unless they also asked for that."
        )
    return ""
