"""Chat-attachment → prompt plumbing, shared by every writing-mode agent path.

`routers/chat_attachments` already turns an upload into either extracted PDF text
(PyMuPDF, via services.pdf_extract) or a base64 data URL for a vision model. What
was missing was the other half: putting that payload in front of the model in a
form it can act on.

Three nodes inject attachments — editor_agent, modify_latex and the answer path in
graph.py — and each had its own copy of the same two lines, capping PDF text at
8000 characters with no explanation to the model of what the file was for. A real
paper extracts to 40k–90k characters, so that cap was handing over the first three
or four pages and silently dropping the rest: "write a related-work section from
this paper" or "turn this paper into slides" never saw the method, results or
conclusion. This module centralises the trimming, adds an explicit truncation
marker so the model knows when it is looking at part of a document, and states
what the attachment is actually for.
"""
from __future__ import annotations

import logging
import re

from app.config import settings

logger = logging.getLogger("agent.attachments")

# A references/bibliography section is dead weight for drafting — it is often 15–25%
# of an extracted paper and contributes nothing the model should be copying from.
# Only matched near the END of the document so a body mention of "References" in
# running text can't decapitate the paper.
_BIB_HEADING = re.compile(
    r"\n\s*(?:\d+\.?\s*)?(references|bibliography|works cited)\s*\n",
    re.IGNORECASE,
)


def strip_bibliography(text: str) -> str:
    """Drop a trailing references section, if the tail of the document has one."""
    matches = list(_BIB_HEADING.finditer(text))
    if not matches:
        return text
    last = matches[-1]
    # Only trust it in the final third — earlier hits are section cross-talk.
    if last.start() < len(text) * 0.6:
        return text
    return text[: last.start()].rstrip()


def trim_pdf_text(text: str, limit: int | None = None) -> str:
    """Fit extracted PDF text into `limit` characters, keeping BOTH ends.

    Head-only truncation is the wrong shape for a paper: the conclusion is
    frequently what a user wants drafted from, and it lives at the very end. So
    beyond the limit we keep the leading two-thirds and the trailing third, with
    an explicit marker between them — the model needs to know it is reading an
    excerpt, or it will confidently summarise a document it only half received.
    """
    limit = limit or settings.attachment_pdf_max_chars
    text = strip_bibliography(text.strip())
    if len(text) <= limit:
        return text
    head = int(limit * 0.67)
    tail = limit - head
    return (
        f"{text[:head].rstrip()}"
        f"\n\n[... {len(text) - limit:,} characters omitted from the middle of this "
        f"document — you are seeing the beginning and the end, not the whole thing. "
        f"Say so if the user asks for something that would need the omitted part ...]\n\n"
        f"{text[-tail:].lstrip()}"
    )


_IMAGE_GUIDANCE = (
    "How to use an attached IMAGE: it is normally an equation to transcribe, a "
    "figure or plot to describe or recreate, a table to rebuild, or a screenshot "
    "giving context. Transcribe mathematics into REAL LaTeX (\\[ … \\], equation, "
    "align) — never describe an equation in prose when you can write it out. "
    "Rebuild tables as a tabular environment rather than describing them. If the "
    "image is only context, let it inform what you write and don't try to "
    "reproduce it. Never guess at content you cannot actually read in the image."
)

_PDF_GUIDANCE = (
    "How to use an attached PDF: it is a source document. Typical requests are to "
    "draft or extend a section from it, summarise it, pull its method or results "
    "into the document, or turn it into slides. Use only what the PDF actually "
    "says — never invent findings it does not contain. If you cite it, use a real "
    "bibkey and make sure a matching BibTeX entry exists. If you are asked to turn "
    "it into a slide deck, map it onto frames — motivation, method, results, "
    "conclusion — one idea per frame, phrases rather than sentences."
)

# Chat-flavored variants, for the research/review chat renderers. Those surfaces
# render markdown + KaTeX and require $...$ / $$...$$ math — the writing-mode
# guidance above would push the model toward \[...\], tabular environments and
# bibkeys, which the chat renderers cannot display.
_IMAGE_GUIDANCE_CHAT = (
    "How to use an attached IMAGE: it is normally an equation to transcribe, a "
    "figure or plot to describe, a table to rebuild, or a screenshot giving "
    "context. Transcribe mathematics using $...$ for inline and $$...$$ for "
    "display math — never \\(...\\) or \\[...\\]. Rebuild tables as markdown "
    "tables rather than describing them. If the image is only context, let it "
    "inform your answer and don't try to reproduce it. Never guess at content "
    "you cannot actually read in the image."
)

_PDF_GUIDANCE_CHAT = (
    "How to use an attached PDF: it is a source document. Typical requests are to "
    "summarise it, compare it with other papers, answer questions from it, or "
    "brainstorm from it. Use only what the PDF actually says — never invent "
    "findings it does not contain, and say so when the excerpt does not cover "
    "what was asked."
)

# Shown when the PDF arrived as RETRIEVED PASSAGES rather than as raw text.
_RETRIEVED_PDF_GUIDANCE = (
    "The passages above were retrieved from the attached PDF against what you were "
    "asked to do — they are the document's actual text, not a summary, and they are "
    "what you should write from. They are not the whole paper: if you need something "
    "they don't cover and deep_read is available to you this turn, call it with a "
    "sentence describing what you are establishing. Never describe a method, result, "
    "dataset or number that no passage supports. If you are asked to turn the paper "
    "into slides, map the passages onto frames — motivation, method, results, "
    "conclusion — one idea per frame, phrases rather than sentences."
)


def format_retrieved_block(att: dict) -> str | None:
    """Render an attachment's pre-retrieved passages, or None if it has none.

    The passages are put there by `prepare_attachments` once per turn and carried
    in checkpointed state, so this stays a pure function of the attachment dict —
    `_build_human_message` re-runs from the top on every interrupt resume and must
    produce byte-identical output each time.
    """
    retrieved = att.get("retrieved") or []
    if not retrieved:
        return None
    name = att.get("filename", "document")
    title = att.get("paper_title") or name
    header = f'Attached PDF ({name}) — "{title}". Passages retrieved for this request:'
    body = "\n\n".join(
        f"[{i} · {(c.get('section') or 'text').upper()}]\n{c.get('text', '')}"
        for i, c in enumerate(retrieved, 1)
    )
    return f"{header}\n\n{body}"


def format_attachment_blocks(attachments: list[dict] | None, *, flavor: str = "writing") -> list[str]:
    """Prompt blocks for the attachments on this turn.

    Returns a list of ready-to-join strings: one block per PDF (trimmed), a
    one-line marker per image (the bytes themselves ride along as multimodal
    content parts — see `image_content_parts`), then the guidance for whichever
    kinds are present. Empty list when there are no attachments, so callers can
    splice it in unconditionally.

    ``flavor``: "writing" (default — LaTeX editor guidance: real LaTeX math,
    tabular, bibkeys) or "chat" (research/review chat renderers: $-math and
    markdown tables). The default keeps every existing caller byte-identical.
    """
    attachments = attachments or []
    if not attachments:
        return []

    blocks: list[str] = []
    has_pdf = has_image = has_retrieved = False

    for att in attachments:
        kind = att.get("file_type")
        if kind == "pdf":
            name = att.get("filename", "document")
            # Retrieval is the intended path: passages selected against what the
            # user actually asked, rather than the first N characters of the file.
            block = format_retrieved_block(att)
            if block is not None:
                has_retrieved = True
                blocks.append(block)
            else:
                # Fallback, and the ONLY place raw document text still ships. A
                # scanned PDF, a failed index or an embedding error must degrade to
                # the old behaviour rather than to nothing — a silently empty
                # attachment is worse than an untargeted one.
                has_pdf = True
                body = trim_pdf_text(att.get("content") or "")
                blocks.append(f"Attached PDF ({name}):\n```\n{body}\n```")
        elif kind == "image":
            has_image = True
            blocks.append(
                f"Attached image: {att.get('filename', 'image')} (the image itself is "
                f"included with this message)"
            )

    chat = flavor == "chat"
    if has_retrieved:
        # Same for both flavors — its deep_read mention self-guards ("if
        # deep_read is available to you this turn").
        blocks.append(_RETRIEVED_PDF_GUIDANCE)
    if has_pdf:
        blocks.append(_PDF_GUIDANCE_CHAT if chat else _PDF_GUIDANCE)
    if has_image:
        blocks.append(_IMAGE_GUIDANCE_CHAT if chat else _IMAGE_GUIDANCE)
    return blocks


async def prepare_attachments(
    attachments: list[dict] | None,
    instruction: str,
    *,
    budget_key: str | None = None,
) -> list[dict] | None:
    """Retrieve inside each ingested PDF attachment, ONCE, before the graph runs.

    This is the whole reason attachment handling can be retrieval-based on every
    path, including the single-shot nodes (`answer_question`, `modify_latex`) that
    have no `deep_read` tool bound: the passages are fetched here and travel in
    the prompt as text, so no node needs a tool to benefit.

    Called at the transport while building initial state, for three reasons:
      - the user's instruction is the retrieval query, and it is known here;
      - the result is checkpointed, so `_build_human_message` stays deterministic
        across Accept/Reject resumes (it must be — the node re-runs from its top);
      - it is one retrieval per turn, not one per loop iteration.

    Best-effort throughout: any failure leaves the attachment untouched, and
    `format_attachment_blocks` falls back to inline text.
    """
    attachments = attachments or []
    targets = [a for a in attachments
               if a.get("file_type") == "pdf" and a.get("paper_id")]
    if not targets or not (instruction or "").strip():
        return attachments or None

    from uuid import UUID

    from sqlalchemy import select

    from app.db import AsyncSessionLocal
    from app.models.research import ResearchPaper
    from app.services.deep_read import deep_read_papers

    out = list(attachments)
    try:
        ids = []
        for a in targets:
            try:
                ids.append(UUID(str(a["paper_id"])))
            except (ValueError, TypeError):
                continue
        if not ids:
            return out

        async with AsyncSessionLocal() as db:
            rows = list((await db.execute(
                select(ResearchPaper).where(ResearchPaper.id.in_(ids))
            )).scalars().all())
            if not rows:
                return out
            result = await deep_read_papers(
                rows, instruction, db, max_papers=len(rows), budget_key=budget_key,
            )

        by_paper: dict[str, list[dict]] = {}
        for c in result.get("chunks") or []:
            by_paper.setdefault(str(c["paper_id"]), []).append(c)

        for i, a in enumerate(out):
            got = by_paper.get(str(a.get("paper_id") or ""))
            if got:
                out[i] = {**a, "retrieved": got}
    except Exception:
        logger.warning("attachment pre-retrieval failed; falling back to inline text",
                       exc_info=True)
        return attachments or None
    return out


def image_content_parts(attachments: list[dict] | None) -> list[dict]:
    """The `image_url` parts for a multimodal HumanMessage. Empty → send plain text."""
    return [
        {"type": "image_url", "image_url": {"url": a["content"]}}
        for a in (attachments or [])
        if a.get("file_type") == "image" and a.get("content")
    ]
