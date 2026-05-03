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

_SERP_URL = "https://serpapi.com/search.json"
_SS_MATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/search/match"
_SS_FIELDS = "abstract,url,externalIds,title,venue"


def search_google_scholar(query: str, num: int = 10, venue: str | None = None) -> list[dict]:
    """Search Google Scholar via SerpAPI. Returns list of paper dicts."""
    if not settings.scholar_serp_api_key:
        logger.warning("No SCHOLAR_SERP_API_KEY set — skipping Google Scholar")
        return []

    if venue:
        query = f'{query} source:"{venue}"'

    logger.info("Google Scholar search: '%s' (max %d)", query[:80], num)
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

    return papers


async def fetch_abstract(title: str) -> dict | None:
    """Look up a paper by title on Semantic Scholar and return abstract + URL."""
    headers: dict[str, str] = {"User-Agent": "claude-latex/1.0"}
    if settings.semantic_scholar_api_key:
        headers["x-api-key"] = settings.semantic_scholar_api_key

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                _SS_MATCH_URL,
                params={"query": title, "fields": _SS_FIELDS},
                headers=headers,
            )
            if resp.status_code in (404, 429):
                return None
            resp.raise_for_status()
            data = resp.json()

        papers = data.get("data", [])
        if not papers:
            return None
        paper = papers[0]

        result = {
            "abstract": paper.get("abstract") or "",
            "url": paper.get("url") or "",
            "venue": paper.get("venue") or "",
            "title": paper.get("title") or title,
        }

        ext_ids = paper.get("externalIds") or {}
        if ext_ids.get("DOI"):
            result["doi_link"] = f"https://doi.org/{ext_ids['DOI']}"

        return result
    except Exception:
        return None


async def enrich_with_abstracts(papers: list[dict]) -> list[dict]:
    """Enrich papers with full abstracts from Semantic Scholar. Batches of 5, 0.5s delay."""
    if not papers:
        return papers

    logger.info("Enriching %d papers with abstracts from Semantic Scholar", len(papers))

    batch_size = 5
    for i in range(0, len(papers), batch_size):
        batch = papers[i:i + batch_size]
        tasks = [fetch_abstract(p["title"]) for p in batch]
        results = await asyncio.gather(*tasks)

        for paper, result in zip(batch, results):
            if result:
                if result.get("abstract"):
                    paper["abstract"] = result["abstract"]
                if result.get("doi_link"):
                    paper["link"] = result["doi_link"]
                elif result.get("url"):
                    paper["link"] = result["url"]

        if i + batch_size < len(papers):
            await asyncio.sleep(0.5)

    enriched = sum(1 for p in papers if p.get("abstract"))
    logger.info("Enriched %d/%d papers with abstracts", enriched, len(papers))
    return papers
