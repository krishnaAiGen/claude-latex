"""Turn an attached PDF into a collection paper.

A PDF attached in writing-mode chat used to be a dead end: extracted to text,
flattened into the prompt, and forgotten. It never became a `ResearchPaper`, so
nothing could retrieve over it — `deep_read` could not see the one document the
user most obviously wanted read.

Ingesting it into the project's collection makes the collection the single surface
every tool looks at. The same row then powers deep_read, the Paper Index panel,
`get_papers`, and citation — an upload behaves exactly like a paper found by
search, because it IS one.

Indexing is deliberately NOT done here. Chunk-and-embed happens lazily on the
first `deep_read`, so uploading a PDF the user never asks about costs nothing
beyond the S3 write.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import pymupdf
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research import ResearchPaper
from app.services.deep_read import pdf_key
from app.services.s3_store import aput_object_bytes

logger = logging.getLogger("services.attachment_ingest")

# PDF metadata titles are frequently the authoring tool's leftovers rather than the
# paper's name. Anything matching is discarded in favour of the text heuristic.
_JUNK_TITLE = re.compile(
    r"^\s*(untitled|document\d*|microsoft word|microsoft powerpoint|pdfsam|"
    r"print|output|paper|draft|final|temp|new document)\b|\.(docx?|pptx?|tex|pdf|rtf)\s*$",
    re.IGNORECASE,
)
# "Abstract" on its own line (most layouts), or the IEEE-style "Abstract—text…"
# where the body starts on the same line. Group 1 holds any same-line body.
_ABSTRACT_HEADING = re.compile(
    r"^\s*a\s*b\s*s\s*t\s*r\s*a\s*c\s*t\s*(?:[—–\-:.]\s*(.*))?$", re.IGNORECASE
)
_MIN_TITLE, _MAX_TITLE = 8, 300


def _clean_title(raw: str | None) -> str | None:
    """Normalise a candidate title, or None if it isn't usable as one."""
    if not raw:
        return None
    t = re.sub(r"\s+", " ", raw).strip(" .-_\t")
    if not (_MIN_TITLE <= len(t) <= _MAX_TITLE) or _JUNK_TITLE.search(t):
        return None
    # A "title" that is mostly digits/punctuation is a header or a page artefact.
    if sum(c.isalpha() for c in t) < len(t) * 0.5:
        return None
    return t


def _title_from_layout(pdf_bytes: bytes) -> str | None:
    """Largest-font text on page 1 — how a title actually looks in a paper.

    More reliable than "first line", which is routinely a journal banner, an arXiv
    stamp, or a running header.
    """
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        if not doc.page_count:
            return None
        blocks = doc[0].get_text("dict").get("blocks", [])
        doc.close()
    except Exception as e:
        logger.debug("layout title extraction failed: %r", e)
        return None

    best_size, best_text = 0.0, ""
    for block in blocks:
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            size = max(s.get("size", 0) for s in spans)
            text = "".join(s.get("text", "") for s in spans).strip()
            if not text:
                continue
            # Same visual size as the current best → the title wrapped; join it.
            if abs(size - best_size) < 0.5 and best_text:
                best_text = f"{best_text} {text}"
            elif size > best_size:
                best_size, best_text = size, text
    return _clean_title(best_text)


def derive_title(pdf_bytes: bytes, text: str, filename: str) -> str:
    """Best available title: embedded metadata → page-1 layout → filename stem.

    Always returns something — the row's title is the dedup key and cannot be null.
    """
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        meta_title = _clean_title((doc.metadata or {}).get("title"))
        doc.close()
        if meta_title:
            return meta_title
    except Exception as e:
        logger.debug("metadata title extraction failed: %r", e)

    if (layout := _title_from_layout(pdf_bytes)):
        return layout

    for line in text.split("\n"):
        if (candidate := _clean_title(line)):
            return candidate

    return Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename


def derive_abstract(text: str, limit: int = 2000) -> str | None:
    """The abstract if the document labels one, else the opening prose.

    Only ever used for orientation and for the abstract-level tools; the real
    content is reached through deep_read.
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if (m := _ABSTRACT_HEADING.match(line)):
            # Same-line body for the "Abstract—Early diagnosis…" form.
            body: list[str] = [m.group(1)] if m.group(1) else []
            for nxt in lines[i + 1:]:
                # Stop at the next section heading.
                if re.match(r"^\s*(\d+\.?\s+)?(introduction|1\.?\s|keywords|index terms)\b",
                            nxt, re.IGNORECASE):
                    break
                body.append(nxt)
                if sum(len(b) for b in body) > limit:
                    break
            if (joined := " ".join(body).strip()):
                return re.sub(r"\s+", " ", joined)[:limit]

    opening = re.sub(r"\s+", " ", text).strip()
    return opening[:limit] or None


async def ingest_pdf_attachment(
    project_id: str,
    *,
    pdf_bytes: bytes,
    text: str,
    filename: str,
    db: AsyncSession,
) -> dict | None:
    """Add an attached PDF to the project's collection, or attach it to the paper
    already there under the same title.

    Returns ``{paper_id, title, created}``, or None if ingestion failed — the
    caller treats that as non-fatal and keeps the attachment working as plain
    prompt text.
    """
    try:
        title = derive_title(pdf_bytes, text, filename)
        abstract = derive_abstract(text)

        # ON CONFLICT DO NOTHING against uq_research_paper_project_title: two
        # concurrent uploads of the same paper must not create two rows.
        stmt = (
            pg_insert(ResearchPaper)
            .values(
                project_id=project_id,
                title=title,
                authors="",
                abstract=abstract,
                abstract_source="full" if abstract else "none",
                source="upload",
                has_pdf=True,
            )
            .on_conflict_do_nothing(index_elements=["project_id", "title"])
            .returning(ResearchPaper.id)
        )
        inserted = (await db.execute(stmt)).scalar()

        if inserted is None:
            # Already in the collection — attach this PDF to the existing row
            # rather than duplicating it. Dropping sections_json forces a re-index
            # against the new bytes; a stale chunk cache would otherwise answer
            # from whatever the row held before.
            existing = (await db.execute(
                select(ResearchPaper).where(
                    ResearchPaper.project_id == project_id,
                    ResearchPaper.title == title,
                )
            )).scalar_one_or_none()
            if existing is None:
                return None
            paper_id, created = str(existing.id), False
            if not existing.has_pdf or existing.sections_json:
                existing.has_pdf = True
                existing.sections_json = None
        else:
            paper_id, created = str(inserted), True

        await db.commit()
        await aput_object_bytes(pdf_key(paper_id), pdf_bytes, "application/pdf")
        logger.info(
            "[attachment-ingest] %s %s as %r (project=%s)",
            "created" if created else "updated", paper_id, title[:80], project_id,
        )
        return {"paper_id": paper_id, "title": title, "created": created}
    except Exception as e:
        # Never fail the upload over this: the attachment still works as prompt
        # text, it just isn't deep-readable.
        logger.warning("[attachment-ingest] failed for %r: %r", filename, e)
        await db.rollback()
        return None
