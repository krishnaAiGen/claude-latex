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


async def _ss_cooldown() -> None:
    """Call on a 429, then retry. Holds back EVERY queued request, not just this one:
    when only the refused caller waited, the rest of a parallel batch kept hitting the
    limit in the meantime, so its retry was usually refused as well.
    """
    global _ss_last_request_time
    async with _ss_throttle_lock:
        _ss_last_request_time = max(_ss_last_request_time, time.monotonic() + 2 - _SS_MIN_GAP)
    await _ss_throttle()


# OpenAlex authenticated pool allows ~10 req/s — a separate, much looser gate than
# Semantic Scholar's 1 RPS. Because it's an independent lock, an OpenAlex search
# runs CONCURRENTLY with an SS search instead of queuing behind the SS throttle —
# that overlap is what lets the compiler's parallel searches actually parallelise.
_OA_MIN_GAP = 0.12
_oa_last_request_time = 0.0
_oa_throttle_lock = asyncio.Lock()


async def _oa_throttle() -> None:
    global _oa_last_request_time
    async with _oa_throttle_lock:
        wait = _oa_last_request_time + _OA_MIN_GAP - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _oa_last_request_time = time.monotonic()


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
                await _ss_cooldown()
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
_OA_SELECT = (
    "id,doi,title,publication_year,cited_by_count,authorships,"
    "primary_location,open_access,abstract_inverted_index"
)


def _oa_clean_doi(doi: str | None) -> str:
    if not doi:
        return ""
    return (doi.replace("https://doi.org/", "").replace("http://doi.org/", "")).strip().lower()


def _oa_map_work(w: dict) -> dict:
    """Map one OpenAlex work → the same paper dict shape SS returns."""
    authors = ", ".join(
        (a.get("author") or {}).get("display_name", "")
        for a in (w.get("authorships") or [])[:6]
    )
    loc = w.get("primary_location") or {}
    venue = ((loc.get("source") or {}).get("display_name")) or ""
    oa = w.get("open_access") or {}
    doi = _oa_clean_doi(w.get("doi"))
    pdf = oa.get("oa_url") or ""
    link = pdf or (f"https://doi.org/{doi}" if doi else "")
    abstract = _reconstruct_abstract(w.get("abstract_inverted_index") or {})
    return {
        "title": w.get("title") or "",
        "authors": authors,
        "year": w.get("publication_year") or 0,
        "venue": venue,
        "citations": w.get("cited_by_count") or 0,
        "abstract": abstract,
        "doi": doi,
        "link": link,
        "snippet": "",
    }


async def search_openalex_bulk(
    query: str,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    sort: str = "relevance",
    open_access_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[dict]:
    """Search OpenAlex — a second source that runs CONCURRENTLY with Semantic
    Scholar (its ~10 RPS gate is independent of the SS 1 RPS lock). Mirrors
    ``search_semantic_scholar_bulk``'s signature and return shape. Never raises —
    returns [] on any failure so a merged search degrades to SS-only.

    Note: ``venue`` is ignored (OpenAlex venue filtering needs source-id lookups,
    not names) — SS handles the exact-venue case; OpenAlex adds breadth.
    """
    filters: list[str] = []
    if min_year:
        filters.append(f"from_publication_date:{int(min_year)}-01-01")
    if max_year:
        filters.append(f"to_publication_date:{int(max_year)}-12-31")
    if open_access_only:
        filters.append("is_oa:true")

    params: dict = {
        "search": query,
        "select": _OA_SELECT,
        "per-page": min(max(limit, 1), 100),
    }
    if filters:
        params["filter"] = ",".join(filters)
    if sort == "citations":
        params["sort"] = "cited_by_count:desc"
    if offset:
        # OpenAlex uses 1-based pages; map an SS-style offset to a page.
        params["page"] = max(1, offset // max(limit, 1) + 1)
    if settings.openalex_api_key:
        params["api_key"] = settings.openalex_api_key

    try:
        await _oa_throttle()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                _OA_WORKS_URL, params=params,
                headers={"User-Agent": "academic-os/1.0 (mailto:support@sagitra.com)"},
            )
            if resp.status_code == 429:
                logger.warning("[OA-search] Rate limited, retrying in 1s")
                await asyncio.sleep(1)
                await _oa_throttle()
                resp = await client.get(
                    _OA_WORKS_URL, params=params,
                    headers={"User-Agent": "academic-os/1.0 (mailto:support@sagitra.com)"},
                )
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.warning("[OA-search] Request failed: %s", e)
        return []

    papers = [_oa_map_work(w) for w in data.get("results", []) if w.get("title")]
    logger.info("[OA-search] '%s' → %d results", query[:60], len(papers))
    return papers


def _norm_title(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").strip().lower())


def _merge_dedup_papers(primary: list[dict], secondary: list[dict]) -> list[dict]:
    """Merge two source result lists, deduping by cleaned DOI then normalized
    title. ``primary`` (Semantic Scholar) wins on collision — its abstracts are
    curated and venue names cleaner; ``secondary`` (OpenAlex) only ADDS papers the
    primary missed. Preserves primary order, then appends secondary-only papers.
    """
    seen_doi: set[str] = set()
    seen_title: set[str] = set()
    out: list[dict] = []
    for p in primary:
        doi = _oa_clean_doi(p.get("doi"))
        if doi:
            seen_doi.add(doi)
        seen_title.add(_norm_title(p.get("title", "")))
        out.append(p)
    for p in secondary:
        doi = _oa_clean_doi(p.get("doi"))
        title = _norm_title(p.get("title", ""))
        if (doi and doi in seen_doi) or (title and title in seen_title):
            continue
        if doi:
            seen_doi.add(doi)
        seen_title.add(title)
        out.append(p)
    return out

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


class SearchUnavailable(Exception):
    """Local edition only: a refused search is not the same as no results."""


async def _ss_get(url: str, params: dict, headers: dict) -> dict:
    """One throttled SS GET with a single 429 retry. Returns {} on failure."""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            await _ss_throttle()
            resp = await client.get(url, params=params, headers=headers)
            if resp.status_code == 429:
                logger.warning("[SS-ui] Rate limited, retrying in 2s")
                await _ss_cooldown()
                resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            return resp.json()
    except Exception as e:
        logger.error("[SS-ui] Request failed: %s", e)
        if settings.local_mode:
            busy = isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429
            raise SearchUnavailable(
                "Semantic Scholar is limiting searches right now. Wait a minute, or add its free API key in Settings."
                if busy else "Semantic Scholar could not be reached. Check your internet connection."
            ) from e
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


def search_patents(
    query: str,
    num: int = 20,
    min_year: int | None = None,
    max_year: int | None = None,
    sort: str = "relevance",
) -> list[dict]:
    """Search Google Patents via SerpAPI. Returns paper-shaped dicts tagged
    ``source="patent"``. Snippet-only (no google_patents_details full-text call) —
    the short snippet becomes the ``abstract``. Patents carry no citation count, so
    ``citations`` is 0; ``authors``=inventor, ``venue``=assignee. Returns [] on any
    failure so a patent search degrades gracefully."""
    if not settings.scholar_serp_api_key:
        logger.warning("No SCHOLAR_SERP_API_KEY set — skipping Google Patents")
        return []

    params: dict = {
        "engine": "google_patents",
        "q": query,
        "num": min(max(num, 10), 100),  # API minimum is 10
        "api_key": settings.scholar_serp_api_key,
    }
    if sort == "new":
        params["sort"] = "new"
    # Date range uses the type:YYYYMMDD form; we filter on publication date.
    if min_year:
        params["after"] = f"publication:{int(min_year)}0101"
    if max_year:
        params["before"] = f"publication:{int(max_year)}1231"

    logger.info("Google Patents search: '%s' (max %d)", query[:80], num)
    t0 = time.monotonic()
    try:
        resp = httpx.get(_SERP_URL, params=params, timeout=30.0)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.TimeoutException, httpx.HTTPStatusError) as e:
        logger.error("Google Patents request failed: %s", e)
        return []
    logger.info("Google Patents: %d results in %.1fs",
                len(data.get("organic_results", [])), time.monotonic() - t0)

    papers = []
    for item in data.get("organic_results", []):
        pub_date = item.get("publication_date") or item.get("filing_date") or ""
        year = 0
        if len(pub_date) >= 4 and pub_date[:4].isdigit():
            year = int(pub_date[:4])
        pub_num = item.get("publication_number", "")
        papers.append({
            "title": item.get("title", ""),
            "authors": item.get("inventor", ""),        # inventor(s)
            "venue": item.get("assignee", ""),           # assignee (company/holder)
            "year": year,
            "citations": 0,                              # patents have no citation count
            "abstract": "",                              # snippet-only → keep abstract empty
            "snippet": item.get("snippet", ""),          # so abstract_source resolves to "snippet"
            "doi": "",
            "link": item.get("patent_link", "") or (
                f"https://patents.google.com/patent/{pub_num}/en" if pub_num else ""
            ),
            "source": "patent",
            "publication_number": pub_num,
        })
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


async def _oa_abstract_by_title(title: str) -> dict | None:
    """OpenAlex lookup by TITLE (not DOI) → {abstract, venue, doi}. Used to enrich
    Google Scholar results, which carry no abstract and often no clean DOI. Gated by
    the fast ``_oa_throttle`` (~10 RPS), so bulk enrichment here avoids the SS 1 RPS
    bottleneck. Returns None on miss / no abstract."""
    if not title:
        return None
    params: dict = {"search": title, "per-page": 1, "select": _OA_SELECT}
    if settings.openalex_api_key:
        params["api_key"] = settings.openalex_api_key
    try:
        await _oa_throttle()
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                _OA_WORKS_URL, params=params,
                headers={"User-Agent": "academic-os/1.0 (mailto:support@sagitra.com)"},
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
    except Exception as e:
        logger.warning("[OA-title] lookup failed for '%s': %s", title[:50], e)
        return None
    if not results:
        return None
    w = _oa_map_work(results[0])  # reuse the standard mapper (abstract, venue, doi, …)
    if not w.get("abstract"):
        return None
    return {"abstract": w["abstract"], "venue": w.get("venue", ""), "doi": w.get("doi", "")}


async def enrich_with_abstracts_oa_first(papers: list[dict]) -> list[dict]:
    """OpenAlex-FIRST abstract enrichment for Google-Scholar (venue) results.

    Pass 1: OpenAlex by DOI (if present) then by title — all in parallel behind the
    fast ~10 RPS OpenAlex gate. Pass 2: for the few still missing an abstract, fall
    back to a Semantic Scholar title match (the slow 1 RPS gate, but only for the
    residue). This keeps venue-search enrichment ~10x cheaper than SS-first while
    preserving SS as a coverage backstop. Mutates and returns ``papers``.
    """
    if not papers:
        return papers

    async def _oa_one(p: dict) -> dict | None:
        doi = p.get("doi") or (p["link"] if "doi.org/" in (p.get("link") or "") else None)
        r = await fetch_abstract_openalex(doi, p.get("title", "")) if doi else None
        if not (r and r.get("abstract")):
            r = await _oa_abstract_by_title(p.get("title", ""))
        return r

    oa_results = await asyncio.gather(*[_oa_one(p) for p in papers])
    for p, r in zip(papers, oa_results):
        if r:
            if r.get("abstract"):
                p["abstract"] = r["abstract"]
            # Only fill venue if GS gave none — do NOT overwrite, because an OpenAlex
            # title match can resolve to a DIFFERENT-venue version of the paper.
            if r.get("venue") and not p.get("venue"):
                p["venue"] = r["venue"]
            if r.get("doi") and not p.get("doi"):
                p["doi"] = r["doi"]

    # SS fallback only for the residue (bounded — most are filled by OpenAlex above).
    missing = [p for p in papers if not p.get("abstract")]
    if missing:
        ss_results = await asyncio.gather(*[fetch_abstract(p["title"]) for p in missing])
        for p, r in zip(missing, ss_results):
            if r and r.get("abstract"):
                p["abstract"] = r["abstract"]
            if r and r.get("doi") and not p.get("doi"):
                p["doi"] = r["doi"]

    enriched = sum(1 for p in papers if p.get("abstract"))
    logger.info("[venue-enrich] OpenAlex-first filled %d/%d abstracts", enriched, len(papers))
    return papers
