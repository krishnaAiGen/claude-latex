"""Phase B of the hybrid research pipeline — DeepSeek V4 Flash final synthesis.

Phase A (Gemini Flash, in research_agent.run_research_agent) runs the
tool-calling ReAct loop and gathers papers. Phase B (this module) consumes
the gathered material and writes the user-facing answer in one streaming
completion — no tools, no ReAct.

Wiring: research_agent.run_research_agent dispatches here when
model_name == HYBRID_MODEL_ID. Single-model selections (V4 Pro, Sonnet,
Gemini direct) keep the existing single-LLM behavior; nothing in here runs.

Billing: each phase posts its own TokenUsage row tagged with the real model
id (Gemini for Phase A, V4 Flash for Phase B) and a distinct `source`. The
virtual HYBRID_MODEL_ID never reaches record_usage — putting it there would
miss MODEL_PRICING and silently fall back to Sonnet rates.
"""
from __future__ import annotations

import json
import logging

from openai import AsyncOpenAI

from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body
from app.services.usage_tracker import (
    record_usage,
    usage_user_id_ctx,
    usage_project_id_ctx,
    usage_billed_user_id_ctx,
)

logger = logging.getLogger("agent.research.synthesis")


# Virtual id surfaced in the model dropdown. Never billed under this id.
HYBRID_MODEL_ID = "hybrid/gemini-deepseek-v4-flash"
# Real model ids the two phases bill against.
LOOP_MODEL = "google/gemini-3-flash-preview"
SYNTH_MODEL = "deepseek/deepseek-v4-flash-0731"


# Phase A prompt — same operational guidance as the unified prompt, with an
# explicit "don't write the answer" instruction so Gemini doesn't pre-empt
# Phase B. Trimmed slightly because Gemini doesn't need the writing rules.
LOOP_SYSTEM_PROMPT = """You are the search planning half of a two-stage research assistant. Your ONLY job is to gather material — another model (DeepSeek V4 Flash) writes the user's final answer after you exit the tool loop.

Your workflow:
1. When the user asks to research a topic, call search_and_index with multiple targeted queries to build a comprehensive collection.
2. Call get_collection_summary to see what's already indexed before searching (avoid duplicates).
3. If the user wants to remove or replace papers, use remove_papers_from_collection (bulk).
4. Exit the loop as soon as the collection has enough material to answer the user's request. Do NOT write the final report yourself.

What you must NOT do:
- Do NOT write the final summary, table, report, or any user-facing analysis. The synthesis model does that. Text you produce after stopping tool calls will be discarded.
- Do NOT over-search. Stop as soon as the collection is sufficient.

Search rules:
- PAPER BUDGET: 50 papers per session. Stop early when you have enough — don't max out the cap.
- PAPER COUNT: If the user specifies a count ("around 15"), stop near that many.
- YEAR RANGE: "last N years" or "after YYYY" → compute min_year and pass to search_and_index.
- CITATION THRESHOLD: "highly cited" / "influential" → pass min_citations.
- PAPER TYPE: "only surveys" → include "survey review" in queries. "no surveys" → add "experimental results".
- TOPIC EXCLUSION: "not about X" → craft queries that avoid X.
- COLLECTION RESET: "start fresh" / "switch topics" → use remove_papers_from_collection (bulk) before searching. Confirm if >20 papers exist.
- VENUE FILTER: Use venue= with exact Semantic Scholar names — NeurIPS, ICML, ICLR, AAAI, CCS, CVPR, USENIX, NDSS, "IEEE S&P". Don't put venue names in the query string.
- SORTING: sort="citations" for influential/foundational papers; sort="relevance" otherwise.
- PDF FILTER: open_access_only=True when user asks for papers they can read.
- PAGINATION: offset=50 to fetch the next batch from the same query. Max 2 pages per query.
- DEFAULT SIZE: num_results=50 per call.
- BULK REMOVE: use remove_papers_from_collection with a list of titles in one call.

When you've gathered enough, simply stop calling tools."""


# Phase B prompt — only writing rules. No tools, no search decisions.
SYNTHESIS_SYSTEM_PROMPT = """You are the answer-writing half of a two-stage research assistant. Another model (Gemini Flash) just finished gathering papers using academic search tools. Write the user's final answer using only the gathered material below.

Writing rules:
- CITATIONS: Every paper below has a citation number shown as a leading [n]. ALWAYS cite using that exact bracketed number, e.g. "as shown in [12]". You may append author-year for readability — "[12] (Pham et al., 2025)" — but the [n] is required. Only cite numbers that actually appear in the material below; never invent a number.
- For comparison tables, use markdown table syntax.
- Use specific details from paper abstracts — never fabricate.
- If a paper's abstract is unavailable, say so.
- Write in well-formatted markdown.
- For math, use $...$ for inline and $$...$$ for display equations — never use \\(...\\) or \\[...\\] (the chat renderer only parses dollar delimiters).
- When brainstorming, reference specific papers by their [n].
- Be honest about gaps — if the gathered set doesn't cover what the user asked for, say so explicitly and explain what's missing.
- Do NOT propose further searches. The search phase is over."""


def build_synthesis_user_content(
    user_instruction: str,
    existing_papers_block: str,
    new_papers_summaries: list[dict],
    queries_run: list[str],
    chat_history: list | None,
    structure_block: str | None = None,
) -> str:
    """Compose the user message for Phase B from the loop's gathered context.

    Keeps the prefix structure stable so OpenRouter's automatic prompt
    caching can hit (existing collection + chat history are most stable;
    the new-papers block + user request go last because they change most).
    """
    parts: list[str] = []

    if chat_history:
        history_lines = []
        for m in chat_history:
            role = "User" if m.get("role") == "user" else "Assistant"
            history_lines.append(f"{role}: {(m.get('content') or '')[:400]}")
        parts.append("Previous conversation:\n" + "\n".join(history_lines))

    if existing_papers_block:
        parts.append(existing_papers_block)

    if queries_run:
        parts.append(
            "Searches the planner ran this turn:\n"
            + "\n".join(f"  - {q}" for q in queries_run)
        )

    if new_papers_summaries:
        def _fmt_new(p: dict) -> str:
            n = p.get("n")
            prefix = f"[{n}] " if n else "- "
            return (
                f"{prefix}{p.get('title', '?')} ({p.get('authors', '?')}, {p.get('year', '?')}) — "
                f"{p.get('venue', '?')}, {p.get('citations', 0)} citations\n"
                f"  Abstract: {p.get('abstract') or ''}"  # full abstract — the LLM needs the complete text
            )
        new_block = "\n".join(_fmt_new(p) for p in new_papers_summaries[:40])
        parts.append(
            f"Newly added papers this turn ({len(new_papers_summaries)} total, top 40 shown). "
            f"The leading [n] is the citation number — cite with it:\n{new_block}"
        )
    else:
        parts.append(
            "Newly added papers this turn: none. Answer from previously-indexed papers, "
            "or admit the gap if there's nothing relevant."
        )

    parts.append(f"---\nUser request: {user_instruction}")

    # Advisory structure block from the dynamic planner (loop engineering). Comes
    # last so it's the most salient instruction; the system prompt's citation /
    # grounding rules still take precedence.
    if structure_block:
        parts.append(structure_block)

    return "\n\n".join(parts)


async def synthesize_with_v4_flash(user_content: str, ws, rlog=None) -> str:
    """One streaming completion against DeepSeek V4 Flash. Streams tokens to ws.

    Bills against the real `deepseek/deepseek-v4-flash-0731` id with
    source="research_synthesis". On Stop / CancelledError mid-stream the
    partial output is still billed via the same chars/4 estimator used by
    research.py::ask_paper, so the provider charge isn't absorbed silently.

    Caller (run_research_agent) must have already set the usage context vars
    (usage_user_id_ctx etc.) — _handle_research_chat does this once per turn.
    Optional `rlog` is the per-session ResearchLogger; when present we emit
    synthesis-start/end markers so Phase B shows up in the file log too.
    """
    user_id = usage_user_id_ctx.get()
    project_id = usage_project_id_ctx.get()
    billed_user_id = usage_billed_user_id_ctx.get()
    if not user_id:
        # No context — the outer caller forgot to set usage context vars.
        # Stream anyway so the user sees an answer, but log loudly so the
        # missing billing surfaces in observability.
        logger.error("synthesize_with_v4_flash: missing usage_user_id_ctx — call won't be billed")

    client = AsyncOpenAI(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
    )
    extras = openrouter_extra_body(SYNTH_MODEL)
    create_kwargs: dict = {
        "model": SYNTH_MODEL,
        "messages": [
            {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        "stream": True,
        "max_tokens": settings.research_max_tokens,
        "stream_options": {"include_usage": True},
    }
    if extras:
        create_kwargs["extra_body"] = extras

    prompt_chars = sum(len(m["content"]) for m in create_kwargs["messages"])
    output_chars = 0
    full_text = ""
    usage_obj = None

    if rlog is not None:
        try:
            rlog.log_synthesis_start(SYNTH_MODEL, prompt_chars)
        except Exception:
            logger.warning("rlog.log_synthesis_start failed", exc_info=True)

    try:
        stream = await client.chat.completions.create(**create_kwargs)
        async for chunk in stream:
            if getattr(chunk, "usage", None) is not None:
                usage_obj = chunk.usage
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                output_chars += len(delta)
                full_text += delta
                if ws:
                    try:
                        await ws.send_text(json.dumps({"type": "agent_message_delta", "content": delta}))
                    except Exception:
                        pass

        if usage_obj is not None and user_id:
            input_tokens = getattr(usage_obj, "prompt_tokens", 0) or 0
            output_tokens = getattr(usage_obj, "completion_tokens", 0) or 0
            await record_usage(
                user_id, project_id, "research", "research_synthesis",
                SYNTH_MODEL, input_tokens, output_tokens,
                billed_user_id=billed_user_id,
            )
            if rlog is not None:
                try:
                    rlog.log_synthesis_end(len(full_text), input_tokens, output_tokens)
                except Exception:
                    logger.warning("rlog.log_synthesis_end failed", exc_info=True)
            prompt_chars = output_chars = 0  # final usage event arrived — don't double-bill in finally
        elif rlog is not None:
            # Stream ended without a final usage event (rare provider behavior).
            # Still log so the file shows synthesis happened; tokens unknown.
            try:
                rlog.log_synthesis_end(len(full_text))
            except Exception:
                logger.warning("rlog.log_synthesis_end failed", exc_info=True)

    finally:
        # Partial bill on cancel / disconnect: provider already charged for the
        # tokens that streamed; we record them so the user's quota stays honest.
        if user_id and (prompt_chars > 0 or output_chars > 0):
            try:
                est_input = max(1, prompt_chars // 4) if prompt_chars else 0
                est_output = max(1, output_chars // 4) if output_chars else 0
                if est_input or est_output:
                    await record_usage(
                        user_id, project_id, "research", "research_synthesis",
                        SYNTH_MODEL, est_input, est_output,
                        billed_user_id=billed_user_id,
                    )
            except Exception:
                logger.warning("synthesis partial-bill failed", exc_info=True)

    return full_text
