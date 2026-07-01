"""arXiv PDF fallback — title search + download, for when OpenAlex has no cached PDF.

Used when ``openalex_pdf.resolve_pdf_url`` returns None. Hits the arXiv export API
(HTTPS is required — plain http returns empty) by title, verifies the returned title
actually matches so we don't grab a wrong paper, and returns the arXiv PDF URL.
Download is a plain GET (no api key), validated as a real PDF.

No new dependency: the raw export API via ``httpx`` + stdlib ``xml.etree`` matches how
the codebase already calls Semantic Scholar / OpenAlex.
"""
from __future__ import annotations

import asyncio
import re
import time
import logging
import xml.etree.ElementTree as ET

import httpx

logger = logging.getLogger("arxiv_pdf")

_QUERY_URL = "https://export.arxiv.org/api/query"
_MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB — matches the manual-upload cap.
_ATOM = "{http://www.w3.org/2005/Atom}"
_UA = "academic-os/1.0 (research PDF fetch; mailto:support@academic-os.example)"

# arXiv asks for <= 1 request / 3s. Process-wide min-gap throttle (only waits when
# a prior arXiv call happened within the window — a single lookup rarely blocks).
_MIN_GAP = 3.0
_last_request = 0.0
_throttle_lock = asyncio.Lock()


async def _throttle() -> None:
    global _last_request
    async with _throttle_lock:
        wait = _last_request + _MIN_GAP - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_request = time.monotonic()


def _norm_title(t: str | None) -> str:
    """Lowercase, collapse non-alphanumerics — for comparing titles without noise."""
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def is_arxiv_pdf_url(url: str | None) -> bool:
    return bool(url) and "arxiv.org/pdf/" in url


async def resolve_arxiv_pdf(title: str | None) -> str | None:
    """Find an arXiv PDF URL by title. Returns the URL only when a returned entry's
    title actually matches (exact / prefix, punctuation-insensitive), else None.
    """
    if not (title and title.strip()):
        return None
    norm_q = _norm_title(title)
    if not norm_q:
        return None

    # Phrase-search the title with punctuation stripped (arXiv tokenizes on it too),
    # then verify the match ourselves from the top few results.
    cleaned = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", title)).strip()
    params = {"search_query": f'ti:"{cleaned}"', "max_results": 5}

    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            await _throttle()
            resp = await client.get(_QUERY_URL, params=params, headers={"User-Agent": _UA})
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
    except Exception as e:
        logger.error("[arxiv] query failed for %r: %s", (title or "")[:80], e)
        return None

    for entry in root.findall(f"{_ATOM}entry"):
        et_title = entry.find(f"{_ATOM}title")
        nt = _norm_title(et_title.text if et_title is not None else "")
        if not nt or not (nt == norm_q or nt.startswith(norm_q) or norm_q.startswith(nt)):
            continue
        for link in entry.findall(f"{_ATOM}link"):
            href = link.get("href")
            if link.get("title") == "pdf" and href:
                if href.startswith("http://"):
                    href = "https://" + href[len("http://"):]
                return href
    return None


async def download_arxiv_pdf(url: str, *, follow_redirects: bool = True) -> bytes | None:
    """Download an arXiv (or other direct) PDF — plain GET, no api key. Returns bytes
    only when the response is a real PDF (content-type or %PDF- magic; 50 MB cap).

    ``follow_redirects=False`` is used for user-supplied URLs so a redirect can't be
    used to reach an internal host after the SSRF host check.
    """
    try:
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=follow_redirects) as client:
            await _throttle()
            resp = await client.get(url, headers={"User-Agent": _UA})
            resp.raise_for_status()
            body = resp.content
            ctype = resp.headers.get("content-type", "").lower()
            if "application/pdf" not in ctype and body[:5] != b"%PDF-":
                logger.info("[arxiv] non-PDF response (%s) from %s", ctype, url[:90])
                return None
            if len(body) > _MAX_PDF_BYTES:
                logger.info("[arxiv] PDF exceeds %d-byte cap: %s", _MAX_PDF_BYTES, url[:90])
                return None
            return body
    except Exception as e:
        logger.error("[arxiv] download failed for %s: %s", url[:90], e)
        return None
