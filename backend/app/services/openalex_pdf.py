"""OpenAlex full-text PDF helpers — availability lookup + authenticated download.

OpenAlex serves its OWN cached PDF copy (content.openalex.org), so a work's
``has_content.pdf`` flag is equivalent to "the download will succeed" — unlike the
original publisher URLs Semantic Scholar exposes, which often redirect to login
walls or HTML landing pages. That equivalence is why PDF availability + download
move to OpenAlex.

Two cost/security facts drive the design:
- The content endpoint REQUIRES the api key (401 without) and bills ~$0.01 per
  download → downloads stay server-side and user-initiated; the key never reaches
  the browser.
- The /works metadata API (availability) is FREE → batch availability checks are
  cheap.
"""
from __future__ import annotations

import asyncio
import re
import time
import logging

import httpx

from app.config import settings

logger = logging.getLogger("openalex_pdf")

_WORKS_URL = "https://api.openalex.org/works"
_CONTENT_PREFIX = "https://content.openalex.org/works/"
_MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB — matches the manual-upload cap.
_DOI_BATCH = 50                    # OpenAlex OR-filter cap per request.

# Light client-side throttle. OpenAlex's authenticated pool allows ~10 req/s;
# staying well under keeps us polite across concurrent users.
_MIN_GAP = 0.12
_last_request = 0.0
_throttle_lock = asyncio.Lock()


async def _throttle() -> None:
    global _last_request
    async with _throttle_lock:
        wait = _last_request + _MIN_GAP - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_request = time.monotonic()


def _clean_doi(doi: str | None) -> str | None:
    """Normalise a DOI to its bare lowercase form (no scheme / doi: prefix)."""
    if not (doi and doi.strip()):
        return None
    d = doi.strip().lower()
    for pre in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(pre):
            d = d[len(pre):]
            break
    return d or None


def is_openalex_content_url(url: str | None) -> bool:
    return bool(url) and url.startswith(_CONTENT_PREFIX)


def _norm_title(t: str | None) -> str:
    """Lowercase, collapse all non-alphanumerics to single spaces — for comparing
    a stored title against an OpenAlex search hit without punctuation noise."""
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def _params(extra: dict) -> dict:
    p = dict(extra)
    if settings.openalex_api_key:
        p["api_key"] = settings.openalex_api_key
    return p


def _pdf_url_if_available(work: dict) -> str | None:
    """The OpenAlex content PDF URL for a work, but only when a cached PDF exists."""
    if (work.get("has_content") or {}).get("pdf"):
        return (work.get("content_urls") or {}).get("pdf") or None
    return None


async def _get_json(url: str, params: dict) -> dict | None:
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await _throttle()
            resp = await client.get(url, params=params)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        logger.error("[openalex] GET %s failed: %s", url, e)
        return None


async def batch_pdf_urls_by_doi(dois: list[str]) -> dict[str, str | None]:
    """Map each (cleaned) DOI → OpenAlex content PDF URL, or None when no cached
    PDF exists. Free metadata call, chunked at OpenAlex's 50-per-OR-filter limit.
    """
    out: dict[str, str | None] = {}
    cleaned: list[str] = []
    for raw in dois:
        c = _clean_doi(raw)
        if c and c not in out:
            out[c] = None
            cleaned.append(c)

    for i in range(0, len(cleaned), _DOI_BATCH):
        chunk = cleaned[i : i + _DOI_BATCH]
        data = await _get_json(
            _WORKS_URL,
            _params({
                "filter": "doi:" + "|".join(chunk),
                "select": "doi,has_content,content_urls",
                "per_page": _DOI_BATCH,
            }),
        )
        for w in (data or {}).get("results", []):
            wd = _clean_doi(w.get("doi"))
            if wd in out:
                out[wd] = _pdf_url_if_available(w)
    return out


async def resolve_pdf_url(doi: str | None, title: str | None) -> str | None:
    """Resolve a single paper's OpenAlex content PDF URL.

    DOI lookup first (exact); if that has no cached PDF and a title is given, fall
    back to the closest title match. Returns the content URL only when OpenAlex
    actually has a PDF, else None.
    """
    c = _clean_doi(doi)
    if c:
        data = await _get_json(f"{_WORKS_URL}/doi:{c}", _params({"select": "has_content,content_urls"}))
        if data:
            url = _pdf_url_if_available(data)
            if url:
                return url

    if title and title.strip():
        # Verify the title actually matches — OpenAlex's top relevance hit is often
        # a *different* paper, so per_page=1 would resolve the wrong work. Scan the
        # top few and require a real title match (exact, or one a prefix of the
        # other to tolerate truncation/subtitles).
        norm_q = _norm_title(title)
        data = await _get_json(
            _WORKS_URL,
            _params({
                "search": title.strip(),
                "per_page": 5,
                "select": "display_name,has_content,content_urls",
            }),
        )
        for w in (data or {}).get("results") or []:
            nt = _norm_title(w.get("display_name"))
            if nt and norm_q and (nt == norm_q or nt.startswith(norm_q) or norm_q.startswith(nt)):
                return _pdf_url_if_available(w)

    return None


async def download_pdf(content_url: str) -> bytes | None:
    """Download a cached PDF from content.openalex.org with the server-side api
    key. Returns bytes only when the response is a real PDF; None on any failure
    (missing key / 401 / 404 / non-PDF / oversize).
    """
    if not settings.openalex_api_key:
        logger.error("[openalex] OPENALEX_API_KEY not configured; cannot download PDFs")
        return None
    try:
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            await _throttle()
            resp = await client.get(content_url, params={"api_key": settings.openalex_api_key})
            resp.raise_for_status()
            body = resp.content
            ctype = resp.headers.get("content-type", "").lower()
            if "application/pdf" not in ctype and body[:5] != b"%PDF-":
                logger.info("[openalex] non-PDF response (%s) from %s", ctype, content_url[:90])
                return None
            if len(body) > _MAX_PDF_BYTES:
                logger.info("[openalex] PDF exceeds %d-byte cap: %s", _MAX_PDF_BYTES, content_url[:90])
                return None
            return body
    except Exception as e:
        logger.error("[openalex] download failed for %s: %s", content_url[:90], e)
        return None
