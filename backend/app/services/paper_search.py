"""Shared paper search utilities — Google Scholar (SerpAPI) + Semantic Scholar abstract enrichment.

Used by both the review pipeline (benchmark_fetch.py) and the editor chat agent (tool_agent.py).
"""
from __future__ import annotations

import asyncio
import time
import logging

import httpx

from app.config import settings

logger = logging.getLogger("paper_search")

# Optional ToolLogger instance — set by tool_agent before calling search functions
_tool_logger = None


def set_tool_logger(tlog):
    global _tool_logger
    _tool_logger = tlog

_SERP_URL = "https://serpapi.com/search.json"
_SS_MATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search/match"
_SS_FIELDS = "abstract,url,externalIds,title,venue"
_OA_WORKS_URL = "https://api.openalex.org/works"


def search_google_scholar(query: str, num: int = 10, venue: str | None = None) -> list[dict]:
    """Search Google Scholar via SerpAPI. Returns list of paper dicts."""
    if not settings.scholar_serp_api_key:
        logger.warning("No SCHOLAR_SERP_API_KEY set — skipping Google Scholar")
        return []

    if venue:
        query = f'{query} source:"{venue}"'

    logger.info("Google Scholar search: '%s' (max %d)", query[:80], num)
    if _tool_logger:
        _tool_logger.log_search_start(query, venue, num)
    t0 = time.monotonic()

    try:
        resp = httpx.get(_SERP_URL, params={
            "engine": "google_scholar",
            "q": query,
            "hl": "en",
            "num": min(num, 20),
            "api_key": settings.scholar_serp_api_key,
        }, timeout=30.0)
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

    if _tool_logger:
        _tool_logger.log_search_results(papers)

    return papers


async def fetch_abstract(title: str) -> dict | None:
    """Look up a paper by title on Semantic Scholar and return abstract + URL."""
    headers: dict[str, str] = {"User-Agent": "academic-os/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    short_title = title[:50]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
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
                headers={"User-Agent": "academic-os/1.0 (mailto:support@scholarsk.com)"},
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


# Semaphore: enforce at most 1 concurrent Semantic Scholar request with a gap between each
_ss_semaphore = asyncio.Semaphore(1)
_SS_REQUEST_GAP = 1.1  # seconds between SS requests — stays safely under the free-tier 1 req/s limit


async def _fetch_abstract_rate_limited(title: str) -> dict | None:
    """Wrapper that serialises Semantic Scholar requests to avoid 429s."""
    async with _ss_semaphore:
        result = await fetch_abstract(title)
        await asyncio.sleep(_SS_REQUEST_GAP)
        return result


async def enrich_with_abstracts(papers: list[dict]) -> list[dict]:
    """Enrich papers with abstracts. Cascade: Semantic Scholar → OpenAlex → Google Scholar snippet.

    Semantic Scholar requests are serialised (one at a time, 1.1s gap) to respect the
    free-tier rate limit and avoid 429 blocks.
    """
    if not papers:
        return papers

    logger.info("Enriching %d papers with abstracts (sequential SS requests)", len(papers))
    if _tool_logger:
        _tool_logger.log_enrich_start(len(papers))

    # Fire all requests "concurrently" — the semaphore makes them sequential
    tasks = [_fetch_abstract_rate_limited(p["title"]) for p in papers]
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

        if _tool_logger:
            _tool_logger.log_enrich_result(
                paper.get("title", "?") + enrich_reason,
                paper.get("abstract"),
                paper.get("link"),
            )

    enriched = sum(1 for p in papers if p.get("abstract"))
    logger.info("Enriched %d/%d papers with abstracts", enriched, len(papers))
    if _tool_logger:
        _tool_logger.log_enrich_summary(enriched, len(papers))
    return papers
