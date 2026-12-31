"""Keep a model's working-out separate from its answer.

It arrives in three ways. Reasoning models send it in its own field, kept by
`StreamingChatOpenAI`. Some models think in the plain text they write before each
tool call. Some also deliberate inside the ANSWER, untagged: pages of "Let me
re-read... Wait..." and then the reply. All go to the collapsed "Thinking" block. Nothing is discarded, so a wrong split costs a click, not text.
"""
from __future__ import annotations

import re

MAX_CHARS = 40_000

_TAGGED = re.compile(r"<(think|thinking|reasoning)>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
_CLOSE = re.compile(r"</(?:think|thinking|reasoning)>", re.IGNORECASE)
# How a paragraph opens when a model talks to itself rather than to the reader.
_ALOUD = re.compile(
    r"^(?:wait\b|hmm\b|ok(?:ay)?,|actually,|let me (?!know\b)|let's (?:see|check|re-?read)\b|"
    r"i (?:need|have) to\b|i should\b|i(?:'ll| will) (?:also |now |just )?(?:provide|present|give|write|construct|produce|attempt)\b|"
    r"the user (?:wants|asked|asks|is asking|explicitly|said)\b|so i (?:should|need|can|will)\b|now i\b)",
    re.IGNORECASE,
)
_MIN_ALOUD = 3
# "Let me give a clear summary." right above a heading: the reply starts at the heading.
_LEAD_IN = re.compile(
    r"\blet me (?:now |just )?(?:give|write|provide|present|summari[sz]e)\b[^.:\n]*[.:]\s*$", re.IGNORECASE)


def _paragraphs(text: str) -> list[tuple[int, int, str]]:
    """(start, end, text) of each paragraph, a fenced block counting as one."""
    out, start, pos, fenced = [], None, 0, False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if line.strip() or fenced:
            start = pos if start is None else start
        elif start is not None:
            out.append((start, pos, text[start:pos]))
            start = None
        pos += len(line)
    if start is not None:
        out.append((start, pos, text[start:pos]))
    return out


def split(text: str) -> tuple[str, str]:
    """(thinking, answer). The answer is never empty when the text was not."""
    text = text or ""
    thoughts = [m.group(2).strip() for m in _TAGGED.finditer(text)]
    answer = _TAGGED.sub("", text)
    if stray := list(_CLOSE.finditer(answer)):  # some providers drop the opening tag
        thoughts.append(answer[:stray[-1].start()].strip())
        answer = answer[stray[-1].end():]
    if not answer.strip():
        return "", text.strip()

    paragraphs = _paragraphs(answer)
    aloud = [end for _, end, p in paragraphs if _ALOUD.match(p.strip())]
    cuts = aloud[-1:] if len(aloud) >= _MIN_ALOUD else []
    cuts += [end for (_, end, p), (_, _, after) in zip(paragraphs, paragraphs[1:])
             if after.startswith("#") and _LEAD_IN.search(p)]
    if cuts:
        before, after = answer[:max(cuts)], answer[max(cuts):]
        # Keep it whole if folding would hide the only code block, or most of the reply
        # is missing: then the "thinking" was the answer.
        if len(after.strip()) >= 40 and not ("```" in before and "```" not in after):
            thoughts.append(before.strip())
            answer = after
    return "\n\n".join(t for t in thoughts if t), answer.strip()


def of_messages(messages: list, answer: str = "") -> str:
    """What the model thought across a turn: the reasoning sent separately, and what it
    wrote before each tool call. `answer` is the reply already being shown, so a turn
    that ended on a tool call doesn't repeat it here."""
    parts = []
    for m in messages:
        parts.append((getattr(m, "additional_kwargs", None) or {}).get("reasoning_content"))
        if getattr(m, "tool_calls", None) and m.content != answer:
            parts.append(m.content)
    return "\n\n".join(p.strip() for p in parts if isinstance(p, str) and p.strip())


def join(*parts: str | None) -> str | None:
    """Joined and bounded; the end is kept, being nearest the answer. None when empty."""
    text = "\n\n".join(p.strip() for p in parts if p and p.strip())
    return text[-MAX_CHARS:] or None
