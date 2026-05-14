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
from app.agent.tool_logger import ToolLogger

logger = logging.getLogger("agent.tool_agent")

# Pause context keyed by project_id. Populated when the ReAct loop hits
# recursion_limit; injected & cleared on the next tool_agent invocation
# so the agent resumes with full prior-session awareness instead of
# silently re-running on a fallback model and double-billing.
_writing_pause_context: dict[str, str] = {}

# Active /research/... corpus for the current tool_agent invocation. Set at the top
# of tool_agent() before the ReAct loop runs and cleared in finally; collection_search
# reads from it. Using a ContextVar (not a module global) so concurrent agent runs
# under asyncio don't trample each other.
_active_collection_ctx: contextvars.ContextVar[list[dict]] = contextvars.ContextVar(
    "_active_collection_ctx", default=[]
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
    print(f"\n{'─'*50}")
    print(f"[TOOL] 🔍 paper_search")
    print(f"[TOOL]   Query: {query}")
    print(f"[TOOL]   Venue: {venue or '(any)'} | Years: {min_year or '?'}-{max_year or '?'} | min_cites: {min_citations or 0} | sort: {sort}")
    print(f"[TOOL]   Max results: {num_results}")
    print(f"{'─'*50}")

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
        return json.dumps({
            "papers": [],
            "message": (
                "No matches in the referenced collection. "
                "Tell the user and ask whether to widen to Semantic Scholar — do not call paper_search yourself."
            ),
        })

    await _send_tool_status("Collection", f"Matched {len(top)} paper(s) in collection", "var(--ok)")

    formatted = []
    for i, (score, p) in enumerate(top, 1):
        abstract = p.get("abstract") or ""
        formatted.append({
            "id": f"C{i}",
            "paper_id": p.get("id"),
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
- If nothing in the referenced collection fits the user's request, reply with EXACTLY this sentence and stop — do NOT emit \\cite{} or SEARCH/REPLACE blocks:
  "I couldn't find a fit in your referenced collection. Should I widen the search to Semantic Scholar?"
- Multiple referenced collections are one combined pool. Dedupe by paper title.
- Generate LaTeX modifications with SEARCH/REPLACE blocks (same format as normal):
  <<<SEARCH
  exact lines from document
  >>>REPLACE
  replacement lines with \\cite{} added
  <<<END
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

After collecting papers, generate LaTeX modifications using SEARCH/REPLACE blocks:
<<<SEARCH
exact lines from document
>>>REPLACE
replacement lines with \\cite{} added
<<<END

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
        # Build pool for collection_search (dedup across multiple collections)
        for p in papers:
            pid = p.get("id")
            if pid and pid in pool_seen:
                continue
            if pid:
                pool_seen.add(pid)
            pool.append(p)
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
                "title-only listing; call `collection_search` to retrieve abstracts before citing):\n"
                f"{body}"
            )

    return "\n\n".join(blocks), pool


async def tool_agent(state: AgentState) -> dict:
    """Run the tool agent using LangGraph's built-in ReAct loop."""
    tlog = ToolLogger(state.get("project_id", ""), state.get("user_instruction", ""))
    set_tool_logger(tlog)

    model = state.get("model") or settings.heavy_model
    extra_kwargs: dict = {}
    if "v4" in model.lower() and "deepseek" in model.lower():
        extra_kwargs["model_kwargs"] = {"extra_body": {"reasoning": {"enabled": True}}}

    llm = ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=4096,
        **extra_kwargs,
    )

    # Build context
    latex = state["latex_content"]
    instruction = state["user_instruction"]
    selected = state.get("selected_text") or ""

    from app.agent.graph import _build_conv_context
    conv_ctx = _build_conv_context(state, max_messages=5)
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
        names = ", ".join(f'"{r.get("project_name","?")}"' for r in refs)
        print(f"[TOOL_AGENT] Collection mode — refs={len(refs)} ({names}) pool={len(collection_pool)}")
    else:
        collection_pool = []
        active_system = TOOL_AGENT_SYSTEM
        active_tools = TOOLS

    # Inject prior-session pause context if we're resuming after a recursion-limit pause.
    # This survives across the user's "continue" reply so the agent doesn't re-search what
    # it already found.
    stored_pause = _writing_pause_context.pop(state.get("project_id", ""), None)
    if stored_pause:
        user_content = (
            f"PREVIOUS SESSION CONTEXT (paused at step limit):\n{stored_pause}\n\n"
            f"---\n{user_content}"
        )
        print(f"[TOOL_AGENT] Resuming from paused session — injected prior context")

    print(f"\n{'='*60}")
    print(f"[TOOL_AGENT] Starting ReAct agent")
    print(f"[TOOL_AGENT] Model: {model}")
    print(f"[TOOL_AGENT] Instruction: {instruction[:80]}{'...' if len(instruction) > 80 else ''}")
    print(f"{'='*60}")

    tlog.log_llm_call(1, model)
    tlog.log_llm_prompt(active_system, user_content)

    if refs:
        await _send_tool_status(
            "Init",
            f"Restricted to your collection ({sum(len(r.get('papers') or []) for r in refs)} paper(s))…",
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
        raise
    except Exception as exc:
        # ── Recursion-limit pause ──────────────────────────────────────────
        if type(exc).__name__ == "GraphRecursionError":
            # Try to recover any messages that ran before the limit fired
            messages_so_far = []
            try:
                state_snap = await react_agent.aget_state({"configurable": {"thread_id": state.get("project_id", "")}})
                if state_snap and state_snap.values.get("messages"):
                    messages_so_far = state_snap.values["messages"]
            except Exception:
                pass

            # Extract partial papers and queries from the truncated session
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
                        if tc.get("name") == "paper_search":
                            q = tc.get("args", {}).get("query", "")
                            if q and q not in partial_queries:
                                partial_queries.append(q)

            top_papers = sorted(partial_papers, key=lambda p: p.get("citations", 0) or 0, reverse=True)[:5]
            paper_lines = "\n".join(
                f"- {p.get('title','?')} ({p.get('venue','?')}, {p.get('year','?')}) — {p.get('citations', 0)} cites"
                for p in top_papers
            ) or "*(no papers collected before pause)*"
            query_lines = "\n".join(f"- `{q}`" for q in partial_queries) or "*(no queries logged)*"

            # User-facing pause card (rendered as a normal markdown assistant message)
            pause_text = (
                f"⏸ **Paused at step limit** — collected {len(partial_papers)} paper(s) so far.\n\n"
                f"**Searches run:**\n{query_lines}\n\n"
                f"**Top papers:**\n{paper_lines}\n\n"
                f"Reply with **\"continue\"** to keep searching, or tell me what to do with the papers I already have."
            )

            # Server-side summary for next-turn injection
            pause_summary = (
                f"Original instruction: {instruction}\n"
                f"Queries already run: {', '.join(partial_queries) or '(none)'}\n"
                f"Papers already collected: {len(partial_papers)}\n"
                f"Top papers:\n{paper_lines}"
            )
            _writing_pause_context[state.get("project_id", "")] = pause_summary

            # Record partial-run usage so the user is billed for what actually consumed
            from app.services.usage_tracker import track_llm_response
            for m in messages_so_far:
                if hasattr(m, "type") and m.type == "ai":
                    await track_llm_response("research", "tool_agent", model, m)

            print(f"[TOOL_AGENT] ⏸ Recursion limit hit — pausing with {len(partial_papers)} papers, {len(partial_queries)} queries")
            tlog.log_final_output(len(partial_papers), False, len(pause_text))
            tlog.close()

            _active_collection_ctx.reset(_collection_token)
            # Return a normal-shaped result. modified_latex=None tells the graph to skip
            # validate_latex/compile_pdf; respond_to_user forwards pause_text to the user.
            return {
                "response_message": pause_text,
                "modified_latex": None,
                "raw_patches": None,
                "diff": None,
                "search_papers": partial_papers or None,
                "messages": [AIMessage(content=pause_text)],
            }

        # ── Other failures → model fallback (existing behavior) ────────────
        print(f"[FALLBACK] {model} failed in ReAct loop: {exc}")
        tlog.log_fallback(model, settings.fallback_model, str(exc))
        fallback_llm = ChatOpenAI(
            model=settings.fallback_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=4096,
        )
        react_fallback = create_react_agent(
            fallback_llm,
            tools=active_tools,
            prompt=SystemMessage(content=active_system),
        )
        messages = await _run_react(react_fallback, [HumanMessage(content=user_content)])

    # Extract final response from the last AI message
    final_content = ""
    for m in reversed(messages):
        if hasattr(m, "type") and m.type == "ai" and m.content:
            final_content = m.content
            break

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
    has_patches = "<<<SEARCH" in final_content
    print(f"[TOOL_AGENT] Has patches: {has_patches} | Response: {len(final_content)} chars")
    print(f"{'='*60}\n")

    tlog.log_llm_response(final_content, {})
    tlog.log_final_output(len(all_papers), has_patches, len(final_content))
    if has_patches:
        tlog.log_patches(final_content)

    # Apply SEARCH/REPLACE patches if present
    modified_latex = None
    raw_patches = None
    diff = None

    if "<<<SEARCH" in final_content:
        from app.agent.nodes.modify_latex import apply_patches
        from app.services.diff import compute_diff

        patched = apply_patches(state["latex_content"], final_content)
        if patched != state["latex_content"]:
            modified_latex = patched
            raw_patches = final_content
            diff = compute_diff(state["latex_content"], patched)

    tlog.close()
    _active_collection_ctx.reset(_collection_token)

    return {
        "response_message": final_content,
        "modified_latex": modified_latex,
        "raw_patches": raw_patches,
        "diff": diff,
        "search_papers": all_papers if all_papers else None,
        "messages": [AIMessage(content=final_content)],
    }
