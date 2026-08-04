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

import re

from app.config import settings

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

# Shown instead of _PDF_GUIDANCE once the PDF is in the collection: the document
# is reachable through deep_read, so it must NOT also be pasted in whole.
_INGESTED_PDF_GUIDANCE = (
    "The attached PDF is in this project's collection, so its full text is NOT "
    "reproduced above — only an opening excerpt for orientation. Attaching a paper "
    "and asking you to write from it IS the statement that its abstract is not "
    "enough: call deep_read with a sentence describing what you are writing, and "
    "work from the passages it returns. Do not describe the method, the results, "
    "the datasets or any number from the excerpt alone. If you are asked to turn "
    "it into slides, deep_read for motivation, method and results, then map each "
    "onto its own frame — one idea per frame, phrases rather than sentences."
)

# How much of an ingested PDF still ships inline. Enough to know what the paper is
# and pick a deep_read task; far short of enough to write from.
_ORIENTATION_CHARS = 1200


def format_attachment_blocks(attachments: list[dict] | None) -> list[str]:
    """Prompt blocks for the attachments on this turn.

    Returns a list of ready-to-join strings: one block per PDF (trimmed), a
    one-line marker per image (the bytes themselves ride along as multimodal
    content parts — see `image_content_parts`), then the guidance for whichever
    kinds are present. Empty list when there are no attachments, so callers can
    splice it in unconditionally.
    """
    attachments = attachments or []
    if not attachments:
        return []

    blocks: list[str] = []
    has_pdf = has_image = has_ingested = False

    for att in attachments:
        kind = att.get("file_type")
        if kind == "pdf":
            name = att.get("filename", "document")
            if att.get("paper_id"):
                # In the collection → reachable via deep_read. Shipping the whole
                # document here as well would re-bill ~20k tokens on every
                # iteration of the ReAct loop, which is exactly what deep_read
                # exists to avoid.
                has_ingested = True
                title = att.get("paper_title") or name
                excerpt = (att.get("content") or "")[:_ORIENTATION_CHARS].strip()
                blocks.append(
                    f'Attached PDF ({name}) — in this project\'s collection as "{title}". '
                    f"Read inside it with deep_read; the opening excerpt below is for "
                    f"orientation only:\n```\n{excerpt}\n```"
                )
            else:
                has_pdf = True
                body = trim_pdf_text(att.get("content") or "")
                blocks.append(f"Attached PDF ({name}):\n```\n{body}\n```")
        elif kind == "image":
            has_image = True
            blocks.append(
                f"Attached image: {att.get('filename', 'image')} (the image itself is "
                f"included with this message)"
            )

    if has_ingested:
        blocks.append(_INGESTED_PDF_GUIDANCE)
    if has_pdf:
        blocks.append(_PDF_GUIDANCE)
    if has_image:
        blocks.append(_IMAGE_GUIDANCE)
    return blocks


def image_content_parts(attachments: list[dict] | None) -> list[dict]:
    """The `image_url` parts for a multimodal HumanMessage. Empty → send plain text."""
    return [
        {"type": "image_url", "image_url": {"url": a["content"]}}
        for a in (attachments or [])
        if a.get("file_type") == "image" and a.get("content")
    ]
