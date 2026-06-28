"""Shared paper search utilities — Google Scholar (SerpAPI) + Semantic Scholar abstract enrichment.

Used by both the review pipeline (benchmark_fetch.py) and the editor chat agent (tool_agent.py).
"""
from __future__ import annotations

import asyncio
import re
import time
import logging
from contextvars import ContextVar

import httpx

from app.config import settings

logger = logging.getLogger("paper_search")

# ContextVar — each async task gets its own logger (safe for concurrent users)
_tool_logger_ctx: ContextVar = ContextVar("paper_search_tool_logger", default=None)


def set_tool_logger(tlog):
    _tool_logger_ctx.set(tlog)


# Process-wide Semantic Scholar rate gate. SS allows 1 req/sec per API key,
# cumulative across every endpoint. Every coroutine that hits api.semanticscholar.org
# must `await _ss_throttle()` before its GET — that serialises all SS traffic in
# this process. Multi-worker / multi-replica deploys still need a Redis token
# bucket to be strictly under the account-wide 1 RPS.
_SS_MIN_GAP = 1.1
_ss_last_request_time = 0.0
_ss_throttle_lock = asyncio.Lock()


async def _ss_throttle() -> None:
    global _ss_last_request_time
    async with _ss_throttle_lock:
        wait = _ss_last_request_time + _SS_MIN_GAP - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _ss_last_request_time = time.monotonic()


async def search_semantic_scholar_bulk(
    query: str,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    sort: str = "relevance",
    open_access_only: bool = False,
    limit: int = 50,
    offset: int = 0,
    fields_of_study: str | None = "Computer Science",
) -> list[dict]:
    """Search Semantic Scholar for papers. Returns up to 100 results with abstracts included.

    Args:
        query: Keyword search query.
        venue: Conference/journal filter — exact SS name e.g. "NeurIPS", "ICML", "ICLR", "AAAI", "CCS", "CVPR".
        min_year: Only papers published this year or later.
        max_year: Only papers published this year or earlier.
        sort: "relevance" (default) or "citations" (most-cited first).
        open_access_only: If True, only return papers with a freely available PDF.
        limit: Number of results (max 100).
        offset: Pagination offset (0 = first batch, 50 = second batch).
        fields_of_study: Comma-separated SS fields-of-study filter. Defaults to
            "Computer Science" (the agent's gather behaviour). Pass None to search
            across every discipline — used by the manual Search tab.
    """
    params: dict = {
        "query": query,
        "fields": _SS_SEARCH_FIELDS,
        "limit": min(limit, 100),
        "offset": offset,
    }
    if fields_of_study:
        params["fieldsOfStudy"] = fields_of_study
    if venue:
        params["venue"] = venue
    if min_year or max_year:
        lo = str(min_year) if min_year else ""
        hi = str(max_year) if max_year else ""
        params["year"] = f"{lo}-{hi}"
    if sort == "citations":
        params["sort"] = "citationCount"
    if open_access_only:
        params["openAccessPdf"] = ""

    headers: dict[str, str] = {"User-Agent": "academic-os/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await _ss_throttle()
            resp = await client.get(_SS_SEARCH_URL, params=params, headers=headers)
            if resp.status_code == 429:
                logger.warning("[SS-search] Rate limited, retrying in 2s")
                await asyncio.sleep(2)
                await _ss_throttle()
                resp = await client.get(_SS_SEARCH_URL, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.error("[SS-search] Request failed: %s", e)
        return []

    papers = []
    for item in data.get("data", []):
        authors = ", ".join(
            a.get("name", "") for a in (item.get("authors") or [])[:6]
        )
        ext = item.get("externalIds") or {}
        doi = ext.get("DOI") or ext.get("doi") or ""
        pdf_info = item.get("openAccessPdf") or {}
        pdf_url = pdf_info.get("url") or ""
        link = pdf_url or (f"https://doi.org/{doi}" if doi else "")
        papers.append({
            "title": item.get("title") or "",
            "authors": authors,
            "year": item.get("year") or 0,
            "venue": item.get("venue") or "",
            "citations": item.get("citationCount") or 0,
            "abstract": item.get("abstract") or "",
            "doi": doi,
            "link": link,
            "snippet": "",
        })

    logger.info("[SS-search] '%s' (venue=%s) → %d results", query[:60], venue, len(papers))
    return papers


_SERP_URL = "https://serpapi.com/search.json"
_SS_SEARCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
_SS_MATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search/match"
_SS_FIELDS = "abstract,url,externalIds,title,venue"
_SS_SEARCH_FIELDS = "title,authors,year,venue,citationCount,abstract,externalIds,openAccessPdf"
_OA_WORKS_URL = "https://api.openalex.org/works"

# ─── Rich UI search (manual "Search" tab) ────────────────────────────────────
# Returns full result cards (tldr, fields of study, dates, influence, PDF) plus
# the corpus total and a pagination cursor. Kept separate from
# search_semantic_scholar_bulk so the agent/benchmark paths are untouched.

_SS_UI_FIELDS = (
    "title,authors,year,publicationDate,venue,citationCount,influentialCitationCount,"
    "fieldsOfStudy,tldr,abstract,externalIds,openAccessPdf"
)
# Non-relevance sorts rank WITHIN the top-N relevance matches. The /paper/search
# relevance endpoint ignores `sort` (verified empirically), and the bulk endpoint
# that does sort returns up to 1000/call with no limit — too heavy for a paged
# UI. Ranking the top-100 relevance hits gives "most cited/recent/influential on
# this topic", which is what the user wants, in a single API call.
_SS_SORT_POOL = 100


async def _ss_get(url: str, params: dict, headers: dict) -> dict:
    """One throttled SS GET with a single 429 retry. Returns {} on failure."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await _ss_throttle()
            resp = await client.get(url, params=params, headers=headers)
            if resp.status_code == 429:
                logger.warning("[SS-ui] Rate limited, retrying in 2s")
                await asyncio.sleep(2)
                await _ss_throttle()
                resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        logger.error("[SS-ui] Request failed: %s", e)
        return {}


def _source_label(ext: dict, pdf_url: str) -> str:
    """Short provenance label shown on each card (arXiv / IEEE / Publisher …)."""
    if ext.get("ArXiv"):
        return "arXiv"
    if ext.get("ACL"):
        return "ACL"
    if ext.get("PubMedCentral") or ext.get("PMID"):
        return "PubMed"
    u = (pdf_url or "").lower()
    if "ieee" in u:
        return "IEEE"
    if "springer" in u:
        return "Springer Nature"
    if "arxiv" in u:
        return "arXiv"
    if "aclanthology" in u or "aclweb" in u:
        return "ACL"
    if pdf_url:
        return "PDF"
    if ext.get("DOI") or ext.get("doi"):
        return "Publisher"
    return ""


def _map_ui_paper(item: dict) -> dict:
    ext = item.get("externalIds") or {}
    pdf = item.get("openAccessPdf") or {}
    pdf_url = pdf.get("url") or ""
    doi = ext.get("DOI") or ext.get("doi") or ""
    paper_id = item.get("paperId") or ""
    ss_url = f"https://www.semanticscholar.org/paper/{paper_id}" if paper_id else ""
    link = ss_url or pdf_url or (f"https://doi.org/{doi}" if doi else "")
    return {
        "paperId": paper_id,
        "title": item.get("title") or "",
        "authors": [
            {"name": a.get("name", ""), "authorId": a.get("authorId")}
            for a in (item.get("authors") or [])
        ],
        "year": item.get("year"),
        "publicationDate": item.get("publicationDate"),
        "venue": item.get("venue") or "",
        "citations": item.get("citationCount") or 0,
        "influentialCitations": item.get("influentialCitationCount") or 0,
        "fieldsOfStudy": item.get("fieldsOfStudy") or [],
        "tldr": (item.get("tldr") or {}).get("text") or "",
        "abstract": item.get("abstract") or "",
        "doi": doi,
        "url": link,
        "pdfUrl": pdf_url,
        "hasPdf": bool(pdf_url),
        "source": _source_label(ext, pdf_url),
    }


async def search_semantic_scholar_ui(
    query: str,
    *,
    sort: str = "relevance",
    cursor: str | None = None,
    page_size: int = 10,
    min_year: int | None = None,
    max_year: int | None = None,
    has_pdf: bool = False,
    fields_of_study: str | None = None,
    venue: str | None = None,
    author: str | None = None,
) -> dict:
    """Search Semantic Scholar for the manual Search tab.

    Returns ``{total, results, next_cursor, pool_capped}``.

    - ``sort="relevance"`` paginates natively via the opaque ``off:<n>`` cursor.
    - ``sort`` in {citations, recency, influential} ranks the top ``_SS_SORT_POOL``
      relevance matches in Python and paginates within them (``pool:<n>`` cursor);
      ``pool_capped`` is True so the UI can note the depth limit.
    """
    q = (query or "").strip()
    if author and author.strip():
        # /paper/search has no author facet; fold the name into the query so
        # results lean toward that author.
        q = f"{q} {author.strip()}".strip()
    if not q:
        return {"total": 0, "results": [], "next_cursor": None, "pool_capped": False}

    headers: dict[str, str] = {"User-Agent": "academic-os/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    params: dict = {"query": q, "fields": _SS_UI_FIELDS}
    if fields_of_study:
        params["fieldsOfStudy"] = fields_of_study
    if venue:
        params["venue"] = venue
    if has_pdf:
        params["openAccessPdf"] = ""
    if min_year or max_year:
        params["year"] = f"{min_year or ''}-{max_year or ''}"

    sorted_mode = sort in ("citations", "recency", "influential")

    if sorted_mode:
        params["offset"] = 0
        params["limit"] = _SS_SORT_POOL
    else:
        offset = 0
        if cursor and cursor.startswith("off:"):
            try:
                offset = max(0, int(cursor[4:]))
            except ValueError:
                offset = 0
        params["offset"] = offset
        params["limit"] = min(max(page_size, 1), 100)

    data = await _ss_get(_SS_SEARCH_URL, params, headers)
    items = data.get("data") or []
    total = data.get("total") or 0
    results = [_map_ui_paper(it) for it in items]

    if sorted_mode:
        if sort == "recency":
            results.sort(
                key=lambda r: r.get("publicationDate")
                or (f"{r['year']}-01-01" if r.get("year") else ""),
                reverse=True,
            )
        elif sort == "influential":
            results.sort(key=lambda r: r["influentialCitations"], reverse=True)
        else:  # citations
            results.sort(key=lambda r: r["citations"], reverse=True)

        start = 0
        if cursor and cursor.startswith("pool:"):
            try:
                start = max(0, int(cursor[5:]))
            except ValueError:
                start = 0
        page = results[start : start + page_size]
        nxt = start + page_size
        next_cursor = f"pool:{nxt}" if nxt < len(results) else None
        return {"total": total, "results": page, "next_cursor": next_cursor, "pool_capped": True}

    nxt = data.get("next")
    next_cursor = f"off:{nxt}" if nxt is not None else None
    return {"total": total, "results": results, "next_cursor": next_cursor, "pool_capped": False}


# ─── Open-access PDF fetch (one-click "Get PDF") ─────────────────────────────

_SS_PAPER_URL = "https://api.semanticscholar.org/graph/v1/paper/"
_MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB — matches the manual-upload cap.


_SS_BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
_ARXIV_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([0-9]+\.[0-9]+)", re.IGNORECASE)


def ss_id_for_paper(doi: str | None, link: str | None) -> str | None:
    """Build a Semantic Scholar batch ID from a paper's identifiers.

    Returns ``DOI:<doi>`` or ``ARXIV:<id>`` when resolvable, else None (the paper
    can't be looked up by ID — e.g. agent-generated rows with neither). Title
    matching is deliberately not used here: it's per-paper (rate-limited) and
    fuzzy-matches the wrong paper for non-existent titles.
    """
    if doi and doi.strip():
        d = doi.strip().replace("https://doi.org/", "").replace("http://doi.org/", "")
        return f"DOI:{d}"
    if link:
        m = _ARXIV_RE.search(link)
        if m:
            return f"ARXIV:{m.group(1)}"
    return None


async def batch_open_access_pdf(ids: list[str]) -> dict[str, str | None]:
    """Look up open-access PDF URLs for many papers via /paper/batch.

    Chunks at the 500-id API limit, one throttled call per chunk. Returns
    ``{input_id: pdf_url_or_None}`` — None for papers SS can't find or that have
    no open-access PDF. This is how availability is resolved ahead of time, so the
    per-click fetch never has to call Semantic Scholar.
    """
    if not ids:
        return {}
    headers: dict[str, str] = {"User-Agent": "academic-os/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    out: dict[str, str | None] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                await _ss_throttle()
                resp = await client.post(
                    _SS_BATCH_URL,
                    params={"fields": "externalIds,openAccessPdf"},
                    json={"ids": chunk},
                    headers=headers,
                )
                if resp.status_code == 429:
                    logger.warning("[SS-batch] Rate limited, retrying in 2s")
                    await asyncio.sleep(2)
                    await _ss_throttle()
                    resp = await client.post(
                        _SS_BATCH_URL,
                        params={"fields": "externalIds,openAccessPdf"},
                        json={"ids": chunk},
                        headers=headers,
                    )
                resp.raise_for_status()
                rows = resp.json()
        except Exception as e:
            logger.error("[SS-batch] Request failed: %s", e)
            rows = []
        # /paper/batch returns a list aligned to the input ids (null for misses).
        for cid, row in zip(chunk, rows or []):
            out[cid] = ((row or {}).get("openAccessPdf") or {}).get("url") or None
    return out


async def resolve_open_access_pdf(doi: str | None) -> str | None:
    """Resolve a single paper's open-access PDF URL by DOI (exact lookup).

    A per-click fallback for the fetch endpoint when a paper somehow lacks a
    stored ``pdf_url`` but has a DOI. Returns the direct PDF URL or None. Title
    matching is intentionally omitted — see ``ss_id_for_paper``.
    """
    if not (doi and doi.strip()):
        return None
    headers: dict[str, str] = {"User-Agent": "academic-os/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key
    data = await _ss_get(f"{_SS_PAPER_URL}DOI:{doi.strip()}", {"fields": "openAccessPdf"}, headers)
    return (data.get("openAccessPdf") or {}).get("url") if data else None


async def download_pdf_bytes(url: str) -> bytes | None:
    """Download an open-access PDF, following redirects.

    The URL points at the publisher/repository host (arXiv, PMC, ACL, …), so it
    may redirect or serve an HTML landing/login page instead of a raw PDF. Returns
    bytes only when the response really is a PDF (content-type or %PDF- magic), and
    None otherwise (caller turns that into a clear error).
    """
    headers = {"User-Agent": "Mozilla/5.0 (compatible; academic-os/1.0; +https://www.semanticscholar.org)"}
    try:
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            body = resp.content
            ctype = resp.headers.get("content-type", "").lower()
            if "application/pdf" not in ctype and body[:5] != b"%PDF-":
                logger.info("[pdf-fetch] non-PDF response (%s) from %s", ctype, url[:90])
                return None
            if len(body) > _MAX_PDF_BYTES:
                logger.info("[pdf-fetch] PDF exceeds %d-byte cap: %s", _MAX_PDF_BYTES, url[:90])
                return None
            return body
    except Exception as e:
        logger.error("[pdf-fetch] download failed for %s: %s", url[:90], e)
        return None


def search_google_scholar(
    query: str,
    num: int = 10,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    start: int = 0,
) -> list[dict]:
    """Search Google Scholar via SerpAPI. Returns list of paper dicts."""
    if not settings.scholar_serp_api_key:
        logger.warning("No SCHOLAR_SERP_API_KEY set — skipping Google Scholar")
        return []

    if venue:
        query = f'{query} source:"{venue}"'

    logger.info("Google Scholar search: '%s' (max %d)", query[:80], num)
    if (_tl := _tool_logger_ctx.get()):
        _tl.log_search_start(query, venue, num)
    t0 = time.monotonic()

    params: dict = {
        "engine": "google_scholar",
        "q": query,
        "hl": "en",
        "num": min(num, 20),
        "api_key": settings.scholar_serp_api_key,
    }
    if min_year:
        params["as_ylo"] = min_year
    if max_year:
        params["as_yhi"] = max_year
    if start:
        params["start"] = start

    try:
        resp = httpx.get(_SERP_URL, params=params, timeout=30.0)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.TimeoutException, httpx.HTTPStatusError) as e:
        logger.error("Google Scholar request failed: %s", e)
        return []

    elapsed = time.monotonic() - t0
    organic = data.get("organic_results", [])
    logger.info("Google Scholar: %d results in %.1fs", len(organic), elapsed)

    papers = []
    for item in organic:
        pub_info = item.get("publication_info", {})
        summary = pub_info.get("summary", "")
        authors_part = summary.split(" - ")[0] if " - " in summary else ""

        year = None
        for part in summary.split(" - "):
            for token in part.replace(",", " ").split():
                if token.isdigit() and 1900 < int(token) <= 2030:
                    year = int(token)
                    break
            if year:
                break

        title = item.get("title", "")
        snippet = item.get("snippet", "")
        cited_by = item.get("inline_links", {}).get("cited_by", {})
        citations = cited_by.get("total", 0) if isinstance(cited_by, dict) else 0
        link = item.get("link", "")

        # Extract venue from summary
        venue_str = ""
        parts = summary.split(" - ")
        if len(parts) >= 2:
            venue_str = parts[-1].strip()

        papers.append({
            "title": title,
            "authors": authors_part,
            "venue": venue_str,
            "year": year or 0,
            "citations": citations,
            "snippet": snippet,
            "link": link,
        })

    if (_tl := _tool_logger_ctx.get()):
        _tl.log_search_results(papers)

    return papers


async def fetch_abstract(title: str) -> dict | None:
    """Look up a paper by title on Semantic Scholar and return abstract + URL."""
    headers: dict[str, str] = {"User-Agent": "academic-os/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    short_title = title[:50]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await _ss_throttle()
            resp = await client.get(
                _SS_MATCH_URL,
                params={"query": title, "fields": _SS_FIELDS},
                headers=headers,
            )
            if resp.status_code == 404:
                logger.info("[SS] 404 not found: '%s'", short_title)
                return None
            if resp.status_code == 429:
                logger.warning("[SS] 429 rate limited: '%s'", short_title)
                return {"_error": "rate_limited", "url": "", "abstract": ""}
            resp.raise_for_status()
            data = resp.json()

        papers = data.get("data", [])
        if not papers:
            logger.info("[SS] No match: '%s'", short_title)
            return None
        paper = papers[0]

        abstract = paper.get("abstract") or ""
        if not abstract:
            logger.info("[SS] Found but NO abstract in database: '%s' (SS title: '%s')", short_title, paper.get("title", "?")[:50])
        else:
            logger.info("[SS] Found with abstract (%d chars): '%s'", len(abstract), short_title)

        result = {
            "abstract": abstract,
            "url": paper.get("url") or "",
            "venue": paper.get("venue") or "",
            "title": paper.get("title") or title,
        }

        ext_ids = paper.get("externalIds") or {}
        if ext_ids.get("DOI"):
            result["doi"] = ext_ids["DOI"]
            result["doi_link"] = f"https://doi.org/{ext_ids['DOI']}"

        return result
    except httpx.TimeoutException:
        logger.warning("[SS] Timeout: '%s'", short_title)
        return None
    except Exception as e:
        logger.warning("[SS] Error for '%s': %s", short_title, e)
        return None


def _reconstruct_abstract(inverted_index: dict) -> str:
    """Reconstruct plain text abstract from OpenAlex's abstract_inverted_index format."""
    if not inverted_index:
        return ""
    word_positions = []
    for word, positions in inverted_index.items():
        for pos in positions:
            word_positions.append((pos, word))
    word_positions.sort()
    return " ".join(word for _, word in word_positions)


async def fetch_abstract_openalex(doi: str | None, title: str = "") -> dict | None:
    """Fallback: look up a paper on OpenAlex by DOI and return abstract."""
    if not doi:
        return None

    short_title = title[:50] or doi[:50]
    # Clean DOI — remove https://doi.org/ prefix if present
    clean_doi = doi.replace("https://doi.org/", "").replace("http://doi.org/", "")

    params: dict = {"select": "id,title,abstract_inverted_index"}
    if settings.openalex_api_key:
        params["api_key"] = settings.openalex_api_key

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{_OA_WORKS_URL}/doi:{clean_doi}",
                params=params,
                headers={"User-Agent": "academic-os/1.0 (mailto:support@sagitra.com)"},
            )
            if resp.status_code in (404, 403):
                logger.info("[OA] Not found: '%s'", short_title)
                return None
            resp.raise_for_status()
            data = resp.json()

        inverted_index = data.get("abstract_inverted_index")
        if not inverted_index:
            logger.info("[OA] Found but NO abstract: '%s'", short_title)
            return None

        abstract = _reconstruct_abstract(inverted_index)
        logger.info("[OA] Found with abstract (%d chars): '%s'", len(abstract), short_title)
        return {"abstract": abstract}
    except httpx.TimeoutException:
        logger.warning("[OA] Timeout: '%s'", short_title)
        return None
    except Exception as e:
        logger.warning("[OA] Error for '%s': %s", short_title, e)
        return None


async def enrich_with_abstracts(papers: list[dict]) -> list[dict]:
    """Enrich papers with abstracts. Cascade: Semantic Scholar → OpenAlex → Google Scholar snippet.

    Serialisation is handled by `_ss_throttle()` inside `fetch_abstract`, so concurrent
    tasks here transparently queue at the SS gate.
    """
    if not papers:
        return papers

    logger.info("Enriching %d papers with abstracts (sequential SS requests)", len(papers))
    if (_tl := _tool_logger_ctx.get()):
        _tl.log_enrich_start(len(papers))

    tasks = [fetch_abstract(p["title"]) for p in papers]
    results = await asyncio.gather(*tasks)

    for paper, result in zip(papers, results):
        enrich_reason = ""
        if result:
            if result.get("_error") == "rate_limited":
                enrich_reason = " [RATE LIMITED by Semantic Scholar]"
            elif result.get("abstract"):
                paper["abstract"] = result["abstract"]
            else:
                enrich_reason = " [SS: abstract NULL]"
            if result.get("doi"):
                paper["doi"] = result["doi"]
            if result.get("doi_link"):
                paper["link"] = result["doi_link"]
            elif result.get("url"):
                paper["link"] = result["url"]
        else:
            enrich_reason = " [Not found in Semantic Scholar]"

        # OpenAlex fallback — try if SS didn't return abstract
        if not paper.get("abstract") and paper.get("link"):
            doi = paper["link"] if "doi.org/" in paper.get("link", "") else None
            oa_result = await fetch_abstract_openalex(doi, paper.get("title", ""))
            if oa_result and oa_result.get("abstract"):
                paper["abstract"] = oa_result["abstract"]
                enrich_reason = " [SS failed → OpenAlex fallback ✓]"
            elif doi:
                enrich_reason += " → [OpenAlex also NULL]"

        if (_tl := _tool_logger_ctx.get()):
            _tl.log_enrich_result(
                paper.get("title", "?") + enrich_reason,
                paper.get("abstract"),
                paper.get("link"),
            )

    enriched = sum(1 for p in papers if p.get("abstract"))
    logger.info("Enriched %d/%d papers with abstracts", enriched, len(papers))
    if (_tl := _tool_logger_ctx.get()):
        _tl.log_enrich_summary(enriched, len(papers))
    return papers
