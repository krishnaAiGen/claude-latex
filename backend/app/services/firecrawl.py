"""Firecrawl scraping — full page text for sources whose search API only returns a snippet.

The concrete need: Google Patents results come back from SerpAPI with a ~2-line
truncated snippet, while the patent's own page carries the complete abstract. We
scrape that page (Firecrawl `POST /v2/scrape`, markdown format) and cut the
Abstract section out of the markdown.

Design rules:
  * A scrape failure is NEVER fatal to a research run — per-URL failures return
    None and the caller keeps the snippet it already had.
  * Account-level problems (missing key, bad key, no credits) raise
    ``FirecrawlUnavailable`` instead, because retrying the other URLs in the batch
    is pointless and the user needs to be told to fix the key.
  * Patents don't change, so scrapes are served from Firecrawl's cache
    (``maxAge``) — cheap and fast on repeat runs.
"""
from __future__ import annotations

import asyncio
import logging
import re

import httpx

from app.config import settings

logger = logging.getLogger("firecrawl")

# Bound parallel scrapes: Firecrawl bills per page and rate-limits per account.
# Constructed at import (no loop bound in 3.10+, same convention as paper_search).
_scrape_gate = asyncio.Semaphore(max(1, settings.firecrawl_max_concurrency))


class FirecrawlUnavailable(RuntimeError):
    """Account-level failure — no key, rejected key, or exhausted credits.

    Distinct from a per-URL miss: nothing else in the batch can succeed either,
    so callers should stop and surface the message rather than retry.
    """


def is_configured() -> bool:
    return bool(settings.firecrawl_api_key)


async def scrape_markdown(
    url: str,
    *,
    timeout_ms: int | None = None,
    max_age_ms: int | None = None,
    client: httpx.AsyncClient | None = None,
) -> str | None:
    """Scrape one URL and return its main content as markdown.

    Returns None when the page can't be scraped (bad URL, timeout, 5xx, empty
    body). Raises FirecrawlUnavailable on 401/402/403 — those doom the batch.
    """
    if not settings.firecrawl_api_key:
        raise FirecrawlUnavailable(
            "Firecrawl is not configured — set FIRECRAWL_API_KEY in .env"
        )
    if not url:
        return None

    timeout_ms = timeout_ms or settings.firecrawl_timeout_ms
    payload = {
        "url": url,
        "formats": ["markdown"],
        "onlyMainContent": True,
        "blockAds": True,
        "timeout": timeout_ms,
        # Patent pages are immutable — a week-old cached copy is as good as a
        # fresh fetch and costs a fraction of the latency.
        "maxAge": settings.firecrawl_max_age_ms if max_age_ms is None else max_age_ms,
    }
    headers = {
        "Authorization": f"Bearer {settings.firecrawl_api_key}",
        "Content-Type": "application/json",
    }
    # Our own ceiling sits above Firecrawl's own budget so the server, not the
    # client, decides the page timed out (its error tells us why).
    http_timeout = timeout_ms / 1000 + 15

    async def _post(c: httpx.AsyncClient) -> httpx.Response:
        return await c.post(
            f"{settings.firecrawl_base_url.rstrip('/')}/scrape",
            json=payload, headers=headers, timeout=http_timeout,
        )

    async with _scrape_gate:
        for attempt in (1, 2):
            try:
                if client is not None:
                    resp = await _post(client)
                else:
                    async with httpx.AsyncClient() as c:
                        resp = await _post(c)
            except httpx.TimeoutException:
                logger.warning("firecrawl timeout (attempt %d): %s", attempt, url[:100])
                return None
            except httpx.HTTPError as e:
                logger.warning("firecrawl request failed: %s (%s)", e, url[:100])
                return None

            if resp.status_code in (401, 402, 403):
                detail = {
                    401: "Firecrawl rejected the API key (401) — check FIRECRAWL_API_KEY",
                    402: "Firecrawl account is out of credits (402)",
                    403: "Firecrawl denied this request (403)",
                }[resp.status_code]
                raise FirecrawlUnavailable(detail)
            if resp.status_code == 429:
                # One polite retry; the semaphore already caps our own concurrency.
                if attempt == 1:
                    await asyncio.sleep(3.0)
                    continue
                logger.warning("firecrawl rate-limited twice: %s", url[:100])
                return None
            if resp.status_code >= 400:
                logger.warning("firecrawl HTTP %d for %s", resp.status_code, url[:100])
                return None
            break

    try:
        body = resp.json()
    except ValueError:
        logger.warning("firecrawl returned non-JSON for %s", url[:100])
        return None

    if not body.get("success", True):
        logger.warning("firecrawl unsuccessful for %s: %s", url[:100], body.get("error"))
        return None
    markdown = (body.get("data") or {}).get("markdown") or ""
    return markdown or None


# ─── Abstract extraction ─────────────────────────────────────────────────────

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s*(.+?)\s*#*\s*$")
# "Abstract", "**Abstract**", "Abstract:" — used both as a heading and as a bare
# label line on some patent-office mirrors.
_ABSTRACT_LABEL_RE = re.compile(r"^\**\s*abstract\s*:?\s*\**$", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_BLANKS_RE = re.compile(r"\n{3,}")

# ─── Markdown → readable prose ───────────────────────────────────────────────
#
# Firecrawl's markdown is faithful to the page but full of syntax a reader
# shouldn't see: patent office numerals arrive bolded (`**314**`), every literal
# bracket is backslash-escaped (`\[0038\]`, `1\.`), subscripts survive as raw
# HTML, and each paragraph number sits on its own bullet line above the
# paragraph it belongs to. We store PLAIN prose instead — which also keeps Read
# Mode's highlight matching (plain substring search) working.
_MD_ESCAPE_RE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.S)
_UNDER_BOLD_RE = re.compile(r"__(.+?)__", re.S)
_INLINE_TAG_RE = re.compile(r"</?(?:sub|sup|span|b|i|em|strong|br)\b[^>]*>", re.I)
# "[0038]", "- [0038]", "\[0038\]" alone on a line — a paragraph number, not text.
_PARA_NUM_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?\[(\d{3,5})\]\s*$")

# Sections that mark the END of the abstract on a Google Patents page.
_STOP_HEADINGS = (
    "description", "claims", "classifications", "info", "images",
    "similar documents", "citations", "legal events", "priority",
    "patent citations", "cited by", "families citing",
)

# An abstract shorter than this is a parse artefact (a stray label, a nav crumb);
# longer than this and we almost certainly swallowed the description instead.
_MIN_ABSTRACT_CHARS = 40
_MAX_ABSTRACT_CHARS = 20000


def _is_stop_label(line: str) -> bool:
    """True for a bare section label that ends the abstract — "**Description**",
    "Claims:", "CLASSIFICATIONS". Only short label-shaped lines qualify, so a
    sentence beginning with "Description of..." isn't mistaken for one."""
    bare = line.strip().strip("*_#").strip().rstrip(":").strip().lower()
    if not bare or len(bare) > 40:
        return False
    return any(bare.startswith(s) for s in _STOP_HEADINGS)


def _find_abstract_start(lines: list[str]) -> tuple[int | None, int]:
    """Locate where the abstract body begins → (first body line, heading level).

    Two passes, and the order matters. A real Google Patents page opens with a
    search form whose filter menu contains a bare "Abstract" line long before the
    actual `### Abstract` heading — taking the first match found would capture the
    menu. So headings win outright, and the bare-label form is only a fallback for
    pages (patent-office mirrors) that have no heading levels at all.
    """
    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if m and m.group(2).strip().lower().lstrip("*").strip().startswith("abstract"):
            return i + 1, len(m.group(1))
    for i, line in enumerate(lines):
        if _ABSTRACT_LABEL_RE.match(line.strip()):
            return i + 1, 0
    return None, 0


def _looks_like_prose(text: str) -> bool:
    """Reject menu/nav captures. An abstract is sentences; a filter menu is a
    stack of short labels with no sentence in it."""
    if "." not in text:
        return False
    filled = [ln.strip() for ln in text.split("\n") if ln.strip()]
    return bool(filled) and max(len(ln) for ln in filled) >= 60


def _clean(text: str) -> str:
    """Markdown → readable plain prose.

    Order matters: unescape before matching paragraph-number lines, because they
    arrive as ``\\[0038\\]``. Paragraph numbers are folded onto the front of the
    paragraph they label ("[0038] An error function…") so a reader — and Read
    Mode, which renders them in the margin — sees one block per paragraph
    instead of a number stranded on its own line.
    """
    text = _MD_LINK_RE.sub(r"\1", text)          # [label](url) / ![](img) → label
    text = _INLINE_TAG_RE.sub("", text)          # <sub>i</sub> → i
    text = _MD_ESCAPE_RE.sub(r"\1", text)        # \[0038\] → [0038], 1\. → 1.
    text = _BOLD_RE.sub(r"\1", text)             # **314** → 314
    text = _UNDER_BOLD_RE.sub(r"\1", text)

    out: list[str] = []
    pending: str | None = None                   # paragraph number awaiting its text
    for line in text.split("\n"):
        m = _PARA_NUM_LINE_RE.match(line)
        if m:
            pending = m.group(1)
            continue
        if pending and line.strip():
            out.append(f"[{pending}] {line.lstrip()}")
            pending = None
        else:
            out.append(line)

    text = _BLANKS_RE.sub("\n\n", "\n".join(out))
    # Trailing spaces left by removed markers make paragraphs look ragged in a
    # <pre>-ish reader; strip per line, then collapse the blank runs again.
    text = "\n".join(ln.rstrip() for ln in text.split("\n"))
    return _BLANKS_RE.sub("\n\n", text).strip()


def extract_abstract(markdown: str) -> str | None:
    """Cut the Abstract section out of a scraped patent page.

    Returns None when no plausible abstract is found — the caller then keeps the
    snippet it already had rather than storing page furniture. Never truncates a
    real abstract: an over-long capture is treated as a failed parse, not trimmed.
    """
    if not markdown:
        return None

    lines = markdown.split("\n")
    start, heading_level = _find_abstract_start(lines)
    if start is None:
        return None

    body: list[str] = []
    for line in lines[start:]:
        m = _HEADING_RE.match(line)
        if m:
            title = m.group(2).strip().lower()
            # Any same-or-higher-level heading ends the section; deeper headings
            # (rare inside an abstract) only end it when they name a known
            # following section.
            if heading_level == 0 or len(m.group(1)) <= heading_level:
                break
            if any(title.startswith(s) for s in _STOP_HEADINGS):
                break
        elif _is_stop_label(line) and body:
            # Bold/plain label form ("**Description**") — no # to key off, so the
            # section name itself is the terminator.
            break
        elif _ABSTRACT_LABEL_RE.match(line.strip()) and body:
            break
        body.append(line)

    text = _clean("\n".join(body))
    if len(text) < _MIN_ABSTRACT_CHARS or len(text) > _MAX_ABSTRACT_CHARS:
        logger.debug("abstract extraction rejected (%d chars)", len(text))
        return None
    if not _looks_like_prose(text):
        logger.debug("abstract extraction rejected (not prose): %r", text[:80])
        return None
    return text


# ─── Full document extraction ────────────────────────────────────────────────
#
# The scrape already downloads the WHOLE page for its one credit — on a typical
# Google Patents page that's ~37k chars, of which the abstract is ~700. Keeping
# only the abstract throws away the Description and Claims (i.e. the patent) and
# guarantees we'd have to pay a second credit to read it later: Firecrawl bills
# cached hits too ("Cached results still cost 1 credit per page"). So we extract
# the reading sections in the same pass and store them.

# Sections worth keeping, in reading order. Everything else on the page is
# furniture — classifications, landscapes, image strips, citation tables.
_DOC_SECTIONS = ("abstract", "description", "claims")


def _iter_sections(markdown: str):
    """Yield (heading title, body text) for every markdown heading, in order.

    Heading-based by design: the search form Google renders above the document
    has no headings, so iterating this way skips the whole filter menu.
    """
    lines = markdown.split("\n")
    current: str | None = None
    body: list[str] = []
    for line in lines:
        m = _HEADING_RE.match(line)
        if m:
            if current is not None:
                yield current, "\n".join(body)
            current, body = m.group(2).strip(), []
        elif current is not None:
            body.append(line)
    if current is not None:
        yield current, "\n".join(body)


def _section_name(title: str) -> str | None:
    """Normalise a real heading to one of _DOC_SECTIONS.

    Real headings are noisy — "Abstract     translated from", "Claims (20)
    Hide Dependent   translated from" — so match on the leading word.
    """
    key = title.strip().lower().lstrip("*#").strip()
    for name in _DOC_SECTIONS:
        if key.startswith(name):
            return name.capitalize()
    return None


def extract_document(markdown: str) -> dict | None:
    """Split a scraped patent page into its readable sections.

    Returns ``{"abstract": str|None, "sections": [{"name", "text"}], "full_text": str}``
    or None when the page yielded nothing readable. The abstract comes from
    ``extract_abstract`` (with its nav/prose guards) so the stored abstract is
    exactly what the model already gets today.
    """
    if not markdown:
        return None

    abstract = extract_abstract(markdown)

    seen: dict[str, list[str]] = {}
    for title, body in _iter_sections(markdown):
        name = _section_name(title)
        if not name:
            continue
        text = _clean(body)
        if len(text) < _MIN_ABSTRACT_CHARS or not _looks_like_prose(text):
            continue
        # A page can repeat a heading (e.g. the translated + original Claims);
        # keep the longest body per section rather than concatenating duplicates.
        if name not in seen or len(text) > len(seen[name][0]):
            seen[name] = [text]

    if abstract and "Abstract" not in seen:
        seen["Abstract"] = [abstract]

    sections = [
        {"name": name.capitalize(), "text": seen[name.capitalize()][0]}
        for name in _DOC_SECTIONS
        if name.capitalize() in seen
    ]
    if not sections:
        return None

    full_text = "\n\n".join(f"## {s['name']}\n\n{s['text']}" for s in sections)
    return {"abstract": abstract, "sections": sections, "full_text": full_text}


async def fetch_patent_abstract(url: str, *, client: httpx.AsyncClient | None = None) -> str | None:
    """Scrape a patent page and return its full abstract (None if unavailable)."""
    doc = await fetch_patent_document(url, client=client)
    return doc.get("abstract") if doc else None


async def fetch_patent_document(url: str, *, client: httpx.AsyncClient | None = None) -> dict | None:
    """Scrape a patent page → its abstract AND readable sections, in ONE credit."""
    markdown = await scrape_markdown(url, client=client)
    if not markdown:
        return None
    return extract_document(markdown)


async def fetch_patent_documents(urls: list[str]) -> dict[str, dict | None]:
    """Scrape many patent pages concurrently → {url: document or None}.

    Concurrency is capped by ``firecrawl_max_concurrency``; one shared HTTP client
    keeps connections warm across the batch. FirecrawlUnavailable from any URL
    propagates — the whole batch is doomed once the account is.
    """
    urls = [u for u in dict.fromkeys(urls) if u]
    if not urls:
        return {}
    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(
            *(fetch_patent_document(u, client=client) for u in urls),
            return_exceptions=True,
        )
    out: dict[str, dict | None] = {}
    for url, res in zip(urls, results):
        if isinstance(res, (FirecrawlUnavailable, asyncio.CancelledError)):
            raise res  # account-level failure, or the user stopped the run
        if isinstance(res, BaseException):
            logger.warning("patent scrape failed for %s: %r", url[:100], res)
            out[url] = None
        else:
            out[url] = res
    return out


async def fetch_patent_abstracts(urls: list[str]) -> dict[str, str | None]:
    """Abstract-only view of :func:`fetch_patent_documents` (same single credit)."""
    docs = await fetch_patent_documents(urls)
    return {u: (d.get("abstract") if d else None) for u, d in docs.items()}
