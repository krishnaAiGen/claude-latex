"""Tool agent node — uses LangGraph's built-in ReAct loop for tool calling.

The LLM autonomously decides which tools to call and when to stop.
Uses create_react_agent from langgraph.prebuilt.
"""
from __future__ import annotations

import json
import logging

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent
from app.agent.utils import extract_chunk_text

from app.agent.state import AgentState
from app.config import settings
from app.services.paper_search import search_google_scholar, enrich_with_abstracts, set_tool_logger
from app.agent.tool_logger import ToolLogger

logger = logging.getLogger("agent.tool_agent")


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
async def google_scholar_search(query: str, venue: str | None = None, num_results: int = 8) -> str:
    """Search Google Scholar for academic papers relevant to a topic or claim.

    Use this tool when the user asks to:
    - Find papers to cite
    - Add citations to a claim or paragraph
    - Write a section with references
    - Find related work
    - Look up a specific paper by title

    Args:
        query: The search query — a paper title (for exact lookup) or keywords (for topic search).
        venue: Optional venue/conference name to filter results (e.g., "NeurIPS", "ICML").
        num_results: Number of results to fetch (default 8).

    Returns:
        JSON string with list of papers including title, authors, year, venue, abstract, and link.
    """
    print(f"\n{'─'*50}")
    print(f"[TOOL] 🔍 google_scholar_search")
    print(f"[TOOL]   Query: {query}")
    print(f"[TOOL]   Venue: {venue or '(any)'}")
    print(f"[TOOL]   Max results: {num_results}")
    print(f"{'─'*50}")

    await _send_tool_status("Search", f"Searching: \"{query[:50]}{'…' if len(query)>50 else ''}\"", "var(--accent-2)")

    papers = search_google_scholar(query, num=num_results, venue=venue)
    if not papers:
        print(f"[TOOL] ✗ No papers found")
        await _send_tool_status("Search", "No papers found — try different terms", "var(--err)")
        return json.dumps({"papers": [], "message": "No papers found. Try a different query."})
    print(f"[TOOL] ✓ Found {len(papers)} papers from Google Scholar")
    await _send_tool_status("Found", f"Found {len(papers)} papers from Google Scholar", "var(--ok)")
    for i, p in enumerate(papers[:3], 1):
        await _send_tool_status("Paper", f"{p.get('title', '?')[:60]} ({p.get('year', '?')})", "var(--ink-3)", is_sub_item=True)
        print(f"[TOOL]   {i}. {p.get('title', '?')[:70]} ({p.get('year', '?')})")
    if len(papers) > 3:
        print(f"[TOOL]   ... and {len(papers) - 3} more")

    print(f"[TOOL] → Enriching with abstracts from Semantic Scholar...")
    await _send_tool_status("Enrich", f"Fetching abstracts for {len(papers)} papers from Semantic Scholar…", "var(--accent)")
    papers = await enrich_with_abstracts(papers)
    enriched = sum(1 for p in papers if p.get("abstract"))
    print(f"[TOOL] ✓ Enriched {enriched}/{len(papers)} papers with abstracts")
    await _send_tool_status("Enrich", f"Enriched {enriched}/{len(papers)} papers with abstracts", "var(--ok)")

    formatted = []
    for i, p in enumerate(papers, 1):
        has_full_abstract = bool(p.get("abstract"))
        has_snippet = bool(p.get("snippet"))
        abstract_source = "full" if has_full_abstract else ("snippet" if has_snippet else "none")
        abstract_text = p.get("abstract") or p.get("snippet", "")

        formatted.append({
            "id": f"P{i}",
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year", 0),
            "venue": p.get("venue", ""),
            "citations": p.get("citations", 0),
            "abstract": abstract_text,
            "abstract_source": abstract_source,
            "link": p.get("link", ""),
        })

    return json.dumps({"papers": formatted})


TOOLS = [google_scholar_search]


# ─── System Prompt ────────────────────────────────────────────────────────────

TOOL_AGENT_SYSTEM = """You are a LaTeX document editing assistant with access to academic paper search tools.

You decide the search strategy based on the user's request:
- If the user provides specific paper titles → search each title exactly as given (one search per paper)
- If the user asks to find papers on a topic → formulate targeted keyword queries
- If the user wants both → search given titles first, then search for more by topic
- If the user asks about a paper's abstract/details → search the title and report what you find

You decide when you have enough results. Keep searching until you've found what the user needs.

After collecting papers, generate LaTeX modifications using SEARCH/REPLACE blocks:
<<<SEARCH
exact lines from document
>>>REPLACE
replacement lines with \\cite{} added
<<<END

Rules:
- Use \\cite{key} where key is authorYear format (e.g., \\cite{smith2023})
- Include BibTeX entries so the user can add them to their .bib file
- If no relevant papers are found, say so honestly
- NEVER generate citations from memory — ALWAYS use the search tool first

CRITICAL — Anti-hallucination rules:
- Every claim you write about a paper MUST be traceable to the abstract text returned by the tool. Do NOT use your training knowledge to add details.
- Each paper in the results has an "abstract_source" field:
  - "full": Full abstract available — extract and include the key contributions, specific methods/techniques, datasets, and quantitative results mentioned in the abstract. Be specific, not vague. For example, instead of "proposed a novel approach", write "proposed a lexical-feature-based approach using 9 URL features to detect phishing in real-time across IoT and cloud devices".
  - "snippet": Only a short Google Scholar snippet available (often incomplete sentences). ONLY state what the snippet explicitly says. Add "(full paper: <link>)" so the user can verify.
  - "none": No abstract or snippet available. ONLY mention the paper's title, authors, year, and venue. Do NOT describe its content at all.
- NEVER fabricate specific numbers (accuracy percentages, dataset sizes, speedups) unless they appear verbatim in the abstract text.
- When in doubt, write less. A correct 1-sentence summary is better than a hallucinated 3-sentence description.
- If any papers have abstract_source "snippet" or "none", add a note at the end: "⚠️ Note: Full deatils were not available for [paper titles]. The descriptions above are based on limited information. Please verify details from the original papers."
"""


# ─── Tool Agent Node ──────────────────────────────────────────────────────────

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

    print(f"\n{'='*60}")
    print(f"[TOOL_AGENT] Starting ReAct agent")
    print(f"[TOOL_AGENT] Model: {model}")
    print(f"[TOOL_AGENT] Instruction: {instruction[:80]}{'...' if len(instruction) > 80 else ''}")
    print(f"{'='*60}")

    tlog.log_llm_call(1, model)
    tlog.log_llm_prompt(TOOL_AGENT_SYSTEM, user_content)

    await _send_tool_status("Init", "Starting citation search…", "var(--accent-3)")

    # Create ReAct agent — LangGraph handles the tool loop
    react_agent = create_react_agent(
        llm,
        tools=TOOLS,
        prompt=SystemMessage(content=TOOL_AGENT_SYSTEM),
    )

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

    # Run with streaming — fallback on error
    try:
        messages = await _run_react(react_agent, [HumanMessage(content=user_content)])
    except Exception as e:
        print(f"[FALLBACK] {model} failed in ReAct loop: {e}")
        tlog.log_fallback(model, settings.fallback_model, str(e))
        fallback_llm = ChatOpenAI(
            model=settings.fallback_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=4096,
        )
        react_fallback = create_react_agent(
            fallback_llm,
            tools=TOOLS,
            prompt=SystemMessage(content=TOOL_AGENT_SYSTEM),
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

    return {
        "response_message": final_content,
        "modified_latex": modified_latex,
        "raw_patches": raw_patches,
        "diff": diff,
        "search_papers": all_papers if all_papers else None,
        "messages": [AIMessage(content=final_content)],
    }
