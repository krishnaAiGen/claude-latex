"""Look at the COMPILED PDF — the artifact the reader actually gets.

Everything else in the pipeline inspects the source: `citation_lint` reads the
.tex and .bib, `compile_check` reads what the engine said about them. Neither can
see the page. A document can pass both and still be visibly broken — a figure
spilling into the margin, a table running off the column, a citation rendering as
a literal `[?]`, a page that came out blank.

Two layers, in order of authority:

1. TEXT LAYER (exact, free). PyMuPDF gives us the rendered text and the geometry
   of every block. `[?]` in the rendered text is not a heuristic — it IS the
   unresolved citation the reader will see. Same for `??` refs, blank pages, and
   a block whose bounding box crosses the page edge.
2. VISUAL (a model's reading, and labelled as such). Pages are rasterized and
   handed to the vision model, which catches what has no text signature at all:
   overlapping elements, a figure at the wrong scale, a chart rendered as a grey
   box, a caption orphaned from its float.

Layer 1 never lies and layer 2 sometimes does, so the report keeps them apart and
says which is which. An agent that cannot tell a measurement from an impression
will "fix" things that were never broken.
"""
from __future__ import annotations

import base64
import logging
import re
import unicodedata
from dataclasses import dataclass, field

import pymupdf

from app.config import settings

logger = logging.getLogger("pdf_inspect")

# What makes a page blank is WHERE its text sits, not how much of it there is.
# A page carrying only "41" or "CHAPTER 3. INTRODUCTION    41" is blank to a
# reader; a page carrying only "Chapter 3" in the body is a section opener and
# perfectly fine. A character count cannot tell those apart in either direction —
# the running header is longer than the real content.
#
# So: ignore the header/footer bands (the top and bottom tenth of the page, where
# folios and running heads live) and ask whether anything landed in the body.
_MARGIN_BAND = 0.10
_BLANK_BODY_CHARS = 4

# How far past the page edge a text block must reach to count as overflow.
# Deliberately measured against the PAGE EDGE, not the text margin: an overfull
# hbox of 3pt is a LaTeX warning, but text crossing the paper's edge is content
# the reader loses. The log already reports the former; this catches the latter.
#
# The tolerance absorbs sub-point glyph-extent noise (an italic's overhang, a
# clipped final character), which otherwise flags ordinary pages. Note this can
# only see content that STRADDLES the boundary: anything entirely outside the
# crop box is dropped by the extractor before we see it. Straddling is the real
# case anyway — an overfull line starts inside the column and runs off the edge.
_EDGE_TOLERANCE_PT = 2.0

# Caps. Rendering is cheap; sending pages to a vision model is not.
MAX_VISION_PAGES = 4
_RENDER_DPI = 110


@dataclass
class PageReport:
    number: int              # 1-based, as the reader counts
    chars: int               # all text on the page
    body_chars: int          # text outside the header/footer bands
    images: int
    drawings: int
    unresolved_cites: int    # literal "[?]" on the page
    unresolved_refs: int     # literal "??" on the page
    overflowing: bool

    @property
    def blank(self) -> bool:
        return (
            self.body_chars < _BLANK_BODY_CHARS
            and not self.images
            and not self.drawings
        )


@dataclass
class PdfReport:
    pages: list[PageReport] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def problem_pages(self) -> list[int]:
        """Pages worth LOOKING at — where the vision budget should go."""
        return [
            p.number for p in self.pages
            if p.blank or p.overflowing or p.unresolved_cites or p.unresolved_refs
        ]


def analyze(pdf_bytes: bytes) -> PdfReport:
    """Layer 1: exact facts about the rendered document."""
    report = PdfReport()
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        for i, page in enumerate(doc, 1):
            text = page.get_text() or ""
            try:
                drawings = len(page.get_drawings())
            except Exception:  # pragma: no cover - defensive, varies by PDF
                drawings = 0
            try:
                images = len(page.get_images(full=False))
            except Exception:  # pragma: no cover
                images = 0

            overflowing = False
            body_chars = 0
            try:
                rect = page.rect
                band = rect.height * _MARGIN_BAND
                body_top, body_bottom = rect.y0 + band, rect.y1 - band
                for block in page.get_text("blocks"):
                    x0, y0, x1, y1 = block[:4]
                    if (
                        x1 > rect.x1 + _EDGE_TOLERANCE_PT
                        or x0 < rect.x0 - _EDGE_TOLERANCE_PT
                        or y1 > rect.y1 + _EDGE_TOLERANCE_PT
                    ):
                        overflowing = True
                    # A block counts as body content when it overlaps the band
                    # between the running head and the folio.
                    if y1 > body_top and y0 < body_bottom:
                        body_chars += len(str(block[4] or "").strip())
            except Exception:  # pragma: no cover
                body_chars = len(text.strip())

            report.pages.append(PageReport(
                number=i,
                chars=len(text.strip()),
                body_chars=body_chars,
                images=images,
                drawings=drawings,
                # "[?]" is what an unresolved \cite renders as; "??" an unresolved
                # \ref. Counting them here means we are reading the reader's page,
                # not the engine's opinion of it.
                unresolved_cites=text.count("[?]"),
                unresolved_refs=text.count("??"),
                overflowing=overflowing,
            ))
    finally:
        doc.close()
    return report


def page_width(pdf_bytes: bytes) -> float:
    """Width of the first page in points."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        return float(doc[0].rect.width)
    finally:
        doc.close()


def _tokens(text: str) -> list[str]:
    """Comparable words. TeX commands go, so pasted source matches printed text."""
    text = re.sub(r"\\[A-Za-z]+\*?", " ", unicodedata.normalize("NFKD", text or ""))
    return re.findall(r"[a-z0-9]+", text.lower())


def find_text(pdf_bytes: bytes, quote: str) -> tuple[int, tuple[float, float, float, float], float] | None:
    """(page number, box, share of words matched) of the passage most like `quote`.

    Approximate on purpose. People quote from memory, a PDF hyphenates and splits
    math into pieces, and the passage worth looking at is often garbled.
    """
    want = _tokens(quote)[:60]
    if not want:
        return None
    best: tuple[float, int, tuple[float, float, float, float]] | None = None
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        for number, page in enumerate(doc, 1):
            words = [(t, w[:4]) for w in page.get_text("words", sort=False) for t in _tokens(w[4])]
            size = max(len(want), 3) + len(want) // 4
            for i in range(0, max(1, len(words) - len(want) + 1)):
                window = words[i:i + size]
                left = list(want)
                hits = []
                for token, box in window:
                    if token in left:
                        left.remove(token)
                        hits.append(box)
                score = len(hits) / len(want)
                if hits and (best is None or score > best[0]):
                    best = (score, number, (min(b[0] for b in hits), min(b[1] for b in hits),
                                            max(b[2] for b in hits), max(b[3] for b in hits)))
                    if score == 1:
                        break
            if best and best[0] == 1:
                break
    finally:
        doc.close()
    return (best[1], best[2], best[0]) if best and best[0] >= 0.5 else None


def crop(pdf_bytes: bytes, page: int, box: tuple[float, float, float, float], *,
         margin: float = 40, max_px: int = 1500) -> str:
    """A close-up of part of a page as a PNG data: URL. The full height around the box
    and at least half the page width, so the surroundings are visible."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        pg = doc[max(0, min(page - 1, doc.page_count - 1))]
        x0, y0, x1, y1 = box
        spare = max(0.0, pg.rect.width / 2 - (x1 - x0)) / 2
        clip = pymupdf.Rect(x0 - spare - 20, y0 - margin, x1 + spare + 20, y1 + margin) & pg.rect
        zoom = min(3.0, max_px / max(clip.width, clip.height, 1))
        png = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip).tobytes("png")
    finally:
        doc.close()
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def render_pages(pdf_bytes: bytes, pages: list[int], dpi: int = _RENDER_DPI) -> list[str]:
    """Rasterize 1-based `pages` to PNG data URLs for the vision model."""
    out: list[str] = []
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        for n in pages:
            if n < 1 or n > doc.page_count:
                continue
            pix = doc[n - 1].get_pixmap(dpi=dpi)
            png = pix.tobytes("png")
            out.append("data:image/png;base64," + base64.b64encode(png).decode("ascii"))
    finally:
        doc.close()
    return out


def select_pages(report: PdfReport, requested: list[int] | None, limit: int = MAX_VISION_PAGES) -> list[int]:
    """Which pages to actually look at.

    An explicit request wins. Otherwise spend the budget on the pages layer 1
    already flagged, then fill from the front — a problem the text layer cannot
    see is most often on page 1 (title block, first float, abstract).
    """
    if requested:
        return [p for p in requested if 1 <= p <= report.page_count][:limit]
    picked = report.problem_pages[:limit]
    for p in range(1, report.page_count + 1):
        if len(picked) >= limit:
            break
        if p not in picked:
            picked.append(p)
    return sorted(picked)


_VISION_SYSTEM = """You are proofreading rendered pages of a LaTeX document — the PDF a reader or reviewer will see. Report only what is VISIBLE in the images.

Look for:
- Citations or references printed as [?] or ??, or bracketed keys left raw in the text.
- Figures/tables: overflowing the column or page, cut off, wildly out of scale, blank or grey boxes where a graphic should be, a caption separated from its float or missing.
- Text running into the margin or off the page; columns overlapping; lines colliding.
- Math that rendered as literal source, boxes, or overlapping symbols.
- Tables wider than the column, with broken rules or overlapping cells.
- Pages that are blank or nearly blank, or a float stranded alone on a page.
- Obvious structural breakage: a heading in body type, duplicated headers, missing page numbers where every other page has one.

Rules:
- Report ONLY what you can see. Do not infer problems from what a paper "should" have — a missing section is not a visual defect.
- If a page looks fine, say so for that page. Do not manufacture findings.
- Name the page number for every finding, and say what you see rather than what to do about it.
- Be brief: one line per finding. If nothing is wrong anywhere, reply exactly "No visual problems found."."""


async def visual_review(
    images: list[str],
    page_numbers: list[int],
    question: str | None,
    model: str | None = None,
) -> str:
    """Layer 2: ask the vision model what looks wrong. Returns prose, or an
    explanation of why the look failed — never raises into the agent loop."""
    if not images:
        return ""
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    from app.services.openrouter_extras import openrouter_extra_body
    from app.services.usage_tracker import track_llm_response

    model = model or settings.vision_model
    extras = openrouter_extra_body(model)
    kwargs: dict = {"extra_body": extras} if extras else {}
    llm = ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=2048,
        **kwargs,
    )

    ask = (
        f"Page {page_numbers[0]} of the compiled PDF." if len(page_numbers) == 1
        else f"Pages {', '.join(str(p) for p in page_numbers)} of the compiled PDF, in that order."
    )
    if question:
        ask += f"\n\nThe person asking wants to know specifically: {question}"
    parts: list[dict] = [{"type": "text", "text": ask}]
    for url in images:
        parts.append({"type": "image_url", "image_url": {"url": url}})

    try:
        resp = await llm.ainvoke(
            [SystemMessage(content=_VISION_SYSTEM), HumanMessage(content=parts)]
        )
    except Exception as e:
        logger.warning("visual review failed: %s", e, exc_info=True)
        return f"(The visual check could not run: {e}. The exact checks above still hold.)"

    try:
        await track_llm_response("writing", "read_pdf", model, resp)
    except Exception:  # pragma: no cover - billing must never break the tool
        logger.warning("read_pdf billing failed", exc_info=True)

    return (getattr(resp, "content", "") or "").strip()


def format_report(
    report: PdfReport,
    looked_at: list[int],
    visual: str,
    *,
    staleness_note: str = "",
) -> str:
    """Render both layers for the agent, exact findings first and clearly
    separated from the model's reading of the pages."""
    lines: list[str] = [f"PDF: {report.page_count} page(s)."]
    if staleness_note:
        lines.append(staleness_note)

    exact: list[str] = []
    cites = [p for p in report.pages if p.unresolved_cites]
    if cites:
        total = sum(p.unresolved_cites for p in cites)
        where = ", ".join(f"p{p.number}×{p.unresolved_cites}" for p in cites[:10])
        exact.append(
            f"{total} citation(s) print as a literal [?] ({where}). This is what the "
            "reader sees — the key has no BibTeX entry, or the bibliography never "
            "loaded. check_references() names the specific remedy."
        )
    refs = [p for p in report.pages if p.unresolved_refs]
    if refs:
        where = ", ".join(f"p{p.number}" for p in refs[:10])
        exact.append(
            f"Unresolved \\ref printed as ?? on {where}. Each needs a matching \\label."
        )
    blanks = [p.number for p in report.pages if p.blank]
    if blanks:
        exact.append(
            f"Blank or near-blank page(s): {', '.join(f'p{n}' for n in blanks)}. Often a "
            "stranded float or a stray \\clearpage."
        )
    over = [p.number for p in report.pages if p.overflowing]
    if over:
        exact.append(
            f"Content crosses the page edge on {', '.join(f'p{n}' for n in over)} — text "
            "or a float is wider than the paper, so part of it is lost in print."
        )

    if exact:
        lines.append("")
        lines.append("EXACT (read off the rendered page, not inferred):")
        lines += [f"  {i}. {t}" for i, t in enumerate(exact, 1)]
    else:
        lines.append("No [?] citations, ?? references, blank pages or overflow in the rendered text.")

    if visual:
        lines.append("")
        lines.append(
            f"VISUAL CHECK of page(s) {', '.join(str(p) for p in looked_at)} — this part is a "
            "model LOOKING at the pages, so treat it as a lead to verify, not a fact:"
        )
        lines.append(visual)

    return "\n".join(lines)
