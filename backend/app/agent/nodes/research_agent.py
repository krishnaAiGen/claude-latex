"""Research mode agent — searches, indexes papers, and brainstorms using a ReAct loop.

Two modes:
  - Plan: search papers, build collection, brainstorm ideas
  - Edit: read/write editor content using indexed papers as context
"""
from __future__ import annotations

import json
import logging
from uuid import uuid4

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from app.config import settings
from app.db import AsyncSessionLocal
from app.models.research import ResearchPaper
from app.services.paper_search import search_google_scholar, enrich_with_abstracts
from app.agent.research_logger import ResearchLogger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.agent.utils import extract_chunk_text

logger = logging.getLogger("agent.research")

# Module-level reference for the current invocation's logger (set in run_research_agent)
_rlog: ResearchLogger | None = None

# Context vars to pass project_id into tools
_current_project_id: str = ""


async def _send_status(step: str, message: str, color: str = "var(--accent-2)"):
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
        if ws:
            await ws.send_text(json.dumps({
                "type": "tool_status", "step": step, "message": message, "color": color,
            }))
    except Exception:
        pass


# ─── Tools ───────────────────────────────────────────────────────────────────

@tool
async def search_and_index(query: str, num_results: int = 10) -> str:
    """Search Google Scholar for papers and add them to the research collection.

    Args:
        query: Search query — topic keywords or specific paper title.
        num_results: Number of results to fetch (default 10, max 20).
    """
    global _current_project_id
    pid = _current_project_id

    await _send_status("Search", f'Searching: "{query[:50]}"', "var(--accent-2)")
    papers = search_google_scholar(query, num=min(num_results, 20))
    if not papers:
        await _send_status("Search", "No papers found", "var(--err)")
        return json.dumps({"indexed": 0, "message": "No papers found. Try different keywords."})

    # Pre-filter: only enrich papers not already in the collection (saves SS API calls)
    async with AsyncSessionLocal() as db:
        existing_rows = await db.execute(
            select(ResearchPaper.title).where(ResearchPaper.project_id == pid)
        )
        existing_titles = {row[0] for row in existing_rows.all()}

    new_papers = [p for p in papers if p.get("title", "") not in existing_titles]
    already_have = len(papers) - len(new_papers)

    if not new_papers:
        await _send_status("Indexed", f"All {len(papers)} papers already in collection", "var(--ok)")
        return json.dumps({"indexed": 0, "total_found": len(papers), "already_indexed": already_have,
                           "message": "All found papers are already in your collection.", "papers": []})

    if already_have:
        await _send_status("Found", f"Found {len(papers)} papers ({already_have} already indexed, enriching {len(new_papers)} new)...", "var(--ok)")
    else:
        await _send_status("Found", f"Found {len(papers)} papers, fetching abstracts...", "var(--ok)")

    new_papers = await enrich_with_abstracts(new_papers)

    # Upsert — ON CONFLICT DO NOTHING handles any remaining races atomically
    from app.review.venue_lookup import (
        lookup_venue_by_issn, lookup_venue_fuzzy,
        get_fuzzy_candidates, crossref_lookup, llm_disambiguate_venue, lookup_core,
    )

    _CONF_KEYWORDS = {"conference", "symposium", "workshop", "proceedings", "congress", "meeting"}

    indexed = 0
    async with AsyncSessionLocal() as db:
        for p in new_papers:
            venue_name = p.get("venue", "")
            doi = p.get("doi")
            sjr_val = h_idx = quartile = pub = paper_type = core_rank = None
            cr: dict = {}

            # ── Layer 1: DOI → CrossRef → publisher/type/ISSN ────────────────
            if doi:
                cr = await crossref_lookup(doi)
                paper_type = cr.get("type") or None
                pub = cr.get("publisher") or None
                for issn in cr.get("issns", []):
                    info = lookup_venue_by_issn(issn)
                    if info:
                        sjr_val = float(info["sjr"].replace(",", ".")) if info.get("sjr") else None
                        h_idx = int(info["h_index"]) if info.get("h_index") else None
                        quartile = info.get("quartile") or None
                        pub = pub or info.get("publisher") or None
                        break
                if not quartile and cr.get("container_title"):
                    info = lookup_venue_fuzzy(cr["container_title"])
                    if info:
                        sjr_val = float(info["sjr"].replace(",", ".")) if info.get("sjr") else None
                        h_idx = int(info["h_index"]) if info.get("h_index") else None
                        quartile = info.get("quartile") or None

            # ── CORE CS lookup (conferences only, before SJR fallback) ────────
            is_conference = (
                paper_type == "proceedings-article"
                or any(w in venue_name.lower() for w in _CONF_KEYWORDS)
            )
            if is_conference:
                core_entry = None
                if cr.get("container_title"):
                    core_entry = lookup_core(cr["container_title"])
                if not core_entry and venue_name:
                    core_entry = lookup_core(venue_name)
                if core_entry:
                    core_rank = core_entry["rank"]

            # ── Layer 2: Fuzzy SJR on raw venue string ────────────────────────
            if not quartile and venue_name:
                info = lookup_venue_fuzzy(venue_name)
                if info:
                    sjr_val = float(info["sjr"].replace(",", ".")) if info.get("sjr") else None
                    h_idx = int(info["h_index"]) if info.get("h_index") else None
                    quartile = info.get("quartile") or None
                    pub = pub or info.get("publisher") or None
                else:
                    # ── Layer 3: LLM disambiguation ──────────────────────────
                    candidates = get_fuzzy_candidates(venue_name)
                    if candidates:
                        info = await llm_disambiguate_venue(venue_name, candidates)
                        if info:
                            sjr_val = float(info["sjr"].replace(",", ".")) if info.get("sjr") else None
                            h_idx = int(info["h_index"]) if info.get("h_index") else None
                            quartile = info.get("quartile") or None
                            pub = pub or info.get("publisher") or None

            stmt = pg_insert(ResearchPaper).values(
                id=uuid4(),
                project_id=pid,
                title=p.get("title", ""),
                authors=p.get("authors", ""),
                year=p.get("year"),
                venue=venue_name,
                doi=doi,
                abstract=p.get("abstract") or p.get("snippet", ""),
                abstract_source="full" if p.get("abstract") else ("snippet" if p.get("snippet") else "none"),
                link=p.get("link", ""),
                citations=p.get("citations", 0),
                sjr=sjr_val,
                h_index=h_idx,
                sjr_quartile=quartile,
                publisher=pub,
                paper_type=paper_type,
                core_rank=core_rank,
                added_by="ai",
            ).on_conflict_do_nothing(index_elements=["project_id", "title"])
            result = await db.execute(stmt)
            if result.rowcount > 0:
                indexed += 1
        await db.commit()

    await _send_status("Indexed", f"Added {indexed} new papers to collection", "var(--ok)")
    if _rlog:
        _rlog.log_search(query, len(papers))
        _rlog.log_index(indexed, len(papers) - indexed)

    # Return summary for the LLM
    summaries = []
    for p in papers:
        abstract = p.get("abstract") or p.get("snippet", "")
        summaries.append({
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year"),
            "venue": p.get("venue", ""),
            "citations": p.get("citations", 0),
            "abstract": abstract[:500] if abstract else "",
        })
    return json.dumps({"indexed": indexed, "total_found": len(papers), "papers": summaries})


@tool
async def get_collection_summary() -> str:
    """Get a summary of all papers currently in the research collection.
    Call this to see what papers are already indexed before searching for more.
    """
    global _current_project_id
    pid = _current_project_id

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ResearchPaper)
            .where(ResearchPaper.project_id == pid)
            .order_by(ResearchPaper.created_at.desc())
        )
        papers = result.scalars().all()

    if not papers:
        return json.dumps({"total": 0, "papers": [], "message": "Collection is empty. Use search_and_index to add papers."})

    summaries = []
    for p in papers:
        abstract = p.abstract or ""
        summaries.append({
            "id": str(p.id),
            "title": p.title,
            "authors": p.authors,
            "year": p.year,
            "venue": p.venue or "",
            "citations": p.citations,
            "abstract": abstract[:300] + ("..." if len(abstract) > 300 else ""),
        })

    return json.dumps({"total": len(summaries), "papers": summaries})


@tool
async def remove_paper_from_collection(paper_title: str) -> str:
    """Remove a paper from the collection by title.

    Args:
        paper_title: The title of the paper to remove (exact or partial match).
    """
    global _current_project_id
    pid = _current_project_id

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ResearchPaper).where(
                ResearchPaper.project_id == pid,
                ResearchPaper.title.ilike(f"%{paper_title}%"),
            ).limit(1)
        )
        paper = result.scalars().first()
        if not paper:
            return json.dumps({"removed": False, "message": f"Paper not found: {paper_title}"})
        title = paper.title
        await db.delete(paper)
        await db.commit()

    return json.dumps({"removed": True, "title": title})


TOOLS = [search_and_index, get_collection_summary, remove_paper_from_collection]


# ─── System Prompt ───────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a research assistant with access to a paper collection and academic search tools.

You can do everything in a single conversation:
- Search and index papers into the collection
- Brainstorm ideas and identify research gaps
- Write reports, summaries, comparison tables, and notes
- Remove irrelevant papers from the collection

Your workflow:
1. When the user asks to research a topic, call search_and_index with multiple targeted queries to build a comprehensive collection
2. Call get_collection_summary to see what's already indexed before searching (avoid duplicates)
3. When asked to write content (reports, tables, summaries), use the indexed papers as your source
4. If a question can't be answered from the current collection, search for more papers automatically

Writing rules:
- Reference papers by [Author, Year] format
- For comparison tables, use markdown table syntax
- Use specific details from paper abstracts — never fabricate
- If a paper's abstract is unavailable, say so
- Write in well-formatted markdown

General rules:
- Use specific, targeted search queries — not generic ones
- After indexing new papers, briefly summarize what you found
- When brainstorming, reference specific papers by title
- Be honest about gaps in the collection"""


# ─── Agent Runner ────────────────────────────────────────────────────────────

async def run_research_agent(
    project_id: str,
    user_instruction: str,
    model: str | None = None,
    editor_content: str | None = None,
) -> dict:
    """Run the unified research agent and return response."""
    global _current_project_id, _rlog
    _current_project_id = project_id

    rlog = ResearchLogger(project_id, user_instruction)
    _rlog = rlog

    model_name = model or settings.heavy_model
    llm = ChatOpenAI(
        model=model_name,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=4096,
    )

    # Inject existing collection so LLM knows what's already indexed
    async with AsyncSessionLocal() as db:
        existing_rows = await db.execute(
            select(ResearchPaper.title, ResearchPaper.year, ResearchPaper.authors)
            .where(ResearchPaper.project_id == project_id)
            .order_by(ResearchPaper.created_at.desc())
        )
        existing_papers = existing_rows.all()

    if existing_papers:
        lines = [f"- {r[0]} ({r[2].split(',')[0] if r[2] else '?'}, {r[1] or '?'})"
                 for r in existing_papers[:60]]
        collection_ctx = (
            f"Already indexed in this collection ({len(existing_papers)} papers):\n"
            + "\n".join(lines)
            + "\n\nSearch for papers NOT already in this list. "
              "If the user asks about the current collection, use get_collection_summary."
        )
        user_content = collection_ctx + "\n\n---\nUser instruction: " + user_instruction
    else:
        user_content = f"Instruction: {user_instruction}"

    if editor_content:
        user_content += f"\n\nCurrent editor content:\n```\n{editor_content[:4000]}\n```"

    rlog.log_setup(model_name, user_content)

    react_agent = create_react_agent(llm, tools=TOOLS, prompt=SystemMessage(content=SYSTEM_PROMPT))

    # Get WebSocket for streaming
    ws = None
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
    except Exception:
        pass

    messages = []
    async for event in react_agent.astream_events(
        {"messages": [HumanMessage(content=user_content)]},
        config={"recursion_limit": 20},
        version="v2",
    ):
        kind = event.get("event")
        if kind == "on_chat_model_stream":
            chunk = event.get("data", {}).get("chunk")
            if chunk and hasattr(chunk, "content") and ws:
                text = extract_chunk_text(chunk.content)
                if text:
                    try:
                        await ws.send_text(json.dumps({"type": "agent_message_delta", "content": text}))
                    except Exception:
                        pass
        elif kind == "on_chain_end":
            output = event.get("data", {}).get("output")
            if isinstance(output, dict) and "messages" in output:
                messages = output["messages"]

    # Log all messages from the ReAct loop
    tool_call_count = 0
    llm_call_count = 0
    for m in messages:
        if hasattr(m, "type"):
            if m.type == "ai":
                llm_call_count += 1
                usage = getattr(m, "usage_metadata", None) or {}
                rlog.log_llm_response(m.content or "", usage if isinstance(usage, dict) else {})
                # Log tool calls if present
                tool_calls = getattr(m, "tool_calls", None)
                if tool_calls:
                    for tc in tool_calls:
                        rlog.log_tool_call(tc.get("name", "?"), json.dumps(tc.get("args", {})))
            elif m.type == "tool":
                tool_call_count += 1
                rlog.log_tool_result(getattr(m, "name", "tool"), m.content or "")

    # Extract final response
    final_content = ""
    for m in reversed(messages):
        if hasattr(m, "type") and m.type == "ai" and m.content:
            final_content = m.content
            break

    rlog.log_final(len(final_content), len(messages), tool_call_count, llm_call_count)

    # Track token usage
    from app.services.usage_tracker import track_llm_response
    for m in messages:
        if hasattr(m, "type") and m.type == "ai":
            await track_llm_response("research", "research_agent", model_name, m)

    rlog.close()
    _rlog = None

    return {
        "response_message": final_content,
        "messages": [AIMessage(content=final_content)],
    }
