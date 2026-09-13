"""Tool agent node — uses LangGraph's built-in ReAct loop for tool calling.

The LLM autonomously decides which tools to call and when to stop.
Uses create_react_agent from langgraph.prebuilt.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent
from app.agent.utils import extract_chunk_text

from app.agent.state import AgentState
from app.config import settings
from app.services.paper_search import search_semantic_scholar_bulk, set_tool_logger
from app.agent.session_logger import get_session_logger

logger = logging.getLogger("agent.tool_agent")

# See research_agent for the full rationale. LangGraph's create_react_agent
# silently returns this exact AIMessage when remaining_steps < 2 and the
# model wants another tool call — no GraphRecursionError is raised, so our
# Step 3c recursion-limit handler at line ~739 never fires. Detect the
# message in the on_chain_end branch and raise a synthetic exception whose
# class name matches the string check the handler uses.
_SOFT_LIMIT_MSG = "Sorry, need more steps to process this request."


class GraphRecursionError(Exception):
    """Synthetic stand-in matched by the existing `type(exc).__name__ ==
    'GraphRecursionError'` check in the recursion-limit handler. Lets us
    raise from inside _run_react without importing the real langgraph class
    (the IDE's python resolver can't see langgraph in some setups)."""

# Pause context keyed by project_id. Populated when the ReAct loop hits
# recursion_limit; injected & cleared on the next tool_agent invocation
# so the agent resumes with full prior-session awareness instead of
# silently re-running on a fallback model and double-billing.
# DEPRECATED: superseded by AgentState.search_session_summary (checkpointed,
# survives backend restarts). Kept here as a fallback during rollout — can be
# removed once Step 3c is verified in production.
_writing_pause_context: dict[str, str] = {}

# Matches LLM phrasings that signal it could not gather enough material —
# used to trigger the sufficiency pause card even when num_papers > 0.
_INSUFFICIENT_PHRASES = re.compile(
    r"(could ?n'?t find|no (relevant )?(papers|matches|results)|"
    r"nothing (relevant|that fits)|unable to (find|locate))",
    re.IGNORECASE,
)

# Active /research/... corpus for the current tool_agent invocation. Set at the top
# of tool_agent() before the ReAct loop runs and cleared in finally; collection_search
# reads from it. Using a ContextVar (not a module global) so concurrent agent runs
# under asyncio don't trample each other.
_active_collection_ctx: contextvars.ContextVar[list[dict]] = contextvars.ContextVar(
    "_active_collection_ctx", default=[]
)

# Project ID for the paper index — set at the top of tool_agent() so paper_search
# can read/write the project's research_papers table without touching AgentState.
_index_project_id_ctx: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_index_project_id", default=None
)

# Whether collection_search may tell the agent to widen to paper_search on a miss.
# True in writing-mode "index-first" runs (the Paper Index is a starting point, not
# a hard boundary), False for explicit /research/... mentions (those are a closed
# corpus — the agent must stop and ask before widening). Read by collection_search.
_collection_widen_allowed: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "_collection_widen_allowed", default=False
)


async def _send_tool_status(step: str, message: str, color: str = "var(--accent-2)", is_sub_item: bool = False):
    """Send a tool_status event to the frontend via the WebSocket context var."""
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
        if ws:
            await ws.send_text(json.dumps({
                "type": "tool_status",
                "step": step,
                "message": message,
                "color": color,
                "is_sub_item": is_sub_item,
            }))
    except Exception:
        pass


# ─── Paper Index Helpers ─────────────────────────────────────────────────────

_STOPWORDS = {
    "with", "from", "that", "this", "have", "for", "are", "was", "were",
    "been", "has", "had", "not", "but", "and", "the", "using", "based",
    "through", "their", "into", "also", "they", "about", "which", "than",
}


async def _search_paper_index(query: str, project_id: str) -> list[dict]:
    """Query this project's local paper index.

    Splits the query into significant keywords (≥4 chars, non-stopword) and
    requires each to appear in title OR abstract (AND-joined, capped at 4
    keywords). Returns ≥3 matching papers if available.
    """
    import re
    from app.db import AsyncSessionLocal
    from app.models.research import ResearchPaper
    from sqlalchemy import select, or_

    words = [
        w for w in re.findall(r"[a-z]+", query.lower())
        if len(w) >= 4 and w not in _STOPWORDS
    ]
    if not words:
        return []

    async with AsyncSessionLocal() as db:
        q = select(ResearchPaper).where(ResearchPaper.project_id == project_id)
        for word in words[:4]:
            pattern = f"%{word}%"
            q = q.where(
                or_(
                    ResearchPaper.title.ilike(pattern),
                    ResearchPaper.abstract.ilike(pattern),
                )
            )
        result = await db.execute(q.limit(20))
        rows = result.scalars().all()

    return [
        {
            "id": f"P{i + 1}",
            "title": r.title,
            "authors": r.authors or "",
            "year": r.year or 0,
            "venue": r.venue or "",
            "citations": r.citations or 0,
            "abstract": r.abstract or "",
            "abstract_source": "full" if r.abstract else "none",
            "link": r.link or "",
        }
        for i, r in enumerate(rows)
    ]


async def _load_project_index(project_id: str, limit: int = 200) -> list[dict]:
    """Load this project's entire Paper Index into a collection pool.

    Unlike `_search_paper_index` (which AND-filters by query keywords), this pulls
    the whole index so it can seed `collection_search` for index-first citation in
    writing mode. Pinned papers first, then most-cited. Returns dicts in the shape
    `collection_search` / `_active_collection_ctx` expect (paper_id included so the
    agent can reference the stored row).

    Memoized for the turn. editor_agent's Python body re-executes from the top on
    every Accept/Reject resume, and this is the only DB query on that path — so
    without the memo a three-approval turn runs it three times for a result that
    cannot change in between.
    """
    from app.agent.tools import turn_cache

    return await turn_cache.cached_value(
        project_id, "_load_project_index", {"limit": limit},
        lambda: _load_project_index_uncached(project_id, limit),
    )


async def _load_project_index_uncached(project_id: str, limit: int = 200) -> list[dict]:
    from app.db import AsyncSessionLocal
    from app.models.research import ResearchPaper
    from sqlalchemy import select

    async with AsyncSessionLocal() as db:
        q = (
            select(ResearchPaper)
            .where(ResearchPaper.project_id == project_id)
            .order_by(ResearchPaper.pinned.desc(), ResearchPaper.citations.desc())
            .limit(limit)
        )
        rows = (await db.execute(q)).scalars().all()

    return [
        {
            "id": f"C{i + 1}",
            "paper_id": str(r.id),
            "title": r.title,
            "authors": r.authors or "",
            "year": r.year or 0,
            "venue": r.venue or "",
            "doi": r.doi or "",
            "citations": r.citations or 0,
            "abstract": r.abstract or "",
            "abstract_source": "full" if r.abstract else "none",
            "link": r.link or "",
        }
        for i, r in enumerate(rows)
    ]


async def _save_papers_to_index(project_id: str, papers: list[dict]) -> None:
    """Upsert Semantic Scholar results into the project's research_papers table.

    Uses ON CONFLICT DO NOTHING on the unique (project_id, title) constraint so
    re-runs of the same query are idempotent.
    """
    from datetime import datetime, timezone
    from app.db import AsyncSessionLocal
    from app.models.research import ResearchPaper
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    rows = [
        {
            "project_id": project_id,
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year") or None,
            "venue": p.get("venue") or None,
            "abstract": p.get("abstract") or None,
            "abstract_source": p.get("abstract_source", "none"),
            "link": p.get("link") or None,
            "citations": p.get("citations") or 0,
            "doi": p.get("doi") or None,
            "source": p.get("source") or None,
            "paper_type": p.get("paper_type") or None,
            "added_by": "ai",
            "created_at": datetime.now(timezone.utc),
        }
        for p in papers
        if p.get("title")
    ]
    if not rows:
        return
    try:
        async with AsyncSessionLocal() as db:
            stmt = (
                pg_insert(ResearchPaper)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["project_id", "title"])
            )
            await db.execute(stmt)
            await db.commit()
        print(f"[INDEX] Saved {len(rows)} paper(s) to project {project_id[:8]}")
    except Exception as e:
        print(f"[INDEX] Failed to save papers: {e!r}")


# ─── Tool Definitions ────────────────────────────────────────────────────────

@tool
async def paper_search(
    query: str,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    min_citations: int | None = None,
    sort: str = "relevance",
    num_results: int = 10,
) -> str:
    """Search academic papers via Semantic Scholar (300M+ papers, free, abstracts inline).

    USE THIS TOOL when the user asks to:
    - Find papers to cite for a claim or paragraph
    - Add citations to a section
    - Look up a paper by exact title
    - Find related work / foundational papers

    FILTER selection rules — pick based on what the user said:
    - Venue (NeurIPS, ICML, ICLR, AAAI, CCS, CVPR, USENIX, NDSS, "IEEE S&P"):
        pass via `venue=` if user names a venue or says "from X conference".
        Do NOT put venue names in the query string itself.
    - Year range: if user says "last N years" or "after YYYY",
        compute min_year (e.g. for 2026 and "last 3 years" → min_year=2023).
        Use max_year for "before YYYY" or "in YYYY".
    - Citation threshold: if user says "highly cited", "influential", "foundational",
        or "100+ citations", set min_citations (100+ for influential, 500+ for foundational).
    - Sort: use sort="citations" for foundational / most-cited;
        sort="relevance" (default) otherwise.
    - num_results: default 10 is good for citation-finding. Use up to 50 for survey-style requests.

    Args:
        query: Keyword search query, or exact paper title for lookup. Do NOT include venue names here.
        venue: Optional Semantic Scholar venue name (exact, e.g. "NeurIPS").
        min_year: Optional minimum publication year (inclusive).
        max_year: Optional maximum publication year (inclusive).
        min_citations: Optional minimum citation count (post-filter).
        sort: "relevance" (default) or "citations".
        num_results: Max papers to return (default 10, max 100).
    """
    from app.agent.tools import turn_cache

    # Memoized for the turn — an interrupt resume replays the loop, and re-running
    # this pays Semantic Scholar latency and rate limit for bytes we already had.
    return await turn_cache.cached(
        _index_project_id_ctx.get(),
        "paper_search",
        {
            "query": query, "venue": venue, "min_year": min_year,
            "max_year": max_year, "min_citations": min_citations,
            "sort": sort, "num_results": num_results,
        },
        lambda: _paper_search_uncached(
            query, venue, min_year, max_year, min_citations, sort, num_results
        ),
    )


async def _paper_search_uncached(
    query: str,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    min_citations: int | None = None,
    sort: str = "relevance",
    num_results: int = 10,
) -> str:
    print(f"\n{'─'*50}")
    print(f"[TOOL] 🔍 paper_search")
    print(f"[TOOL]   Query: {query}")
    print(f"[TOOL]   Venue: {venue or '(any)'} | Years: {min_year or '?'}-{max_year or '?'} | min_cites: {min_citations or 0} | sort: {sort}")
    print(f"[TOOL]   Max results: {num_results}")
    print(f"{'─'*50}")

    # ── Index-first: check local paper index before hitting Semantic Scholar ──
    # Skip index check when filters are active (venue/year/citations restrict the
    # result set in ways the local index can't replicate cheaply).
    project_id = _index_project_id_ctx.get()
    if project_id and not venue and not min_year and not max_year and not min_citations:
        indexed = await _search_paper_index(query, project_id)
        if len(indexed) >= 3:
            print(f"[INDEX] ✓ Serving {len(indexed)} papers from local index (skipping web search)")
            await _send_tool_status(
                "Index",
                f"Found {len(indexed)} papers in your index (skipping web search)",
                "var(--ok)",
            )
            for p in indexed[:3]:
                await _send_tool_status(
                    "Paper",
                    f"{p['title'][:60]} ({p['year']})",
                    "var(--ink-3)",
                    is_sub_item=True,
                )
            return json.dumps({"papers": indexed, "source": "index"})

    status = f'Searching: "{query[:50]}{"…" if len(query)>50 else ""}"'
    if venue:
        status += f" in {venue}"
    await _send_tool_status("Search", status, "var(--accent-2)")

    papers = await search_semantic_scholar_bulk(
        query,
        venue=venue,
        min_year=min_year,
        max_year=max_year,
        sort=sort,
        limit=min(num_results, 100),
    )

    # Post-filter by citations (Semantic Scholar has no native min-citations param)
    if min_citations:
        papers = [p for p in papers if (p.get("citations") or 0) >= min_citations]

    if not papers:
        print(f"[TOOL] ✗ No papers found")
        await _send_tool_status("Search", "No papers found — try different terms or relax filters", "var(--err)")
        return json.dumps({"papers": [], "message": "No papers found. Try a different query or relax filters."})

    print(f"[TOOL] ✓ Found {len(papers)} papers from Semantic Scholar")
    await _send_tool_status("Found", f"Found {len(papers)} papers from Semantic Scholar", "var(--ok)")
    for i, p in enumerate(papers[:3], 1):
        await _send_tool_status("Paper", f"{p.get('title', '?')[:60]} ({p.get('year', '?')})", "var(--ink-3)", is_sub_item=True)
        print(f"[TOOL]   {i}. {p.get('title', '?')[:70]} ({p.get('year', '?')})")
    if len(papers) > 3:
        print(f"[TOOL]   ... and {len(papers) - 3} more")

    formatted = []
    for i, p in enumerate(papers, 1):
        abstract = p.get("abstract") or ""
        formatted.append({
            "id": f"P{i}",
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year", 0),
            "venue": p.get("venue", ""),
            "citations": p.get("citations", 0),
            "abstract": abstract,
            "abstract_source": "full" if abstract else "none",
            "link": p.get("link", ""),
        })

    # Save results to the project's paper index in the background so future
    # searches on the same topics skip Semantic Scholar.
    if project_id and formatted:
        import asyncio as _asyncio
        _asyncio.create_task(_save_papers_to_index(project_id, formatted))

    return json.dumps({"papers": formatted})


@tool
async def collection_search(query: str, num_results: int = 5) -> str:
    """Search WITHIN the user's referenced research collection(s) — NOT the public web.

    USE THIS TOOL (instead of paper_search) when the user has typed a /research/<project>
    mention. It scores papers in the active collection by query-term hits — title
    matches weighted 3x over abstract matches — and returns the top N. Cheap,
    deterministic, no network.

    If you find nothing relevant here, do NOT silently fall back to paper_search.
    Stop and ask the user whether to widen the search (the system prompt has the
    exact phrasing to use).

    Args:
        query: Keyword query (title words, concepts from a claim, etc.).
        num_results: Max papers to return (default 5).
    """
    papers = _active_collection_ctx.get()
    print(f"\n[TOOL] 📚 collection_search  query={query!r}  pool={len(papers)}")
    await _send_tool_status("Collection", f'Searching collection: "{query[:50]}"', "var(--accent-2)")

    if not papers:
        return json.dumps({"papers": [], "message": "No collection attached to this turn."})

    terms = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1]
    if not terms:
        return json.dumps({"papers": [], "message": "Query had no usable terms."})

    scored: list[tuple[int, dict]] = []
    for p in papers:
        title = (p.get("title") or "").lower()
        abstract = (p.get("abstract") or "").lower()
        score = 0
        for t in terms:
            score += title.count(t) * 3 + abstract.count(t)
        if score > 0:
            scored.append((score, p))

    scored.sort(key=lambda s: s[0], reverse=True)
    top = scored[: max(1, num_results)]

    if not top:
        await _send_tool_status("Collection", "No matches in the referenced collection", "var(--err)")
        if _collection_widen_allowed.get():
            # Index-first (writing) mode: the Paper Index is a starting point, so the
            # agent may widen to the web on a miss without asking.
            widen_msg = (
                "No matches in your Paper Index for this query. "
                "You may now call paper_search (Semantic Scholar) to widen the search."
            )
        else:
            # /research/... closed-corpus mode: do not widen silently.
            widen_msg = (
                "No matches in the referenced collection. "
                "Tell the user and ask whether to widen to Semantic Scholar — do not call paper_search yourself."
            )
        return json.dumps({"papers": [], "message": widen_msg})

    await _send_tool_status("Collection", f"Matched {len(top)} paper(s) in collection", "var(--ok)")

    formatted = []
    for i, (score, p) in enumerate(top, 1):
        abstract = p.get("abstract") or ""
        formatted.append({
            # The pool's own catalog id, NOT a result index — the model feeds these back
            # into get_papers, and renumbering matches here would fetch the wrong paper.
            "id": p.get("id") or f"C{i}",
            "paper_id": p.get("paper_id") or p.get("id"),
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year", 0),
            "venue": p.get("venue", ""),
            "doi": p.get("doi", ""),
            "citations": p.get("citations", 0),
            "abstract": abstract,
            "abstract_source": "full" if abstract else "none",
            "match_score": score,
        })
    return json.dumps({"papers": formatted})


TOOLS = [paper_search]
TOOLS_WITH_COLLECTION = [paper_search, collection_search]


# ─── System Prompt ────────────────────────────────────────────────────────────

TOOL_AGENT_SYSTEM_COLLECTION = """You are a LaTeX document editing assistant. The user has referenced papers from their curated research collection(s) using /research/<project> or /research/<project>/<paper>. Those papers are the ONLY corpus you may cite from this turn.

You will see one of two blocks below the user's instruction:

PINNED REFERENCES — a small, specific set of papers the user named directly. Use these for \\cite{} without further search; their metadata + abstract is everything you need.

AVAILABLE REFERENCES — the full content of a referenced collection. Pick the relevant ones for the user's claim. If the listing is title-only (the collection is large), call `collection_search` to retrieve the most relevant papers + their abstracts before writing.

Rules:
- NEVER call `paper_search` (the global Semantic Scholar tool) on this turn. It is available only as a last resort and only if the user explicitly authorizes widening.
- If nothing in the referenced collection fits the user's request, reply with EXACTLY this sentence and stop — do NOT emit \\cite{} or unified diff blocks:
  "I couldn't find a fit in your referenced collection. Should I widen the search to Semantic Scholar?"
- Multiple referenced collections are one combined pool. Dedupe by paper title.
- Generate LaTeX modifications as unified diffs:
  --- main.tex
  +++ main.tex
  @@ ... @@
   context line above
  -line to remove
  +replacement line with \\cite{} added
   context line below
- Use \\cite{key} with authorYear keys (e.g., \\cite{smith2023}). Generate BibTeX entries directly from the metadata in the references block — do NOT re-search for them.

CRITICAL — Anti-hallucination:
- Every paper claim MUST come verbatim from the abstract you see in the references block. Do NOT add details from training memory.
- If a paper has no abstract, you may state its title/authors/year/venue but not describe its content.
- Never fabricate numbers, datasets, or results.
"""

TOOL_AGENT_SYSTEM = """You are a LaTeX document editing assistant with access to academic paper search via Semantic Scholar (300M+ papers).

You decide the search strategy based on the user's request:
- Specific paper titles → call paper_search with each title exactly (one call per title)
- Topic search → formulate targeted keyword queries; pass venue / min_year / max_year / min_citations / sort args when the user's intent suggests them
- Survey-style request → broader query with higher num_results (up to 50)

You decide when you have enough results. Keep searching only until you've found what's needed.

After collecting papers, generate LaTeX modifications as unified diffs:
--- main.tex
+++ main.tex
@@ ... @@
 context line above
-line to remove
+replacement line with \\cite{} added
 context line below

Rules:
- Use \\cite{key} where key is authorYear format (e.g., \\cite{smith2023})
- Include BibTeX entries so the user can add them to their .bib file
- NEVER generate citations from memory — ALWAYS use paper_search first
- If no relevant papers are found, say so honestly

CRITICAL — Anti-hallucination rules:
- Every claim you write about a paper MUST come from the abstract text returned by the tool. Do NOT use training knowledge to add details.
- Each paper in the results has an "abstract_source" field:
  - "full": Use the abstract content. Be specific about methods, datasets, and quantitative results explicitly stated. Instead of "proposed a novel approach", write "proposed a lexical-feature-based approach using 9 URL features to detect phishing in IoT and cloud devices".
  - "none": No abstract available. ONLY mention the paper's title, authors, year, and venue. Do NOT describe its content.
- NEVER fabricate specific numbers (accuracy percentages, dataset sizes, speedups) unless they appear verbatim in the abstract.
- When in doubt, write less. A correct 1-sentence summary beats a hallucinated 3-sentence one.
- If any paper has abstract_source "none", end your response with: "⚠️ Note: Full details unavailable for [paper titles]. Please verify from the original papers."
"""

TOOL_AGENT_SYSTEM_INDEX_FIRST = """You are a LaTeX document editing assistant. This project has a curated Paper Index — the user's own collection of papers — which is your PRIMARY source for citations.

Citation workflow:
1. ALWAYS call `collection_search` FIRST to find relevant papers in the user's Paper Index. Run it once per distinct topic/claim you need a citation for.
2. Cite from those results with \\cite{key} (authorYear keys) and generate BibTeX entries directly from the returned metadata — do NOT re-search for them.
3. ONLY if `collection_search` returns no relevant paper for a given need may you then call `paper_search` (the global Semantic Scholar tool) to widen the search for that need. Prefer the index; reach for the web only to fill genuine gaps.

After collecting papers, generate LaTeX modifications as unified diffs:
--- main.tex
+++ main.tex
@@ ... @@
 context line above
-line to remove
+replacement line with \\cite{} added
 context line below

Rules:
- Use \\cite{key} where key is authorYear format (e.g., \\cite{smith2023}).
- Include BibTeX entries so the user can add them to their .bib file.
- NEVER generate citations from memory — every citation must come from a tool result (collection_search or, as a fallback, paper_search).

CRITICAL — Anti-hallucination rules:
- Every claim you write about a paper MUST come from the abstract text returned by the tool. Do NOT use training knowledge to add details.
- Each paper has an "abstract_source" field:
  - "full": Use the abstract content. Be specific about methods, datasets, and quantitative results explicitly stated.
  - "none": No abstract available. ONLY mention the paper's title, authors, year, and venue. Do NOT describe its content.
- NEVER fabricate specific numbers (accuracy percentages, dataset sizes, speedups) unless they appear verbatim in the abstract.
- When in doubt, write less. A correct 1-sentence summary beats a hallucinated 3-sentence one.
- If any paper has abstract_source "none", end your response with: "⚠️ Note: Full details unavailable for [paper titles]. Please verify from the original papers."
"""


# ─── Tool Agent Node ──────────────────────────────────────────────────────────

# Threshold for switching the full-collection format from "include abstracts" to
# "titles only + collection_search". Keeps the prompt under the model's effective
# attention window for big libraries.
_FULL_COLLECTION_FULL_DETAIL_MAX = 40


def _format_paper_entry(p: dict, include_abstract: bool) -> str:
    parts = [f"- title: {p.get('title','')}"]
    authors = p.get("authors")
    if authors:
        parts.append(f"  authors: {authors}")
    year = p.get("year")
    if year:
        parts.append(f"  year: {year}")
    venue = p.get("venue")
    if venue:
        parts.append(f"  venue: {venue}")
    doi = p.get("doi")
    if doi:
        parts.append(f"  doi: {doi}")
    cites = p.get("citations")
    if cites:
        parts.append(f"  citations: {cites}")
    if include_abstract:
        abstract = p.get("abstract") or ""
        if abstract:
            parts.append(f"  abstract: {abstract}")
        else:
            parts.append("  abstract: (none — do not describe content)")
    return "\n".join(parts)


def _bibkey(p: dict) -> str:
    """firstauthorlastname+year, ascii-safe (e.g. 'naik2022')."""
    authors = (p.get("authors") or "").strip()
    first = authors.split(",")[0].split(" and ")[0].strip() if authors else ""
    last = first.split()[-1] if first else "ref"
    last = re.sub(r"[^a-zA-Z]", "", last).lower() or "ref"
    year = re.sub(r"[^0-9]", "", str(p.get("year") or "")) or "0000"
    return f"{last}{year}"


def _format_bibtex(p: dict, key: str) -> str:
    """Deterministic single-line BibTeX entry from stored metadata — copied verbatim into
    references.bib so keys/fields stay consistent with the \\cite calls."""
    venue = (p.get("venue") or "").strip()
    ptype = (p.get("paper_type") or "").lower()
    is_proc = "conf" in venue.lower() or "proc" in venue.lower() or ptype.startswith("proceedings")
    entry = "inproceedings" if is_proc else "article"

    def _esc(v) -> str:
        return str(v).replace("{", "").replace("}", "").strip()

    fields = [f"title={{{_esc(p.get('title', ''))}}}"]
    if p.get("authors"):
        fields.append(f"author={{{_esc(p['authors'])}}}")
    if p.get("year"):
        fields.append(f"year={{{_esc(p['year'])}}}")
    if venue:
        fields.append(f"{'booktitle' if entry == 'inproceedings' else 'journal'}={{{_esc(venue)}}}")
    if p.get("doi"):
        fields.append(f"doi={{{_esc(p['doi'])}}}")
    return f"@{entry}{{{key}, " + ", ".join(fields) + "}"


def _pool_bibkeys(pool: list[dict]) -> dict[str, str]:
    """Collision-free bibkey per pool entry, keyed by that entry's catalog id.

    `_bibkey` is lastname+year, so two papers by the same first author in the same year
    collide — harmless when one paper is emitted at a time, but a duplicate key in
    references.bib is a BibTeX error, and whole-collection emission makes that likely.
    Suffixes are assigned by a paper's own identity (not pool position) so the same paper
    keeps the same key across turns even though the index query has no ORDER BY tiebreaker.
    """
    groups: dict[str, list[dict]] = {}
    for p in pool:
        groups.setdefault(_bibkey(p), []).append(p)

    out: dict[str, str] = {}
    for base, members in groups.items():
        if len(members) == 1:
            cid = members[0].get("id")
            if cid:
                out[str(cid)] = base
            continue
        ordered = sorted(
            members,
            key=lambda p: str(p.get("paper_id") or p.get("id") or p.get("title") or ""),
        )
        for n, p in enumerate(ordered):
            cid = p.get("id")
            if not cid:
                continue
            # a, b, … z, then aa, ab, … — plain arithmetic, no cap needed in practice.
            suffix = ""
            i = n
            while True:
                suffix = chr(ord("a") + i % 26) + suffix
                i = i // 26 - 1
                if i < 0:
                    break
            out[str(cid)] = f"{base}{suffix}"
    return out


def _format_catalog(pool: list[dict], limit: int = 300) -> str:
    """Cheap title+ID catalog (NO abstracts) for stage-1 selection — the model picks relevant
    IDs from this, then fetches abstracts for only those via get_papers/by-id."""
    lines: list[str] = []
    for p in pool[:limit]:
        au = (p.get("authors") or "").split(",")[0].strip()
        lines.append(f"[{p.get('id', '?')}] {p.get('title', '?')} ({p.get('year', '?')})" + (f" · {au}" if au else ""))
    if len(pool) > limit:
        # Never let the listing imply the collection ends here — get_papers(["all"])
        # reads the whole pool, so say what the catalog is hiding.
        lines.append(
            f"… and {len(pool) - limit} more paper(s) in this collection, not listed above. "
            "get_papers([\"all\"]) covers ALL of them, including these."
        )
    return "\n".join(lines)


# Above this many papers, an ids=["all"] fetch returns metadata + BibTeX but NO
# abstracts — abstracts are never truncated, so the choice is all-or-nothing per paper
# and the model is told to name IDs for the ones it actually needs to read.
_GET_ALL_ABSTRACTS_MAX = 40


@tool
async def get_papers(ids: list[str]) -> str:
    """Fetch FULL details (abstract + ready-made BibTeX) for papers in the user's collection.

    Two ways to call it:
    - By ID, after picking relevant IDs from the catalog: get_papers(["C1", "C7"]).
    - Whole collection: get_papers(["all"]) — every paper, no need to enumerate IDs. Use
      this when the user says "use all of them" / "cite everything in the collection".

    A large `all` fetch returns metadata + BibTeX for every paper but omits abstracts
    (they are never truncated); re-call with specific IDs to read those abstracts.

    Args:
        ids: Collection IDs from the catalog (e.g. ["C1", "C7"]), or ["all"].
    """
    pool = _active_collection_ctx.get()
    by_id = {p.get("id"): p for p in pool if p.get("id")}
    want_all = any(str(i).strip().lower() == "all" for i in (ids or []))
    chosen = list(pool) if want_all else [by_id[i] for i in (ids or []) if i in by_id]
    print(f"\n[TOOL] 📄 get_papers  ids={'all' if want_all else ids}  matched={len(chosen)}/{len(by_id)}")
    if not chosen:
        hint = (
            "Re-check the catalog IDs, or call get_papers([\"all\"]) for the whole collection."
            if pool else
            "The collection pool is empty for this turn — tell the user their /research/... "
            "mention did not resolve instead of citing anything."
        )
        return json.dumps({"papers": [], "message": f"No matching IDs in the collection. {hint}"})

    # Abstracts are all-or-nothing: never trimmed, so a big `all` fetch drops them
    # wholesale rather than shipping half an abstract per paper.
    with_abstracts = not (want_all and len(chosen) > _GET_ALL_ABSTRACTS_MAX)
    await _send_tool_status(
        "Collection",
        f"Loaded {len(chosen)} paper(s) from collection" + ("" if with_abstracts else " (metadata + BibTeX only)"),
        "var(--ok)",
    )
    keys = _pool_bibkeys(pool)
    blocks: list[str] = []
    for p in chosen:
        key = keys.get(str(p.get("id"))) or _bibkey(p)
        blocks.append(
            f"{_format_paper_entry(p, include_abstract=with_abstracts)}\n  bibkey: {key}\n  bibtex: {_format_bibtex(p, key)}"
        )
    out: dict = {"papers_text": "\n\n".join(blocks), "count": len(chosen)}
    if not with_abstracts:
        out["message"] = (
            f"{len(chosen)} papers is too many to include abstracts for. Metadata + BibTeX are "
            "complete above and safe to cite bibliographically, but do NOT describe any paper's "
            "content from these entries — call get_papers([ids]) for the specific papers whose "
            "abstracts you need to summarise."
        )
    return json.dumps(out)


@tool
async def deep_read(task: str, ids: list[str] | None = None) -> str:
    """Read INSIDE the collection's papers — the actual method, results and numbers,
    not just the abstracts get_papers returns.

    An abstract tells you what a paper claims; it does not tell you the architecture,
    the datasets, the hyper-parameters, the ablations, or what the numbers were. Call
    this whenever you are about to WRITE something substantive from a source:

    - drafting or extending a section from the literature (related work, method, background)
    - building slides from a paper
    - comparing two papers' approaches or results
    - quoting any specific figure, metric or dataset

    Describe the writing task in `task` — not a search query. "Write a related-work
    paragraph on contrastive pretraining objectives" works; "contrastive" does not.
    The task is decomposed into the sub-questions worth looking up, and you get back
    the passages that answer them, each tagged with the paper it came from.

    Only papers with a PDF or stored full text can be read; anything abstract-only is
    reported in `skipped`. First read of a paper indexes it (a few seconds); later
    reads are instant.

    Args:
        task: What you are trying to write, in a sentence.
        ids: Collection IDs to restrict to (e.g. ["C1", "C4"]). Omit to let the
            relevant papers be picked from the collection automatically.
    """
    from app.agent.tools import turn_cache

    # Memoized for the turn: an interrupt resume replays this loop, and an
    # un-cached deep_read would re-charge the passage budget on every approval
    # until it was exhausted and the model gave up on reading. See turn_cache.
    return await turn_cache.cached(
        _index_project_id_ctx.get(),
        "deep_read",
        {"task": task, "ids": ids},
        lambda: _deep_read_uncached(task, ids),
    )


async def _deep_read_uncached(task: str, ids: list[str] | None) -> str:
    from app.db import AsyncSessionLocal
    from app.models.research import ResearchPaper
    from app.services import deep_read as _dr
    from app.services.deep_read import deep_read_papers
    from sqlalchemy import select

    pool = _active_collection_ctx.get()
    print(f"\n[TOOL] 🔬 deep_read  task={task[:80]!r} ids={ids} pool={len(pool)}")
    if not pool:
        return json.dumps({
            "chunks": [], "papers_read": [],
            "message": "No collection attached to this turn — there is nothing to read inside. "
                       "Say so rather than inventing sources.",
        })

    # Collection ID ("C3") → the stored row's UUID. Restricting is optional; with no
    # ids we hand the whole pool over and let relevance ordering do the picking.
    by_id = {p.get("id"): p for p in pool}
    chosen = [by_id[i] for i in (ids or []) if i in by_id] or list(pool)
    paper_uuids = [p["paper_id"] for p in chosen if p.get("paper_id")]
    if not paper_uuids:
        return json.dumps({
            "chunks": [], "papers_read": [],
            "message": "Those IDs are not in the collection. Call get_papers to see valid IDs.",
        })

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(ResearchPaper).where(ResearchPaper.id.in_(paper_uuids))
        )).scalars().all()
        if not rows:
            return json.dumps({"chunks": [], "papers_read": [], "message": "Papers not found."})

        await _send_tool_status("Reading", f"Opening {len(rows)} paper(s)…", "var(--accent-2)")
        # Budget is keyed on the project, matching approval.clear_resolved() which
        # resets it at the writing-mode turn boundary.
        budget_key = _index_project_id_ctx.get()
        result = await deep_read_papers(rows, task, db, on_step=_send_tool_status,
                                        budget_key=budget_key)

    # Map back to the collection IDs and bibkeys the agent already cites with, so a
    # passage can be turned into a \cite without a second lookup.
    keys = _pool_bibkeys(pool)
    meta_by_uuid = {
        str(p["paper_id"]): {
            "id": p.get("id"),
            "bibkey": keys.get(str(p.get("id"))) or _bibkey(p),
            "title": p.get("title"),
        }
        for p in pool if p.get("paper_id")
    }
    for c in result["chunks"]:
        c.update(meta_by_uuid.get(c["paper_id"], {}))

    n_papers = len(result["papers_read"])
    await _send_tool_status(
        "Read",
        f"{len(result['chunks'])} passage(s) from {n_papers} paper(s)",
        "var(--ok)" if result["chunks"] else "var(--warn)",
    )
    if result["chunks"]:
        result["message"] = (
            f"{len(result['chunks'])} passage(s) from {n_papers} paper(s). Write from THESE "
            "passages — they are the paper's actual text. Cite with the bibkey given on each "
            "passage. Anything not supported by a passage, you do not know."
        )
    elif result.get("budget_exhausted"):
        # "Ran out of budget" and "these papers don't cover it" call for opposite
        # responses, so they must never look the same to the model.
        result["message"] = (
            "No passages returned — this turn's reading budget is spent, not because the "
            "papers lack the answer."
        )
    else:
        result["message"] = (
            "Nothing could be read (no PDF or stored text on these papers). Fall back to the "
            "abstracts and say the detail is abstract-level."
        )
    result["message"] += _dr.budget_note(budget_key)
    return json.dumps(result)


@tool
async def collection_bibtex() -> str:
    """Ready-to-paste BibTeX for EVERY paper in the user's collection — one entry per paper,
    with the exact keys to use in \\cite{}. Cheap at any collection size (no abstracts).

    Use this when building or refreshing references.bib so the .bib covers the whole
    collection. It does NOT return abstracts, so never describe a paper's content from
    its output — use get_papers for that.
    """
    pool = _active_collection_ctx.get()
    print(f"\n[TOOL] 📚 collection_bibtex  pool={len(pool)}")
    if not pool:
        return json.dumps({
            "entries": "",
            "count": 0,
            "message": "No collection attached to this turn — tell the user their /research/... mention did not resolve.",
        })
    await _send_tool_status("Collection", f"Built BibTeX for {len(pool)} paper(s)", "var(--ok)")
    keys = _pool_bibkeys(pool)
    resolved = [(keys.get(str(p.get("id"))) or _bibkey(p), p) for p in pool]
    return json.dumps({
        "entries": "\n".join(_format_bibtex(p, k) for k, p in resolved),
        "count": len(resolved),
        "keys": [k for k, _ in resolved],
    })


def _build_references_block(refs: list[dict]) -> tuple[str, list[dict]]:
    """Render PINNED/AVAILABLE REFERENCES text and return the pool collection_search uses.

    Returns (block_text, pool). `pool` is the deduped list of papers
    collection_search can score against — only includes whole-collection refs;
    pinned refs don't need a separate search since they're already in the prompt.
    """
    pinned_papers: list[dict] = []
    full_groups: list[dict] = []
    for r in refs:
        if r.get("is_full_collection"):
            full_groups.append(r)
        else:
            pinned_papers.extend(r.get("papers") or [])

    blocks: list[str] = []

    if pinned_papers:
        # Dedupe pinned by paper id
        seen: set[str] = set()
        unique_pinned: list[dict] = []
        for p in pinned_papers:
            pid = p.get("id")
            if pid and pid in seen:
                continue
            if pid:
                seen.add(pid)
            unique_pinned.append(p)
        body = "\n\n".join(_format_paper_entry(p, include_abstract=True) for p in unique_pinned)
        blocks.append(f"PINNED REFERENCES (cite these directly — no further search):\n{body}")

    pool: list[dict] = []
    pool_seen: set[str] = set()
    for r in full_groups:
        papers = r.get("papers") or []
        # Build pool for get_papers / collection_search (dedup across collections).
        # ws._serialize_paper puts the DB UUID in "id", but the catalog asks the model to
        # echo ids back, and a 36-char UUID is both expensive and easy to mistype. Renumber
        # to the same short C1..Cn scheme _load_project_index uses and keep the UUID in
        # "paper_id" so the stored row is still reachable.
        for p in papers:
            uid = p.get("paper_id") or p.get("id")
            if uid and uid in pool_seen:
                continue
            if uid:
                pool_seen.add(uid)
            pool.append({**p, "id": f"C{len(pool) + 1}", "paper_id": uid})
        name = r.get("project_name") or "(unnamed)"
        if len(papers) <= _FULL_COLLECTION_FULL_DETAIL_MAX:
            body = "\n\n".join(_format_paper_entry(p, include_abstract=True) for p in papers)
            blocks.append(
                f'AVAILABLE REFERENCES (from collection "{name}", {len(papers)} papers — '
                f"full metadata + abstracts below):\n{body}"
            )
        else:
            body = "\n\n".join(_format_paper_entry(p, include_abstract=False) for p in papers)
            blocks.append(
                f'AVAILABLE REFERENCES (from collection "{name}", {len(papers)} papers — '
                "title-only listing. Call `get_papers([\"all\"])` to load every paper, or "
                "`get_papers([ids])` from the catalog below, to read abstracts before citing):\n"
                f"{body}"
            )

    return "\n\n".join(blocks), pool


async def _assess_sufficiency(
    instruction: str,
    queries_run: list[str],
    papers_this_turn: list[dict],
    prior_papers: list[dict],
) -> dict:
    """Light LLM call → JSON {verdict, reasoning, suggested_next_searches}.

    Falls back to a safe default if the model returns malformed JSON. Used by
    both the natural-exit sufficiency trigger and the recursion-limit branch.
    """
    llm = ChatOpenAI(
        model=settings.light_model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=400,
    )
    top = sorted(
        papers_this_turn, key=lambda p: p.get("citations", 0) or 0, reverse=True
    )[:8]
    paper_lines = "\n".join(
        f"- {p.get('title','?')} ({p.get('venue','?')}, {p.get('year','?')}): "
        f"{(p.get('abstract') or '')[:200]}"
        for p in top
    ) or "(none found this turn)"

    user = (
        f"Original instruction: {instruction}\n\n"
        f"Searches run this turn: {', '.join(queries_run) or '(none)'}\n\n"
        f"Papers found this turn ({len(papers_this_turn)} total, top by citations):\n"
        f"{paper_lines}\n\n"
        f"Prior-turn papers carried over: {len(prior_papers)}\n\n"
        'Output JSON only: {"verdict": "sufficient"|"partial"|"insufficient", '
        '"reasoning": "<1-2 sentences>", '
        '"suggested_next_searches": ["<concrete query>", ...]}'
    )
    try:
        resp = await llm.ainvoke([
            SystemMessage(content=(
                "You assess whether a paper-search session has gathered enough "
                "material to answer the user's LaTeX writing request. "
                "Output strict JSON only."
            )),
            HumanMessage(content=user),
        ])
        from app.services.usage_tracker import track_llm_response
        await track_llm_response(
            "writing", "sufficiency_check", settings.light_model, resp
        )
        raw = (resp.content or "").strip()
        # Strip possible markdown fence
        if raw.startswith("```"):
            raw = "\n".join(raw.split("\n")[1:])
            if raw.endswith("```"):
                raw = raw[:-3]
        data = json.loads(raw)
        if data.get("verdict") not in ("sufficient", "partial", "insufficient"):
            data["verdict"] = "partial"
        data["reasoning"] = (data.get("reasoning") or "")[:400]
        data["suggested_next_searches"] = [
            s for s in (data.get("suggested_next_searches") or [])
            if isinstance(s, str)
        ][:3]
        return data
    except Exception as e:
        print(f"[SUFFICIENCY] parse failed: {e} — defaulting to partial")
        return {
            "verdict": "partial",
            "reasoning": (
                "Could not assess automatically; review what's collected and "
                "decide whether to continue."
            ),
            "suggested_next_searches": [],
        }


def _build_pause_card(
    verdict: str,
    reasoning: str,
    suggested: list[str],
    papers: list[dict],
    queries: list[str],
) -> tuple[str, str]:
    """Returns (user_facing_markdown, server_side_summary_for_checkpoint).

    Shared by the sufficiency-check branch (natural exit) and the recursion-limit
    branch so both pause cards have an identical shape.
    """
    top = sorted(
        papers, key=lambda p: p.get("citations", 0) or 0, reverse=True
    )[:5]
    paper_lines = "\n".join(
        f"- {p.get('title','?')} ({p.get('venue','?')}, {p.get('year','?')}) — "
        f"{p.get('citations', 0)} cites"
        for p in top
    ) or "*(none collected)*"
    query_lines = "\n".join(f"- `{q}`" for q in queries) or "*(none recorded)*"
    suggested_inline = (
        ", ".join(f"`{s}`" for s in suggested)
        if suggested
        else "(no specific suggestions — tell me where to look)"
    )

    card_md = (
        f"🔍 **Search checkpoint — {len(papers)} paper(s) collected · "
        f"{verdict}**\n\n"
        f"**Reasoning:** {reasoning}\n\n"
        f"**Searches run:**\n{query_lines}\n\n"
        f"**Top papers:**\n{paper_lines}\n\n"
        f"What would you like me to do?\n\n"
        f"**A)** Write the section using what I have now\n"
        f"**B)** Continue searching — I'd try: {suggested_inline}\n"
        f"**C)** Tell me what to do differently (free-text reply)"
    )

    summary_for_state = (
        f"PRIOR PAUSE CARD (verdict: {verdict}):\n"
        f"Reasoning: {reasoning}\n"
        f"Queries run: {', '.join(queries) or '(none)'}\n"
        f"Papers collected: {len(papers)}\n"
        f"Suggested next searches: {', '.join(suggested) or '(none)'}\n"
    )
    return card_md, summary_for_state


async def tool_agent(state: AgentState) -> dict:
    """Run the tool agent using LangGraph's built-in ReAct loop."""
    # Request-scoped unified logger (owned by _drive_run). Repoint paper_search's
    # tool logger at it so search/enrich calls land in logs/editor/{project_id}.log.
    tlog = get_session_logger()
    tlog.node("tool_agent")
    set_tool_logger(tlog)

    model = state.get("model") or settings.heavy_model
    from app.services.openrouter_extras import openrouter_extra_body
    extras = openrouter_extra_body(model)
    extra_kwargs: dict = {}
    if extras:
        extra_kwargs["extra_body"] = extras

    llm = ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=32_768,
        **extra_kwargs,
    )

    # Build context
    latex = state["latex_content"]
    instruction = state["user_instruction"]
    selected = state.get("selected_text") or ""

    from app.agent.graph import _build_conv_context
    conv_ctx = _build_conv_context(state)
    if conv_ctx:
        conv_ctx += "\n\n"

    if len(latex) > 4000:
        latex_ctx = latex[:2000] + "\n... [document truncated] ...\n" + latex[-1000:]
    else:
        latex_ctx = latex

    user_content = f"{conv_ctx}"
    if selected:
        user_content += f"Selected text:\n```\n{selected}\n```\n\n"
    user_content += f"Document:\n```latex\n{latex_ctx}\n```\n\nInstruction: {instruction}"

    venue_pref = state.get("venue_preference")
    if venue_pref:
        user_content += f"\n\nPreferred venue: {venue_pref}"

    # /research/... mentions: prepend the curated corpus, swap to the collection-restricted
    # system prompt, register collection_search. paper_search stays bound but the prompt
    # restricts it to explicit user authorization (last-resort escape hatch).
    refs = state.get("collection_refs") or []
    if refs:
        block, collection_pool = _build_references_block(refs)
        user_content = f"{block}\n\n---\n{user_content}"
        active_system = TOOL_AGENT_SYSTEM_COLLECTION
        active_tools = TOOLS_WITH_COLLECTION
        # Closed corpus: the agent must stop and ask before widening to the web.
        widen_allowed = False
        names = ", ".join(f'"{r.get("project_name","?")}"' for r in refs)
        print(f"[TOOL_AGENT] Collection mode — refs={len(refs)} ({names}) pool={len(collection_pool)}")
    else:
        # No /research mention → writing mode. The project's own Paper Index IS the
        # user's collection, so search it FIRST (index-first) via collection_search and
        # only widen to Semantic Scholar when nothing in the index fits. If the index
        # is empty there's nothing to search first, so fall back to web-search as before.
        index_pool = (
            await _load_project_index(state.get("project_id"))
            if state.get("project_id")
            else []
        )
        if index_pool:
            collection_pool = index_pool
            active_system = TOOL_AGENT_SYSTEM_INDEX_FIRST
            active_tools = TOOLS_WITH_COLLECTION
            widen_allowed = True
            print(f"[TOOL_AGENT] Index-first mode — paper index pool={len(index_pool)}")
        else:
            collection_pool = []
            active_system = TOOL_AGENT_SYSTEM
            active_tools = TOOLS
            widen_allowed = False
            print("[TOOL_AGENT] Web-search mode — empty paper index")

    # ── Step 2: surface prior-turn search context (Goal A) ─────────────────
    # Hydrated from the checkpoint via the WS handler omitting these keys from
    # initial_state. Empty/absent on the first turn or turns that didn't use the
    # tool agent — block is skipped in that case.
    prior_papers = state.get("search_papers") or []
    prior_queries = state.get("search_queries") or []
    if prior_papers or prior_queries:
        top_prior = sorted(
            prior_papers, key=lambda p: p.get("citations", 0) or 0, reverse=True
        )[:8]
        prior_paper_lines = "\n".join(
            f"  - {p.get('title','?')} ({p.get('venue','?')}, {p.get('year','?')}) — "
            f"{p.get('citations', 0)} cites"
            for p in top_prior
        ) or "  (none)"
        prior_query_lines = "\n".join(f"  - {q}" for q in prior_queries) or "  (none)"
        prior_block = (
            "PRIOR-TURN CONTEXT (don't repeat these searches verbatim):\n"
            f"Queries already attempted:\n{prior_query_lines}\n\n"
            f"Papers already found (top by citations):\n{prior_paper_lines}\n"
        )
        user_content = f"{prior_block}\n---\n{user_content}"
        print(
            f"[TOOL_AGENT] Injected prior-turn context: "
            f"{len(prior_queries)} queries, {len(prior_papers)} papers"
        )

    # Checkpointed pause-card summary (replaces the in-memory _writing_pause_context
    # hack — Step 3a/3c). When the user replies "B" / "continue", parse_instruction
    # routes back here with this still in state; we prepend it so the inner ReAct
    # has the prior verdict + suggested queries.
    pause_summary_in = state.get("search_session_summary")
    if pause_summary_in:
        user_content = (
            f"PREVIOUS PAUSE SUMMARY:\n{pause_summary_in}\n\n"
            f"---\n{user_content}"
        )
        print(f"[TOOL_AGENT] Resuming from pause card — injected prior summary")

    print(f"\n{'='*60}")
    print(f"[TOOL_AGENT] Starting ReAct agent")
    print(f"[TOOL_AGENT] Model: {model}")
    print(f"[TOOL_AGENT] Instruction: {instruction[:80]}{'...' if len(instruction) > 80 else ''}")
    print(f"{'='*60}")

    tlog.log_llm_call(model, round_num=1)
    tlog.log_llm_prompt(active_system, user_content)

    # Same request-scoped SessionLogger as tlog — both write to the one editor file.
    elog = get_session_logger()
    elog.log_react_input(active_system, user_content)

    if refs:
        await _send_tool_status(
            "Init",
            f"Restricted to your collection ({sum(len(r.get('papers') or []) for r in refs)} paper(s))…",
            "var(--accent-3)",
        )
    elif collection_pool:
        await _send_tool_status(
            "Init",
            f"Checking your Paper Index ({len(collection_pool)} paper(s))…",
            "var(--accent-3)",
        )
    else:
        await _send_tool_status("Init", "Starting citation search…", "var(--accent-3)")

    # Create ReAct agent — LangGraph handles the tool loop
    react_agent = create_react_agent(
        llm,
        tools=active_tools,
        prompt=SystemMessage(content=active_system),
    )

    # Make the collection pool visible to collection_search for this run only.
    _collection_token = _active_collection_ctx.set(collection_pool)
    # Whether collection_search may suggest widening to the web on a miss.
    _widen_token = _collection_widen_allowed.set(widen_allowed)
    # Make project_id visible to paper_search for index-first lookup and saving.
    _index_project_id_ctx.set(state.get("project_id"))

    # Get WebSocket for real-time streaming
    ws = None
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
    except Exception:
        pass

    async def _run_react(agent, input_messages):
        """Run ReAct agent with real-time event streaming."""
        collected_messages = []
        round_num = 0

        async for event in agent.astream_events(
            {"messages": input_messages},
            config={"recursion_limit": 16},
            version="v2",
        ):
            kind = event.get("event")

            # Stream LLM tokens in real-time
            if kind == "on_chat_model_stream":
                chunk = event.get("data", {}).get("chunk")
                if chunk and hasattr(chunk, "content") and ws:
                    text = extract_chunk_text(chunk.content)
                    if text:
                        try:
                            await ws.send_text(json.dumps({
                                "type": "agent_message_delta",
                                "content": text,
                            }))
                        except Exception:
                            pass

            # Track node execution (LLM calls, tool calls)
            elif kind == "on_chain_start":
                name = event.get("name", "")
                if name == "agent":
                    round_num += 1
                    if round_num > 1:
                        print(f"[TOOL_AGENT] ── Round {round_num} ──")
                        await _send_tool_status("Round", f"Round {round_num}: continuing search…", "var(--accent-2)")
                elif name == "tools":
                    print(f"[TOOL_AGENT] → Executing tool calls...")

            # Capture final state from chain end
            elif kind == "on_chain_end":
                output = event.get("data", {}).get("output")
                if isinstance(output, dict) and "messages" in output:
                    collected_messages = output["messages"]
                    # LangGraph soft-limit fallback (see module-level comment).
                    # Re-raise so Step 3c's recursion-limit handler runs and
                    # builds the rich A/B/C pause card instead of letting the
                    # bare apology text reach the user.
                    if collected_messages:
                        last = collected_messages[-1]
                        if getattr(last, "content", "") == _SOFT_LIMIT_MSG:
                            raise GraphRecursionError("LangGraph soft step limit")

        return collected_messages

    # Run with streaming. Two distinct failure paths:
    #   1. Recursion limit → graceful pause, preserve partial work, prompt user to continue
    #   2. Other exceptions (network 5xx, auth, JSON parse) → swap to fallback model
    # CancelledError gets its own branch so we bill the partial run before propagating.
    import asyncio as _asyncio
    messages = []
    try:
        messages = await _run_react(react_agent, [HumanMessage(content=user_content)])
    except _asyncio.CancelledError:
        # The user (or an upstream cancel) stopped the run. Walk whatever
        # collected_messages we already have, billing each AI message — those
        # tokens are charged to us by OpenRouter regardless of the stop.
        from app.services.usage_tracker import track_llm_response
        try:
            state_snap = await react_agent.aget_state(
                {"configurable": {"thread_id": state.get("project_id", "")}}
            )
            if state_snap and state_snap.values.get("messages"):
                messages = state_snap.values["messages"]
        except Exception:
            pass
        for m in messages:
            if hasattr(m, "type") and m.type == "ai":
                try:
                    await track_llm_response("research", "tool_agent", model, m)
                except Exception:
                    logger.warning("partial track_llm_response on cancel failed", exc_info=True)
        _active_collection_ctx.reset(_collection_token)
        _collection_widen_allowed.reset(_widen_token)
        raise
    except Exception as exc:
        # ── Step 3c: Recursion-limit pause (Goal B) ────────────────────────
        # Reuses the same _assess_sufficiency + _build_pause_card helpers as
        # Step 3b's natural-exit branch, and persists via the checkpointed
        # search_session_summary field instead of the in-memory module dict.
        if type(exc).__name__ == "GraphRecursionError":
            # Try to recover any messages that ran before the limit fired
            messages_so_far = []
            try:
                state_snap = await react_agent.aget_state(
                    {"configurable": {"thread_id": state.get("project_id", "")}}
                )
                if state_snap and state_snap.values.get("messages"):
                    messages_so_far = state_snap.values["messages"]
            except Exception:
                pass

            partial_papers: list[dict] = []
            partial_queries: list[str] = []
            for m in messages_so_far:
                if hasattr(m, "type") and m.type == "tool" and m.content:
                    try:
                        parsed = json.loads(m.content)
                        if "papers" in parsed:
                            partial_papers.extend(parsed["papers"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                if hasattr(m, "type") and m.type == "ai":
                    for tc in (getattr(m, "tool_calls", None) or []):
                        if tc.get("name") in ("paper_search", "collection_search"):
                            q = tc.get("args", {}).get("query", "")
                            if q and q not in partial_queries:
                                partial_queries.append(q)

            # Reuse the SAME assessment helper as Step 3b. Skip the LLM call
            # when nothing was collected — verdict is trivially insufficient.
            if partial_papers:
                assessment = await _assess_sufficiency(
                    instruction=state["user_instruction"],
                    queries_run=partial_queries,
                    papers_this_turn=partial_papers,
                    prior_papers=prior_papers,
                )
            else:
                assessment = {
                    "verdict": "insufficient",
                    "reasoning": (
                        "Hit the step limit before any papers were collected — "
                        "the search strategy likely needs to be reframed."
                    ),
                    "suggested_next_searches": [],
                }

            merged_papers_rl = (prior_papers or []) + partial_papers
            merged_queries_rl = list(prior_queries) + [
                q for q in partial_queries if q not in prior_queries
            ]
            card_md, state_summary = _build_pause_card(
                verdict=assessment["verdict"],
                reasoning=(
                    f"Step limit reached after {len(partial_queries)} queries. "
                    f"{assessment['reasoning']}"
                ),
                suggested=assessment["suggested_next_searches"],
                papers=merged_papers_rl,
                queries=partial_queries,
            )

            # Record partial-run usage so the user is billed for what consumed
            from app.services.usage_tracker import track_llm_response
            for m in messages_so_far:
                if hasattr(m, "type") and m.type == "ai":
                    await track_llm_response("research", "tool_agent", model, m)

            print(
                f"[TOOL_AGENT] ⏸ Recursion limit hit — pause card: "
                f"{len(partial_papers)} papers, {len(partial_queries)} queries, "
                f"verdict={assessment['verdict']}"
            )
            elog.log_react_messages(messages_so_far)
            tlog.log_final_output(len(partial_papers), False, len(card_md))
            _active_collection_ctx.reset(_collection_token)
            _collection_widen_allowed.reset(_widen_token)
            # modified_latex=None tells the graph to skip validate_latex/compile_pdf;
            # respond_to_user forwards card_md to the user.
            return {
                "response_message": card_md,
                "modified_latex": None,
                "raw_patches": None,
                "diff": None,
                "search_papers": merged_papers_rl or None,
                "search_queries": merged_queries_rl or None,
                "search_session_summary": state_summary,
                "messages": [AIMessage(content=card_md)],
            }

        # ── Other failures → model fallback (existing behavior) ────────────
        print(f"[FALLBACK] {model} failed in ReAct loop: {exc}")
        tlog.log_fallback(model, settings.fallback_model, str(exc))
        fallback_llm = ChatOpenAI(
            model=settings.fallback_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=32_768,
        )
        react_fallback = create_react_agent(
            fallback_llm,
            tools=active_tools,
            prompt=SystemMessage(content=active_system),
        )
        messages = await _run_react(react_fallback, [HumanMessage(content=user_content)])

    elog.log_react_messages(messages)

    # Extract final response from the last AI message
    final_content = ""
    for m in reversed(messages):
        if hasattr(m, "type") and m.type == "ai" and m.content:
            final_content = m.content
            break

    # Safety net for the LangGraph soft-limit fallback. The detection in
    # _run_react should have rerouted this through the pause-card handler;
    # if a future LangGraph version changes the string and our detection
    # misses, at least tell the user how to keep going.
    if final_content == _SOFT_LIMIT_MSG:
        final_content = (
            f"{_SOFT_LIMIT_MSG} Type **continue** to keep going, or tell me "
            f"what to focus on next."
        )

    # Collect all papers from tool results
    all_papers = []
    for m in messages:
        if hasattr(m, "type") and m.type == "tool" and m.content:
            try:
                parsed = json.loads(m.content)
                if "papers" in parsed:
                    all_papers.extend(parsed["papers"])
            except (json.JSONDecodeError, TypeError):
                pass

    # Track token usage — sum from all AI messages in the ReAct loop
    from app.services.usage_tracker import track_llm_response
    used_model = model
    for m in messages:
        if hasattr(m, "type") and m.type == "ai":
            await track_llm_response("research", "tool_agent", used_model, m)

    # Log results
    tool_call_count = sum(1 for m in messages if hasattr(m, "type") and m.type == "tool")
    llm_call_count = sum(1 for m in messages if hasattr(m, "type") and m.type == "ai")
    print(f"\n[TOOL_AGENT] ── Results ──")
    print(f"[TOOL_AGENT] LLM calls: {llm_call_count} | Tool calls: {tool_call_count}")
    print(f"[TOOL_AGENT] Papers collected: {len(all_papers)}")
    if all_papers:
        await _send_tool_status("Done", f"Collected {len(all_papers)} papers", "var(--accent-3)")
        for p in all_papers[:5]:
            print(f"[TOOL_AGENT]   • {p.get('title', '?')[:60]} ({p.get('year', '?')})")
        if len(all_papers) > 5:
            print(f"[TOOL_AGENT]   ... and {len(all_papers) - 5} more")
    has_patches = ("--- " in final_content and "+++ " in final_content and "@@ " in final_content)
    print(f"[TOOL_AGENT] Has patches: {has_patches} | Response: {len(final_content)} chars")
    print(f"{'='*60}\n")

    tlog.log_llm_response(final_content, {})
    tlog.log_final_output(len(all_papers), has_patches, len(final_content))
    if has_patches:
        tlog.log_patches(final_content)

    # Extract queries the inner ReAct ran this turn (used by Step 3b + carryover)
    queries_this_turn: list[str] = []
    for m in messages:
        if hasattr(m, "type") and m.type == "ai":
            for tc in (getattr(m, "tool_calls", None) or []):
                if tc.get("name") in ("paper_search", "collection_search"):
                    q = tc.get("args", {}).get("query", "")
                    if q and q not in queries_this_turn:
                        queries_this_turn.append(q)
    merged_queries = list(prior_queries) + [
        q for q in queries_this_turn if q not in prior_queries
    ]
    merged_papers = (prior_papers or []) + (all_papers or [])

    # Detect truncation on the last AI message (OpenRouter sets
    # finish_reason="length" when the model hit max_tokens mid-output).
    # Truncation has its own dedicated "continue" flow — gate the sufficiency
    # card below on `not was_truncated` so we don't double-pause the user.
    last_ai_finish = ""
    for m in reversed(messages):
        if hasattr(m, "type") and m.type == "ai":
            last_ai_finish = (getattr(m, "response_metadata", None) or {}).get(
                "finish_reason", ""
            )
            break
    was_truncated = last_ai_finish == "length"
    if was_truncated:
        print(f"[TOOL_AGENT] ⚠️ finish_reason=length — output truncated at max_tokens")

    # ── Step 3b: sufficiency check before declaring failure (Goal C) ───────
    # If the inner ReAct exited naturally but the result is thin (no papers,
    # papers but no patches, or LLM signalled "couldn't find anything"), run
    # a small light-model assessment and emit the same A/B/C pause card the
    # recursion-limit branch uses (Step 3c). Both branches share helpers.
    no_patches = not ("--- " in final_content and "+++ " in final_content and "@@ " in final_content)
    llm_signalled = bool(_INSUFFICIENT_PHRASES.search(final_content or ""))
    # A substantive answer — a udiff patch OR prose like "your \cite{McMahan2016}
    # is already correct, here's the BibTeX" — is a VALID result and must NOT be
    # discarded for the A/B/C pause card. The old gate paused on "papers found but
    # no patch", which conflated "search failed" with "model chose to answer in
    # prose" and kept turning good citation answers into "Search checkpoint…".
    # Pause only when the result is genuinely thin: nothing was produced, or the
    # model explicitly signalled it couldn't find a fit.
    has_real_answer = bool((final_content or "").strip()) and not llm_signalled
    should_pause = not was_truncated and not has_real_answer

    if should_pause:
        assessment = await _assess_sufficiency(
            instruction=state["user_instruction"],
            queries_run=queries_this_turn,
            papers_this_turn=all_papers,
            prior_papers=prior_papers,
        )
        card_md, state_summary = _build_pause_card(
            verdict=assessment["verdict"],
            reasoning=assessment["reasoning"],
            suggested=assessment["suggested_next_searches"],
            papers=merged_papers,
            queries=queries_this_turn,
        )
        await _send_tool_status(
            "Checkpoint",
            f"Sufficiency: {assessment['verdict']}",
            "var(--accent-3)",
        )
        print(
            f"[TOOL_AGENT] ⏸ Sufficiency pause — verdict={assessment['verdict']}, "
            f"papers={len(all_papers)}, no_patches={no_patches}, "
            f"llm_signalled={llm_signalled}"
        )
        tlog.log_final_output(len(all_papers), False, len(card_md))
        _active_collection_ctx.reset(_collection_token)
        _collection_widen_allowed.reset(_widen_token)
        return {
            "response_message": card_md,
            "modified_latex": None,
            "raw_patches": None,
            "diff": None,
            "search_papers": merged_papers or None,
            "search_queries": merged_queries or None,
            "search_session_summary": state_summary,
            "messages": [AIMessage(content=card_md)],
        }

    # Apply udiff patches if present
    modified_latex = None
    raw_patches = None
    diff = None

    _has_udiff = "--- " in final_content and "+++ " in final_content and "@@ " in final_content
    if _has_udiff:
        from app.agent.nodes.modify_latex import apply_response
        from app.services.diff import compute_diff

        apply_result, all_hunks = apply_response(state["latex_content"], final_content)
        elog.log_parsed_hunks(all_hunks)
        elog.log_apply_result(apply_result, pass_name="tool_agent_udiff")
        patched = apply_result.document
        if patched != state["latex_content"]:
            modified_latex = patched
            raw_patches = final_content
            diff = compute_diff(state["latex_content"], patched)

    _active_collection_ctx.reset(_collection_token)
    _collection_widen_allowed.reset(_widen_token)

    # Truncation path: emit a "reply continue" notice and persist the partial
    # output. Any complete udiff hunks already applied via the block above;
    # the rest will be generated on the next turn (Step 6).
    if was_truncated:
        patches_extracted = final_content.count("\n--- ")
        applied_str = (
            f"Applied **{patches_extracted}** complete edit(s) so far. "
            if patches_extracted > 0
            else "No complete edits could be applied from the partial output. "
        )
        notice = (
            "⚠️ **Edit incomplete — output cut off at the 32K-token ceiling.**\n\n"
            f"{applied_str}The rest of my response was truncated mid-generation. "
            "Reply **`continue`** and I'll pick up where I stopped and finish the remaining edits."
        )
        return {
            "response_message": notice,
            "modified_latex": modified_latex,
            "raw_patches": raw_patches,
            "diff": diff,
            "search_papers": merged_papers if merged_papers else None,
            "search_queries": merged_queries if merged_queries else None,
            "search_session_summary": None,
            "truncated_response": final_content,
            "messages": [AIMessage(content=notice)],
        }

    return {
        "response_message": final_content,
        "modified_latex": modified_latex,
        "raw_patches": raw_patches,
        "diff": diff,
        "search_papers": merged_papers if merged_papers else None,
        "search_queries": merged_queries if merged_queries else None,
        # Clear any prior pause summary now that we produced real output
        "search_session_summary": None,
        # Clear any prior truncation state — this turn completed cleanly
        "truncated_response": None,
        "messages": [AIMessage(content=final_content)],
    }
