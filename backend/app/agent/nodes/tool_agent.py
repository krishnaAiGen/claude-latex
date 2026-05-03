"""Tool agent node — uses LLM with bound tools to handle citation search, etc.

The LLM decides which tools to call based on the user's instruction.
Tool results are fed back to the LLM to generate final LaTeX modifications.
"""
from __future__ import annotations

import json
import logging

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from langchain_core.tools import tool

from app.agent.state import AgentState
from app.config import settings
from app.services.paper_search import search_google_scholar, enrich_with_abstracts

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
        pass  # Don't break the tool if WebSocket is unavailable


# ─── Tool Definitions ────────────────────────────────────────────────────────

@tool
async def google_scholar_search(query: str, venue: str | None = None, num_results: int = 8) -> str:
    """Search Google Scholar for academic papers relevant to a topic or claim.

    Use this tool when the user asks to:
    - Find papers to cite
    - Add citations to a claim or paragraph
    - Write a section with references
    - Find related work

    Args:
        query: The search query — a topic, claim, or research question.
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

    # Step 1: Search Google Scholar
    print(f"[TOOL] → Searching Google Scholar...")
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

    # Step 2: Enrich with abstracts from Semantic Scholar
    print(f"[TOOL] → Enriching with abstracts from Semantic Scholar...")
    await _send_tool_status("Enrich", f"Fetching abstracts for {len(papers)} papers from Semantic Scholar…", "var(--accent)")
    papers = await enrich_with_abstracts(papers)
    enriched = sum(1 for p in papers if p.get("abstract"))
    print(f"[TOOL] ✓ Enriched {enriched}/{len(papers)} papers with abstracts")
    await _send_tool_status("Enrich", f"Enriched {enriched}/{len(papers)} papers with abstracts", "var(--ok)")

    # Format for LLM consumption
    formatted = []
    for i, p in enumerate(papers, 1):
        entry = {
            "id": f"P{i}",
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year", 0),
            "venue": p.get("venue", ""),
            "citations": p.get("citations", 0),
            "abstract": (p.get("abstract") or p.get("snippet", ""))[:500],
            "link": p.get("link", ""),
        }
        formatted.append(entry)

    logger.info("google_scholar_search: returning %d papers", len(formatted))
    return json.dumps({"papers": formatted})


# ─── Available Tools ──────────────────────────────────────────────────────────

TOOLS = [google_scholar_search]


# ─── System Prompt ────────────────────────────────────────────────────────────

TOOL_AGENT_SYSTEM = """You are a LaTeX document editing assistant with access to academic paper search tools.

When the user asks to cite, find papers, or add references:
1. Use the google_scholar_search tool to find relevant papers
2. Formulate good search queries from the user's request — use academic keywords, not the full sentence
3. If the user mentions a specific venue (e.g., "for NeurIPS"), pass it as the venue parameter
4. For shallow searches: make 1 focused query. For deep searches: make 2-3 diverse queries (e.g., one for the specific method, one for surveys, one for the broader field)

After getting search results:
- Select the most relevant papers (typically 3-5)
- Generate LaTeX modifications using SEARCH/REPLACE blocks:
  - Insert \\cite{authorYear} commands at appropriate locations in the text
  - Add corresponding BibTeX entries at the end (in a \\begin{thebibliography} or as a note for the user's .bib file)

SEARCH/REPLACE format:
<<<SEARCH
exact lines from document
>>>REPLACE
replacement lines with \\cite{} added
<<<END

Important:
- Use \\cite{key} where key is authorYear format (e.g., \\cite{smith2023})
- Only cite papers that are genuinely relevant to the claim
- Include the BibTeX entries so the user can add them to their .bib file
- If no relevant papers are found, say so honestly
"""


# ─── Tool Agent Node ──────────────────────────────────────────────────────────

async def tool_agent(state: AgentState) -> dict:
    """Run the tool agent: LLM with bound tools processes the user's request."""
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
    llm_with_tools = llm.bind_tools(TOOLS)

    # Determine search depth from classification
    search_depth = state.get("search_depth") or "shallow"
    if search_depth == "deep":
        max_rounds = 3
        papers_per_query = 10
        depth_hint = "This is a DEEP search — make 2-3 different search queries to find 15-20 diverse papers covering the topic comprehensively."
    else:
        max_rounds = 1
        papers_per_query = 5
        depth_hint = "This is a SHALLOW search — make 1 focused search query to find the 3-5 most relevant papers."

    # Build context
    latex = state["latex_content"]
    instruction = state["user_instruction"]
    selected = state.get("selected_text") or ""

    # Build conversation history
    messages = state.get("messages", [])
    chat_history = [m for m in messages if hasattr(m, "type") and m.type in ("human", "ai")]
    recent = chat_history[-11:-1]
    conv_ctx = ""
    if recent:
        parts = []
        for m in recent:
            role = "User" if m.type == "human" else "AI"
            content = m.content[:300] + "..." if len(m.content) > 300 else m.content
            parts.append(f"{role}: {content}")
        conv_ctx = "Recent conversation:\n" + "\n".join(parts) + "\n\n"

    # Truncate latex for context (keep first 2000 + last 1000 chars for large docs)
    if len(latex) > 4000:
        latex_ctx = latex[:2000] + "\n... [document truncated] ...\n" + latex[-1000:]
    else:
        latex_ctx = latex

    user_content = f"{conv_ctx}"
    if selected:
        user_content += f"Selected text:\n```\n{selected}\n```\n\n"
    user_content += f"Document:\n```latex\n{latex_ctx}\n```\n\nInstruction: {instruction}"

    # Add search depth hint
    user_content += f"\n\n{depth_hint}"

    # Add venue preference if available
    venue_pref = state.get("venue_preference")
    if venue_pref:
        user_content += f"\n\nPreferred venue: {venue_pref}"

    llm_messages = [
        SystemMessage(content=TOOL_AGENT_SYSTEM),
        HumanMessage(content=user_content),
    ]

    # Tool calling loop (max 3 rounds)
    all_papers = []
    print(f"\n{'='*60}")
    print(f"[TOOL_AGENT] Starting tool agent")
    print(f"[TOOL_AGENT] Search depth: {search_depth} (max {max_rounds} rounds, {papers_per_query} papers/query)")
    print(f"[TOOL_AGENT] Instruction: {instruction[:80]}{'...' if len(instruction) > 80 else ''}")
    if venue_pref:
        print(f"[TOOL_AGENT] Venue preference: {venue_pref}")
    print(f"{'='*60}")

    await _send_tool_status("Init", f"Starting {search_depth} citation search ({max_rounds} round{'s' if max_rounds > 1 else ''})", "var(--accent-3)")

    for round_num in range(max_rounds):
        print(f"\n[TOOL_AGENT] ── Round {round_num + 1} ──")
        print(f"[TOOL_AGENT] → Invoking LLM ({model})...")
        if round_num > 0:
            await _send_tool_status("Round", f"Round {round_num + 1}: searching for more papers…", "var(--accent-2)")
        try:
            response = await llm_with_tools.ainvoke(llm_messages)
        except Exception as e:
            print(f"[FALLBACK] {model} failed in tool loop: {e}")
            print(f"[FALLBACK] Retrying with {settings.fallback_model}...")
            fallback_llm = ChatOpenAI(
                model=settings.fallback_model,
                api_key=settings.openrouter_api_key,
                base_url=settings.openrouter_base_url,
                max_tokens=4096,
            ).bind_tools(TOOLS)
            response = await fallback_llm.ainvoke(llm_messages)
        llm_messages.append(response)

        usage = response.usage_metadata or {}
        print(f"[TOOL_AGENT] ✓ LLM response | Tokens: in={usage.get('input_tokens', '?')} out={usage.get('output_tokens', '?')}")

        # Check if LLM wants to call tools
        if not response.tool_calls:
            print(f"[TOOL_AGENT] ✓ No more tool calls — LLM has final answer")
            break

        print(f"[TOOL_AGENT] LLM requested {len(response.tool_calls)} tool call(s)")
        await _send_tool_status("LLM", f"LLM requesting {len(response.tool_calls)} tool call{'s' if len(response.tool_calls) > 1 else ''}", "var(--accent-3)")

        # Execute each tool call
        for tc in response.tool_calls:
            tool_name = tc["name"]
            tool_args = tc["args"]
            print(f"[TOOL_AGENT] → Calling: {tool_name}({json.dumps(tool_args)[:120]})")

            # Find and execute the tool
            tool_fn = next((t for t in TOOLS if t.name == tool_name), None)
            if tool_fn:
                result = await tool_fn.ainvoke(tool_args)
                # Collect papers for state
                try:
                    parsed = json.loads(result)
                    if "papers" in parsed:
                        all_papers.extend(parsed["papers"])
                        print(f"[TOOL_AGENT] ✓ Tool returned {len(parsed['papers'])} papers")
                except (json.JSONDecodeError, TypeError):
                    print(f"[TOOL_AGENT] ✓ Tool returned non-JSON result")
            else:
                result = f"Tool '{tool_name}' not found."
                print(f"[TOOL_AGENT] ✗ Tool '{tool_name}' not found")

            llm_messages.append(ToolMessage(content=result, tool_call_id=tc["id"]))

    # If the last response was a tool call (hit max_rounds), do one final LLM call WITHOUT tools
    if response.tool_calls:
        print(f"[TOOL_AGENT] → Hit max rounds — making final LLM call without tools to generate response...")
        await _send_tool_status("Generate", f"Generating LaTeX with {len(all_papers)} papers…", "var(--accent-3)")

        # Try user's model first, fallback to Sonnet if anything goes wrong
        llm_no_tools = ChatOpenAI(
            model=model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=4096,
        )
        try:
            response = await llm_no_tools.ainvoke(llm_messages)
            final_text = response.content or ""
            if len(final_text.strip()) < 100:
                raise ValueError(f"Response too short ({len(final_text.strip())} chars)")
        except Exception as e:
            print(f"[FALLBACK] {model} failed for final generation: {e}")
            print(f"[FALLBACK] Retrying with {settings.fallback_model}...")
            llm_fallback = ChatOpenAI(
                model=settings.fallback_model,
                api_key=settings.openrouter_api_key,
                base_url=settings.openrouter_base_url,
                max_tokens=4096,
            )
            response = await llm_fallback.ainvoke(llm_messages)

        usage = response.usage_metadata or {}
        print(f"[TOOL_AGENT] ✓ Final response | Tokens: in={usage.get('input_tokens', '?')} out={usage.get('output_tokens', '?')}")

    # Final response from LLM (after all tool calls)
    final_content = response.content or ""
    print(f"\n[TOOL_AGENT] ── Results ──")
    print(f"[TOOL_AGENT] Total papers collected: {len(all_papers)}")
    if all_papers:
        await _send_tool_status("Done", f"Collected {len(all_papers)} papers — generating citations…", "var(--accent-3)")
    if all_papers:
        for p in all_papers[:5]:
            print(f"[TOOL_AGENT]   • {p.get('title', '?')[:60]} ({p.get('year', '?')})")
        if len(all_papers) > 5:
            print(f"[TOOL_AGENT]   ... and {len(all_papers) - 5} more")
    has_patches = "<<<SEARCH" in final_content
    print(f"[TOOL_AGENT] Has SEARCH/REPLACE patches: {has_patches}")
    print(f"[TOOL_AGENT] Response length: {len(final_content)} chars")
    print(f"{'='*60}\n")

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

    return {
        "response_message": final_content,
        "modified_latex": modified_latex,
        "raw_patches": raw_patches,
        "diff": diff,
        "search_papers": all_papers if all_papers else None,
        "messages": [AIMessage(content=final_content)],
    }
