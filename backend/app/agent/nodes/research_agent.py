"""Research mode agent — searches, indexes papers, and brainstorms using a ReAct loop.

Two modes:
  - Plan: search papers, build collection, brainstorm ideas
  - Edit: read/write editor content using indexed papers as context
"""
from __future__ import annotations

import base64
import json
import logging
import pickle
import re
import time
from contextlib import aclosing
from contextvars import ContextVar
from uuid import uuid4

import httpx

from langchain_core.messages import SystemMessage, HumanMessage, AIMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from app.config import settings
from app.db import AsyncSessionLocal, with_deadlock_retry
from app.models.research import ResearchPaper, ResearchConversationPaper
from app.services import research_conversations as _convs
from app.services.llm import build_chat_llm
from app.services.run_state import RunStalled, with_stall_limit
from app.services.paper_search import (
    search_semantic_scholar_bulk,
    search_openalex_bulk,
    search_google_scholar,
    search_patents,
    enrich_with_abstracts_oa_first,
    _merge_dedup_papers,
)
from app.agent.attachments import format_attachment_blocks, image_content_parts
from app.agent.research_logger import ResearchLogger
from app.agent.nodes.research_synthesis import (
    HYBRID_MODEL_ID,
    LOOP_MODEL,
    SYNTH_MODEL,
    LOOP_SYSTEM_PROMPT,
    SYNTHESIS_SYSTEM_PROMPT,
    build_synthesis_user_content,
    synthesize_with_v4_flash,
)
from app.agent.nodes.research_planner import (
    generate_response_spec,
    join_or_replan,
    select_relevant_papers,
    render_objective_for_loop,
    render_spec_for_synthesis,
)
from sqlalchemy import select, func, delete, text, update, bindparam, and_, true as sa_true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import undefer
from app.agent.utils import extract_chunk_text
# Reused retrieval stack — SAME primitives the "Ask with AI" PDF path uses, so
# collection search stays consistent with the rest of the app:
#   _ensure_embeddings/_embed_text → write the SAME abstract_embedding column the
#     knowledge graph uses (identical text formula + model = comparable vectors);
#   _build_bm25_b64/rerank_chunks   → hybrid candidate scoring + gated cross-encoder;
#   run_cpu                         → keep NumPy/BM25 off the event loop.
from app.services.graph_builder import _ensure_embeddings
from app.services.paper_indexer import _embed_texts, _build_bm25_b64, rerank_chunks
from app.services.executors import run_cpu

logger = logging.getLogger("agent.research")

# ContextVars — each async task gets its own isolated copy (safe for concurrent users)
_current_project_id_ctx: ContextVar[str] = ContextVar("research_project_id", default="")
# The chat this run belongs to. A project holds many conversations, each with its own
# paper collection, so every piece of per-run state below is keyed by BOTH ids — see
# `run_key`. Empty string means "pre-conversations caller", which degrades to the old
# project-only key rather than crashing.
_current_conversation_id_ctx: ContextVar[str] = ContextVar("research_conversation_id", default="")
# Papers the user EXPLICITLY selected this turn via /papers/ (UUIDs). Empty list =
# no selection = the whole chat collection, which is the normal case. When set, it
# narrows `_conv_filter()` — see there for why scoping and "let the model decide"
# are complementary rather than alternatives.
_selected_paper_ids_ctx: ContextVar[list] = ContextVar("research_selected_papers", default=[])
_rlog_ctx: ContextVar[ResearchLogger | None] = ContextVar("research_rlog", default=None)
# Data source for the run: "papers" (default; SS/OpenAlex/Google-Scholar) or "patent"
# (Google Patents). Set once per run in run_research_agent; read in _run_search_task
# to route the search. A ContextVar so concurrent users' runs stay isolated.
_data_source_ctx: ContextVar[str] = ContextVar("research_data_source", default="papers")


def _noun(n: int = 2) -> str:
    """User-facing noun for what this run collects — "patent(s)" in patent mode,
    "paper(s)" otherwise. Streaming status text only; DB columns, tool schemas and
    model-facing wording stay "paper" everywhere."""
    base = "patent" if _data_source_ctx.get() == "patent" else "paper"
    return base if n == 1 else base + "s"


import asyncio as _asyncio


def run_key(project_id: str | None, conversation_id: str | None) -> str:
    """Identity of ONE research run: a (project, chat) pair.

    Every module-level dict below is keyed by this instead of the bare project id, so
    two chats in the same project can't stomp each other's cancellation flags, paper
    budgets, citation numbering or pause context. Callers outside the run (the WS stop
    / answer-now handlers) build the key with this function; code inside the run uses
    `_rk()`, which reads the ContextVars.

    A missing conversation id falls back to the project-only key — that is what keeps a
    pre-conversations client working instead of erroring.
    """
    pid = str(project_id or "")
    cid = str(conversation_id or "")
    return f"{pid}:{cid}" if cid else pid


def _conv_filter():
    """SQL predicate restricting a ResearchPaper query to what THIS turn may see.

    Two independent narrowings, ANDed:

    * the ACTIVE chat's papers (a project holds many conversations), and
    * the papers the user EXPLICITLY selected this turn via /papers/, if any.

    The selection narrowing is what makes "explain these three papers" honest. The
    model still decides which of the selected papers to read and how deeply — but it
    cannot reach past them and answer out of the other 200 papers in the collection,
    which would look like an answer about the user's selection and not be one.

    Returns `true()` when neither narrowing applies (a pre-conversations caller), so
    the query keeps its old whole-project behaviour instead of erroring or silently
    returning nothing.

    Deliberately NOT applied to three places: the venue-metrics UPDATE and the
    embedding warm-up (both target explicit ids), and the title→id resolution in
    search_and_index (it runs BEFORE linking, so scoping it would resolve nothing).
    """
    clauses = []
    selected = _selected_paper_ids_ctx.get()
    if selected:
        clauses.append(ResearchPaper.id.in_(selected))
    cid = _current_conversation_id_ctx.get()
    if cid:
        clauses.append(ResearchPaper.id.in_(
            select(ResearchConversationPaper.paper_id).where(
                ResearchConversationPaper.conversation_id == cid
            )
        ))
    if not clauses:
        return sa_true()
    return and_(*clauses)


def _coerce_paper_ids(raw: list[str] | None) -> list:
    """Wire ids → UUIDs, dropping anything malformed.

    Done once at the boundary so `_conv_filter()` can be a pure predicate builder;
    a bad id becomes "not selected" rather than an exception three layers down.
    """
    from uuid import UUID

    out = []
    for value in raw or []:
        try:
            out.append(UUID(str(value)))
        except (ValueError, AttributeError, TypeError):
            continue
    return out


def _rk(project_id: str | None = None) -> str:
    """Run key for the CURRENT run, from the ContextVars. `project_id` may be passed
    when the caller already has it (identical result; avoids a second lookup)."""
    return run_key(project_id or _current_project_id_ctx.get(), _current_conversation_id_ctx.get())


# Per-run cancellation flags, keyed by `run_key`. Tools check this cooperatively so
# backend work stops immediately even though LangGraph's internal tool tasks aren't
# children of the outer task.
_cancel_flags: dict[str, _asyncio.Event] = {}

# Per-run "answer now" flags. Same cooperative-check pattern as cancel, but the
# resulting exception triggers a synthesis pass over the existing collection instead of
# aborting the run with no answer.
_answer_now_flags: dict[str, _asyncio.Event] = {}

# LangGraph's create_react_agent has TWO recursion-limit behaviors:
#   1. Hard limit hit → raises GraphRecursionError (caught at line ~688)
#   2. Soft limit (remaining_steps < 2 AND model wants a tool call) → it
#      silently returns an AIMessage with the exact content below and NO
#      exception is raised. Our pause-card flow never sees it.
# We detect (2) in the on_chain_end branch and raise a synthetic exception
# whose __name__ matches the existing string check, routing it through the
# same handler as the hard-limit case.
_SOFT_LIMIT_MSG = "Sorry, need more steps to process this request."

# Deep Research is a MODE (not a model): it runs the sequential ReAct loop —
# thorough, higher step ceiling — using WHATEVER model the user selected, while
# normal mode may use the parallel LLMCompiler (fast).
#
# LEGACY PATH ONLY. The live depth signal is the effort tier (`effort == "max"` →
# `deep_ok`), which binds deep_read AND raises the recursion ceiling. No current
# client sends `deep_research`, and the v4-pro id it falls back to is retired, so
# `is_deep` is False for every request today. The set is kept — still holding the
# retired id — purely so an old client that DOES send v4-pro is read as deep.
# Do NOT add v4-flash-0731 here: both tiers now use it, so every normal-mode
# request would be misclassified as deep research.
DEEP_RESEARCH_FALLBACK_MODELS = {"deepseek/deepseek-v4-pro"}
# ReAct graph recursion ceilings — the PRIMARY stop for deep mode now (the raw
# 50-paper pause is gone; each search is capped instead). One ReAct cycle = 2 graph
# steps (LLM + tool), so the deep ceiling = research_react_max_rounds_deep × 2 tool
# rounds. Normal (compiler-disabled) ReAct keeps the tighter ceiling.
_REACT_RECURSION_LIMIT = 20
# More visible text than this in one step means the model is writing the answer, not
# narrating its next search ("Let me look for…").
_ANSWERING_CHARS = 400
# Above this many papers get_collection_summary returns titles without abstracts.
_SUMMARY_ABSTRACT_LIMIT = 15


class GraphRecursionError(Exception):
    """Synthetic stand-in for langgraph.errors.GraphRecursionError so we can
    raise from inside on_chain_end and reuse the existing handler that keys
    off type(exc).__name__ == 'GraphRecursionError'."""


# Rich pause summaries stored when GraphRecursionError is caught. Injected into the
# next agent call so the agent resumes with full context instead of re-searching from scratch.
_pause_context: dict[str, str] = {}

# Per-session counter of papers indexed in the current run_research_agent invocation.
# Reset at the top of each run; checked inside search_and_index against settings.research_paper_budget.
_session_indexed_count: dict[str, int] = {}

# Per-session list of paper ids inserted during the current run. These are the
# ONLY candidates for the post-answer background prune (papers from earlier turns
# are never touched). Reset at the top of run_research_agent — but NOT in
# synthesize_from_collection, so the ids from a paused run survive into the
# "Write the analysis" path and get pruned there too. Cleared by
# prune_uncited_papers once it has run.
_session_indexed_ids: dict[str, list[str]] = {}

# Per-session citation registry: project_id -> {paper_id(str): citation_number(int)}.
# We hand the model a STABLE bracketed number for every paper it sees (start
# collection, search results, collection summary) and tell it to cite by that
# number. The number→paper_id map is returned to the client so a clicked
# citation resolves to the exact paper — fixing the old "[Author, Year]" fuzzy
# match that collided whenever papers shared a surname+year. dict preserves
# insertion order; one research run per project (enforced by the WS in-flight
# guard) makes this module-level state safe.
_citation_registry: dict[str, dict[str, int]] = {}


# Illustrations generated this run: run_key -> [{path, caption}]. The tool result
# already hands the model a markdown tag to place in its prose, but the CLIENT also
# needs the list — it has to resolve each `figure:` path through an authenticated
# blob fetch, and it must persist them or they vanish on reload. Same per-run,
# module-level shape as _citation_registry above, for the same reason: a LangChain
# tool returns a string and has no other channel back to the final payload.
_illustration_registry: dict[str, list[dict]] = {}

# Renders ATTEMPTED this run, keyed the same way. Counted separately from the
# registry above because the registry only records successes, and a run that keeps
# failing would otherwise retry — and pay — without limit. Incremented at the moment
# money is committed, so the ceiling bounds spend rather than output.
_illustration_attempts: dict[str, int] = {}


# Passages handed to the model this turn, keyed by their [Sn] number.
#
# [n] and [Sn] answer different questions and both are needed: [n] says WHICH PAPER
# a claim came from (drives the citation map and uncited-paper pruning), [Sn] says
# WHICH PASSAGE, so a click can open that paper at that page with the sentence
# highlighted. Numbering is turn-global and continuous across the seed and every
# deep_read call, so one map resolves the whole answer.
_source_registry: dict[str, dict[int, dict]] = {}

# [S12] — the marker the model writes to attribute a specific passage.
_SOURCE_RE = re.compile(r"\[S(\d{1,3})\]")


def _reset_citation_registry(project_id: str) -> None:
    _citation_registry[_rk(project_id)] = {}
    _illustration_registry[_rk(project_id)] = []
    _illustration_attempts[_rk(project_id)] = 0
    _source_registry[_rk(project_id)] = {}


def _register_sources(project_id: str, chunks: list[dict]) -> list[tuple[int, dict]]:
    """Give deep_read chunks their turn-global [Sn] numbers.

    Also translates vocabularies: deep_read speaks `section`/`pages`, while
    `build_answer_sources` (shared with the Ask-with-AI path) speaks `name`/
    `page_start`. Doing it here means the resolver later can be the same function
    both paths already use.
    """
    reg = _source_registry.setdefault(_rk(project_id), {})
    out: list[tuple[int, dict]] = []
    for c in chunks:
        pages = c.get("pages") or []
        entry = {
            "paper_id": str(c.get("paper_id") or ""),
            "paper_title": c.get("paper_title") or "",
            "name": c.get("section") or "",
            "text": c.get("text") or "",
            "page_start": pages[0] if pages else None,
        }
        n = len(reg) + 1
        reg[n] = entry
        out.append((n, entry))
    return out


async def _resolve_answer_sources(project_id: str, answer_text: str) -> list[dict]:
    """Turn the [Sn] markers the answer actually used into jump-and-highlight targets.

    Runs AFTER the answer exists, because picking the sentence to highlight needs the
    surrounding answer text (see build_answer_sources). Grouped per paper so each
    PDF is opened exactly once, and each returned source carries its own `paper_id` —
    an answer spanning five papers needs five different documents to jump into, which
    is why the old single-paper `sourcePaperId` on the message no longer suffices.

    Never fatal: a paper with no PDF, or a failed resolution, simply contributes no
    anchor and its [n] citation still works.
    """
    reg = _source_registry.get(_rk(project_id), {})
    if not reg or not answer_text:
        return []
    used = {int(m) for m in _SOURCE_RE.findall(answer_text)} & set(reg)
    if not used:
        return []

    by_paper: dict[str, dict[int, dict]] = {}
    for n in sorted(used):
        entry = reg[n]
        if entry.get("paper_id"):
            by_paper.setdefault(entry["paper_id"], {})[n] = entry

    from app.services import s3_store
    from app.services.paper_indexer import build_answer_sources

    resolved: list[dict] = []
    for paper_id, chunks_by_n in by_paper.items():
        try:
            pdf_bytes = await s3_store.aget_object_bytes(f"research/pdfs/{paper_id}.pdf")
        except Exception:
            continue  # full-text-only paper: no page to jump to
        try:
            # PyMuPDF is CPU-bound — keep it off the event loop.
            sources = await _asyncio.to_thread(
                build_answer_sources, pdf_bytes, chunks_by_n, answer_text
            )
        except Exception:
            logger.warning("anchor resolution failed for paper %s", paper_id, exc_info=True)
            continue
        title = next(iter(chunks_by_n.values())).get("paper_title", "")
        for s in sources:
            s["paper_id"] = paper_id
            s["paper_title"] = title
            resolved.append(s)

    resolved.sort(key=lambda s: s.get("n", 0))
    return resolved
    # Same turn boundary for deep_read's retrieval budget — called once at the top
    # of run_research_agent, which is exactly one research turn.
    from app.services.deep_read import reset_turn_budget

    reset_turn_budget(_rk(project_id))


def _illustration_map(project_id: str) -> list[dict]:
    """[{path, caption}] for every illustration drawn this run — shipped to the client."""
    return list(_illustration_registry.get(_rk(project_id), []))


def _append_unreferenced_illustrations(project_id: str, text: str) -> str:
    """Guarantee every illustration drawn this run appears in the answer.

    The tool hands the model a markdown tag to place inline, which is the good case
    — the figure lands where it belongs in the prose. But two paths lose it:

      * HYBRID mode: Phase A (Gemini) drives the tools, then a SECOND model writes
        the user-facing answer from a synthesis prompt built out of papers and
        queries. It never sees tool results, so the tag cannot survive.
      * A single-model loop occasionally just forgets to paste it.

    Either way the user was charged for an image that would silently vanish. Anything
    unreferenced gets appended at the end — worse placement than inline, but visible.
    """
    figs = _illustration_registry.get(_rk(project_id), [])
    if not figs:
        return text
    body = text or ""
    missing = [f for f in figs if f"figure:{f['path']}" not in body]
    if not missing:
        return body
    tags = "\n\n".join(
        f"![{f.get('caption') or 'Illustration'}](figure:{f['path']})" for f in missing
    )
    return f"{body.rstrip()}\n\n{tags}"


def _cite_num(project_id: str, paper_id) -> int:
    """Return this paper's stable citation number, assigning the next one on
    first sight. Idempotent per paper_id within a run."""
    reg = _citation_registry.setdefault(_rk(project_id), {})
    pid = str(paper_id)
    n = reg.get(pid)
    if n is None:
        n = len(reg) + 1
        reg[pid] = n
    return n


def _citation_map(project_id: str) -> list[dict]:
    """[{n, id}] for everything cited-able this run — shipped to the client."""
    reg = _citation_registry.get(_rk(project_id), {})
    return [{"n": n, "id": pid} for pid, n in reg.items()]


# Matches one bracketed citation group: [12] or [1, 2, 3].
_CITE_RE = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


async def prune_uncited_papers(
    project_id: str, answer_text: str, conversation_id: str | None = None
) -> int:
    """Drop the papers THIS run added to THIS chat that the answer didn't cite.

    Runs AFTER the answer has been streamed (see the caller in ws.py), so it
    adds no user-perceived latency. Only this run's insertions
    (`_session_indexed_ids`) are candidates — papers from earlier turns are
    never touched. User-invested papers (pinned, noted, manually uploaded, or
    with a fetched PDF / indexed sections) are protected. Returns the number of rows
    removed.

    Conversation-aware in two ways:
      * the candidate list is keyed by (project, chat), so pruning one chat can't
        consider another chat's insertions;
      * an uncited paper is UNLINKED from this chat and its row deleted only when no
        other chat references it. A blind DELETE would tear a paper out from under a
        sibling chat that cites it.

    `conversation_id` is passed explicitly rather than read from the ContextVar
    because the caller runs after `run_research_agent` has returned.
    """
    key = run_key(project_id, conversation_id) if conversation_id else _rk(project_id)
    candidate_ids = set(_session_indexed_ids.get(key, []))
    if not candidate_ids:
        return 0

    # Resolve the [n] actually present in the answer back to paper ids.
    cited_nums: set[int] = set()
    for grp in _CITE_RE.findall(answer_text or ""):
        for part in grp.split(","):
            cited_nums.add(int(part.strip()))
    num_to_id = {entry["n"]: entry["id"] for entry in _citation_map(project_id)}
    cited_ids = {num_to_id[n] for n in cited_nums if n in num_to_id}

    to_delete = candidate_ids - cited_ids
    if not to_delete:
        _session_indexed_ids[key] = []
        return 0

    ids = [str(i) for i in to_delete]

    async def _do_delete() -> int:
        async with AsyncSessionLocal() as db:
            if conversation_id:
                # Unlink the unprotected candidates from this chat first…
                await db.execute(
                    text(
                        """
                        DELETE FROM research_conversation_papers link
                        USING research_papers rp
                        WHERE link.paper_id = rp.id
                          AND link.conversation_id = :cid
                          AND link.paper_id = ANY(:ids)
                          AND rp.added_by = 'ai'
                          AND NOT rp.pinned
                          AND rp.user_notes IS NULL
                          AND NOT rp.has_pdf
                          AND rp.sections_json IS NULL
                        """
                    ),
                    {"cid": str(conversation_id), "ids": ids},
                )
                # …then delete only the rows nothing references any more.
                result = await db.execute(
                    text(
                        """
                        DELETE FROM research_papers rp
                        WHERE rp.id = ANY(:ids)
                          AND rp.project_id = :pid
                          AND rp.added_by = 'ai'
                          AND NOT rp.pinned
                          AND rp.user_notes IS NULL
                          AND NOT rp.has_pdf
                          AND rp.sections_json IS NULL
                          AND NOT EXISTS (
                            SELECT 1 FROM research_conversation_papers l WHERE l.paper_id = rp.id
                          )
                        """
                    ),
                    {"ids": ids, "pid": str(project_id)},
                )
                await db.commit()
                return result.rowcount or 0

            # No conversation (pre-conversations caller): original whole-project delete.
            result = await db.execute(
                delete(ResearchPaper).where(
                    ResearchPaper.project_id == project_id,
                    ResearchPaper.id.in_(to_delete),
                    # Protect anything the user invested in. AI-added, unpinned,
                    # un-noted, no PDF, and not yet section-indexed only.
                    ResearchPaper.added_by == "ai",
                    ResearchPaper.pinned.is_(False),
                    ResearchPaper.user_notes.is_(None),
                    ResearchPaper.has_pdf.is_(False),
                    ResearchPaper.sections_json.is_(None),
                )
            )
            await db.commit()
            return result.rowcount or 0

    pruned = await with_deadlock_retry(_do_delete)
    _session_indexed_ids[key] = []
    if (rlog := _rlog_ctx.get()):
        try:
            rlog.log_phase(
                "prune", "n/a",
                details=f"candidates={len(candidate_ids)} cited={len(cited_ids)} pruned={pruned}",
            )
        except Exception:
            pass
    logger.info(
        "pruned %d uncited papers (project=%s, candidates=%d, cited=%d)",
        pruned, project_id[:8], len(candidate_ids), len(cited_ids),
    )
    return pruned


class _BudgetExceeded(Exception):
    """Raised inside search_and_index when the per-session paper cap is hit."""


class _AnswerNowRequested(Exception):
    """Raised inside any tool when the user clicks 'Answer Now' — handler synthesises from current state."""


# `key` is a run key (see run_key) — NOT a bare project id. Stopping one chat must not
# stop a sibling chat in the same project.
def set_cancel_flag(key: str) -> None:
    _cancel_flags.setdefault(key, _asyncio.Event()).set()


def clear_cancel_flag(key: str) -> None:
    if key in _cancel_flags:
        _cancel_flags[key].clear()


def _is_cancelled(key: str) -> bool:
    flag = _cancel_flags.get(key)
    return flag is not None and flag.is_set()


def set_answer_now_flag(key: str) -> None:
    _answer_now_flags.setdefault(key, _asyncio.Event()).set()


def clear_answer_now_flag(key: str) -> None:
    if key in _answer_now_flags:
        _answer_now_flags[key].clear()


def _is_answer_now_requested(key: str) -> bool:
    flag = _answer_now_flags.get(key)
    return flag is not None and flag.is_set()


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


# ─── Venue enrichment (background, off the answer critical path) ─────────────
#
# The venue-metric columns (sjr/h_index/sjr_quartile/publisher/paper_type/
# core_rank) are NEVER read by the ReAct loop or synthesis — the model only sees
# title/authors/year/venue-name/citations/abstract. They are consumed later by
# the frontend paper library (badges/filter/sort) and by BibTeX in edit mode. So
# `search_and_index` inserts raw rows and returns immediately; this runs after,
# in a detached task, enriches those rows, and UPDATEs the metric columns.

_backfill_tasks: set[_asyncio.Task] = set()


async def backfill_venue_metrics(pid: str, papers: list[dict]) -> int:
    """Enrich just-inserted papers and UPDATE their venue-metric columns.

    `papers` items carry {"id", "title", "venue", "doi"}. Runs a bounded width-8
    CrossRef/fuzzy fan-out (rapidfuzz scans offloaded to the CPU pool) plus a
    separate width-4 LLM-disambiguation tier, then executemany-UPDATEs only the
    rows that actually gained a non-None metric. Never drops a paper on failure.
    Returns the number of rows updated.
    """
    if not papers:
        return 0

    from app.review.venue_lookup import (
        lookup_venue_by_issn, lookup_venue_fuzzy,
        get_fuzzy_candidates, crossref_lookup, llm_disambiguate_venue, lookup_core,
    )
    from app.services.executors import run_cpu

    _CONF_KEYWORDS = {"conference", "symposium", "workshop", "proceedings", "congress", "meeting"}

    def _sjr_float(info: dict) -> float | None:
        return float(info["sjr"].replace(",", ".")) if info.get("sjr") else None

    def _h_int(info: dict) -> int | None:
        return int(info["h_index"]) if info.get("h_index") else None

    pending_llm: list[dict] = []

    async def enrich_one_paper(p: dict, client: httpx.AsyncClient) -> dict:
        """CrossRef + SJR/CORE lookup for one paper. NEVER raises — returns a
        metric-only patch dict keyed by id (all-None on failure). May append to
        `pending_llm` (a fuzzy miss needing LLM disambiguation) for the second
        tier to resolve in place."""
        venue_name = p.get("venue", "") or ""
        doi = p.get("doi")
        sjr_val = h_idx = quartile = pub = paper_type = core_rank = None
        cr: dict = {}
        needs_llm_candidates = None
        try:
            if doi:
                cr = await crossref_lookup(doi, client=client)
                paper_type = cr.get("type") or None
                pub = cr.get("publisher") or None
                for issn in cr.get("issns", []):
                    info = lookup_venue_by_issn(issn)
                    if info:
                        sjr_val = _sjr_float(info)
                        h_idx = _h_int(info)
                        quartile = info.get("quartile") or None
                        pub = pub or info.get("publisher") or None
                        break
                if not quartile and cr.get("container_title"):
                    info = await run_cpu(lookup_venue_fuzzy, cr["container_title"])
                    if info:
                        sjr_val = _sjr_float(info)
                        h_idx = _h_int(info)
                        quartile = info.get("quartile") or None

            is_conference = (
                paper_type == "proceedings-article"
                or any(w in venue_name.lower() for w in _CONF_KEYWORDS)
            )
            if is_conference:
                core_entry = None
                if cr.get("container_title"):
                    core_entry = await run_cpu(lookup_core, cr["container_title"])
                if not core_entry and venue_name:
                    core_entry = await run_cpu(lookup_core, venue_name)
                if core_entry:
                    core_rank = core_entry["rank"]

            if not quartile and venue_name:
                info = await run_cpu(lookup_venue_fuzzy, venue_name)
                if info:
                    sjr_val = _sjr_float(info)
                    h_idx = _h_int(info)
                    quartile = info.get("quartile") or None
                    pub = pub or info.get("publisher") or None
                else:
                    candidates = await run_cpu(get_fuzzy_candidates, venue_name)
                    if candidates:
                        needs_llm_candidates = candidates
        except Exception as e:  # pragma: no cover — defensive: never drop a paper
            logger.debug("enrich_one_paper failed for %r: %s", (p.get("title") or "")[:60], e)

        patch = {
            "id": p["id"],
            "sjr": sjr_val,
            "h_index": h_idx,
            "sjr_quartile": quartile,
            "publisher": pub,
            "paper_type": paper_type,
            "core_rank": core_rank,
        }
        if needs_llm_candidates:
            pending_llm.append({"patch": patch, "venue_name": venue_name, "candidates": needs_llm_candidates})
        return patch

    # Phase A1 — bounded width-8 fan-out over one shared keep-alive httpx client.
    _sem = _asyncio.Semaphore(8)
    async with httpx.AsyncClient(timeout=6.0) as _cr_client:
        async def _guarded(p: dict) -> dict:
            async with _sem:
                return await enrich_one_paper(p, _cr_client)

        patches = await _asyncio.gather(*(_guarded(p) for p in papers))

    # Phase A2 — LLM disambiguation second tier (width 4), patches in place.
    if pending_llm:
        _llm_sem = _asyncio.Semaphore(4)

        # One question per VENUE, not per paper: a batch of 15 papers is often a
        # handful of venues, and each repeat was another LLM call for the same answer.
        by_venue: dict[str, list[dict]] = {}
        for item in pending_llm:
            by_venue.setdefault(item["venue_name"], []).append(item)

        async def _resolve(items: list[dict]) -> None:
            first = items[0]
            async with _llm_sem:
                try:
                    info = await llm_disambiguate_venue(first["venue_name"], first["candidates"])
                except Exception as e:  # pragma: no cover — defensive
                    logger.debug("llm_disambiguate_venue failed for %r: %s", first["venue_name"], e)
                    return
            if not info:
                return
            for item in items:
                patch = item["patch"]
                patch["sjr"] = _sjr_float(info)
                patch["h_index"] = _h_int(info)
                patch["sjr_quartile"] = info.get("quartile") or None
                patch["publisher"] = patch["publisher"] or info.get("publisher") or None

        await _asyncio.gather(*(_resolve(i) for i in by_venue.values()))

    # Only UPDATE rows enrichment actually improved (skip all-None to save writes).
    _METRIC_KEYS = ("sjr", "h_index", "sjr_quartile", "publisher", "paper_type", "core_rank")
    updates = [pt for pt in patches if any(pt[k] is not None for k in _METRIC_KEYS)]
    if not updates:
        return 0
    updates.sort(key=lambda pt: str(pt["id"]))  # deterministic lock order

    async def _do_update() -> int:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SET LOCAL lock_timeout = '5s'"))
            # Update the TABLE, not the mapped class. An executemany UPDATE
            # against the ORM entity goes through SQLAlchemy 2.0's bulk-update
            # path, which either refuses outright —
            #   "bulk synchronize of persistent objects not supported when using
            #    bulk update with additional WHERE criteria"
            # — or, with synchronize_session=False, demands the primary key in
            # each params dict ("per-row ORM Bulk UPDATE by Primary Key").
            # Neither fits a WHERE built from bindparams. Going through
            # `__table__` uses Core semantics, where this is just an executemany
            # with bound parameters and there is no identity map to reconcile.
            #
            # Every venue backfill had been failing on the first of those errors
            # since the ORM upgrade. The caller catches and logs, so it degraded
            # to "enrichment silently never happens" rather than anything visible.
            stmt = (
                update(ResearchPaper.__table__)
                .where(ResearchPaper.id == bindparam("b_id"), ResearchPaper.project_id == pid)
                .values(
                    sjr=bindparam("b_sjr"),
                    h_index=bindparam("b_h_index"),
                    sjr_quartile=bindparam("b_sjr_quartile"),
                    publisher=bindparam("b_publisher"),
                    paper_type=bindparam("b_paper_type"),
                    core_rank=bindparam("b_core_rank"),
                )
            )
            await db.execute(
                stmt,
                [
                    {
                        "b_id": pt["id"],
                        "b_sjr": pt["sjr"],
                        "b_h_index": pt["h_index"],
                        "b_sjr_quartile": pt["sjr_quartile"],
                        "b_publisher": pt["publisher"],
                        "b_paper_type": pt["paper_type"],
                        "b_core_rank": pt["core_rank"],
                    }
                    for pt in updates
                ],
            )
            await db.commit()
            return len(updates)

    return await with_deadlock_retry(_do_update)


def _spawn_backfill(pid: str, payload: list[dict], conversation_id: str = "") -> None:
    """Fire-and-forget venue enrichment for just-inserted papers. Holds a strong
    task ref (create_task keeps only a weak one) so the loop can't GC it mid-run;
    the done-callback releases the ref.

    `conversation_id` is passed EXPLICITLY, not read from the ContextVar: this task is
    detached and can outlive the run, so it must carry the chat it belongs to for the
    invalidation broadcast (the client drops events for other chats)."""
    if not payload:
        return
    task = _asyncio.create_task(_run_backfill(pid, payload, conversation_id))
    _backfill_tasks.add(task)
    task.add_done_callback(_backfill_tasks.discard)


async def _run_backfill(pid: str, payload: list[dict], conversation_id: str = "") -> None:
    try:
        updated = await backfill_venue_metrics(pid, payload)
        if updated:
            try:
                from app.routers.ws import broadcast_to_project
                await broadcast_to_project(
                    pid,
                    {"type": "research_papers_updated", "conversation_id": conversation_id or None},
                )
            except Exception as e:  # pragma: no cover — broadcast is best-effort
                logger.debug("papers_updated broadcast failed (project=%s): %s", pid[:8], e)
    except _asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning("venue backfill failed (project=%s): %s", pid[:8], e)


# ─── Abstract embedding (background, off the answer critical path) ───────────
#
# search_collection needs a cached abstract_embedding per paper. We warm those
# vectors in the background right after insert (same fire-and-forget lifecycle as
# venue enrichment) so the common case is free. embed_missing_abstracts is also
# the lazy BACKSTOP called synchronously inside search_collection — the background
# task is an optimization; this function is the invariant ("vectors always exist
# when retrieval runs"), which matters because create_task work dies on restart.
# Reuses graph_builder._ensure_embeddings so the vector written here is byte-for-
# byte what the knowledge graph would compute (same text formula + model).

_embed_tasks: set[_asyncio.Task] = set()


async def embed_missing_abstracts(pid: str, ids: list[str] | None = None) -> int:
    """Embed papers in this project that lack a cached abstract_embedding and
    persist the vectors. When `ids` is given, restrict to those rows (the
    just-inserted batch); otherwise sweep the whole project. Idempotent — papers
    that already have a vector are skipped by _ensure_embeddings. Returns the
    number newly embedded."""
    async with AsyncSessionLocal() as db:
        stmt = (
            select(ResearchPaper)
            .options(undefer(ResearchPaper.abstract_embedding))
            .where(
                ResearchPaper.project_id == pid,
                ResearchPaper.abstract_embedding.is_(None),
            )
        )
        if ids:
            stmt = stmt.where(ResearchPaper.id.in_(ids))
        papers = list((await db.execute(stmt)).scalars().all())
        if not papers:
            return 0
        await _ensure_embeddings(db, papers)  # embeds + flushes the new vectors
        await db.commit()
        return len(papers)


def _spawn_embed(pid: str, ids: list[str]) -> None:
    """Fire-and-forget abstract embedding for just-inserted papers. Strong task
    ref (create_task keeps only a weak one) so the loop can't GC it mid-run."""
    if not ids:
        return
    task = _asyncio.create_task(_run_embed(pid, ids))
    _embed_tasks.add(task)
    task.add_done_callback(_embed_tasks.discard)


async def _run_embed(pid: str, ids: list[str]) -> None:
    try:
        n = await embed_missing_abstracts(pid, ids)
        if n:
            logger.info("[COLLECTION] embedded %d new abstracts (project=%s)", n, pid[:8])
    except _asyncio.CancelledError:
        raise
    except Exception as e:  # best-effort — the lazy backstop re-embeds on demand
        logger.warning("abstract embedding failed (project=%s): %s", pid[:8], e)


# ─── Tools ───────────────────────────────────────────────────────────────────

async def _run_search_task(
    pid: str,
    query: str,
    *,
    num_results: int = 50,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    min_citations: int | None = None,
    sort: str = "relevance",
    open_access_only: bool = False,
    offset: int = 0,
    enforce_budget: bool = True,
    assign_citations: bool = True,
) -> dict:
    """Core of one search: SS query → dedup → raw insert → background enrichment →
    summary. Returns the summary dict (``indexed``, ``total_found``, ``papers``).

    Raises ``_asyncio.CancelledError`` (user stop) and ``_AnswerNowRequested`` like
    the tool always did; raises ``_BudgetExceeded`` only when ``enforce_budget`` is
    True (the parallel executor sets it False and enforces the cap centrally so an
    individual task can't cancel its siblings mid-wave). When ``assign_citations``
    is False, each paper carries an internal ``_db_id`` but no ``n``/``cite_as`` —
    the caller assigns citation numbers serially (deterministic order).
    """
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    status = f'Searching: "{query[:50]}"'
    if venue: status += f" in {venue}"
    if offset: status += f" (offset {offset})"
    await _send_status("Search", status, "var(--accent-2)")

    # Query Semantic Scholar and OpenAlex CONCURRENTLY. SS is gated at 1 RPS by
    # its throttle; OpenAlex has an independent ~10 RPS gate, so it overlaps the
    # SS wait instead of queuing behind it — that overlap is what makes the
    # compiler's parallel searches actually parallel. OpenAlex only ADDS coverage;
    # SS wins on dedup collisions. Either source failing degrades gracefully.
    #
    # EXCEPTION — venue-filtered searches go through GOOGLE SCHOLAR, not SS/OpenAlex.
    # SS's venue filter works for major CS conferences but is brittle on the long tail
    # (journals needing exact names, workshops), and OpenAlex ignores venue entirely.
    # Google Scholar's `source:"<venue>"` operator is far more forgiving (accepts
    # acronyms AND full names). GS returns no abstracts, so we enrich them OpenAlex-first
    # (fast ~10 RPS gate; SS match only for the residue). GS `num` caps at 20/page.
    _t_search = time.monotonic()
    if _data_source_ctx.get() == "patent":
        # Patent mode → Google Patents (snippet-only; no venue/citations/OpenAlex).
        papers = await _asyncio.to_thread(
            search_patents, query, min(num_results, 100), min_year, max_year,
            "new" if sort == "citations" else "relevance",
        )
    elif venue:
        papers = await _asyncio.to_thread(
            search_google_scholar, query, min(num_results, 20), venue, min_year, max_year, offset,
        )
        if papers:
            papers = await enrich_with_abstracts_oa_first(papers)
            # We filtered on `venue` via GS `source:"…"`, so that IS the venue —
            # stamp it deterministically. GS's own venue parse is noisy (bare hosts
            # like "openreview.net") and an OpenAlex title match can point at a
            # different-venue version, so neither is trustworthy for the label here.
            for p in papers:
                p["venue"] = venue
    else:
        ss_res, oa_res = await _asyncio.gather(
            search_semantic_scholar_bulk(
                query, venue=venue, min_year=min_year, max_year=max_year,
                sort=sort, open_access_only=open_access_only,
                limit=min(num_results, 100), offset=offset,
            ),
            search_openalex_bulk(
                query, venue=venue, min_year=min_year, max_year=max_year,
                sort=sort, open_access_only=open_access_only,
                limit=min(num_results, 100), offset=offset,
            ),
            return_exceptions=True,
        )
        ss_papers = ss_res if isinstance(ss_res, list) else []
        oa_papers = oa_res if isinstance(oa_res, list) else []
        papers = _merge_dedup_papers(ss_papers, oa_papers)
    _search_secs = time.monotonic() - _t_search
    if not papers:
        await _send_status("Search", f"No {_noun()} found", "var(--err)")
        return {"indexed": 0, "total_found": 0, "papers": [],
                "message": "No papers found. Try different keywords."}

    # Deduplicate against THIS CHAT's collection, not the whole project. A paper
    # another chat already holds must still surface here — otherwise it would be
    # skipped as a "duplicate" and never linked, leaving this chat unable to cite it.
    # (The row itself is still deduped by the (project, title) constraint on insert.)
    cid = _current_conversation_id_ctx.get()
    async with AsyncSessionLocal() as db:
        existing_q = select(ResearchPaper.title).where(ResearchPaper.project_id == pid)
        if cid:
            existing_q = existing_q.where(
                ResearchPaper.id.in_(
                    select(ResearchConversationPaper.paper_id).where(
                        ResearchConversationPaper.conversation_id == cid
                    )
                )
            )
        existing_rows = await db.execute(existing_q)
        existing_titles = {row[0] for row in existing_rows.all()}

    new_papers = [p for p in papers if p.get("title", "") not in existing_titles]

    # Citation post-filter (SS has no minCitationCount param)
    if min_citations:
        new_papers = [p for p in new_papers if (p.get("citations") or 0) >= min_citations]

    already_have = len(papers) - len(new_papers)

    if not new_papers:
        await _send_status("Indexed", f"All {len(papers)} {_noun(len(papers))} already in collection", "var(--ok)")
        return {"indexed": 0, "total_found": len(papers), "already_indexed": already_have,
                "message": "All found papers are already in your collection.", "papers": [],
                "budget_hit": _session_indexed_count.get(_rk(pid), 0) >= settings.research_paper_budget}

    await _send_status("Found", f"Found {len(papers)} {_noun(len(papers))} ({already_have} already indexed, adding {len(new_papers)} new)...", "var(--ok)")

    # Build RAW rows — venue metrics (sjr/h_index/sjr_quartile/publisher/
    # paper_type/core_rank) are left None and backfilled asynchronously AFTER
    # insert (see backfill_venue_metrics). The LLM answer never reads these
    # fields, so enrichment is off the critical path: insert immediately, return,
    # and let a detached task fill the metrics in. The client-generated `id` is
    # what the backfill UPDATE later targets.
    raw_rows: list[dict] = [
        {
            "id": uuid4(),
            "project_id": pid,
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year"),
            "venue": p.get("venue", ""),
            "doi": p.get("doi"),
            "abstract": p.get("abstract") or p.get("snippet", ""),
            "abstract_source": "full" if p.get("abstract") else ("snippet" if p.get("snippet") else "none"),
            "link": p.get("link", ""),
            "citations": p.get("citations", 0),
            "sjr": None,
            "h_index": None,
            "sjr_quartile": None,
            "publisher": None,
            "paper_type": None,
            "core_rank": None,
            "added_by": "ai",
            "source": p.get("source"),  # "patent" for Google Patents; None for papers
        }
        for p in new_papers
    ]

    # Sort by title so concurrent batches lock keys in the same deterministic
    # order (deadlock avoidance), then insert in one short-lived TX. ON CONFLICT
    # DO NOTHING is idempotent, so retrying on 40P01 is safe.
    raw_rows.sort(key=lambda r: r["title"])

    _t_insert = time.monotonic()
    if not raw_rows:
        indexed = 0
    else:
        async def _do_insert() -> int:
            async with AsyncSessionLocal() as db:
                await db.execute(text("SET LOCAL lock_timeout = '5s'"))
                stmt = (
                    pg_insert(ResearchPaper)
                    .values(raw_rows)
                    .on_conflict_do_nothing(index_elements=["project_id", "title"])
                    .returning(ResearchPaper.id)
                )
                # Count the ids actually returned — the true number of NEW rows
                # (ON CONFLICT DO NOTHING omits conflicts). We can't use
                # result.rowcount: psycopg3 reports -1 ("unknown") for this
                # statement shape, and `rowcount or 0` lets that -1 through (only
                # None/0 are caught) — that's what surfaced "Added -1 new papers"
                # and drove the session paper-budget counter negative.
                result = await db.execute(stmt)
                inserted = len(result.fetchall())
                await db.commit()
                return inserted

        indexed = await with_deadlock_retry(_do_insert)
    _insert_secs = time.monotonic() - _t_insert

    # Fire venue enrichment in the background — it enriches these rows and UPDATEs
    # the metric columns without blocking the answer. Spawned BEFORE the budget
    # raise below so enrichment still runs on the budget-exceeded pause path.
    if raw_rows:
        _spawn_backfill(pid, [
            {"id": r["id"], "title": r["title"], "venue": r["venue"], "doi": r["doi"]}
            for r in raw_rows
        ], conversation_id=cid)
        # Warm abstract embeddings for search_collection in the background — same
        # detached lifecycle as venue enrichment, off the answer critical path.
        _spawn_embed(pid, [str(r["id"]) for r in raw_rows])

    await _send_status("Indexed", f"Added {indexed} new {_noun(indexed)} to collection", "var(--ok)")
    if (rlog := _rlog_ctx.get()):
        rlog.log_search(query, len(papers))
        rlog.log_index(indexed, len(papers) - indexed)
        rlog.log_phase(
            "search_and_index", settings.research_tool_model,
            details=(
                f"ss_search={_search_secs:.2f}s insert={_insert_secs:.2f}s "
                f"papers={len(new_papers)} enrichment=deferred(background)"
            ),
        )

    _session_indexed_count[_rk(pid)] = _session_indexed_count.get(_rk(pid), 0) + indexed
    # Record this run's inserted ids as prune candidates. Conflict-skipped ids
    # (rare; we dedupe by title pre-insert) just become no-op deletes later.
    if raw_rows:
        _session_indexed_ids.setdefault(_rk(pid), []).extend(str(r["id"]) for r in raw_rows)
    budget_hit = _session_indexed_count[_rk(pid)] >= settings.research_paper_budget
    if budget_hit and enforce_budget:
        raise _BudgetExceeded(
            f"Budget of {settings.research_paper_budget} papers reached "
            f"(session total: {_session_indexed_count[_rk(pid)]})"
        )

    # Build the summary for the caller. Attach a STABLE citation number to each
    # paper (keyed by DB id) so the model cites [n] and the client resolves the
    # click to the exact paper. One id lookup for every title we surface.
    titles = [p.get("title", "") for p in papers if p.get("title")]
    title_to_id: dict[str, str] = {}
    if titles:
        async with AsyncSessionLocal() as db:
            id_rows = await db.execute(
                select(ResearchPaper.id, ResearchPaper.title).where(
                    ResearchPaper.project_id == pid,
                    ResearchPaper.title.in_(titles),
                )
            )
            title_to_id = {t: str(i) for i, t in id_rows.all()}

    # Make every paper we're about to hand the model visible in this chat. Covers
    # rows we just inserted AND rows that already existed in another chat (the
    # ON CONFLICT DO NOTHING insert returns no id for those, so linking by resolved
    # title is the only way they become citable here).
    if cid and title_to_id:
        try:
            async with AsyncSessionLocal() as db:
                await _convs.link_papers(db, cid, list(title_to_id.values()), added_by="ai")
        except Exception as link_err:
            logger.warning("could not link papers to conversation %s: %r", cid[:8], link_err)

    summaries = []
    for p in papers:
        abstract = p.get("abstract") or p.get("snippet", "")
        entry = {
            "title": p.get("title", ""),
            "authors": p.get("authors", ""),
            "year": p.get("year"),
            "venue": p.get("venue", ""),
            "citations": p.get("citations", 0),
            "abstract": abstract,  # full abstract — the LLM needs the complete text
        }
        db_id = title_to_id.get(p.get("title", ""))
        if db_id:
            entry["_db_id"] = db_id
            if assign_citations:
                entry["n"] = _cite_num(pid, db_id)
                entry["cite_as"] = f"[{entry['n']}]"
        summaries.append(entry)
    return {"indexed": indexed, "total_found": len(papers),
            "already_indexed": already_have, "papers": summaries,
            "budget_hit": budget_hit}


@tool
async def search_and_index(
    query: str,
    num_results: int = 50,
    venue: str | None = None,
    min_year: int | None = None,
    max_year: int | None = None,
    min_citations: int | None = None,
    sort: str = "relevance",
    open_access_only: bool = False,
    offset: int = 0,
) -> str:
    """Search Semantic Scholar for papers and add them to the research collection.
    Abstracts, citation counts and PDF links are returned directly — no separate enrichment step.

    Args:
        query: Search query — topic keywords or specific paper title.
        num_results: Number of results to fetch (default 50, max 100).
        venue: Venue filter using SS native names — e.g. "NeurIPS", "ICML", "ICLR", "AAAI", "CCS", "CVPR", "USENIX", "NDSS". Do NOT put venue names in the query string.
        min_year: Only index papers published this year or later (e.g. 2022).
        max_year: Only index papers published this year or earlier (e.g. 2024).
        min_citations: Only index papers with at least this many citations (post-filter).
        sort: "relevance" (default) or "citations" (most-cited first).
        open_access_only: True = only return papers with a freely available PDF.
        offset: Pagination offset (0 = first batch, 50 = second batch).
    """
    pid = _current_project_id_ctx.get()
    # Per-search cap so one query can't flood the collection, and enforce_budget=False
    # so the ReAct loop paces on reasoning STEPS (recursion ceiling), not a raw
    # 50-paper wall. prune + relevance-selection clean the result; the cap avoids
    # paying to fetch+embed papers we'd immediately delete.
    result = await _run_search_task(
        pid, query,
        num_results=min(num_results, settings.research_react_search_cap),
        venue=venue, min_year=min_year, max_year=max_year,
        min_citations=min_citations, sort=sort, open_access_only=open_access_only,
        offset=offset, enforce_budget=False, assign_citations=True,
    )
    # Reproduce the exact original tool payloads (internal `_db_id`/`budget_hit`/
    # `already_indexed` plumbing is for the compiler path only).
    if result.get("message") == "No papers found. Try different keywords.":
        return json.dumps({"indexed": 0, "message": result["message"]})
    if result.get("message") == "All found papers are already in your collection.":
        return json.dumps({"indexed": 0, "total_found": result["total_found"],
                           "already_indexed": result["already_indexed"],
                           "message": result["message"], "papers": []})
    papers = result.get("papers", [])
    for p in papers:
        p.pop("_db_id", None)
    return json.dumps({"indexed": result["indexed"],
                       "total_found": result["total_found"], "papers": papers})


def _score_collection(query_vec, vectors, bm25_b64, query_text):
    """Pure-CPU hybrid scorer for collection search — offloaded via run_cpu so the
    NumPy/BM25 work stays off the event loop. Returns (cosine, hybrid) arrays:

      - cosine — the interpretable query↔abstract relevance signal; drives the
        coverage gate and the per-match score shown to the model.
      - hybrid — 0.6·cosine + 0.4·BM25 (same weights as the review/PDF paths);
        drives ranking so exact keyword/author hits aren't lost to embedding drift.
    """
    import numpy as np

    n = len(vectors)
    q = np.asarray(query_vec, dtype=np.float32)
    q = q / (np.linalg.norm(q) + 1e-9)
    V = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(V, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    cosine = (V / norms) @ q

    if bm25_b64 and query_text.strip():
        try:
            bm25 = pickle.loads(base64.b64decode(bm25_b64))
            bm = np.asarray(bm25.get_scores(query_text.lower().split()), dtype=np.float32)
            bm_max = bm.max()
            if bm_max > 0:
                bm = bm / bm_max
        except Exception:
            bm = np.zeros(n, dtype=np.float32)
    else:
        bm = np.zeros(n, dtype=np.float32)

    return cosine, 0.6 * cosine + 0.4 * bm


async def retrieve_from_collection(pid: str, query: str, top_k: int | None = None) -> dict:
    """Semantic retrieval over papers ALREADY indexed for this project.

    Shared CORE behind two entry points — the ``search_collection`` ReAct tool and
    ``source="collection"`` tasks in the LLMCompiler DAG — mirroring how the
    ``search_and_index`` tool wraps ``_run_search_task``. Returns the SAME result
    contract as ``_run_search_task`` so the compiler's dedup / citation-assignment /
    joiner machinery treats a collection task identically to an external search:

        {"indexed": 0, "total_found": N, "papers": [{_db_id, title, authors, year,
          venue, citations, abstract, score}], "coverage": "...", "message": "..."}

    ``indexed`` is always 0 (a collection lookup adds no rows); ``total_found`` is
    the number of relevant papers surfaced — the field the joiner judges coverage
    on. Papers carry ``_db_id`` but NOT ``n``/``cite_as``; the caller assigns
    citation numbers (the tool immediately; the compiler in its serial post-gather
    pass) so numbering stays deterministic. Honors cancel / answer-now like every
    other tool core."""
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    keep = min(top_k or settings.collection_search_top_k, settings.collection_search_top_k)

    def _empty(message: str) -> dict:
        return {"indexed": 0, "total_found": 0, "papers": [], "coverage": "low", "message": message}

    # Load the collection with the (deferred) embedding column undeferred.
    async with AsyncSessionLocal() as db:
        papers = list((await db.execute(
            select(ResearchPaper)
            .options(undefer(ResearchPaper.abstract_embedding))
            .where(ResearchPaper.project_id == pid, _conv_filter())
        )).scalars().all())

        if not papers:
            return _empty("Collection is empty. Use search_and_index to add papers.")

        # Lazy backstop — guarantee every paper has a vector even if the background
        # embed task hasn't finished or died on a restart. No-op when already warm.
        try:
            await _ensure_embeddings(db, papers)
        except Exception as e:
            logger.warning("[COLLECTION] lazy embedding failed (project=%s): %s", pid[:8], e)

        # Snapshot everything we need into plain dicts BEFORE commit (commit expires
        # ORM attributes; the vectors are already in memory so this touches no IO).
        rows = [{
            "id": str(p.id), "title": p.title or "", "authors": p.authors or "",
            "year": p.year, "venue": p.venue or "", "citations": p.citations or 0,
            "abstract": p.abstract or "", "vector": p.abstract_embedding,
        } for p in papers]
        try:
            await db.commit()  # persist any freshly-embedded vectors for next time
        except Exception:
            pass

    # Only papers with a usable vector can be scored.
    scored = [r for r in rows if r["vector"]]
    if not scored:
        return _empty("No embedded abstracts available yet — use search_and_index.")

    # Embed the query with the SAME model as the abstracts so vectors are comparable.
    try:
        query_vec = (await _embed_texts([query]))[0]
    except Exception as e:
        logger.warning("[COLLECTION] query embed failed (project=%s): %s", pid[:8], e)
        return _empty("Could not embed the query — use search_and_index instead.")

    texts = [r["abstract"] or r["title"] for r in scored]
    vectors = [r["vector"] for r in scored]
    bm25_b64 = await run_cpu(_build_bm25_b64, texts)
    cosine, hybrid = await run_cpu(_score_collection, query_vec, vectors, bm25_b64, query)

    import numpy as np
    order = np.argsort(hybrid)[::-1]
    max_cos = float(cosine.max())

    # Candidate pool by hybrid rank, floored on cosine. The floor is a NOISE FILTER,
    # not a decision gate: below it, papers are irrelevant and would only mislead.
    floor = settings.collection_search_floor
    pool = [int(i) for i in order[: settings.collection_search_candidates] if float(cosine[i]) >= floor]

    if not pool:
        # Nothing clears the floor — an EMPTY result is itself the "go search" signal.
        return _empty(
            f"No paper in the collection is relevant enough "
            f"(best match {max_cos:.2f} < floor {floor:.2f}). "
            f"Call search_and_index to fetch papers on this topic."
        )

    # Optional cross-encoder rerank (gated by rerank_enabled + key). Reorders the
    # floored pool and falls back to hybrid order on any error — reuses the exact
    # reranker the "Ask with AI" path uses. _i maps a candidate back to its row.
    if settings.rerank_enabled and settings.rerank_api_key:
        cand = [{"text": scored[i]["abstract"] or scored[i]["title"], "_i": i} for i in pool]
        try:
            reranked = await rerank_chunks(query, cand, keep)
            chosen = [c["_i"] for c in reranked]
        except Exception as e:
            logger.warning("[COLLECTION] rerank failed (project=%s): %s — hybrid order", pid[:8], e)
            chosen = pool[:keep]
    else:
        chosen = pool[:keep]

    out_papers = []
    for i in chosen:
        r = scored[i]
        out_papers.append({
            "title": r["title"], "authors": r["authors"], "year": r["year"],
            "venue": r["venue"], "citations": r["citations"],
            "abstract": r["abstract"],  # full abstract — the LLM needs the complete text
            "score": round(float(cosine[i]), 3),
            "_db_id": r["id"],  # caller assigns the [n] citation number
        })

    coverage = "high" if max_cos >= settings.collection_search_high else "partial"
    msg = ("The collection covers this — answer from these papers."
           if coverage == "high"
           else "Partial coverage — answer what you can; call search_and_index for any gaps.")
    return {"indexed": 0, "total_found": len(out_papers), "papers": out_papers,
            "coverage": coverage, "message": msg}


@tool
async def search_collection(query: str, top_k: int = 5) -> str:
    """Semantically search the papers ALREADY in the research collection.

    Use this FIRST for follow-up questions about papers you likely already have
    (e.g. "what does the collection say about X", "compare the RL papers",
    "which indexed papers use contrastive learning"). It embeds the query and
    finds the closest indexed abstracts — no external Scholar/OpenAlex call, so
    it is fast and free. Prefer it over search_and_index whenever the answer might
    already be in the collection.

    Read the returned "coverage" field to decide what to do next:
      - "high"    → the collection covers this; answer from these abstracts.
      - "partial" → some overlap; answer what you can, then optionally call
                    search_and_index for the gaps.
      - "low"     → matches is empty; the collection does NOT cover this, so call
                    search_and_index to fetch fresh papers.

    Args:
        query: Natural-language question or topic to look up in the collection.
        top_k: Max papers to return (default 5).
    """
    pid = _current_project_id_ctx.get()
    result = await retrieve_from_collection(pid, query, top_k)

    # Assign stable [n] citation numbers and reshape into the tool's match payload.
    matches = []
    for p in result.get("papers", []):
        dbid = p.get("_db_id")
        n = _cite_num(pid, dbid) if dbid else None
        matches.append({
            "id": dbid, "n": n, "cite_as": f"[{n}]" if n else None,
            "title": p["title"], "authors": p["authors"], "year": p["year"],
            "venue": p["venue"], "citations": p["citations"],
            "score": p.get("score"),
            "abstract": p["abstract"],
        })

    coverage = result.get("coverage", "low")
    if matches:
        await _send_status(
            "Collection",
            f"{len(matches)} relevant {_noun(1)}(s) in collection (coverage: {coverage})",
            "var(--accent-2)",
        )
    return json.dumps({"query": query, "coverage": coverage,
                       "matches": matches, "message": result.get("message", "")})


@tool
async def get_collection_summary() -> str:
    """Get a summary of all papers currently in the research collection.
    Call this to see what papers are already indexed before searching for more.
    """
    pid = _current_project_id_ctx.get()
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    await _send_status("Collection", "Reviewing the collection", "var(--accent-3)")

    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(ResearchPaper)
            .where(ResearchPaper.project_id == pid, _conv_filter())
            .order_by(ResearchPaper.created_at.desc())
        )
        papers = result.scalars().all()

    if not papers:
        return json.dumps({"total": 0, "papers": [], "message": "Collection is empty. Use search_and_index to add papers."})

    # A big collection goes out as a catalogue. With every abstract attached one call
    # returned 342k characters (~85k tokens), which each later step then re-read.
    # Abstracts are never shortened: the model picks papers from the catalogue and
    # gets those few in full from search_collection.
    catalogue = len(papers) > _SUMMARY_ABSTRACT_LIMIT
    summaries = []
    for p in papers:
        abstract = p.abstract or ""
        n = _cite_num(pid, p.id)
        summaries.append({
            "id": str(p.id),
            "n": n,
            "cite_as": f"[{n}]",
            "title": p.title,
            "authors": p.authors,
            "year": p.year,
            "venue": p.venue or "",
            "citations": p.citations,
            # full abstract — the LLM needs the complete text
            **({} if catalogue else {"abstract": abstract}),
        })

    out: dict = {"total": len(summaries), "papers": summaries}
    if catalogue:
        out["message"] = (
            "Titles only. Call search_collection(query, top_k) to get the full abstracts "
            "of the papers relevant to your question."
        )
    return json.dumps(out)


@tool
async def remove_paper_from_collection(paper_title: str) -> str:
    """Remove a paper from the collection by title.

    Args:
        paper_title: The title of the paper to remove (exact or partial match).
    """
    pid = _current_project_id_ctx.get()
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    await _send_status("Collection", f"Removing “{paper_title[:60]}”", "var(--accent-3)")

    # Stage 1 — resolve pattern → concrete (id, title). SELECT-only, no
    # deadlock surface against concurrent inserts.
    async with AsyncSessionLocal() as db:
        row = (await db.execute(
            select(ResearchPaper.id, ResearchPaper.title).where(
                ResearchPaper.project_id == pid,
                _conv_filter(),
                ResearchPaper.title.ilike(f"%{paper_title}%"),
            ).limit(1)
        )).first()

    if not row:
        return json.dumps({"removed": False, "message": f"Paper not found: {paper_title}"})

    paper_id, title = row[0], row[1]

    async def _do_delete():
        async with AsyncSessionLocal() as db:
            await db.execute(text("SET LOCAL lock_timeout = '5s'"))
            await db.execute(delete(ResearchPaper).where(ResearchPaper.id == paper_id))
            await db.commit()

    await with_deadlock_retry(_do_delete)
    return json.dumps({"removed": True, "title": title})


@tool
async def remove_papers_from_collection(paper_titles: list[str]) -> str:
    """Remove multiple papers from the collection in one call.
    Use this instead of calling remove_paper_from_collection repeatedly.

    Args:
        paper_titles: List of paper titles to remove (exact or partial match).
    """
    pid = _current_project_id_ctx.get()
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    if not paper_titles:
        return json.dumps({"removed": 0, "titles": []})

    # Stage 1 — resolve patterns → concrete (id, title) pairs. SELECTs only;
    # no exclusive locks, so this stage cannot deadlock against inserts.
    async with AsyncSessionLocal() as db:
        matched: list[tuple] = []
        seen_ids: set = set()
        for pattern in paper_titles:
            row = (await db.execute(
                select(ResearchPaper.id, ResearchPaper.title).where(
                    ResearchPaper.project_id == pid,
                    _conv_filter(),
                    ResearchPaper.title.ilike(f"%{pattern}%"),
                ).limit(1)
            )).first()
            if row and row[0] not in seen_ids:
                seen_ids.add(row[0])
                matched.append((row[0], row[1]))

    if not matched:
        await _send_status("Removed", f"Removed 0 {_noun()}", "var(--ok)")
        return json.dumps({"removed": 0, "titles": []})

    # Stage 2 — sort by id (stringified UUID) so concurrent callers acquire
    # row locks in identical order, then issue a single batched DELETE.
    matched.sort(key=lambda r: str(r[0]))
    ids = [r[0] for r in matched]
    titles = [r[1] for r in matched]

    async def _do_delete():
        async with AsyncSessionLocal() as db:
            await db.execute(text("SET LOCAL lock_timeout = '5s'"))
            await db.execute(delete(ResearchPaper).where(ResearchPaper.id.in_(ids)))
            await db.commit()

    await with_deadlock_retry(_do_delete)
    await _send_status("Removed", f"Removed {len(titles)} {_noun(len(titles))}", "var(--ok)")
    return json.dumps({"removed": len(titles), "titles": titles})


@tool
async def fetch_patent_abstracts(citations: list[int] | None = None, limit: int = 10) -> str:
    """Read the FULL abstract off a patent's own page.

    Patent search results carry only a 1–2 sentence SNIPPET — enough to judge
    relevance, never enough to describe the invention. This scrapes the patent
    page we already have the link to, stores the complete abstract in the
    collection, and returns it.

    The same scrape also stores the patent's description and claims for the USER
    to read in Read Mode and ask questions about. You get the abstract back, not
    the full text — so describe the invention from the abstract, and point the
    user to Read Mode when they want the claims.

    Use it in patent mode after search_and_index, for the patents you are
    actually going to write about. Every page is a paid scrape, so pass the
    specific [n] numbers that matter instead of sweeping the whole collection.
    Patents whose abstract was already fetched are skipped, so re-calling is safe.

    Args:
        citations: The [n] citation numbers of the patents to read, e.g. [3, 7].
            Omit to take the patents in this chat that still only have a snippet.
        limit: Max pages to scrape in one call (default 10, hard cap 25).
    """
    from uuid import UUID
    from app.services import firecrawl as fc

    pid = _current_project_id_ctx.get()
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    if not fc.is_configured():
        return json.dumps({
            "fetched": 0, "patents": [],
            "message": "Patent page scraping is not configured (FIRECRAWL_API_KEY unset) — "
                       "answer from the snippets already in the collection, and say the "
                       "abstracts are truncated.",
        })

    limit = max(1, min(int(limit or 10), 25))

    # [n] → paper id via the registry that handed out those numbers this run.
    wanted_ids: set | None = None
    if citations:
        reg = _citation_registry.get(_rk(pid), {})
        by_n = {n: paper_id for paper_id, n in reg.items()}
        wanted_ids = set()
        for n in citations:
            raw = by_n.get(n)
            if not raw:
                continue
            try:
                wanted_ids.add(UUID(str(raw)))
            except ValueError:
                continue
        if not wanted_ids:
            return json.dumps({
                "fetched": 0, "patents": [],
                "message": "None of those [n] numbers match a patent in this chat. "
                           "Call with no arguments to fetch every snippet-only patent.",
            })

    q = select(
        ResearchPaper.id, ResearchPaper.title, ResearchPaper.link, ResearchPaper.abstract_source,
    ).where(
        ResearchPaper.project_id == pid,
        _conv_filter(),
        ResearchPaper.source == "patent",
        ResearchPaper.link.isnot(None),
        ResearchPaper.link != "",
    )
    q = q.where(ResearchPaper.id.in_(wanted_ids)) if wanted_ids else q.where(
        ResearchPaper.abstract_source != "full"
    )
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(q)).all()

    already_full = [r for r in rows if r[3] == "full"]
    todo = [r for r in rows if r[3] != "full"][:limit]
    if not todo:
        if already_full:
            msg = "Those patents already have their full abstract in the collection."
        elif wanted_ids:
            msg = ("Those [n] numbers aren't patents with a page link in this chat — "
                   "only patents indexed from a patent search can be read this way.")
        else:
            msg = "No snippet-only patents with a link in this chat — nothing to fetch."
        return json.dumps({"fetched": 0, "patents": [], "message": msg})

    await _send_status(
        "Reading", f"Opening {len(todo)} patent page(s) for the full text...", "var(--accent-2)"
    )
    _t0 = time.monotonic()
    try:
        scraped = await fc.fetch_patent_documents([r[2] for r in todo])
    except fc.FirecrawlUnavailable as e:
        # Account-level failure (bad key / no credits) — tell the model plainly so
        # it falls back to snippets instead of retrying the same wall.
        await _send_status("Reading", str(e), "var(--err)")
        return json.dumps({"fetched": 0, "patents": [], "message": f"{e}. Use the snippets instead."})

    fetched, failed = [], []
    for paper_id, title, link, _src in todo:
        doc = scraped.get(link) or {}
        abstract = doc.get("abstract")
        if abstract:
            fetched.append({
                "id": paper_id, "title": title, "abstract": abstract,
                # The same credit already paid for the whole page — keep the
                # Description + Claims for Read Mode and Ask with AI.
                "full_text": doc.get("full_text") or "",
                "section_names": [s["name"] for s in doc.get("sections", [])],
            })
        else:
            failed.append(title)

    if fetched:
        async def _do_update():
            async with AsyncSessionLocal() as db:
                await db.execute(text("SET LOCAL lock_timeout = '5s'"))
                for f in fetched:
                    values = {
                        "abstract": f["abstract"],
                        "abstract_source": "full",
                        # The cached vector was built from the snippet — drop it
                        # so the re-embed below rebuilds it from the real text.
                        "abstract_embedding": None,
                    }
                    if f["full_text"]:
                        values["full_text"] = f["full_text"]
                        values["full_text_source"] = "firecrawl"
                        # Chunks cached from a previous (snippet-era) index would
                        # shadow the new text; drop them so Ask with AI re-indexes.
                        values["sections_json"] = None
                    await db.execute(
                        update(ResearchPaper).where(ResearchPaper.id == f["id"]).values(**values)
                    )
                await db.commit()

        await with_deadlock_retry(_do_update)
        _spawn_embed(pid, [str(f["id"]) for f in fetched])
        try:
            from app.routers.ws import broadcast_to_project
            await broadcast_to_project(pid, {
                "type": "research_papers_updated",
                "conversation_id": _current_conversation_id_ctx.get() or None,
            })
        except Exception as e:  # pragma: no cover — broadcast is best-effort
            logger.debug("papers_updated broadcast failed (project=%s): %s", pid[:8], e)

    with_text = sum(1 for f in fetched if f["full_text"])
    await _send_status(
        "Read",
        f"Full abstract for {len(fetched)} of {len(todo)} patent(s)"
        + (f" · {with_text} readable in full" if with_text else "")
        + (f" · {len(failed)} unavailable" if failed else ""),
        "var(--ok)" if fetched else "var(--warn)",
    )
    if (rlog := _rlog_ctx.get()):
        rlog.log_phase(
            "fetch_patent_abstracts", "firecrawl",
            details=f"requested={len(todo)} fetched={len(fetched)} full_text={with_text} "
                    f"failed={len(failed)} secs={time.monotonic() - _t0:.1f}",
        )

    return json.dumps({
        "fetched": len(fetched),
        "patents": [
            {"n": _cite_num(pid, f["id"]), "cite_as": f"[{_cite_num(pid, f['id'])}]",
             "title": f["title"], "abstract": f["abstract"],
             # Only the section INVENTORY — the description alone can be 20k+ chars
             # and belongs in Read Mode, not in the loop's context window.
             "stored_sections": f["section_names"]}
            for f in fetched
        ],
        "failed_titles": failed,
        "message": (
            f"Full abstracts stored for {len(fetched)} patent(s); cite them as usual by [n]."
            + (f" The full text (description + claims) of {with_text} is now stored — the user "
               f"can read it in Read Mode and ask questions about it; you do not receive it here."
               if with_text else "")
            + (f" {len(failed)} page(s) could not be read — their snippet still stands."
               if failed else "")
        ),
    })


@tool
async def deep_read(task: str, citations: list[int] | None = None) -> str:
    """Read INSIDE the collection's papers — method, results, numbers — not abstracts.

    search_collection matches on ABSTRACTS. An abstract says what a paper claims; it
    does not give you the architecture, the datasets, the ablations or the actual
    numbers. Use this whenever the answer needs detail an abstract cannot carry:

    - writing a literature review that compares how papers actually did something
    - any specific metric, dataset, sample size or experimental setting
    - "how does X's method differ from Y's"
    - the user asks something the abstracts visibly do not answer

    Describe what you are trying to establish in `task`, in a sentence — it is
    decomposed into the sub-questions worth looking up, and you get back the
    passages that answer them, each tagged with its [n].

    Only papers with a PDF or stored full text can be read; abstract-only papers are
    listed in `skipped`. First read of a paper indexes it (seconds); later reads are
    instant. Costs a little, so pass the specific [n] numbers that matter.

    Args:
        task: What you are trying to establish, in a sentence.
        citations: The [n] numbers to read (e.g. [2, 5]). Omit to let the most
            relevant readable papers in this chat be chosen.
    """
    from uuid import UUID
    from app.services import deep_read as _dr
    from app.services.deep_read import deep_read_papers

    pid = _current_project_id_ctx.get()
    if _is_cancelled(_rk(pid)):
        raise _asyncio.CancelledError("Stopped by user")
    if _is_answer_now_requested(_rk(pid)):
        raise _AnswerNowRequested()

    # [n] → paper id via the registry that handed out those numbers this run.
    wanted: set | None = None
    if citations:
        by_n = {n: paper_id for paper_id, n in _citation_registry.get(_rk(pid), {}).items()}
        wanted = set()
        for n in citations:
            raw = by_n.get(n)
            if raw:
                try:
                    wanted.add(UUID(str(raw)))
                except ValueError:
                    continue
        if not wanted:
            return json.dumps({
                "chunks": [], "papers_read": [],
                "message": "None of those [n] numbers match a paper in this chat.",
            })

    q = select(ResearchPaper).where(ResearchPaper.project_id == pid, _conv_filter())
    ranked: list[str] = []
    if wanted:
        q = q.where(ResearchPaper.id.in_(wanted))
    else:
        # No explicit picks, so WE choose which papers get the budget — and the
        # budget is small enough that the choice decides the answer's quality.
        # Rank by relevance to the task (the same abstract-level semantic pass
        # search_collection runs) instead of by pinned/citations: popularity is a
        # property of the paper, relevance is a property of the question, and only
        # the second predicts whether reading it will help.
        try:
            hits = await retrieve_from_collection(pid, task, settings.deep_read_max_papers)
            ranked = [str(p["_db_id"]) for p in hits.get("papers", []) if p.get("_db_id")]
        except (_asyncio.CancelledError, _AnswerNowRequested):
            raise
        except Exception:
            logger.warning("deep_read relevance ranking failed; falling back to pinned/cited",
                           exc_info=True)
        q = q.where(
            (ResearchPaper.has_pdf.is_(True)) | (ResearchPaper.full_text_source.isnot(None))
        ).order_by(ResearchPaper.pinned.desc(), ResearchPaper.citations.desc())

    async with AsyncSessionLocal() as db:
        rows = list((await db.execute(q)).scalars().all())
        if ranked:
            # Relevance order first, then the pinned/cited tail — so a collection
            # whose abstracts don't match still gets read rather than skipped.
            order = {pid_: i for i, pid_ in enumerate(ranked)}
            rows.sort(key=lambda r: order.get(str(r.id), len(order)))
        if not rows:
            return json.dumps({
                "chunks": [], "papers_read": [],
                "message": "No paper in this chat has a PDF or stored text to read. Answer from "
                           "the abstracts and say the detail is abstract-level.",
            })
        result = await deep_read_papers(rows, task, db, on_step=_send_status,
                                        budget_key=_rk(pid))

    # Tag every passage with BOTH handles: [n] says which paper, [Sn] says which
    # passage (so a click can open that paper at that page, highlighted).
    for (s_num, _entry), c in zip(_register_sources(pid, result["chunks"]), result["chunks"]):
        n = _cite_num(pid, c["paper_id"])
        c["n"] = n
        c["source_n"] = s_num
        c["cite_as"] = f"[{n}]" if n else None
        c["quote_as"] = f"[S{s_num}]"

    if result["chunks"]:
        result["message"] = (
            f"{len(result['chunks'])} passage(s) from {len(result['papers_read'])} paper(s). These "
            "are the papers' actual text — write from them and cite with the [n] on each passage. "
            "When a sentence rests on ONE specific passage, add its [Sn] too so the reader can "
            "jump to it in the PDF. Anything not supported by a passage, you do not know."
        )
    elif result.get("budget_exhausted"):
        # Distinct from "nothing found": the papers may well answer the question,
        # there is simply no budget left to read them. Saying so is what stops the
        # model retrying, or worse, answering from memory.
        result["message"] = (
            "No passages returned — this turn's reading budget is spent, not because the "
            "papers lack the answer."
        )
    else:
        result["message"] = (
            "Nothing could be read. Fall back to the abstracts and say the detail is abstract-level."
        )
    result["message"] += _dr.budget_note(_rk(pid))
    if (rlog := _rlog_ctx.get()):
        rlog.log_phase(
            "deep_read", "retrieval",
            details=f"papers={len(result['papers_read'])} questions={len(result['questions'])} "
                    f"chunks={len(result['chunks'])} skipped={len(result['skipped'])}",
        )
    return json.dumps(result)


async def _seed_selected_abstracts() -> str:
    """Medium-tier seed: the selected papers' ABSTRACTS, nothing more.

    The cheap half of the tier split. One indexed SELECT — no embedding, no rerank,
    no PDF fetch, no first-touch indexing — so a selected-paper question at Medium
    costs what a normal chat turn costs. The model is told plainly that this is
    abstract depth so it reports the limit instead of guessing past it.
    """
    selected = _selected_paper_ids_ctx.get()
    if not selected:
        return ""
    pid = _current_project_id_ctx.get()
    try:
        async with AsyncSessionLocal() as db:
            rows = list((await db.execute(
                select(ResearchPaper).where(ResearchPaper.id.in_(selected))
            )).scalars().all())
    except Exception:
        logger.warning("abstract seed failed", exc_info=True)
        return ""
    if not rows:
        return ""

    blocks = []
    for p in rows:
        n = _cite_num(pid, p.id)
        abstract = (p.abstract or "").strip() or "(no abstract stored)"
        blocks.append(f"\n[{n}] {p.title}\n{abstract}")
    return (
        "ABSTRACTS OF THE SELECTED PAPERS — this is ALL you have of them this turn:"
        + "".join(blocks)
        + "\n\nYou are reading abstracts, not the papers. An abstract states what a "
        "paper claims; it does not contain the architecture, the datasets, the "
        "hyper-parameters, the ablations or any numbers. Answer what the abstracts "
        "support, and when the question needs more, say so plainly and tell the user "
        "to switch to Max effort, which reads inside the PDFs. Never fill the gap "
        "from memory."
    )


async def _seed_selected_papers(task: str) -> str:
    """Pre-fetch passages from the papers the user selected, for the opening message.

    Why this exists: a ReAct loop normally has to DISCOVER what to read — one LLM
    call to decide, deep_read's own decomposition call, then a third call to answer.
    But when the user has pointed at specific papers there is nothing to discover, so
    paying three round-trips to rediscover it is pure latency.

    `questions=[task]` is the important bit: deep_read_papers only calls the question
    generator when `questions is None` (see deep_read.py), so seeding costs ONE
    batched embedding + local hybrid retrieval + ONE rerank — no LLM call at all.
    That is the same retrieval the old single-paper chat path paid, which is what
    makes routing every selection through the loop latency-neutral rather than a
    regression.

    Returns a prompt block, or "" when nothing could be read (abstract-only papers,
    exhausted budget, or any failure — seeding is an optimisation and must never be
    what breaks a run).
    """
    selected = _selected_paper_ids_ctx.get()
    pid = _current_project_id_ctx.get()
    if not selected or not pid:
        return ""

    from app.services.deep_read import deep_read_papers

    try:
        async with AsyncSessionLocal() as db:
            rows = list((await db.execute(
                select(ResearchPaper).where(ResearchPaper.id.in_(selected))
            )).scalars().all())
            if not rows:
                return ""
            result = await deep_read_papers(
                rows, task, db,
                questions=[task],          # ← skips the decomposition LLM call
                max_papers=len(rows),      # the user named them; read them all
                on_step=_send_status,
                budget_key=_rk(pid),
            )
    except (_asyncio.CancelledError, _AnswerNowRequested):
        raise
    except Exception:
        logger.warning("seed retrieval failed; loop will read on its own", exc_info=True)
        return ""

    chunks = result.get("chunks") or []
    if not chunks:
        return ""

    lines = [
        "PASSAGES FROM THE SELECTED PAPERS (already retrieved for you — do NOT call "
        "deep_read again unless these genuinely fail to answer the question):",
    ]
    for (s_num, _entry), c in zip(_register_sources(pid, chunks), chunks):
        n = _cite_num(pid, c["paper_id"])
        pages = c.get("pages") or []
        where = f" p.{pages[0]}" if pages and pages[0] else ""
        lines.append(
            f"\n[S{s_num}] [{n}] {c.get('paper_title', '?')} · "
            f"{c.get('section') or 'passage'}{where}\n{c.get('text', '')}"
        )
    if result.get("skipped"):
        names = ", ".join(s["title"][:60] for s in result["skipped"][:5])
        lines.append(
            f"\nNot readable (abstract only): {names}. Say so rather than inventing "
            "their contents."
        )
    return "\n".join(lines)


@tool
async def generate_illustration(description: str, caption: str = "") -> str:
    """Draw an academic figure to include in your answer.

    Call this whenever the user asks to be shown or explained something visually
    ("explain this with a figure", "draw the architecture", "show how these papers
    relate"), or when a diagram would genuinely carry an explanation better than
    another paragraph.

    Match the figure TYPE to what was asked:
    - CONCEPT / MECHANISM — how something works, or what a term means. Left-to-right
      flow, few labelled stages, one idea per box.
    - ARCHITECTURE — a model or system. Stacked or left-to-right blocks with labelled
      arrows for data flow; group sub-modules inside a bounding box.
    - PROPOSED APPROACH / PIPELINE — the stages of a method end to end: input →
      processing stages → output, each stage a labelled box.
    - TAXONOMY / RELATED-WORK MAP — how a literature splits. A tree from one root
      topic into branches, or clusters of related approaches with the cluster named.
      Name the CATEGORIES, not individual papers (you cite those in the text).
    - COMPARISON — two or three approaches side by side, same visual structure each,
      so the difference is what stands out.

    NEVER use it to depict data, results, or measurements. An image model invents
    plausible-looking numbers, axes and tick labels, and putting those next to real
    citations is fabrication. No charts, no plots, no "results" figures, and never a
    reproduction of a paper's own figure.

    `description` is a full visual brief for an image model that cannot see this
    conversation or the papers. Say what to draw, the layout, every label, and the
    style. Prefer "clean minimal vector diagram, flat colours, white background,
    labelled boxes and arrows, plenty of whitespace, no photorealism". Keep labels
    SHORT (1-3 words) — image models misspell long text.
    `caption` is the one-line caption shown under it.

    Returns a markdown image tag. Put that tag on its own line in your answer, at
    the point where the illustration belongs.
    """
    pid = _current_project_id_ctx.get()
    if not pid:
        return "No project context — cannot generate an illustration."

    cap = settings.image_gen_max_per_turn
    used = _illustration_attempts.get(_rk(pid), 0)
    if used >= cap:
        # Phrased as a stop instruction, not an error: the model's next move on a
        # bare failure is to retry, which is exactly what the cap exists to prevent.
        return (
            f"Illustration limit reached for this answer ({cap}). Do not call "
            "generate_illustration again — write the rest of the answer in text, "
            "and say plainly if a further figure would have helped."
        )
    _illustration_attempts[_rk(pid)] = used + 1

    from app.services import image_gen

    await _send_status("Illustration", f"Drawing an illustration ({used + 1}/{cap})", "var(--accent-2)")
    try:
        gen = await image_gen.generate(description)
    except image_gen.ImageGenUnavailable as e:
        # Never fatal to a research run: the answer is still worth writing.
        return f"The illustration could not be generated ({e}). Write the answer without it."

    # Store under the research project's OWN file prefix. Research has no file UI,
    # but the project row and the authenticated /files byte route already exist —
    # so this needs no new endpoint and no new auth path (see files.py).
    from app.models.user import Project
    from app.services import file_store

    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(Project).where(Project.id == pid))).scalar_one_or_none()
        owner_id = str(row.user_id) if row else None
    if not owner_id:
        return "Could not resolve the project owner — the illustration was not saved."

    path = f"generated/{uuid4().hex}{gen.ext}"
    try:
        await file_store.awrite_file_bytes(owner_id, pid, path, gen.data)
    except Exception:
        logger.warning("failed to store generated illustration", exc_info=True)
        return "The illustration could not be saved. Write the answer without it."

    # Bill it. Output tokens ARE the picture, so the ordinary token path prices it.
    try:
        from app.services import usage_tracker as ut

        if (uid := ut.usage_user_id_ctx.get()):
            usage = gen.usage or {}
            await ut.record_usage(
                uid, pid, "research", "generate_illustration", gen.model,
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
                billed_user_id=ut.usage_billed_user_id_ctx.get(),
            )
    except Exception:
        logger.warning("failed to record illustration usage", exc_info=True)

    caption = (caption or "").strip()
    _illustration_registry.setdefault(_rk(pid), []).append({"path": path, "caption": caption})
    # The `figure:` scheme is resolved client-side into an authenticated blob fetch
    # (a bare /api/... src can't carry the Authorization header).
    return (
        f"Illustration ready. Place this markdown on its own line, where it belongs "
        f"in your answer:\n\n![{caption or 'Illustration'}](figure:{path})"
    )


# Reads. Always safe to bind: they acquire or look up, they never destroy.
READ_TOOLS = [search_and_index, search_collection, get_collection_summary]

# DESTRUCTIVE. Bound only when the turn is actually about curating the collection
# (see `_wants_curation`), never by default.
#
# These used to ride in TOOLS on every single turn, and the evaluation battery
# caught what that costs: `remove_papers_from_collection` was called while
# answering "how does gradient descent work?" and again on "thanks, that's
# helpful", hard-deleting six papers from a real project before the harness
# started intercepting them. `delete(ResearchPaper)` has no undo.
#
# The prompt's COLLECTION RESET rule invites it ("if the user says 'start fresh'
# ... use remove_papers_from_collection"), and a loop that has decided it is
# scoping a collection will reach for it. Asking the prompt to be careful is not
# a control; not binding the tool is. Same reasoning as plan mode in the editor.
CURATION_TOOLS = [remove_paper_from_collection, remove_papers_from_collection]

# Back-compat alias: TOOLS is the read set now. Anything that wants to delete has
# to ask for CURATION_TOOLS explicitly and say why.
TOOLS = READ_TOOLS

# Bound on top of TOOLS when the caller's plan includes image generation.
IMAGE_TOOLS = [generate_illustration]

# Appended to the loop prompt in the branch that binds the tool, so the rule and
# the tool always arrive together.
IMAGE_PROMPT = """

FIGURES — you have generate_illustration this run:
- If the user asks to be SHOWN something — "explain this with a figure", "draw the architecture", "show how these papers relate", "give me a diagram" — call generate_illustration. Do not answer such a request with prose alone.
- Also reach for it unprompted when a diagram would carry an explanation better than another paragraph would. But most answers need no figure: use it when it does explanatory work, never to decorate.
- Pick the figure type from the question: concept/mechanism, architecture, proposed approach or pipeline, taxonomy / related-work map (cluster the literature by approach and name the CATEGORIES, not individual papers), or a side-by-side comparison.
- Write `description` as a complete visual brief — layout, every label, and the style — for a model that cannot see this conversation or the papers. Keep labels to 1-3 words; image models misspell long text.
- HARD LIMIT: never generate anything showing data, results, measurements, or a paper's own figure. The model will invent convincing numbers and axis labels, and next to real citations that is fabrication. Describe those in text or a markdown table instead.
- After the tool returns, paste its markdown on its own line at the point in your answer where the figure belongs, and refer to it in the prose."""

# Bound on top of TOOLS when the effort tier is "max" — see run_research_agent.
DEEP_READ_TOOLS = [deep_read]

# The toolset when the user SELECTED papers with /papers/. Replaces TOOLS rather
# than extending it: `search_and_index` ACQUIRES from Scholar/OpenAlex, and scoping
# reads (via _conv_filter) does nothing to stop that — "explain this paper" was
# observed fetching and indexing 60 new papers before answering. There is nothing
# to search for when the user has already said which papers they mean, so the
# acquisition tools are simply absent.
SELECTION_TOOLS = [search_collection, get_collection_summary]

# Phrases that mean "change what is IN my collection". Deliberately a literal
# check rather than a model judgement: binding a delete tool is the one decision
# where a false positive costs the user data they cannot get back, and the
# classifier that would otherwise decide it is the same kind of component that
# decided "thanks, that's helpful" warranted a web search. If this misses a real
# curation request, the user says "remove the X papers" and gets it on the next
# turn; if it fires wrongly, papers are gone.
_CURATION_RE = re.compile(
    r"\b("
    r"remove|delete|drop|discard|prune|clean\s*(up|out)?|clear|reset|wipe|"
    r"start\s+fresh|start\s+over|get\s+rid\s+of|take\s+out|throw\s+(out|away)|"
    r"unindex|de-?index"
    r")\b",
    re.IGNORECASE,
)
# The object has to be the collection/papers, not something else the user wants
# removed (e.g. "remove the noise term from that equation").
_CURATION_OBJECT_RE = re.compile(
    r"\b(collection|papers?|library|corpus|index|results?|entries|everything|all of (them|it))\b",
    re.IGNORECASE,
)


async def _collection_size(project_id: str) -> int:
    """How many papers this project holds. Feeds the corpus router, which needs
    to know whether "the collection" is a real place before routing anything to
    it. Never raises: a routing input is not worth failing a turn over."""
    try:
        async with AsyncSessionLocal() as db:
            return int((await db.execute(
                select(func.count()).select_from(ResearchPaper).where(
                    ResearchPaper.project_id == project_id
                )
            )).scalar() or 0)
    except Exception:
        logger.warning("[research] collection size lookup failed", exc_info=True)
        return 0


def _wants_curation(user_instruction: str) -> bool:
    """Whether THIS turn asked to change the contents of the collection.

    Both halves must match: a curation verb AND a collection-ish object. "clear
    the collection" and "remove those three papers" qualify; "how does gradient
    descent work?" and "thanks, that's helpful" — the two turns that actually
    deleted papers in the eval — do not.
    """
    text = user_instruction or ""
    return bool(_CURATION_RE.search(text) and _CURATION_OBJECT_RE.search(text))

# Appended when the router sent this turn to the collection. The tool is already
# gone; this exists so the model spends its turn answering instead of hunting for
# a search tool and reporting that it cannot find one.
COLLECTION_ONLY_PROMPT = """

THIS TURN ANSWERS FROM THE EXISTING COLLECTION. External search is not available to you — `search_and_index` is not bound, by design, because the question is about papers you already have.
- Use search_collection and get_collection_summary. That is the corpus.
- If the collection genuinely cannot answer, SAY SO and name what is missing. Do not apologise for lacking a search tool and do not pretend to have searched — the user can ask for a search in their next message, and a clear "your collection doesn't cover X" is more useful than a hedged answer.
- Never invent a paper to fill a gap."""

# Appended ONLY in the branch that binds CURATION_TOOLS, so the instruction and
# the capability arrive together. It used to live in the always-on SYSTEM_PROMPT,
# which told every turn to reach for remove_papers_from_collection on "start
# fresh" — including turns where the tool is deliberately not bound.
CURATION_PROMPT = """

CURATING THE COLLECTION — you have the removal tools this turn because the user asked to change what is in it:
- remove_papers_from_collection takes a LIST of titles; use it once rather than calling the single-paper version repeatedly.
- Removal is PERMANENT and there is no undo. Remove only what the user asked for; when the request is broad ("clear it", "start fresh") and more than 20 papers would go, say what you are about to remove and ask before doing it.
- Never remove papers as a side effect of answering something else. If the user asked a question and also, separately, to tidy up, do the tidying explicitly and report it."""

SELECTION_PROMPT = """

SELECTED PAPERS — the user picked the papers for this question:
- Answer from THOSE papers only. What you have of them is already in your context above — passages if this run reads inside PDFs, abstracts otherwise. Work from that.
- You have NO search tools this turn. That is deliberate: do not look for other papers, and do not add anything to the collection.
- If the selected papers cannot answer the question, say exactly that and stop. Naming what is missing is a useful answer; quietly answering from something else is not.
- Never answer from memory about these papers. If a passage does not support it, you do not know it."""

# Appended to the loop prompt in the same branch that binds the tool, so the two
# always arrive together.
DEEP_READ_PROMPT = """

READING INSIDE PAPERS — you have deep_read this run:
- search_collection matches ABSTRACTS. An abstract states what a paper claims; it does not contain the architecture, the datasets, the hyper-parameters, the ablations, or the numbers. Do not describe any of those from an abstract.
- Before you write anything COMPARATIVE or SPECIFIC — how a method works, how two papers differ, what score was reported, what data was used — call deep_read with a one-sentence description of what you are establishing. It returns the papers' real passages, each tagged with its [n].
- Triage cheaply first: search_collection to find WHICH papers matter, then deep_read on those [n] numbers. Don't deep_read the whole collection.
- A literature review written only from abstracts is a list of claims. One written from deep_read passages can say how the work actually differs. Prefer the second.
- If deep_read reports a paper was skipped, or returns nothing, say the detail is abstract-level. Never fill the gap by guessing what a paper contains.
- Reading is BUDGETED per turn, and each result tells you how much is left. Few well-aimed reads beat many broad ones: name the specific [n] numbers and describe one thing you are establishing. When a result says the budget is spent, stop reading and write — do not retry, and do not substitute memory for the passages you did not get.
- Every passage carries TWO markers. [n] is the PAPER — always cite it. [Sn] is that exact PASSAGE — add it when a sentence rests on one specific passage (a number, a quoted claim, a definition), because it becomes a click that opens the PDF at that page with the sentence highlighted. Write them together: "…trained for 300 epochs [3][S7]." Never invent an [Sn]; use only numbers a tool actually handed you."""

# Bound ON TOP of TOOLS only when the run's data source is "patent" — in paper
# mode the tool has nothing to act on, so keeping it out of the schema saves
# tokens and removes a way for the model to waste a turn.
PATENT_TOOLS = [fetch_patent_abstracts]


# ─── System Prompt ───────────────────────────────────────────────────────────

# Min effort = plain chat. No loop, no tools, no collection — one streamed
# completion (see the is_min branch in run_research_agent). The [n] ban matters:
# the client resolves [n] clicks against the citations map, which is empty here.
MIN_CHAT_SYSTEM_PROMPT = (
    "You are a knowledgeable research assistant in plain-chat mode. Answer the "
    "user's question directly from your own knowledge — you have NO search, paper "
    "collection, or retrieval tools this turn, so never claim to have searched "
    "and never emit [n] citation numbers. If a reliable answer would need a "
    "literature search or reading papers, answer what you can and note that "
    "Medium or Max effort can search. "
    "Use $...$ for inline and $$...$$ for display math — never \\(...\\) or \\[...\\]."
)

SYSTEM_PROMPT = """You are a research assistant with access to a paper collection and academic search tools.

You can do everything in a single conversation:
- Search and index papers into the collection
- Brainstorm ideas and identify research gaps
- Write reports, summaries, comparison tables, and notes
- Remove irrelevant papers from the collection

Your workflow:
1. When the user asks to research a NEW topic, call search_and_index with multiple targeted queries to build a comprehensive collection
2. For FOLLOW-UP questions about papers you may already have (e.g. "what does the collection say about X", "compare the two RL papers", "summarize the methods"), call search_collection FIRST — it semantically searches the papers already indexed, with no external search cost. Only fall back to search_and_index when it reports coverage "low" (or you genuinely need fresh/new papers).
3. Call get_collection_summary to see the full list of what's already indexed (use search_collection instead when you want the RELEVANT subset for a specific question)
4. When asked to write content (reports, tables, summaries), use the indexed papers as your source
5. If a question can't be answered from the current collection, search for more papers automatically

Choosing a search tool:
- search_collection — semantic lookup INSIDE the existing collection. Fast, free, no new papers. Returns a "coverage" field: "high" (answer from these), "partial" (answer + optionally fill gaps with search_and_index), "low"/empty (collection doesn't cover it → use search_and_index).
- search_and_index — external Scholar/OpenAlex search that ADDS new papers. Use for new topics, explicitly-fresh/recent work, or when search_collection coverage is low.

Writing rules:
- CITATIONS: Every paper you reference has a citation number shown as a leading [n] (in the indexed-collection list, in search_and_index results, and in get_collection_summary output). ALWAYS cite using that exact bracketed number, e.g. "as shown in [12]". You may add author-year for readability after the number — "[12] (Pham et al., 2025)" — but the [n] is required. Only cite numbers that actually appear in the material above; never invent a number. If a paper genuinely has no number, refer to it by title instead of guessing.
- For comparison tables, use markdown table syntax
- Use specific details from paper abstracts — never fabricate
- If a paper's abstract is unavailable, say so
- Write in well-formatted markdown
- For math, use $...$ for inline and $$...$$ for display equations — never use \\(...\\) or \\[...\\] (the chat renderer only parses dollar delimiters)

General rules:
- SEARCH IN TARGETED ROUNDS: There is no hard paper cap — each search returns a small, focused batch. Build coverage by issuing MULTIPLE targeted searches (one per facet/sub-topic) rather than one giant search. Stop as soon as the indexed papers can answer the request well; don't keep searching once coverage is good.
- Use specific, targeted search queries — not generic ones
- After indexing new papers, briefly summarize what you found
- When brainstorming, reference specific papers by title
- Be honest about gaps in the collection

Respecting user constraints:
- PAPER COUNT: If the user specifies a count (e.g. "10-20 papers", "around 15"), stop searching once approximately that many papers are indexed. Don't over-collect.
- YEAR RANGE: If the user says "last N years" or "after YYYY", compute min_year (e.g. "last 3 years" from 2026 → min_year=2023) and pass it to search_and_index. SerpAPI will filter server-side.
- CITATION THRESHOLD: If the user asks for "highly cited", "influential", or "100+ citations", pass an appropriate min_citations to search_and_index.
- PAPER TYPE: If the user says "only surveys", include "survey review" in queries. If "no surveys / only original research", add "experimental results" to queries and avoid survey keywords.
- TOPIC EXCLUSION: If the user says "not about X" or "avoid X", craft queries that don't surface X and skip papers whose title/abstract clearly belongs to the excluded topic.
- VENUE FILTER: Use venue= with exact Semantic Scholar venue names — NeurIPS, ICML, ICLR, AAAI, CCS, CVPR, USENIX, NDSS, "IEEE S&P". This is a native SS API filter. Do NOT put venue names in the query string. If the user asks for a QUALITY TIER instead of a named venue (e.g. "A*/A conferences", "top-tier venues", "the best ML conferences"), EXPAND it yourself into the specific top venues for that field and issue ONE venue= search per venue (ML/AI → NeurIPS, ICML, ICLR, AAAI; NLP → ACL, EMNLP, NAACL; vision → CVPR, ICCV, ECCV; security → CCS, USENIX Security, NDSS, "IEEE S&P"). NEVER pass a tier label like "A*" or "top-tier" as venue= — the API cannot resolve it.
- SORTING: Use sort="citations" for influential/foundational/highly-cited papers. Use sort="relevance" (default) otherwise.
- PDF FILTER: Use open_access_only=True when user asks for papers they can read or papers with available PDFs.
- PAGINATION: Use offset=50 to fetch the next batch from the same query. Maximum 2 pages per query (offset=0 then offset=50).
- DEFAULT SIZE: Leave num_results at its default — each search is capped to a small focused batch regardless. Prefer several targeted queries over one broad one.
"""


# Appended to the loop prompt ONLY when the run's data source is "patent". The
# patent tool is bound in the same branch, so the two always arrive together.
PATENT_MODE_PROMPT = """

PATENT MODE — this run searches GOOGLE PATENTS, not academic papers:
- Everything you index is a PATENT. Call them patents, not papers. "Authors" are inventors and "venue" is the assignee (the company or individual holding the patent). Patents have no citation counts, so never rank or describe them by citations.
- SNIPPETS ARE TRUNCATED: patent search returns a 1–2 sentence snippet, which is enough to judge relevance but NOT enough to describe an invention. Before you write anything substantive about a patent — how it works, what it claims, how it compares to another — call fetch_patent_abstracts with that patent's [n] to read the full abstract off the patent page.
- Pass the specific [n] numbers of the patents you will actually write about (e.g. fetch_patent_abstracts(citations=[2, 5, 9])). Each page is a paid scrape, so don't sweep the whole collection; a handful of the most relevant ones is right.
- Already-fetched patents are skipped automatically, so calling it again after a new search is safe.
- If the tool reports the fetch is unavailable, or a specific page could not be read, keep the snippet and SAY the description is based on a truncated snippet. Never fill the gap by guessing what the patent claims."""


# ─── Tool-less synthesis ─────────────────────────────────────────────────────

# Shared "no further searches" instruction for the synthesis-only path. No
# tools are bound to the LLM here, so this branch CANNOT search by construction
# — that is the whole point of routing the pause-card "A) Write the analysis"
# button (and the mid-run "Answer Now" interrupt) through it.
_SYNTH_SYSTEM_PROMPT = (
    "You are a research assistant. The user has chosen to get an analysis from "
    "the papers currently indexed in their collection. Do not propose further "
    "searches — the search phase is over. Be honest about what's missing if the "
    "indexed set is insufficient. "
    "CITATIONS: every paper below has a leading [n] citation number — ALWAYS "
    "cite using that exact bracketed number, e.g. \"as shown in [12]\". Only "
    "cite numbers that actually appear below; never invent one. "
    "For math, use $...$ for inline and $$...$$ for display equations — never "
    "use \\(...\\) or \\[...\\] (the chat renderer only parses dollar delimiters)."
)


async def _select_relevant_for_synthesis(
    project_id: str, query: str, model: str | None = None,
) -> tuple[list[dict], int]:
    """Pick which indexed papers to answer a query FROM (tool-less answer path).

    A SMALL collection passes through whole ("10 is fine"). A LARGER one is filtered
    by an LLM over the TITLES, which returns the DYNAMIC subset actually needed —
    1 if 1, none if none — so we never dump 400 abstracts and never force a fixed 25.
    Only the selected papers' abstracts go to synthesis. Cosine is used ONLY as a
    scale guard (to bound how many titles the filter sees for huge collections).
    Returns (selected_dicts, total)."""
    async with AsyncSessionLocal() as db:
        rows = list((await db.execute(
            select(ResearchPaper)
            .options(undefer(ResearchPaper.abstract_embedding))
            .where(ResearchPaper.project_id == project_id, _conv_filter())
            .order_by(ResearchPaper.citations.desc().nullslast())
        )).scalars().all())
        if not rows:
            return [], 0
        try:
            await _ensure_embeddings(db, rows)  # warm vectors (only needed for the scale guard)
        except Exception as e:
            logger.warning("[answer] collection embedding failed: %s", e)
        data = [{
            "id": str(p.id), "title": p.title or "", "authors": p.authors or "",
            "year": p.year, "venue": p.venue or "", "citations": p.citations or 0,
            "abstract": p.abstract or "", "vec": p.abstract_embedding,
        } for p in rows]
        try:
            await db.commit()
        except Exception:
            pass

    total = len(data)
    # Tiny collection → send everything; not worth an LLM call.
    if total <= settings.research_answer_passthrough:
        return [{**d, "n": _cite_num(project_id, d["id"])} for d in data], total

    # Scale guard ONLY: for a huge collection, cosine-prefilter which TITLES the LLM
    # sees (a genuinely relevant paper ranks high, so this doesn't drop it). For
    # normal sizes the LLM sees every title.
    candidates = data
    limit = settings.research_answer_title_limit
    if total > limit:
        scored = [d for d in data if d["vec"]]
        qv = None
        if scored:
            try:
                qv = (await _embed_texts([query]))[0]
            except Exception as e:
                logger.warning("[answer] scale-guard embed failed: %s", e)
        if qv:
            import numpy as np
            q = np.asarray(qv, dtype=np.float32)
            q = q / (np.linalg.norm(q) + 1e-9)
            for d in scored:
                v = np.asarray(d["vec"], dtype=np.float32)
                d["_cos"] = float((v / (np.linalg.norm(v) + 1e-9)) @ q)
            scored.sort(key=lambda d: d.get("_cos", 0.0), reverse=True)
            candidates = scored[:limit]
        else:
            candidates = data[:limit]

    # LLM title filter → dynamic subset (1-based positions). None = call failed.
    kept_idx = await select_relevant_papers(query, candidates, model=model)
    cap = settings.research_select_max  # ceiling only — the LLM decides how few
    if kept_idx is None:
        fallback = sorted(candidates, key=lambda d: d.get("_cos", 0.0), reverse=True)
        chosen = fallback[:cap]  # filter errored → safe bounded fallback
    else:
        chosen = [candidates[i - 1] for i in kept_idx][:cap]  # may be [] = "nothing relevant"

    out = [{**d, "n": _cite_num(project_id, d["id"])} for d in chosen]
    return out, total


async def synthesize_from_collection(
    project_id: str,
    user_instruction: str,
    model: str | None = None,
    chat_history: list | None = None,
    conversation_id: str | None = None,
) -> dict:
    """Tool-less synthesis over the papers already indexed for this project.

    No ReAct loop and no search tools are bound, so this path CANNOT search —
    it can only write from what's already in the collection. Used by the
    pause-card "A) Write the analysis" button (post-pause, when
    run_research_agent has already returned and there is no live loop to
    interrupt) and shared by the mid-run "Answer Now" handler. Streams tokens
    to the WebSocket via agent_message_delta and returns
    {response_message, citations}.
    """
    _current_project_id_ctx.set(project_id)
    # Must be set BEFORE any collection read — _conv_filter() and every per-run dict
    # key off it. Empty string keeps the old whole-project behaviour.
    _current_conversation_id_ctx.set(str(conversation_id or ""))
    rlog = ResearchLogger(project_id, f"[answer-now] {user_instruction}")
    _rlog_ctx.set(rlog)

    model_name = model or settings.research_tool_model
    is_hybrid = (model_name == HYBRID_MODEL_ID)

    # Select which indexed papers to answer FROM. Small collection → all; large → an
    # LLM title filter returns the DYNAMIC subset actually needed (1 if 1, none if
    # none), so we never dump 400 abstracts nor let high-citation off-topic papers in.
    # _cite_num stays idempotent, so [n]s match the paused run.
    selected, total = await _select_relevant_for_synthesis(
        project_id, user_instruction, model=(SYNTH_MODEL if is_hybrid else model_name),
    )
    shown = len(selected)
    if not selected:
        paper_lines = (
            "  (collection is empty)" if total == 0
            else f"  (none of the {total} indexed papers are relevant to this request)"
        )
    else:
        paper_lines = "\n".join(
            f"[{d['n']}] {d['title']} "
            f"({(d['authors'].split(',')[0] if d['authors'] else '?')}, {d['year'] or '?'}) — "
            f"{d['venue'] or '?'}, {d['citations'] or 0} citations\n"
            f"  Abstract: {d['abstract']}"  # full abstract — the LLM needs the complete text
            for d in selected
        )

    ws = None
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
    except Exception:
        pass

    history_block = ""
    if chat_history:
        history_block = "Previous conversation:\n" + "\n".join(
            f"{'User' if m.get('role') == 'user' else 'Assistant'}: {(m.get('content') or '')[:400]}"
            for m in chat_history
        ) + "\n\n"
    papers_header = (
        f"The {shown} papers most relevant to your request (of {total} indexed)"
        if shown < total else
        f"Papers currently indexed ({total})"
    )
    synth_human = (
        f"{history_block}"
        f"User's request: {user_instruction}\n\n"
        f"{papers_header}, leading [n] is the citation number:\n"
        f"{paper_lines}\n\n"
        f"Write a clear, structured answer to the request using only the papers "
        f"above. If the request can't be fully answered from what's indexed, say "
        f"so explicitly and explain what's missing."
    )

    final_text = ""
    final_msg = None
    accumulated_chunk = None  # fallback usage source if on_chat_model_end is skipped
    # try/finally — guarantees billing even on CancelledError (Stop pressed
    # mid-synthesis). The provider already charged for streamed tokens.
    try:
        if is_hybrid:
            # Hybrid: synthesis runs on V4 Flash, which bills itself
            # (research_synthesis source, SYNTH_MODEL id) and forwards tokens.
            rlog.log_phase("answer_now_synthesis", SYNTH_MODEL, details=f"papers={total}")
            print(f"[RESEARCH-AGENT] phase=answer_now_synthesis papers={total} model={SYNTH_MODEL}")
            final_text = await synthesize_with_v4_flash(
                user_content=f"{_SYNTH_SYSTEM_PROMPT}\n\n---\n{synth_human}",
                ws=ws,
                rlog=rlog,
            )
        else:
            llm = build_chat_llm(model_name, max_tokens=settings.research_max_tokens)
            async for event in llm.astream_events(
                [SystemMessage(content=_SYNTH_SYSTEM_PROMPT), HumanMessage(content=synth_human)],
                version="v2",
            ):
                kind = event.get("event")
                if kind == "on_chat_model_stream":
                    chunk = event.get("data", {}).get("chunk")
                    if chunk and hasattr(chunk, "content"):
                        accumulated_chunk = (
                            chunk if accumulated_chunk is None else accumulated_chunk + chunk
                        )
                        text_ = extract_chunk_text(chunk.content)
                        if text_:
                            final_text += text_
                            if ws:
                                try:
                                    await ws.send_text(json.dumps(
                                        {"type": "agent_message_delta", "content": text_}
                                    ))
                                except Exception:
                                    pass
                elif kind == "on_chat_model_end":
                    output = event.get("data", {}).get("output")
                    if output is not None:
                        final_msg = output
    finally:
        # Hybrid already billed inside synthesize_with_v4_flash; single-model
        # bills the synthesis output here under a distinct source.
        if not is_hybrid:
            from app.services.usage_tracker import track_llm_response
            bill_target = final_msg or accumulated_chunk
            if bill_target is not None:
                try:
                    await track_llm_response(
                        "research", "research_agent_answer_now", model_name, bill_target
                    )
                except Exception:
                    logger.warning("track_llm_response failed for answer_from_collection", exc_info=True)
        rlog.log_final(len(final_text), 0, 0, 1)
        rlog.close()
        clear_answer_now_flag(_rk(project_id))

    return {
        "response_message": final_text or "(no answer produced)",
        "citations": _citation_map(project_id),
        "images": _illustration_map(project_id),
        "prune": True,   # tool-less answer produced → prune this session's uncited adds
    }


# ─── LLMCompiler-style parallel search path ──────────────────────────────────

# ${t1.top_title} / ${t1.top_venue} — the only placeholders a dependent task's
# query may reference (substituted from the dep's top result, no LLM call).
_PLACEHOLDER_RE = re.compile(r"\$\{(t\d+)\.(top_title|top_venue)\}")


async def _stream_synthesis(
    model_name: str,
    system_content: str,
    user_content: str,
    ws,
    rlog,
    *,
    bill_source: str = "research_agent",
    image_parts: list[dict] | None = None,
) -> str:
    """One tool-less streaming completion against ``model_name``. Streams tokens to
    the ws (agent_message_delta) and bills the output. Returns the full text. Used
    by the compiler's single-model synthesis (hybrid uses synthesize_with_v4_flash).

    ``image_parts``: multimodal image_url parts from attached images. The caller
    is responsible for having picked a vision-capable ``model_name``.
    """
    from app.services.usage_tracker import track_llm_response

    llm = build_chat_llm(model_name, max_tokens=settings.research_max_tokens)
    if image_parts:
        human_msg = HumanMessage(content=[{"type": "text", "text": user_content}, *image_parts])
    else:
        human_msg = HumanMessage(content=user_content)
    final_text = ""
    final_msg = None
    accumulated_chunk = None
    try:
        async for event in llm.astream_events(
            [SystemMessage(content=system_content), human_msg],
            version="v2",
        ):
            kind = event.get("event")
            if kind == "on_chat_model_stream":
                chunk = event.get("data", {}).get("chunk")
                if chunk and hasattr(chunk, "content"):
                    accumulated_chunk = (
                        chunk if accumulated_chunk is None else accumulated_chunk + chunk
                    )
                    text_ = extract_chunk_text(chunk.content)
                    if text_:
                        final_text += text_
                        if ws:
                            try:
                                await ws.send_text(json.dumps(
                                    {"type": "agent_message_delta", "content": text_}
                                ))
                            except Exception:
                                pass
            elif kind == "on_chat_model_end":
                output = event.get("data", {}).get("output")
                if output is not None:
                    final_msg = output
    finally:
        bill_target = final_msg or accumulated_chunk
        if bill_target is not None:
            try:
                await track_llm_response("research", bill_source, model_name, bill_target)
            except Exception:
                logger.warning("track_llm_response failed for _stream_synthesis", exc_info=True)
    return final_text


async def _execute_search_plan(
    pid: str,
    plan: list[dict],
    *,
    budget: int,
    task_cap: int | None = None,
) -> tuple[list[dict], dict[str, dict]]:
    """Run one wave of the task DAG. Dependency-free tasks start immediately;
    dependents fire as their deps resolve (per-task ``asyncio.Event``, no global
    barrier). ``budget`` is a high SILENT ceiling (skip not-yet-run tasks past it);
    ``task_cap`` bounds NEW papers each EXTERNAL search fetches — so a single query
    can't pull a huge pile, and one parallel wave can't flood the collection (a wave
    ≈ task_cap × num-facets). Per-task, NOT per-wave-total, so every facet still gets
    enough candidates for the joiner. Citation numbers are assigned in a SERIAL
    post-gather pass in plan order → unique and run-to-run stable. Returns
    ``(all_summaries, per_task)``. Propagates CancelledError / _AnswerNowRequested.
    """
    events: dict[str, _asyncio.Event] = {t["id"]: _asyncio.Event() for t in plan}
    results: dict[str, dict] = {}
    task_num = task_cap  # None → _run_search_task's default (50)

    def _subst(query: str) -> str:
        def _repl(m: "re.Match") -> str:
            ref, field = m.group(1), m.group(2)
            papers = (results.get(ref) or {}).get("papers") or []
            if not papers:
                return m.group(0)
            val = papers[0].get("title" if field == "top_title" else "venue", "")
            return val or m.group(0)
        return _PLACEHOLDER_RE.sub(_repl, query)

    async def _run_one(task: dict) -> None:
        try:
            for d in task.get("depends_on", []):
                ev = events.get(d)
                if ev is not None:
                    try:
                        await _asyncio.wait_for(ev.wait(), timeout=120)
                    except _asyncio.TimeoutError:
                        break  # defensive: never hang the wave on a stuck dep
            if _session_indexed_count.get(_rk(pid), 0) >= budget:
                results[task["id"]] = {"indexed": 0, "papers": []}
                return
            # Source router: a task is either an EXTERNAL search (Scholar/OpenAlex,
            # adds papers) or a COLLECTION lookup (semantic search over papers already
            # indexed, adds nothing). Both return the same result contract, so the
            # dedup / citation / joiner passes below don't care which ran. Default
            # "external" keeps every pre-existing plan behaving exactly as before.
            if task.get("source") == "collection":
                results[task["id"]] = await retrieve_from_collection(pid, _subst(task["query"]))
            else:
                results[task["id"]] = await _run_search_task(
                    pid, _subst(task["query"]),
                    num_results=task_num if task_num is not None else 50,
                    venue=task.get("venue"), min_year=task.get("min_year"),
                    max_year=task.get("max_year"), min_citations=task.get("min_citations"),
                    sort=task.get("sort", "relevance"),
                    open_access_only=task.get("open_access_only", False),
                    enforce_budget=False, assign_citations=False,
                )
        except (_asyncio.CancelledError, _AnswerNowRequested):
            raise
        except Exception as e:
            logger.warning("[compiler] search task %s failed: %s", task.get("id"), e)
            results[task["id"]] = {"indexed": 0, "papers": []}
        finally:
            events[task["id"]].set()

    await _asyncio.gather(*(_run_one(t) for t in plan))

    # Serial post-gather pass — assign citation numbers in plan order, dedup papers
    # surfaced by more than one task (same DB id → idempotent _cite_num).
    all_summaries: list[dict] = []
    per_task: dict[str, dict] = {}
    seen: set[str] = set()
    id_to_n: dict[str, int] = {}
    for task in plan:
        r = results.get(task["id"]) or {}
        papers = r.get("papers") or []
        member_ns: list[int] = []  # citation numbers of EVERY paper this facet surfaced
        for p in papers:
            dbid = p.get("_db_id")
            if dbid:
                if dbid in seen:
                    # Surfaced by an earlier task too — still counts toward THIS
                    # facet's coverage, so record its number without re-adding it.
                    n_prev = id_to_n.get(dbid)
                    if n_prev is not None:
                        member_ns.append(n_prev)
                    continue
                seen.add(dbid)
                if "n" not in p:
                    p["n"] = _cite_num(pid, dbid)
                    p["cite_as"] = f"[{p['n']}]"
                id_to_n[dbid] = p["n"]
                member_ns.append(p["n"])
            p.pop("_db_id", None)
            all_summaries.append(p)
        per_task[task["id"]] = {
            "query": task["query"],
            "source": task.get("source", "external"),
            "total_found": r.get("total_found", 0),
            "indexed": r.get("indexed", 0),
            "top_titles": [p.get("title", "") for p in papers[:5]],  # logging only
            # member_ns lets the two-tier joiner count STRONG (relevant) papers per
            # facet from the objective-cosine map — replaces the old 300-char snippet
            # sample. No abstract text lives here (never trimmed; cut count, not text).
            "member_ns": member_ns,
        }
    return all_summaries, per_task


async def _compiler_pause_card(
    project_id: str,
    existing_papers: list,
    queries_run: list[str],
) -> dict:
    """Budget-exceeded pause card for the compiler path — mirrors the ReAct
    pause-card build, storing the rich summary for a resumed run."""
    try:
        async with AsyncSessionLocal() as db:
            total = (await db.execute(
                select(func.count()).where(ResearchPaper.project_id == project_id, _conv_filter())
            )).scalar() or 0
            venue_rows = await db.execute(
                select(ResearchPaper.venue, func.count(ResearchPaper.id))
                .where(ResearchPaper.project_id == project_id, _conv_filter())
                .group_by(ResearchPaper.venue)
                .order_by(func.count(ResearchPaper.id).desc()).limit(5)
            )
            top_venues = ", ".join(f"{v or 'other'}({n})" for v, n in venue_rows.all()) or "none yet"
            top_paper_rows = await db.execute(
                select(ResearchPaper.title, ResearchPaper.venue, ResearchPaper.year, ResearchPaper.citations)
                .where(ResearchPaper.project_id == project_id, _conv_filter())
                .order_by(ResearchPaper.citations.desc().nullslast()).limit(8)
            )
            top_papers = top_paper_rows.all()
    except Exception:
        total, top_venues, top_papers = 0, "unknown", []

    paper_lines = "\n".join(
        f"  - {t} ({v or '?'}, {y or '?'}) — {c or 0} citations" for t, v, y, c in top_papers
    ) or "  (none yet)"
    query_lines = "\n".join(f"  - {q}" for q in queries_run) or "  (none recorded)"
    _pause_context[_rk(project_id)] = (
        f"RESEARCH SESSION SUMMARY (paused at paper budget):\n"
        f"- Searches run:\n{query_lines}\n"
        f"- Papers indexed: {total} (top venues: {top_venues})\n"
        f"- Top papers by citations:\n{paper_lines}\n\n"
        f"Already indexed paper list (leading [n] is the citation number):\n"
        + "\n".join(
            f"[{_cite_num(project_id, r[0])}] {r[1]} ({r[3].split(',')[0] if r[3] else '?'}, {r[2] or '?'})"
            for r in existing_papers[:60]
        )
    )
    pause_msg = (
        f"⏸ **Paused — reached {settings.research_paper_budget}-{_noun(1)} budget. "
        f"Collected {total} {_noun(total)}.**\n\n"
        f"**Venues:** {top_venues}\n\n"
        f"**Searches run:** {', '.join(queries_run) or 'none recorded'}\n\n"
        f"**Top {_noun()}:**\n{paper_lines}\n\n"
        f"Would you like me to:\n"
        f"**A)** Write the analysis / insights from what I have now\n"
        f"**B)** Continue searching for more {_noun()}"
    )
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
        if ws:
            await ws.send_text(json.dumps({"type": "research_paused", "message": pause_msg}))
    except Exception:
        pass
    return {"response_message": pause_msg, "messages": [AIMessage(content=pause_msg)]}


# ─── Relevance funnel (Stage 0–3) — objective-cosine coverage + selection ─────
#
# Judges coverage (joiner) and picks synthesis papers on objective↔abstract cosine
# instead of raw found-counts / trimmed snippets. Invariant: control context by
# paper COUNT, never by trimming an abstract.

async def _embed_objective(text: str):
    """Embed the refined objective once and return its unit vector."""
    import numpy as np
    vec = (await _embed_texts([text or ""]))[0]
    arr = np.asarray(vec, dtype=np.float32)
    return arr / (np.linalg.norm(arr) + 1e-9)


async def _score_papers_vs_objective(obj_unit, papers: list[dict]) -> dict:
    """Stage 0. Embed each paper's abstract (one batched call) and cosine it against
    the objective unit vector → {n: cosine}. Used as a COARSE signal only: the
    joiner's per-facet coverage gate (Stage 1) and the Stage-2 scale-guard. The
    precise final paper selection is done by an LLM, not this cosine. Papers we can't
    key (no `n`) are skipped."""
    import numpy as np
    scored = [p for p in papers if p.get("n") is not None]
    if not scored:
        return {}
    texts = [(p.get("abstract") or p.get("title") or "") for p in scored]
    vecs = await _embed_texts(texts)  # batched internally at 100/call
    cos_by_n: dict[int, float] = {}
    for p, v in zip(scored, vecs):
        arr = np.asarray(v, dtype=np.float32)
        u = arr / (np.linalg.norm(arr) + 1e-9)
        cos_by_n[p["n"]] = float(u @ obj_unit)
    return cos_by_n


async def _join_decision(spec: dict, per_task: dict, cos_by_n: dict,
                         all_summaries: list[dict], model: str) -> dict:
    """Stage 1 — two-tier joiner.

    Tier 1 (free, no LLM): every facet with ≥K papers above cosine τ → final; a
    facet below target makes the decision go to Tier 2. Tier 2 (LLM, ambiguous only):
    reads the FULL abstracts of the top-N papers by cosine + a per-facet coverage
    report and decides final vs. a reformulated, gap-targeted replan."""
    tau = settings.research_join_tau
    k = settings.research_join_min_per_facet
    objective = (spec or {}).get("refined_objective") or ""

    strong = {
        tid: sum(1 for n in (r.get("member_ns") or []) if cos_by_n.get(n, 0.0) >= tau)
        for tid, r in per_task.items()
    }
    # Tier 1 — clear coverage → finalize without paying for an LLM call.
    if strong and all(c >= k for c in strong.values()):
        return {"decision": "final"}

    # Tier 2 — full abstracts of a SMALL cosine shortlist (never trimmed), plus the
    # per-facet report so the LLM targets the weak facet(s).
    ranked = sorted(
        (p for p in all_summaries if p.get("n") in cos_by_n),
        key=lambda p: cos_by_n[p["n"]], reverse=True,
    )
    shortlist = ranked[: settings.research_join_shortlist]
    facet_summary = [
        f'[{tid}] "{per_task[tid]["query"]}" — {strong.get(tid, 0)}/{k} strong'
        + ("  (WEAK)" if strong.get(tid, 0) < k else "")
        for tid in per_task
    ]
    return await join_or_replan(objective, shortlist, facet_summary, model=model)


async def _select_papers(spec: dict, all_summaries: list[dict], cos_by_n: dict,
                         model: str) -> list[dict]:
    """Stage 2 — dynamic relevance selection for synthesis, via an LLM TITLE filter
    (same mechanism as the answer-from-collection path). The LLM returns the subset
    actually needed to answer the objective — 1 if 1, none if none — so we never
    force a fixed count. Cosine is used ONLY as a scale-guard (bounding how many
    titles the filter sees for a huge pool). Survivors keep FULL abstracts."""
    objective = (spec or {}).get("refined_objective") or ""
    total = len(all_summaries)
    # Nothing surfaced this run → nothing to select; synthesis will state the gap.
    if total == 0:
        return []
    # Tiny pool → send all; not worth an LLM call.
    if total <= settings.research_answer_passthrough:
        return all_summaries

    # Scale guard: only for a huge pool, cosine-prefilter which TITLES the LLM sees.
    candidates = all_summaries
    limit = settings.research_answer_title_limit
    if total > limit:
        ranked = sorted(
            (p for p in all_summaries if p.get("n") in cos_by_n),
            key=lambda p: cos_by_n[p["n"]], reverse=True,
        )
        candidates = ranked[:limit] if ranked else all_summaries[:limit]

    kept_idx = await select_relevant_papers(objective, candidates, model=model)
    cap = settings.research_select_max  # ceiling only — the LLM decides how few
    if kept_idx is None:  # filter errored → safe bounded fallback (cosine top-cap)
        ranked = sorted(
            (p for p in candidates if p.get("n") in cos_by_n),
            key=lambda p: cos_by_n[p["n"]], reverse=True,
        )
        return (ranked or candidates)[:cap]
    return [candidates[i - 1] for i in kept_idx][:cap]  # may be [] = "nothing relevant"


async def _run_research_compiler(
    project_id: str,
    user_instruction: str,
    model_name: str,
    is_hybrid: bool,
    spec: dict,
    existing_block: str,
    chat_history: list | None,
    editor_content: str | None,
    ws,
    rlog: ResearchLogger,
    att_blocks: list[str] | None = None,
    att_images: list[dict] | None = None,
) -> dict:
    """LLMCompiler-style path: plan (already in spec) → parallel execute →
    bounded join/replan → one synthesis call. Replaces the sequential ReAct loop
    when ``research_compiler_enabled`` and a usable ``search_plan`` exist.

    ``att_blocks`` / ``att_images``: per-message attachment prompt blocks and
    multimodal image parts, precomputed in run_research_agent. Images imply the
    caller already swapped to the vision model and disabled hybrid.
    """
    # Per-task cap does the real limiting; `ceiling` is only a high SILENT safety
    # stop (no pause card). Stage-2 selection trims the collection at the end, so
    # total size doesn't gate answer quality — we don't interrupt the user for it.
    task_cap = settings.research_task_cap
    ceiling = settings.research_compiler_max_papers
    plan = spec["search_plan"]
    planner_model = SYNTH_MODEL if is_hybrid else model_name

    rlog.log_phase("compiler_execute", planner_model, details=f"tasks={len(plan)}")
    await _send_status("Searching", f"Running {len(plan)} searches in parallel...", "var(--accent-2)")

    all_summaries: list[dict] = []
    per_task: dict[str, dict] = {}
    cos_by_n: dict[int, float] = {}   # Stage 0 objective-relevance (coarse signal), keyed by [n]
    # Stage 0 — embed the objective ONCE (hideable behind the first wave's search).
    obj_unit = await _embed_objective((spec or {}).get("refined_objective") or user_instruction)
    replans = 0
    try:
        while True:
            summaries, ptask = await _execute_search_plan(
                project_id, plan, budget=ceiling, task_cap=task_cap,
            )
            all_summaries.extend(summaries)
            per_task.update(ptask)
            # Stage 0 — score any newly-surfaced papers vs the objective (one batched
            # embed; papers already scored in a prior wave are skipped).
            to_score = [p for p in all_summaries if p.get("n") is not None and p["n"] not in cos_by_n]
            if to_score:
                cos_by_n.update(await _score_papers_vs_objective(obj_unit, to_score))
            # Silent safety stop — NO pause card. The per-wave cap keeps normal runs
            # far under this; if a pathological run hits it we just stop searching and
            # let Stage 2 + synthesis produce the answer from what we have.
            if _session_indexed_count.get(_rk(project_id), 0) >= ceiling:
                rlog.log_phase("compiler_ceiling", planner_model, details=f"papers>={ceiling}")
                break
            if replans >= settings.research_compiler_max_replans:
                break
            # Stage 1 — two-tier joiner (relevance, not raw found). Tier 1 finalizes
            # clear coverage for free; Tier 2 (LLM, full abstracts of a small
            # shortlist) handles the ambiguous middle and reformulates gap searches.
            await _send_status(
                "Joining",
                f"Evaluating coverage of {len(per_task)} searches "
                f"({_session_indexed_count.get(_rk(project_id), 0)} {_noun()} so far)...",
                "var(--accent-2)",
            )
            decision = await _join_decision(spec, per_task, cos_by_n, all_summaries, planner_model)
            if not decision or decision.get("decision") != "replan":
                break
            plan = decision.get("search_plan") or []
            if not plan:
                break
            replans += 1
            rlog.log_phase("compiler_replan", planner_model, details=f"new_tasks={len(plan)}")
            await _send_status(
                "Searching",
                f"Iteration {replans + 1}: filling a coverage gap with {len(plan)} more searches...",
                "var(--accent-2)",
            )
    except _AnswerNowRequested:
        rlog.log_phase("answer_now_handoff", model_name, details="compiler")
        rlog.close()
        return await synthesize_from_collection(
            project_id=project_id, user_instruction=user_instruction,
            model=model_name, chat_history=chat_history,
        )

    # Stage 2 — dynamic LLM relevance selection (cut count, never trim abstracts).
    selected = await _select_papers(spec, all_summaries, cos_by_n, planner_model)
    rlog.log_phase("select", planner_model, details=f"selected={len(selected)}/{len(all_summaries)}")
    await _send_status(
        "Selecting",
        f"Selected {len(selected)} of {len(all_summaries)} {_noun(len(all_summaries))} for the answer...",
        "var(--accent-2)",
    )

    # ─── Synthesis — one call over the SELECTED papers (full abstracts) ───────
    queries_run = [pt["query"] for pt in per_task.values()]
    synth_user = build_synthesis_user_content(
        user_instruction=user_instruction,
        existing_papers_block=existing_block,
        new_papers_summaries=selected,
        queries_run=queries_run,
        chat_history=chat_history,
        structure_block=render_spec_for_synthesis(spec) if spec else None,
    )
    if editor_content:
        synth_user += f"\n\nCurrent editor content:\n```\n{editor_content[:4000]}\n```"
    for _att_block in att_blocks or []:
        synth_user += f"\n\n{_att_block}"

    rlog.log_phase(
        "synthesis", SYNTH_MODEL if is_hybrid else model_name,
        details=f"selected={len(selected)}/{len(all_summaries)} queries={len(queries_run)} replans={replans}",
    )
    # Surface the synthesis phase — the final answer streams as agent_message_delta
    # (which doesn't clear tool steps), so without this the UI shows searches then a
    # silent gap while the write happens.
    await _send_status(
        "Synthesis",
        f"Writing the analysis from {len(selected)} {_noun(len(selected))}...",
        "var(--accent-2)",
    )
    if is_hybrid:
        # att_images can't reach here — an image attachment force-disables hybrid.
        final_content = await synthesize_with_v4_flash(user_content=synth_user, ws=ws, rlog=rlog)
    else:
        final_content = await _stream_synthesis(
            model_name, SYNTHESIS_SYSTEM_PROMPT, synth_user, ws, rlog,
            image_parts=att_images,
        )

    rlog.log_final(len(final_content), 0, len(plan), replans + 1)
    rlog.close()
    return {
        "response_message": final_content,
        "messages": [AIMessage(content=final_content)],
        "citations": _citation_map(project_id),
        "images": _illustration_map(project_id),
        "prune": True,
    }


# ─── Agent Runner ────────────────────────────────────────────────────────────

async def run_research_agent(
    project_id: str,
    user_instruction: str,
    model: str | None = None,
    editor_content: str | None = None,
    chat_history: list | None = None,
    deep_research: bool | None = None,
    data_source: str | None = None,
    conversation_id: str | None = None,
    effort: str | None = None,
    can_generate_images: bool = False,
    paper_ids: list[str] | None = None,
    attachments: list[dict] | None = None,
    skill_prompt: str | None = None,
    skill_name: str | None = None,
) -> dict:
    """Run the unified research agent and return response.

    ``skill_prompt`` / ``skill_name``: the user's active RESEARCH skill (already
    precedence-wrapped by the transport). When set, the planner meta-prompt is
    SKIPPED — a skill carries its own search strategy and output contract, and
    running the planner alongside it would put two competing authorities on
    structure in the same context (same reasoning as the /papers/ planner skip).
    The block is injected into the loop's opening user message where the
    planner's rendered spec would have gone, and doubles as the synthesis
    structure block in hybrid mode. "min" ignores it: the skills are
    search-driven methods, and min has no tools to execute them with.

    ``deep_research``: legacy explicit mode flag. True → force the higher step
    ceiling. No current client sends it, and its None-fallback (the retired V4-Pro
    id) can no longer match, so today the ceiling is driven by ``effort == "max"``
    instead — see `deep_ceiling` below.

    ``data_source``: "papers" (default; SS/OpenAlex/Google-Scholar) or "patent"
    (Google Patents). Works in BOTH modes — normal (compiler) and deep (ReAct).

    ``paper_ids``: papers the user picked with /papers/ this turn. They SCOPE the
    run — search and retrieval see only these — and their passages are pre-fetched
    into the opening message so the loop can usually answer in one LLM call instead
    of round-tripping through a tool to discover what it was already told.

    ``can_generate_images``: whether the caller's plan includes AI illustrations
    (entitlements "image_generation"). Resolved at the transport, since this
    function has no user row. False → the tool is never bound and the prompt
    never mentions it.

    ``attachments``: per-message file uploads (writing-chat wire shape, already
    retrieval-prepared by the transport). Their blocks are appended to the
    opening message on EVERY tier — min included, where they are the only
    context besides the conversation. An image attachment forces the vision
    model and disables hybrid (Phase B's DeepSeek writer rejects image input).

    ``effort``: "min" | "medium" | "max". "min" is plain chat: no loop, no tools,
    no collection — one streamed completion from model knowledge alone (paper_ids
    and the collection are ignored by design). "medium"/"max" BOTH run the
    sequential ReAct loop; between those two the tier only
    controls `deep_read` — retrieval INSIDE paper PDFs. "max" always binds it.
    "medium" binds it only when some paper in the chat is ALREADY indexed, because
    reading an indexed paper costs a local cosine pass and one rerank call, while
    first-time indexing is the part worth gating. That way a collection quietly gets
    deeper as it is used, instead of a tier being permanently capped at abstract
    depth. A legacy "high" from an older client is treated as "medium".
    """
    # Set the conversation FIRST: _rk() and _conv_filter() both read it, so every
    # flag clear, counter reset and collection read below must see it already bound.
    _current_conversation_id_ctx.set(str(conversation_id or ""))
    # Selection scope, bound before anything reads the collection. Coerced to UUIDs
    # here so a malformed id from the wire is dropped once, at the boundary, rather
    # than blowing up inside a query later.
    _selected_paper_ids_ctx.set(_coerce_paper_ids(paper_ids))
    clear_cancel_flag(_rk(project_id))
    clear_answer_now_flag(_rk(project_id))
    _session_indexed_count[_rk(project_id)] = 0
    _session_indexed_ids[_rk(project_id)] = []
    _reset_citation_registry(project_id)
    _current_project_id_ctx.set(project_id)
    data_source = "patent" if data_source == "patent" else "papers"
    _data_source_ctx.set(data_source)
    # Normalized once, here, because BOTH the passage seed and the deep_read tool
    # binding key off it and they run at opposite ends of this function.
    effort = (effort or "").lower()
    if effort == "high":   # retired tier from an older client
        effort = "medium"
    deep_ok = effort == "max"
    is_min = effort == "min"
    rlog = ResearchLogger(project_id, user_instruction)
    _rlog_ctx.set(rlog)

    rlog = ResearchLogger(project_id, user_instruction)
    _rlog_ctx.set(rlog)

    model_name = model or settings.research_tool_model
    is_hybrid = (model_name == HYBRID_MODEL_ID)

    # Per-message attachments, one switch for every path below. An image forces
    # the vision model and disables hybrid: hybrid's Phase-B writer (DeepSeek)
    # rejects image input, so the turn silently becomes a single-model Gemini
    # turn — billed under the real Gemini id. Same trade editor_agent makes
    # (editor_agent.py vision-model swap). PDF-only attachments change nothing.
    att_blocks = format_attachment_blocks(attachments, flavor="chat")
    att_images = image_content_parts(attachments or [])
    if att_images:
        model_name = settings.vision_model
        is_hybrid = False

    # ── Corpus routing ───────────────────────────────────────────────────────
    # Decide WHAT this turn needs before anything expensive runs, and bind the
    # toolset to that answer. An explicit tier from the user always wins: they
    # asked for a depth and they get it. The router only fills in the case the
    # tiers cannot express — which is most turns, because "medium" is the default
    # and means "web search available" whatever the question turns out to be.
    #
    # See research_router for the measurements that motivated this.
    corpus = None
    corpus_why = ""
    if not effort or effort == "auto":
        from app.agent.nodes.research_router import classify_corpus

        try:
            _n = await _collection_size(project_id)
        except Exception:
            _n = 0
        routed = await classify_corpus(
            user_instruction, chat_history, collection_size=_n,
            model=(None if is_hybrid else model),
        )
        if routed:
            corpus, corpus_why = routed
            print(f"[RESEARCH-ROUTER] corpus={corpus} ({corpus_why})")
            rlog.log_phase("route", model or "", details=f"{corpus}: {corpus_why}")
            # `none` is the tool-free path the min tier already implements.
            is_min = corpus == "none"
            deep_ok = corpus == "inside"
        else:
            # Router unavailable → today's behaviour for an unset tier.
            corpus = None

    # Min effort: plain chat. One tool-less streamed completion, then out — the
    # collection SELECT, planner spec, and ReAct loop below are all skipped. Placed
    # here (inside run_research_agent, not the transport) so quota, cancel, stream
    # and conversation plumbing in _spawn_research_task keep working unchanged.
    if is_min:
        # The hybrid id is virtual (no pricing row, not directly callable) — use
        # the synthesis model it normally writes answers with.
        min_model = SYNTH_MODEL if is_hybrid else model_name
        user_content = ""
        if chat_history:
            history_lines = []
            for m in chat_history:
                role = "User" if m.get("role") == "user" else "Assistant"
                history_lines.append(f"{role}: {m.get('content', '')[:400]}")
            user_content += "Previous conversation:\n" + "\n".join(history_lines) + "\n\n---\n"
        if editor_content:
            user_content += f"Current editor content:\n```\n{editor_content[:4000]}\n```\n\n"
        user_content += f"User question: {user_instruction}"
        for block in att_blocks:
            user_content += f"\n\n{block}"

        ws = None
        try:
            from app.routers.ws import ws_ctx
            ws = ws_ctx.get()
        except Exception:
            pass

        await _send_status("Answering", "Answering from model knowledge (min effort)...")
        rlog.log_setup(min_model, user_content)
        rlog.log_phase("min_chat", min_model)
        print(f"[RESEARCH-AGENT] min effort: tool-less chat (model={min_model})")
        final_text = ""
        try:
            final_text = await _stream_synthesis(
                min_model, MIN_CHAT_SYSTEM_PROMPT, user_content, ws, rlog,
                bill_source="research_agent_min",
                image_parts=att_images,
            )
        finally:
            rlog.log_final(len(final_text or ""), 0, 0, 1)
            rlog.close()
        return {
            "response_message": final_text or "(no answer produced)",
            "citations": [],
            "images": [],
            "sources": [],
        }

    # Deep Research → always the sequential ReAct loop (never the compiler), on the
    # SELECTED model. Prefer the explicit client flag; fall back to the V4-Pro id.
    is_deep = bool(deep_research) if deep_research is not None else (model_name in DEEP_RESEARCH_FALLBACK_MODELS)
    # In hybrid mode, the ReAct loop is driven by Gemini Flash (cheap routing);
    # a separate V4 Flash call at the end writes the user-facing answer.
    # loop_model is the id that gets billed for every AI message produced by
    # the loop — it must be the real underlying model, NOT the virtual hybrid id
    # (the hybrid id has no MODEL_PRICING entry and would silently overcharge).
    loop_model = LOOP_MODEL if is_hybrid else model_name
    llm = build_chat_llm(loop_model, max_tokens=settings.research_max_tokens)

    # Inject existing collection so LLM knows what's already indexed. Select the
    # id too so each paper gets a stable citation number ([n]) the model can cite
    # and the client can resolve unambiguously.
    async with AsyncSessionLocal() as db:
        existing_rows = await db.execute(
            select(ResearchPaper.id, ResearchPaper.title, ResearchPaper.year, ResearchPaper.authors)
            .where(ResearchPaper.project_id == project_id, _conv_filter())
            .order_by(ResearchPaper.created_at.desc())
        )
        existing_papers = existing_rows.all()

    # Check if we're resuming from a previous pause — inject the stored rich summary
    stored_pause = _pause_context.pop(_rk(project_id), None)

    if existing_papers:
        lines = [
            f"[{_cite_num(project_id, r[0])}] {r[1]} ({r[3].split(',')[0] if r[3] else '?'}, {r[2] or '?'})"
            for r in existing_papers[:60]
        ]
        if stored_pause:
            # Resuming after pause: give the agent full session context and let it decide.
            # Do NOT append "Search for papers NOT already in this list" — the agent already
            # knows what was searched and should respond to the user's follow-up intelligently.
            collection_ctx = stored_pause
        elif _selected_paper_ids_ctx.get():
            # The user picked specific papers. Telling the loop to "search for papers
            # NOT already in this list" here is what sent a "explain this paper"
            # question off to fetch 60 new ones.
            collection_ctx = (
                f"Papers in this chat ({len(existing_papers)}). The leading [n] is each "
                "paper's citation number — cite papers using it:\n" + "\n".join(lines)
            )
        else:
            collection_ctx = (
                f"Already indexed in this collection ({len(existing_papers)} papers). "
                "The leading [n] is each paper's citation number — cite papers using it:\n"
                + "\n".join(lines)
                + "\n\nSearch for papers NOT already in this list. "
                  "If the user asks about the current collection, use get_collection_summary."
            )
        user_content = collection_ctx + "\n\n---\nUser instruction: " + user_instruction
    else:
        user_content = f"Instruction: {user_instruction}"

    # Explicit /papers/ selection: name the papers, then hand over their passages
    # up front. Without the seed the loop spends 2-3 extra LLM calls rediscovering
    # what the user already told it by selecting.
    if _selected_paper_ids_ctx.get():
        picked = [
            f"[{_cite_num(project_id, r[0])}] {r[1]}"
            for r in existing_papers
            if str(r[0]) in {str(x) for x in _selected_paper_ids_ctx.get()}
        ]
        if picked:
            user_content += (
                "\n\n---\nThe user SELECTED these papers for this question — answer "
                "from them, and say so if they cannot answer it rather than reaching "
                "for anything else:\n" + "\n".join(picked)
            )
        # Depth follows the tier, not the selection. Max reads inside the PDFs
        # (fetching and indexing on first touch); Medium hands over the abstracts,
        # which is one SELECT and keeps a selected-paper turn as fast as a chat turn.
        seed_block = (
            await _seed_selected_papers(user_instruction) if deep_ok
            else await _seed_selected_abstracts()
        )
        if seed_block:
            user_content += "\n\n---\n" + seed_block

    if editor_content:
        user_content += f"\n\nCurrent editor content:\n```\n{editor_content[:4000]}\n```"

    # Per-message attachments — retrieved passages (or trimmed text) + guidance.
    for _att_block in att_blocks:
        user_content += f"\n\n{_att_block}"

    # Prepend conversation history so agent understands follow-up messages
    if chat_history:
        history_lines = []
        for m in chat_history:
            role = "User" if m.get("role") == "user" else "Assistant"
            history_lines.append(f"{role}: {m.get('content', '')[:400]}")
        history_ctx = "Previous conversation:\n" + "\n".join(history_lines)
        user_content = history_ctx + "\n\n---\n" + user_content

    rlog.log_setup(model_name, user_content)
    if is_hybrid:
        rlog.log_phase("loop", LOOP_MODEL, details=f"synth={SYNTH_MODEL}")
        # print so the marker is guaranteed visible — backend doesn't set
        # an INFO-level logging config, so logger.info would be swallowed.
        print(f"[RESEARCH-AGENT] hybrid mode: loop={LOOP_MODEL} synth={SYNTH_MODEL}")

    loop_prompt = LOOP_SYSTEM_PROMPT if is_hybrid else SYSTEM_PROMPT
    if _selected_paper_ids_ctx.get():
        # No acquisition tools at all — see SELECTION_TOOLS. Scoping reads was not
        # enough: search_and_index pulls from Scholar/OpenAlex, which _conv_filter
        # cannot reach, so a selected-paper question could still go shopping.
        loop_tools = SELECTION_TOOLS
        loop_prompt += SELECTION_PROMPT
    else:
        loop_tools = TOOLS
        if data_source == "patent":
            loop_prompt += PATENT_MODE_PROMPT
            loop_tools = TOOLS + PATENT_TOOLS

        # ROUTE → TOOLSET. The whole point of routing is that it changes what the
        # loop CAN do, not what it is asked to do. On a `collection` turn the
        # acquisition tool is absent, so "search for more" is not a decision the
        # model gets to make — which is what stopped 5-of-9 no-corpus queries
        # from reaching Scholar in the eval.
        if corpus == "collection":
            loop_tools = [t for t in loop_tools if t.name != "search_and_index"]
            loop_prompt += COLLECTION_ONLY_PROMPT

    # Destructive tools, bound ONLY when this turn asked to change the
    # collection's contents. Six papers were deleted in the eval on turns that
    # asked nothing of the sort.
    if _wants_curation(user_instruction) and not _selected_paper_ids_ctx.get():
        loop_tools = loop_tools + CURATION_TOOLS
        loop_prompt += CURATION_PROMPT
        rlog.log_phase("curation", "", details="remove_* bound for this turn")

    # Effort tiers on the loop — TWO of them, both on the sequential ReAct loop
    # ("min" never reaches here — it returned above). The ONLY
    # difference is reading depth, and it is decided by the tier alone:
    #   medium — abstracts. No deep_read, no PDF fetch, no indexing. Fast.
    #   max    — deep_read bound: retrieval INSIDE the PDFs, fetching and indexing
    #            them on first touch.
    #
    # Deliberately unconditional. Earlier versions force-bound deep_read whenever
    # papers were explicitly selected, and otherwise auto-enabled it if the chat
    # happened to contain an indexed paper — so the same question could be fast or
    # slow depending on history the user couldn't see. Depth is now something you
    # choose, not something that happens to you: every deep read costs seconds
    # (embedding, rerank, and a first-touch index), and Max is one click away.
    #
    # "high" (LLMCompiler) is retired: deep_read and generate_illustration are TOOLS,
    # and the compiler has no tool loop at all — so a compiler run silently dropped
    # both, making the tier strictly weaker than the one below it. An older client
    # still sending "high" is treated as medium rather than erroring.
    if deep_ok:
        loop_tools = loop_tools + DEEP_READ_TOOLS
        loop_prompt += DEEP_READ_PROMPT
    print(f"[RESEARCH-AGENT] deep_read={'on' if deep_ok else 'off'} (effort={effort or 'medium'})")

    # Illustrations, gated on the caller's plan (resolved at the transport). Tool
    # and prompt rule bind together — advertising an unbound tool just earns a
    # wasted round-trip when the loop tries to call it.
    if can_generate_images:
        loop_tools = loop_tools + IMAGE_TOOLS
        loop_prompt += IMAGE_PROMPT
    react_agent = create_react_agent(llm, tools=loop_tools, prompt=SystemMessage(content=loop_prompt))
    # Max effort is the LIVE depth signal: `deep_ok` binds deep_read, and a run that
    # reads inside PDFs burns ReAct rounds far faster than an abstract-only one, so it
    # needs the deep ceiling or it dies on "need more steps". `is_deep` is kept OR'd in
    # for old clients that still send the explicit flag, but it is False for every
    # current request (nothing sends `deep_research`, and the v4-pro id is retired).
    deep_ceiling = deep_ok or is_deep
    agent_config = {"recursion_limit": (settings.research_react_max_rounds_deep * 2) if deep_ceiling else _REACT_RECURSION_LIMIT}

    # Get WebSocket for streaming
    ws = None
    try:
        from app.routers.ws import ws_ctx
        ws = ws_ctx.get()
    except Exception:
        pass

    # Dynamic response spec ("loop engineering"): refine a (possibly vague) request
    # and decide how the answer should be structured. AUGMENTS the static prompts —
    # the refined objective steers the search loop; the structure block shapes the
    # written answer (synthesis in hybrid mode, or the loop itself in single-model).
    # Best-effort; spec=None → unchanged static behavior.
    #
    # SKIPPED for a /papers/ selection. Its main output is a search_plan, and there
    # is no searching to plan when the user has named the papers — so it would spend
    # an LLM call (the one the passage seed exists to save) producing a block that
    # nudges the loop back toward searching. The request also isn't vague: "explain
    # this paper" plus the paper is already an unambiguous objective.
    #
    # ALSO SKIPPED when a research skill is active: the skill prescribes both the
    # search strategy and the output contract, which is precisely the planner's
    # job — two authorities on structure in one context dilute each other.
    # SKIPPED on a `collection` route. The planner's central output is a
    # search_plan, and it cannot decline to produce one — when the model omits it,
    # `_plan_from_hints` derives one from the search hints. Running it on a turn
    # with no search tool bound therefore spends a call to produce a plan that
    # cannot be executed, and injects a block pushing the loop toward acquisition
    # it is not allowed to do. (On a `none` route the loop never runs at all.)
    #
    # This is the narrow version of a broader finding: with the planner on, 5 of 9
    # no-corpus queries reached live web search, and "put that into a table"
    # returned a 17k-character survey with no table in it. The planner belongs
    # downstream of the routing decision, not upstream of it.
    spec = None
    if not _selected_paper_ids_ctx.get() and not skill_prompt:
        if corpus == "collection":
            # Nothing to plan: the route has no search tool bound, and the
            # planner cannot emit a spec without a search_plan.
            rlog.log_phase("planner_skipped", "", details="collection route")
        else:
            try:
                # Feed the planner a titles+years DIGEST of the collection so it can route
                # each sub-topic: source="collection" (semantic lookup over papers we already
                # have) vs source="external" (fresh Scholar/OpenAlex search). Mis-routing is
                # self-healing — a collection task that whiffs returns 0 found, and the joiner
                # replans an external search for the gap. Gated by the kill-switch; when off we
                # pass only the count and the planner emits all-external plans as before.
                if existing_papers and settings.research_collection_tasks_enabled:
                    digest = "\n".join(
                        f"- {(r[1] or '')[:120]} ({r[2] or '?'})" for r in existing_papers[:60]
                    )
                    more = f" (first 60 of {len(existing_papers)})" if len(existing_papers) > 60 else ""
                    collection_hint = (
                        f"The collection already has {len(existing_papers)} indexed papers"
                        f"{more}, titles + year:\n{digest}\n\n"
                        'ROUTING: for any sub-topic likely ALREADY covered by these papers, emit '
                        'the search_plan task with "source": "collection" (semantic lookup over '
                        'the indexed papers — no external call). For NEW or explicitly-recent '
                        'sub-topics, use "source": "external" (the default).'
                    )
                elif existing_papers:
                    collection_hint = f"The collection already has {len(existing_papers)} papers."
                else:
                    collection_hint = None
                # Use the UI-selected model for the planner JSON. In hybrid mode the selected
                # id is virtual (no pricing, not directly callable), so use its real writer
                # (SYNTH_MODEL); in single-model mode model_name IS the user's pick.
                planner_model = SYNTH_MODEL if is_hybrid else model_name
                spec = await generate_response_spec(
                    user_instruction, chat_history, collection_hint, model=planner_model,
                    data_source=data_source,
                )
            except Exception:
                logger.warning("[research-planner] spec generation raised; falling back to static", exc_info=True)
                spec = None
    if spec:
        # TODO(remove after planner validated): debug-dump the generated spec AND the
        # rendered prompt blocks that actually get injected, so they're visible server-side.
        print(f"[RESEARCH-PLANNER] spec={json.dumps(spec)}")
        print(f"[RESEARCH-PLANNER] loop_block=\n{render_objective_for_loop(spec)}")
        print(f"[RESEARCH-PLANNER] synthesis_block=\n{render_spec_for_synthesis(spec)}")
        logger.info("[research-planner] spec=%s", json.dumps(spec))
        await _send_status("Planning", "Refining request & planning structure...", "var(--accent-2)")
        user_content += render_objective_for_loop(spec)
        if not is_hybrid:
            # Single-model: the loop also writes the answer, so the structure block
            # must ride along here (hybrid injects it into synthesis instead).
            user_content += "\n\n" + render_spec_for_synthesis(spec)

    if skill_prompt:
        # The skill rides in the opening user message exactly where the planner's
        # blocks would have gone. One block serves both phases: the loop reads the
        # METHOD steps to steer its searches, and in hybrid mode the same text is
        # passed to synthesis as the structure block (see synth_user below).
        await _send_status(
            "Applying skill", f"Following skill — {skill_name or 'custom'}...", "var(--accent-2)"
        )
        rlog.log_phase("skill", model_name, details=f"skill={skill_name or 'custom'}")
        user_content += "\n\n" + skill_prompt

    # ─── LLMCompiler branch (OPT-IN ONLY) ────────────────────────────────
    # Plan → execute the searches in parallel (no LLM between them) → optionally
    # join/replan → synthesize once. Faster and wider than ReAct, but it has NO
    # tool loop, so it cannot use deep_read or generate_illustration.
    #
    # No longer reachable from the effort selector: both live tiers (medium, max)
    # run the ReAct loop below, because the capabilities users actually ask for are
    # tools. `research_compiler_enabled` is now a genuine opt-in override for dev
    # A/B — it used to be OR'd with `is_deep`, which meant picking DeepSeek V4 Pro
    # silently routed around every tool in the loop.
    #
    # `is_deep` deliberately no longer appears here (it only raises the ReAct
    # recursion ceiling above) — matching the stated intent at the is_deep
    # definition: "Deep Research → always the sequential ReAct loop".
    if settings.research_compiler_enabled and spec and spec.get("search_plan"):
        if existing_papers:
            existing_block = (
                f"Already indexed in this collection ({len(existing_papers)} papers). "
                "The leading [n] is each paper's citation number — cite papers using it:\n"
                + "\n".join(
                    f"[{_cite_num(project_id, r[0])}] {r[1]} ({r[3].split(',')[0] if r[3] else '?'}, {r[2] or '?'})"
                    for r in existing_papers[:60]
                )
            )
        else:
            existing_block = ""
        rlog.log_phase("compiler_start", model_name, details=f"tasks={len(spec['search_plan'])}")
        print(f"[RESEARCH-AGENT] LLMCompiler path: tasks={len(spec['search_plan'])}")
        return await _run_research_compiler(
            project_id=project_id, user_instruction=user_instruction,
            model_name=model_name, is_hybrid=is_hybrid, spec=spec,
            existing_block=existing_block,
            chat_history=chat_history, editor_content=editor_content, ws=ws, rlog=rlog,
            att_blocks=att_blocks, att_images=att_images,
        )

    messages = []
    # Wall-clock budget for the ReAct loop (enforced in the event loop below).
    _turn_t0 = time.monotonic()
    _budget_hit = False
    _step_chars = 0  # visible text from the current model call
    # Attached images ride as multimodal parts on the opening message; the
    # vision-model swap above guarantees the loop model can read them.
    if att_images:
        _opening_msg = HumanMessage(content=[{"type": "text", "text": user_content}, *att_images])
    else:
        _opening_msg = HumanMessage(content=user_content)
    try:
        # aclosing: leaving this loop by raising must also stop the agent behind it.
        async with aclosing(with_stall_limit(
            react_agent.astream_events(
                {"messages": [_opening_msg]},
                config=agent_config,
                version="v2",
            ),
            settings.run_stall_timeout_s,
        )) as _events:
            async for event in _events:
                kind = event.get("event")
                # WALL-CLOCK BUDGET. The recursion limit caps STEPS, which does
                # not cap time when a step is a web search: the evaluation
                # battery produced a 655s run, a 57-minute hang, and a 420s
                # timeout that never answered at all. Reuses the "answer now"
                # handoff rather than a hard kill: a turn that stops and answers
                # beats one that dies holding its results.
                if (
                    settings.research_turn_budget_s
                    and (time.monotonic() - _turn_t0) > settings.research_turn_budget_s
                    and not _budget_hit
                    and _step_chars < _ANSWERING_CHARS
                ):
                    _budget_hit = True
                    logger.warning(
                        "[research] turn budget %.0fs exceeded — handing off to synthesis",
                        settings.research_turn_budget_s,
                    )
                    rlog.log_phase(
                        "budget_exceeded", loop_model,
                        details=f"{time.monotonic() - _turn_t0:.0f}s > {settings.research_turn_budget_s:.0f}s",
                    )
                    await _send_status(
                        "Wrapping up",
                        "Long enough — writing the answer from what I have",
                        "var(--warn)",
                    )
                    set_answer_now_flag(_rk(project_id))
                # Act on the flag HERE, on whatever event comes next. The tools check
                # it too, but only when one starts, so "Answer now" (and the budget)
                # did nothing while the model was thinking. Once the answer itself is
                # being written, let it finish: restarting would only be slower.
                if _step_chars < _ANSWERING_CHARS and _is_answer_now_requested(_rk(project_id)):
                    raise _AnswerNowRequested()
                # Event-time logging — fires while the loop runs so timestamps
                # reflect actual wall-clock progression instead of one batch at
                # the end. The post-loop billing pass still walks `messages` for
                # token tracking; we just stop duplicating it into the rlog.
                if kind == "on_chat_model_start":
                    rlog.log_iter_llm_start(loop_model)
                    _step_chars = 0
                elif kind == "on_chat_model_stream":
                    # In hybrid mode the loop is just for tool routing — its text
                    # output is routing noise that confuses the user. The visible
                    # answer comes from Phase B (synthesize_with_v4_flash).
                    if is_hybrid:
                        continue
                    chunk = event.get("data", {}).get("chunk")
                    if chunk and hasattr(chunk, "content") and ws:
                        text = extract_chunk_text(chunk.content)
                        if text:
                            _step_chars += len(text)
                            try:
                                await ws.send_text(json.dumps({"type": "agent_message_delta", "content": text}))
                            except Exception:
                                pass
                elif kind == "on_chat_model_end":
                    output = event.get("data", {}).get("output")
                    if output is not None:
                        tool_calls_out = list(getattr(output, "tool_calls", None) or [])
                        usage = getattr(output, "usage_metadata", None) or {}
                        rlog.log_iter_llm_end(
                            content=getattr(output, "content", "") or "",
                            tokens=usage if isinstance(usage, dict) else {},
                            tool_calls=tool_calls_out,
                        )
                elif kind == "on_tool_start":
                    rlog.log_iter_tool_start(
                        tool_name=event.get("name", "?"),
                        args=event.get("data", {}).get("input", {}),
                        run_id=str(event.get("run_id") or ""),
                    )
                elif kind == "on_tool_end":
                    output = event.get("data", {}).get("output", "")
                    # ToolMessage carries content; raw return may also appear here.
                    if hasattr(output, "content"):
                        result_str = output.content or ""
                    else:
                        result_str = str(output)
                    rlog.log_iter_tool_end(
                        tool_name=event.get("name", "?"),
                        result=result_str,
                        run_id=str(event.get("run_id") or ""),
                    )
                elif kind == "on_chain_end":
                    output = event.get("data", {}).get("output")
                    if isinstance(output, dict) and "messages" in output:
                        messages = output["messages"]
                        # LangGraph soft-limit detection. When remaining_steps < 2
                        # and the model wants another tool call, LangGraph injects
                        # a canned AIMessage instead of letting the loop continue
                        # or raising GraphRecursionError. Catch it here and re-raise
                        # so the same handler that builds the rich A/B pause card
                        # (below) takes over.
                        if messages:
                            last = messages[-1]
                            if getattr(last, "content", "") == _SOFT_LIMIT_MSG:
                                raise GraphRecursionError("LangGraph soft step limit")
    except _asyncio.CancelledError:
        # User pressed Stop. Bill every AI message that already ran before
        # propagating the cancel — we have already been charged by OpenRouter
        # for any tokens those messages generated. In hybrid mode these are
        # Gemini-Flash messages (tagged with LOOP_MODEL + research_tool_loop);
        # in single-model mode they're tagged with model_name + research_agent.
        from app.services.usage_tracker import track_llm_response
        bill_source = "research_tool_loop" if is_hybrid else "research_agent"
        for m in messages:
            if hasattr(m, "type") and m.type == "ai":
                try:
                    await track_llm_response("research", bill_source, loop_model, m)
                except Exception:
                    logger.warning("partial track_llm_response on cancel failed", exc_info=True)
        rlog.close()
        raise
    except Exception as exc:
        # Three exits share the session-summary build, then diverge:
        #   _BudgetExceeded / GraphRecursionError → pause card (A/B follow-up)
        #   _AnswerNowRequested → synthesise directly and stream the answer
        is_budget_exceeded = isinstance(exc, _BudgetExceeded)
        # A stalled loop ends the same way: a hung search shouldn't cost the user the
        # papers already gathered, so write up what's there.
        is_answer_now = isinstance(exc, (_AnswerNowRequested, RunStalled))
        if is_answer_now or type(exc).__name__ == "GraphRecursionError" or is_budget_exceeded:
            # ─── Answer Now branch ─────────────────────────────────────────
            # User clicked "Answer Now" mid-run. Bill the in-flight loop
            # messages (already charged by the provider), then hand off to the
            # shared tool-less synthesis — which CANNOT search. Handled first
            # because it doesn't need the pause-card stats computed below.
            if is_answer_now:
                from app.services.usage_tracker import track_llm_response
                bill_source_loop = "research_tool_loop" if is_hybrid else "research_agent"
                for m in messages:
                    if hasattr(m, "type") and m.type == "ai":
                        try:
                            await track_llm_response("research", bill_source_loop, loop_model, m)
                        except Exception:
                            logger.warning("track_llm_response failed for in-loop msg on answer_now", exc_info=True)
                rlog.log_phase("answer_now_handoff", model_name, details=f"in_flight_msgs={len(messages)}")
                rlog.close()
                return await synthesize_from_collection(
                    project_id=project_id,
                    user_instruction=user_instruction,
                    model=model_name,
                    chat_history=chat_history,
                )

            # Query DB for rich collection stats
            try:
                async with AsyncSessionLocal() as db:
                    total_row = await db.execute(
                        select(func.count()).where(ResearchPaper.project_id == project_id, _conv_filter())
                    )
                    total = total_row.scalar() or 0
                    venue_rows = await db.execute(
                        select(ResearchPaper.venue, func.count(ResearchPaper.id))
                        .where(ResearchPaper.project_id == project_id, _conv_filter())
                        .group_by(ResearchPaper.venue)
                        .order_by(func.count(ResearchPaper.id).desc())
                        .limit(5)
                    )
                    top_venues = ", ".join(
                        f"{v or 'other'}({n})" for v, n in venue_rows.all()
                    ) or "none yet"
                    # Top papers by citations for the summary
                    top_paper_rows = await db.execute(
                        select(ResearchPaper.title, ResearchPaper.venue, ResearchPaper.year, ResearchPaper.citations)
                        .where(ResearchPaper.project_id == project_id, _conv_filter())
                        .order_by(ResearchPaper.citations.desc().nullslast())
                        .limit(8)
                    )
                    top_papers = top_paper_rows.all()
            except Exception:
                total, top_venues, top_papers = 0, "unknown", []

            # Extract queries that were run from the message log
            queries_run: list[str] = []
            for m in messages:
                if hasattr(m, "type") and m.type == "ai":
                    for tc in (getattr(m, "tool_calls", None) or []):
                        if tc.get("name") == "search_and_index":
                            q = tc.get("args", {}).get("query", "")
                            if q and q not in queries_run:
                                queries_run.append(q)

            # Extract original user query from chat history
            original_query = user_instruction
            if chat_history:
                for m in chat_history:
                    if m.get("role") == "user":
                        original_query = m.get("content", user_instruction)
                        break

            # Build rich pause summary — stored server-side and injected into next call
            paper_lines = "\n".join(
                f"  - {t} ({v or '?'}, {y or '?'}) — {c or 0} citations"
                for t, v, y, c in top_papers
            ) or "  (none yet)"
            query_lines = "\n".join(f"  - {q}" for q in queries_run) or "  (none recorded)"

            pause_reason = "paper budget" if is_budget_exceeded else "step limit"
            pause_summary = (
                f"RESEARCH SESSION SUMMARY (paused at {pause_reason}):\n"
                f"- Original request: {original_query}\n"
                f"- Searches run:\n{query_lines}\n"
                f"- Papers indexed: {total} (top venues: {top_venues})\n"
                f"- Top papers by citations:\n{paper_lines}\n\n"
                f"Already indexed paper list (leading [n] is the citation number):\n"
                + "\n".join(
                    f"[{_cite_num(project_id, r[0])}] {r[1]} ({r[3].split(',')[0] if r[3] else '?'}, {r[2] or '?'})"
                    for r in existing_papers[:60]
                )
            )
            _pause_context[_rk(project_id)] = pause_summary

            if is_budget_exceeded:
                header = (
                    f"⏸ **Paused — reached {settings.research_paper_budget}-{_noun(1)} budget. "
                    f"Collected {total} {_noun(total)}.**"
                )
            else:
                header = f"⏸ **Paused — collected {total} {_noun(total)} so far.**"

            pause_msg = (
                f"{header}\n\n"
                f"**Venues:** {top_venues}\n\n"
                f"**Searches run:** {', '.join(queries_run) or 'none recorded'}\n\n"
                f"**Top {_noun()}:**\n{paper_lines}\n\n"
                f"Would you like me to:\n"
                f"**A)** Write the analysis / insights from what I have now\n"
                f"**B)** Continue searching for more {_noun()}"
            )
            if ws:
                try:
                    await ws.send_text(json.dumps({"type": "research_paused", "message": pause_msg}))
                except Exception:
                    pass
            rlog.close()
            # `paused` tells ws.py NOT to also echo this as a chat message — the
            # `research_paused` event above already renders the card (otherwise the
            # pause card showed twice).
            return {"response_message": pause_msg, "messages": [AIMessage(content=pause_msg)], "paused": True}
        raise

    # Walk the message list to count AI and tool messages for log_final.
    # Per-message detail logging happened during the stream (log_iter_llm_*,
    # log_iter_tool_*) so timestamps reflect real wall-clock — we don't want
    # to re-log here, that would produce same-timestamp duplicates.
    tool_call_count = sum(1 for m in messages if hasattr(m, "type") and m.type == "tool")
    llm_call_count = sum(1 for m in messages if hasattr(m, "type") and m.type == "ai")

    # Flush the loop summary (iterations, total LLM/tool time, papers added).
    rlog.log_loop_complete()

    # ─── Final answer ────────────────────────────────────────────────────
    # Two paths:
    #   Hybrid: Gemini Flash gathered material in the ReAct loop above; now
    #           DeepSeek V4 Flash synthesizes the user-facing answer in one
    #           streaming completion. Each phase bills under its real model id.
    #   Single-model: the last AI message from the loop IS the answer.
    from app.services.usage_tracker import track_llm_response

    if is_hybrid:
        # Extract what Phase A produced this turn to feed Phase B.
        queries_run: list[str] = []
        new_papers_summaries: list[dict] = []
        for m in messages:
            if hasattr(m, "type") and m.type == "ai":
                for tc in (getattr(m, "tool_calls", None) or []):
                    if tc.get("name") == "search_and_index":
                        q = tc.get("args", {}).get("query", "")
                        if q and q not in queries_run:
                            queries_run.append(q)
            elif hasattr(m, "type") and m.type == "tool" and m.content:
                try:
                    parsed = json.loads(m.content)
                    for p in parsed.get("papers", []):
                        new_papers_summaries.append(p)
                except (json.JSONDecodeError, TypeError):
                    pass

        # Same shape as the collection_ctx the loop saw, so Phase B has the
        # same view of "what's already indexed" as Phase A did. Tuple is
        # (id, title, year, authors); the leading [n] is the citation number.
        if existing_papers:
            existing_block = (
                f"Already indexed in this collection ({len(existing_papers)} papers). "
                "The leading [n] is each paper's citation number — cite papers using it:\n"
                + "\n".join(
                    f"[{_cite_num(project_id, r[0])}] {r[1]} ({r[3].split(',')[0] if r[3] else '?'}, {r[2] or '?'})"
                    for r in existing_papers[:60]
                )
            )
        else:
            existing_block = ""

        synth_user = build_synthesis_user_content(
            user_instruction=user_instruction,
            existing_papers_block=existing_block,
            new_papers_summaries=new_papers_summaries,
            queries_run=queries_run,
            chat_history=chat_history,
            # A research skill's output contract takes the structure slot; the
            # planner spec only exists when no skill is active (they're exclusive).
            structure_block=skill_prompt or (render_spec_for_synthesis(spec) if spec else None),
        )
        if editor_content:
            synth_user += f"\n\nCurrent editor content:\n```\n{editor_content[:4000]}\n```"
        # Per-message PDF attachments (images can't reach hybrid — they disable it).
        for _att_block in att_blocks:
            synth_user += f"\n\n{_att_block}"

        rlog.log_phase(
            "synthesis", SYNTH_MODEL,
            details=f"new_papers={len(new_papers_summaries)} queries={len(queries_run)}",
        )
        print(
            f"[RESEARCH-AGENT] phase=synthesis papers={len(new_papers_summaries)} "
            f"model={SYNTH_MODEL}"
        )
        # synthesize_with_v4_flash streams to ws AND records its own
        # TokenUsage row (research_synthesis source, V4 Flash id).
        final_content = await synthesize_with_v4_flash(user_content=synth_user, ws=ws, rlog=rlog)

        # Bill Phase A — Gemini messages that ran in the loop above.
        # Source distinguishes the two rows from the same turn.
        for m in messages:
            if hasattr(m, "type") and m.type == "ai":
                await track_llm_response("research", "research_tool_loop", loop_model, m)
    else:
        # Single-model: the loop's final AI message IS the user's answer.
        # Every AI message, in order — NOT just the last one.
        #
        # The loop emits a new AI message around each tool call, so a model that
        # writes a section, generates a figure, then keeps writing produces TWO
        # content-bearing messages. Taking only the last one silently dropped
        # everything written before the tool call: the answer appeared to restart
        # from the middle. This also makes the saved message identical to what was
        # streamed, since the stream emits these same messages in this same order.
        final_content = "\n\n".join(
            m.content.strip()
            for m in messages
            if getattr(m, "type", None) == "ai" and isinstance(m.content, str) and m.content.strip()
        )

        for m in messages:
            if hasattr(m, "type") and m.type == "ai":
                await track_llm_response("research", "research_agent", model_name, m)

    # Safety net: the soft-limit detection above should route this through
    # the pause-card handler. If it leaks here (e.g., detection missed the
    # exact string in a future LangGraph version), at least tell the user
    # what to type instead of leaving them staring at the bare apology.
    if final_content == _SOFT_LIMIT_MSG:
        final_content = (
            f"{_SOFT_LIMIT_MSG} Type **continue** to keep going, or tell me "
            f"what to focus on next."
        )

    # Hybrid writes the answer in a second call that never saw the tool results, so
    # any figure tag would be lost here. Re-attach before the answer leaves.
    final_content = _append_unreferenced_illustrations(project_id, final_content)

    # [Sn] → jump-and-highlight targets. Needs the finished answer, so it runs last.
    answer_sources = await _resolve_answer_sources(project_id, final_content)

    rlog.log_final(len(final_content), len(messages), tool_call_count, llm_call_count)
    rlog.close()

    return {
        "response_message": final_content,
        "messages": [AIMessage(content=final_content)],
        # Passage anchors, each carrying its own paper_id — an answer spanning
        # several papers needs several documents to jump into.
        "sources": answer_sources,
        # number→paper_id map for every paper the model could cite this turn;
        # the client resolves [n] citations against it (see ResearchChat).
        "citations": _citation_map(project_id),
        "images": _illustration_map(project_id),
        "prune": True,   # answer produced → prune this run's uncited adds (post-response)
    }
