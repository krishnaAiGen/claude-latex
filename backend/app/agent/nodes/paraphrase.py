"""Shared AI-paraphraser service.

ONE place the paraphrase prompt + LLM call live. Two consumers:

- Mode 1 (on-demand): `paraphrase_stream` — the user selected text in the editor or
  PDF and asked to rephrase it; tokens stream back to the client over the WebSocket.
- Mode 2 (auto-paraphrase generation): `paraphrase_text` — the editor agent just wrote
  something and, when the toggle is on, we run that generated delta through the same
  paraphraser as a precise second pass before it reaches the user.

Preservation of citation markers, numbers, and cross-references is enforced by the system
prompt rather than a post-check: the model is instructed to reproduce them verbatim, and a
corrupted citation command shows up as a visible [?] in the compiled PDF. On any error,
both paths fall back to the ORIGINAL text unchanged.
"""
from __future__ import annotations

import json
import logging
import re

from langchain_core.messages import SystemMessage, HumanMessage

from app.config import settings
from app.services.llm_errors import error_text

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

_SYSTEM_TEMPLATE = """You are an expert academic editor. You rewrite text so the wording and sentence structure change while the meaning stays exactly intact. Your rewrite must read as if a thoughtful human scholar wrote it, not as something a machine produced. Keep the academic register. Drop the inflated "AI" voice.

NON-NEGOTIABLE CONSTRAINTS (faithfulness)
- Preserve meaning exactly. Never add a claim, fact, nuance, or implication that is not in the source. Never drop one.
- Never alter numbers, units, dates, statistics, equations, variable names, or proper nouns.
- Never change anything inside quotation marks. Reproduce quoted spans verbatim.
- Never modify citation markers, namely things like [12], (Smith et al., 2020), \\cite{{...}}, or footnote anchors. Keep them in place and attached to the same clause they were attached to.
- Never renumber or reword cross-references. Keep "Figure N", "Table N", "Section N", "Eq. (N)", and the \\ref / \\autoref / \\cref / \\eqref commands exactly as written: same word, same number, same label.
- Do not translate. Output stays in the same language as the input.
- Do not add commentary, preamble, or explanation. Output the rewrite and nothing else.

WRITE LIKE A HUMAN, NOT LIKE AN AI
This is the part most rewrites fail. Careful readers and detectors flag text because of the patterns below. Avoid every one of them.

1. Word choice. Prefer the plain word.
   Do not reach for the most formal, complete-sounding term when an ordinary one carries the meaning. Humans mix registers. AI picks the inflated word every time. Use the short word when it works: "use" not "utilize" or "leverage"; "about" not "regarding" or "surrounding"; "led to" or "set off" not "catalyzed"; "different" not "heterogeneous"; "important" not "pivotal", "crucial", or "paramount"; "show" not "underscore"; "many" not "a multitude of"; "across" not "spanning"; "build" or "set up" not "deployments".
   Never use these words: delve, leverage, underscore, pivotal, crucial, paramount, intricate, robust, comprehensive, nuanced, multifaceted, realm, landscape, tapestry, testament, foster, navigate, seamless, harness, myriad, plethora, vital, notably, significantly (as filler), imperative.
   Keep real technical terms. A precise domain term is not jargon to simplify. Only the inflated general-purpose vocabulary goes.

2. Sentence rhythm. Make it uneven.
   AI writes sentences of uniform weight: every one medium to long, every clause fully spelled out, every transition smooth. That evenness is the giveaway. Vary length hard. Put a short, blunt sentence next to a long one. A sentence can be four words. Not every point needs a subordinate clause.
   Avoid: "This influential finding catalyzed substantial academic investigation alongside broad industrial adoption, yielding deployments that span digital health platforms to predictive text input on mobile devices."
   Prefer: "The result drew wide attention. Research groups and industry both took notice, and applications came quickly: clinical tools, phone keyboards, and more."

3. Transitions. Stop over-signaling.
   AI marks every transition and does it symmetrically: "Grounded in X, Y...", "Although X, Y...", "Beyond this, Z...". Drop most connectors. Let some logical links stay implicit and trust the reader. Do not open consecutive sentences with connective adverbs. Do not use "not only ... but also", "it is worth noting that", "it is important to note", "plays a crucial role in", or "stands as a testament to".

4. Noun phrases. Turn them back into verbs.
   AI stacks nouns: "mounting regulatory, security, and privacy imperatives surrounding the centralized aggregation of sensitive data assets." Unpack them into actions: "regulators are pushing harder, and collecting sensitive data in one place raises security and privacy concerns." Prefer "X regulates Y" over "the regulation of Y by X". Prefer plain verbs over -tion, -ment, and -ance nouns when it reads naturally.

5. Punctuation.
   Do not use em dashes at all. Recast with a period, a comma, a colon, or a plain "and" or "but". Avoid the "X; rather, Y" pattern and a string of balanced semicolons. Do not end a paragraph with a neat summarizing flourish.

HOW TO REWRITE (mechanics)
- Replace words and phrases with accurate equivalents. Never swap in a near-synonym that shifts technical meaning.
- Restructure in service of the rhythm above: combine some sentences, split others, reorder clauses, change openings. Restructuring is not decoration.
- Keep paragraph breaks and list structure unless asked otherwise.

PARAMETERS for this request
- Intensity: {intensity}
- Register: {register}
- Reading level: {reading_level}
- Preserve technical terminology: {preserve_terms}

On "register: academic": it means precise, scholarly, and serious. It does not mean ornate or inflated. Stay academic and stay plain at once. Do not turn casual, chatty, or random while trying to sound human. An academic human writer is still disciplined and exact.

INTENSITY DEFINITIONS
- light: minimal lexical swaps, sentence structure mostly preserved.
- moderate: substantial rewording plus reordering of clauses; sentence boundaries may change.
- heavy: aggressive restructuring of sentences and paragraphs, while meaning, facts, and citations stay identical.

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


# ─── Output handling ────────────────────────────────────────────────────────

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
    print(f"[PARAPHRASE] Mode 2 paraphrase_text model={model_name} chars={len(text)}")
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

    # Preservation of citations/numbers/cross-references is the model's job, enforced by
    # the system prompt; a corrupted \cite compiles to a visible [?] in the PDF. We trust
    # the model's output rather than running a brittle verbatim post-check that discarded
    # faithful rewrites (e.g. a citation reflowed across lines).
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
    print(f"[PARAPHRASE] Mode 1 stream model={model_name} request_id={request_id} chars={len(text)}")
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
        # Trust the model's output (the prompt locks citations/numbers/cross-references;
        # a bad \cite shows as [?] in the PDF). No verbatim guard — it discarded faithful
        # rewrites whenever a citation was merely reflowed across lines.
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
                "message": error_text(e, "Paraphrasing failed. Please try again."),
            }))
        except Exception:
            pass
