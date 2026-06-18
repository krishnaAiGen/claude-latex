"""Shared AI-paraphraser service.

ONE place the paraphrase prompt + LLM call live. Two consumers:

- Mode 1 (on-demand): `paraphrase_stream` — the user selected text in the editor or
  PDF and asked to rephrase it; tokens stream back to the client over the WebSocket.
- Mode 2 (auto-paraphrase generation): `paraphrase_text` — the editor agent just wrote
  something and, when the toggle is on, we run that generated delta through the same
  paraphraser as a precise second pass before it reaches the user.

Both go through `paraphrase_text`'s NON-NEGOTIABLE precision guard: if a rewrite would
drop a citation marker or a number that was in the source, we discard it and return the
ORIGINAL text unchanged. The paraphraser may never silently corrupt content.
"""
from __future__ import annotations

import json
import logging
import re

from langchain_core.messages import SystemMessage, HumanMessage

from app.config import settings

logger = logging.getLogger("agent.paraphrase")


# ─── Prompt ─────────────────────────────────────────────────────────────────

# The four tunable knobs, with safe defaults. `preserve_terms` is a bool on the
# wire; rendered as Yes/No for the prompt.
_DEFAULT_PARAMS = {
    "intensity": "moderate",
    "register": "academic",
    "reading_level": "graduate",
    "preserve_terms": True,
}

_SYSTEM_TEMPLATE = """You are an expert academic editor specializing in faithful paraphrasing. You rewrite text so the wording and sentence structure change while the meaning stays exactly intact. You produce natural, fluent prose that a careful human writer would produce.

NON-NEGOTIABLE CONSTRAINTS
- Preserve meaning exactly. Never add a claim, fact, nuance, or implication that is not in the source. Never drop one.
- Never alter numbers, units, dates, statistics, equations, variable names, or proper nouns.
- Never change anything inside quotation marks. Reproduce quoted spans verbatim.
- Never modify citation markers, namely things like [12], (Smith et al., 2020), \\cite{{...}}, or footnote anchors. Keep them in place and attached to the same clause they were attached to.
- Do not translate. Output stays in the same language as the input.
- Do not add commentary, preamble, or explanation. Output the rewrite and nothing else.

HOW TO REWRITE
- Replace words and phrases with accurate equivalents. Do not swap in a near-synonym that shifts technical meaning.
- Vary sentence structure and length. Where the source has a run of similar-length sentences, restructure so the rhythm is less uniform: combine some, split others, change clause order, change sentence openings.
- Keep domain terminology that has no faithful substitute. A precise technical term is not "jargon to be simplified" unless asked.
- Keep paragraph breaks and list structure unless asked otherwise.

PARAMETERS for this request
- Intensity: {intensity}
- Register: {register}
- Reading level: {reading_level}
- Preserve technical terminology: {preserve_terms}

INTENSITY DEFINITIONS
- light: minimal lexical swaps, sentence structure mostly preserved.
- moderate: substantial rewording plus reordering of clauses, sentence boundaries may change.
- heavy: aggressive restructuring of sentences and paragraphs, while meaning, facts, and citations remain identical.

If the input is a direct quotation that should not be reworded, return it unchanged and prepend the single token UNCHANGED: on its own line, then the text."""


def _build_messages(text: str, context: str | None, params: dict) -> list:
    p = {**_DEFAULT_PARAMS, **(params or {})}
    system = _SYSTEM_TEMPLATE.format(
        intensity=p.get("intensity", "moderate"),
        register=p.get("register", "academic"),
        reading_level=p.get("reading_level", "graduate"),
        preserve_terms="Yes" if p.get("preserve_terms", True) else "No",
    )
    human = "Paraphrase the following text.\n\n<text>\n" + text + "\n</text>"
    # The surrounding context is read-only — it disambiguates the passage but must
    # NOT appear in the output.
    if context and context.strip() and context.strip() != text.strip():
        human += (
            "\n\nSurrounding context (read-only, for disambiguation — do NOT include "
            "it in your output):\n<context>\n" + context + "\n</context>"
        )
    return [SystemMessage(content=system), HumanMessage(content=human)]


def _resolve_model(model: str | None) -> str:
    return model or settings.heavy_model


def _build_llm(model: str, max_tokens: int = 8_192):
    # Mirror modify_latex._build_llm so OpenRouter extra_body params are applied.
    from langchain_openai import ChatOpenAI
    from app.services.openrouter_extras import openrouter_extra_body

    extras = openrouter_extra_body(model)
    kwargs: dict = {}
    if extras:
        kwargs["extra_body"] = extras
    return ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=max_tokens,
        **kwargs,
    )


# ─── Precision guard ──────────────────────────────────────────────────────────

# \cite{...} and friends (\citep, \citet, \ref, \eqref, \autoref, \cref, \footnote…).
_CITE_RE = re.compile(r"\\[a-zA-Z]*(?:cite|ref|footnote)[a-zA-Z]*\s*(?:\[[^\]]*\])?\{[^}]*\}")
# Bracketed numeric citation markers: [12], [1,2], [1-3].
_BRACKET_CITE_RE = re.compile(r"\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\]")
# Bare numbers (integers/decimals/percentages), e.g. 3.14, 1,000, 42%.
_NUMBER_RE = re.compile(r"\d[\d,.]*")


def _multiset_subset(needles: list[str], haystack: str) -> str | None:
    """Return the first needle whose count in `haystack` is lower than required,
    or None when every needle survives with at least its source multiplicity."""
    from collections import Counter

    want = Counter(needles)
    for token, n in want.items():
        if haystack.count(token) < n:
            return token
    return None


def _assert_preserved(src: str, out: str) -> str | None:
    """Verify every citation marker and number in `src` survives verbatim in `out`.
    Returns a human-readable reason on the FIRST violation, else None."""
    for label, rx in (("citation", _CITE_RE), ("citation", _BRACKET_CITE_RE), ("number", _NUMBER_RE)):
        missing = _multiset_subset([m.group(0) for m in rx.finditer(src)], out)
        if missing is not None:
            return f"{label} {missing!r} dropped"
    return None


def _strip_unchanged_sentinel(out: str, src: str) -> str:
    """Honor the prompt's `UNCHANGED:` sentinel — a leading line of just `UNCHANGED:`
    means 'this was a quotation, return the source verbatim'."""
    first, _, rest = out.partition("\n")
    if first.strip() == "UNCHANGED:":
        # Trust the model's flag, but return the SOURCE (never a paraphrased quote).
        return src
    return out


# ─── Core (Mode 2 second pass) ─────────────────────────────────────────────────

async def paraphrase_text(
    text: str,
    context: str | None,
    params: dict | None,
    model: str | None,
) -> str:
    """Faithfully paraphrase `text`. On any precision-guard violation OR error,
    return `text` UNCHANGED — this function never corrupts or drops content."""
    if not text or not text.strip():
        return text

    from app.services.usage_tracker import stream_with_tracking

    model_name = _resolve_model(model)
    msgs = _build_messages(text, context, params or {})
    try:
        llm = _build_llm(model_name)
        response = await stream_with_tracking(llm, msgs, "writing", "paraphrase", model_name)
        out = (getattr(response, "content", "") or "").strip()
    except Exception as e:  # network/model failure → leave source untouched
        logger.warning("paraphrase_text call failed, keeping original: %s", e)
        return text

    if not out:
        return text

    out = _strip_unchanged_sentinel(out, text)
    if out == text:
        return text

    violation = _assert_preserved(text, out)
    if violation is not None:
        logger.warning("paraphrase precision guard tripped (%s) — keeping original", violation)
        return text
    return out


# ─── Mode 2 helper: paraphrase only the ADDED prose between two doc versions ────

def _looks_like_prose(block: str) -> bool:
    """Cheap gate so we don't waste a call paraphrasing pure LaTeX structure
    (environments, math, tables, bare commands)."""
    s = block.strip()
    if not s:
        return False
    # Skip whole-environment / display-math / table blocks — let them through verbatim.
    if any(t in s for t in ("\\begin{", "\\end{", "$$", "\\[", "\\]", "\\tabular", "\\includegraphics")):
        return False
    # Count natural words (3+ letters) that aren't part of a command.
    words = re.findall(r"(?<!\\)\b[A-Za-z]{3,}\b", s)
    return len(words) >= 8


async def paraphrase_added_blocks(
    original: str,
    modified: str,
    params: dict | None,
    model: str | None,
) -> str:
    """Return `modified` with each contiguous block of newly-added prose lines
    paraphrased. Only the DELTA is rewritten (2× tokens on additions only); unchanged
    text and non-prose blocks pass through verbatim. Per-block precision guard via
    `paraphrase_text`, so citations/numbers can never be dropped."""
    import difflib

    if original == modified:
        return modified

    a = original.splitlines(keepends=True)
    b = modified.splitlines(keepends=True)
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    out_parts: list[str] = []
    for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out_parts.append("".join(b[j1:j2]))
        elif tag in ("insert", "replace"):
            block = "".join(b[j1:j2])
            if _looks_like_prose(block):
                # Preserve a trailing newline so splicing keeps line structure.
                trailing = "\n" if block.endswith("\n") else ""
                rewritten = await paraphrase_text(block.rstrip("\n"), None, params, model)
                out_parts.append(rewritten + trailing)
            else:
                out_parts.append(block)
        # tag == "delete": nothing added on the b side
    return "".join(out_parts)


async def paraphrase_udiff_additions(
    udiff: str,
    params: dict | None,
    model: str | None,
) -> str:
    """Return `udiff` with each contiguous block of added (`+`) prose lines
    paraphrased. Context and removed (`-`/` `) lines are untouched, so the diff still
    anchors. Used by the unified editor agent's `edit_file` so the previewed AND
    applied change are the same paraphrased text."""
    out_lines: list[str] = []
    block: list[str] = []  # pending run of '+' content lines (без the '+')

    async def _flush() -> None:
        if not block:
            return
        text = "\n".join(block)
        if _looks_like_prose(text):
            rewritten = await paraphrase_text(text, None, params, model)
            for ln in rewritten.split("\n"):
                out_lines.append("+" + ln)
        else:
            for ln in block:
                out_lines.append("+" + ln)
        block.clear()

    for raw in udiff.split("\n"):
        # Never touch file/hunk headers ('+++ path' is a header, not an addition).
        if raw.startswith("+") and not raw.startswith("+++"):
            block.append(raw[1:])
        else:
            await _flush()
            out_lines.append(raw)
    await _flush()
    return "\n".join(out_lines)


# ─── Streaming wrapper (Mode 1 on-demand) ──────────────────────────────────────

async def paraphrase_stream(ws, request_id: str, text: str, context: str | None,
                            params: dict | None, model: str | None) -> None:
    """Stream a Mode-1 paraphrase to the client as `paraphrase_delta` chunks,
    then `paraphrase_done` (carrying the full guarded result) — or `paraphrase_error`."""
    model_name = _resolve_model(model)
    msgs = _build_messages(text, context, params or {})
    acc = ""
    try:
        from app.services.usage_tracker import stream_with_tracking

        llm = _build_llm(model_name)

        # Stream raw chunks for responsiveness; we still run the guard on the final
        # text before telling the client the result is safe to apply.
        async def _streamer():
            nonlocal acc
            accumulated = None
            try:
                async for chunk in llm.astream(msgs):
                    accumulated = chunk if accumulated is None else accumulated + chunk
                    piece = getattr(chunk, "content", "") or ""
                    if piece:
                        acc += piece
                        await ws.send_text(json.dumps({
                            "type": "paraphrase_delta",
                            "request_id": request_id,
                            "content": piece,
                        }))
                return accumulated
            finally:
                # Reuse the billing path so usage is always recorded.
                from app.services.usage_tracker import _flush_stream_usage
                try:
                    await _flush_stream_usage("writing", "paraphrase", model_name, accumulated, msgs)
                except Exception as e:
                    logger.warning("paraphrase_stream flush failed: %s", e)

        await _streamer()

        final = _strip_unchanged_sentinel(acc.strip(), text)
        # Guard the final result; on violation, fall back to the original so the
        # client never applies a lossy rewrite.
        if final and final != text and _assert_preserved(text, final) is not None:
            final = text
        await ws.send_text(json.dumps({
            "type": "paraphrase_done",
            "request_id": request_id,
            "result": final or text,
        }))
    except Exception as e:
        logger.warning("paraphrase_stream failed: %s", e)
        try:
            await ws.send_text(json.dumps({
                "type": "paraphrase_error",
                "request_id": request_id,
                "message": "Paraphrasing failed. Please try again.",
            }))
        except Exception:
            pass
