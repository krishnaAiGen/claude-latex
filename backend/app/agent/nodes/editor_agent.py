"""Unified editor agent — one Claude-Code-style ReAct loop.

Replaces the three legacy editing paths (modify_latex / tool_agent /
file_editor_agent) with a single tool-using loop where every capability is a
tool: paper search, read/list files, and the approval-gated `edit_file` /
`create_file`. Each mutating tool SUSPENDS the run via LangGraph `interrupt()`
so the user can Accept/Reject the diff inline before the loop continues to the
next file — exactly the interleaved-approval model of Claude Code.

Runs behind `settings.unified_agent`. The node uses the proven file_editor_agent
structure (set per-run ContextVars, then `await react.ainvoke(...)`). On a tool
interrupt the GraphInterrupt propagates out through `ainvoke` and suspends the
PARENT graph (ws.py detects it and resumes with `Command(resume=...)`); the code
*after* `ainvoke` therefore runs only once, on final completion — which is where
we extract the summary and bill usage (no double counting across resumes).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.prebuilt import create_react_agent

from app.agent.state import AgentState
from app.agent.tools import approval
from app.agent.nodes.modify_latex import _build_llm
from app.agent.nodes import tool_agent as _ta
from app.config import settings

logger = logging.getLogger("agent.editor_agent")


# ─── System prompt ────────────────────────────────────────────────────────────

EDITOR_SYSTEM = """You are an expert LaTeX editing agent working inside a user's multi-file project, like a pair-programmer. You fulfil the request by calling tools.

Tools:
- list_project_files — see the project's files (read-only).
- read_section(path, title) — read ONE section of a .tex file. Cheap; PREFER this for a targeted edit to a known section.
- read_file(path) — read a WHOLE file. Use it for the preamble/packages, edits spanning multiple sections, or small/unstructured files.
- edit_file(path, udiff) — propose a change to an EXISTING file as a unified diff.
- create_file(path, content) — propose a brand-new file.
- paper_search / collection_search — find REAL papers to cite (when available).

How to work:
1. You're given an OUTLINE of main.tex below. Read before editing so your diff anchors to the real text — but read only what you need: call read_section(path, title) for a targeted edit to one section, and read_file(path) only when you genuinely need the whole file (preamble/packages, changes across multiple sections, or a small/unstructured file). Don't read the whole file when one section will do.
2. Express edits as unified-diff hunks inside edit_file:
   --- path/to/file.tex
   +++ path/to/file.tex
   @@ ... @@
    unchanged context line
   -line to remove
   +line to add
    unchanged context line
   Give 3+ unchanged context lines around each change. Do NOT put line numbers in @@. Preserve LaTeX content exactly (math, braces, backslashes).
3. CRITICAL: edit_file and create_file PAUSE for the user to Accept or Reject — NOTHING is applied until they accept. Make exactly ONE edit_file/create_file call per turn, then WAIT for the tool result before proposing the next change. The result tells you whether it was accepted, rejected, or partially applied.
4. To change several files, do them ONE AT A TIME: propose → wait for the decision → move to the next file. Never bundle multiple file edits into one turn.
5. If the user rejects an edit, do not re-propose the same diff. Adjust or stop.
6. Citations: NEVER cite from memory. Search first, then put \\cite{key} (authorYear) in the .tex AND add the matching BibTeX entry — into an existing .bib via edit_file, or a new references.bib via create_file.
7. Keep prose between tool calls to one short sentence describing what you're about to do.
8. End with a 1–3 sentence summary of what you changed.

If the request is a question, explanation, or brainstorm that needs no file change, just answer in prose — do not call edit tools."""

# Anti-hallucination block shared by every citation mode.
_ANTIHALLUCINATION = """Anti-hallucination (citations):
- Every claim about a paper MUST come from the abstract returned by the search tool. Do not add details from training memory.
- A paper with abstract_source "none": state only title/authors/year/venue, never its content.
- Never fabricate numbers, datasets, or results. When unsure, write less."""

_COLLECTION_NOTE = (
    "Citation corpus: the user referenced specific collection(s) via /research/...; "
    "those papers (shown below the instruction) are the ONLY corpus you may cite this "
    "turn. Use collection_search over them if the listing is title-only. Do NOT call "
    "paper_search unless the user explicitly authorizes widening to the web.\n\n"
    + _ANTIHALLUCINATION
)
_INDEX_FIRST_NOTE = (
    "Citation corpus: this project has a curated Paper Index (the user's own library). "
    "Call collection_search FIRST for each citation need; only fall back to paper_search "
    "(global Semantic Scholar) for genuine gaps the index doesn't cover.\n\n"
    + _ANTIHALLUCINATION
)
_WEB_NOTE = (
    "Citation corpus: no local Paper Index — use paper_search (Semantic Scholar) to find "
    "papers. Search before citing.\n\n" + _ANTIHALLUCINATION
)


# ─── Autonomous (gather-then-batch) mode ────────────────────────────────────────
# Same delivery path as manual (edit_file → interrupt → Accept → apply-live), but the
# searches are gathered up front in parallel and the loop is told to emit ONE batched
# diff per file instead of one edit per turn — collapsing ~15 round-trips to ~2-3.

AUTONOMOUS_SYSTEM = """You are an expert LaTeX editing agent working autonomously inside a user's multi-file project. Fulfil the request by calling tools, in AS FEW calls as possible.

Tools:
- list_project_files / read_section(path, title) / read_file(path) — read-only inspection.
- edit_file(path, udiff) — propose a change to an EXISTING file as a unified diff.
- create_file(path, content) — propose a brand-new file.

How to work (AUTONOMOUS — batch everything):
1. You are given an OUTLINE of main.tex below, plus (if relevant) the papers already found for you. Read only what you must to anchor your diff (prefer read_section over read_file).
2. Make ALL your edits to a file in ONE edit_file call — a single unified diff may contain MANY hunks. Do NOT split changes to the same file across multiple turns.
3. If you must touch several files (e.g. main.tex AND references.bib), call the tool ONCE PER FILE: one edit_file for main.tex, one create_file for references.bib. That's it.
4. edit_file/create_file PAUSE for the user to Accept/Reject; you do NOT need to wait between files — propose each file's complete change.
5. Unified-diff format: 3+ unchanged context lines around each change, no line numbers in @@, preserve LaTeX exactly (math, braces, backslashes).
6. Citations: cite ONLY the papers listed below (they were already searched for you). Put \\cite{bibkey} in the .tex using the EXACT bibkey given, and put the matching BibTeX entry (same key) into references.bib via create_file (add \\bibliographystyle{plain} + \\bibliography{references} before \\end{document} if missing). NEVER invent papers or details beyond the abstract provided.
7. End with a 1–3 sentence summary of everything you changed.

If the request needs no file change, just answer in prose."""

_PLAN_SYSTEM = """You plan an autonomous LaTeX editing task. Decide whether literature search is needed and, if so, up to 4 focused search queries. Respond with ONLY a JSON object, no prose:
{"needs_search": true|false, "queries": ["query 1", "query 2"]}"""

_AUTONOMOUS_NOTE = (
    "AUTONOMOUS mode: the papers below were already found for you — cite ONLY these, using "
    "the given bibkey. Do NOT search. Make all edits in as few edit_file/create_file calls "
    "as possible (one batched diff per file).\n\n" + _ANTIHALLUCINATION
)
_AUTONOMOUS_NOTE_NOSEARCH = (
    "AUTONOMOUS mode: no literature search needed for this request. Make all edits in as few "
    "edit_file/create_file calls as possible (one batched diff per file)."
)


def _bibkey(p: dict) -> str:
    """firstauthorlastname+year, ascii-safe (e.g. 'naik2022'). Falls back to a hash-ish stub."""
    authors = (p.get("authors") or "").strip()
    first = authors.split(",")[0].split(" and ")[0].strip() if authors else ""
    last = first.split()[-1] if first else "ref"
    last = re.sub(r"[^a-zA-Z]", "", last).lower() or "ref"
    year = re.sub(r"[^0-9]", "", str(p.get("year") or "")) or "0000"
    return f"{last}{year}"


def _format_corpus(papers: list[dict]) -> str:
    """Render gathered papers into the corpus_block that _build_human_message injects."""
    if not papers:
        return ""
    lines = [
        "Papers found for this task (cite ONLY these; use the exact bibkey for \\cite AND the "
        ".bib entry):",
    ]
    used: set[str] = set()
    for p in papers:
        key = _bibkey(p)
        while key in used:  # de-dup colliding keys
            key += "a"
        used.add(key)
        p["_bibkey"] = key
        lines.append(
            f"- bibkey={key} | {p.get('title','?')} | {p.get('authors','?')} "
            f"| {p.get('year','?')} | {p.get('venue','?')}"
        )
        ab = (p.get("abstract") or "").strip()
        if ab:
            lines.append(f"  abstract: {ab[:500]}")
    return "\n".join(lines) + "\n\n---"


async def _gather_papers(state: AgentState, model: str, reasoning: bool | None) -> list[dict]:
    """Plan search queries (1 NON-streaming LLM call — its JSON must never reach chat) then
    run them concurrently. Returns the deduped papers (or [])."""
    from app.services.usage_tracker import track_llm_response
    from app.services.paper_search import search_semantic_scholar_bulk
    from app.agent.session_logger import get_session_logger

    slog = get_session_logger()
    slog.node("autonomous_plan")
    instruction = state.get("user_instruction", "")
    latex = (state.get("latex_content") or "")[:4000]

    queries: list[str] = []
    try:
        plan_llm = _build_llm(model, reasoning=reasoning)
        slog.log_llm_call(model, round_num=0)
        # NON-streaming ainvoke (not stream_with_tracking) so the raw plan JSON is never
        # streamed to the chat. Bill it manually like parse_instruction does.
        resp = await plan_llm.ainvoke(
            [SystemMessage(content=_PLAN_SYSTEM),
             HumanMessage(content=f"INSTRUCTION:\n{instruction}\n\nDOCUMENT (start):\n{latex}")]
        )
        await track_llm_response("writing", "autonomous_plan", model, resp)
        txt = (getattr(resp, "content", "") or "").strip()
        slog.log_llm_response(txt, getattr(resp, "usage_metadata", None) or {})
        txt = re.sub(r"^```(?:json)?|```$", "", txt, flags=re.MULTILINE).strip()
        if "{" in txt:  # tolerate prose around the JSON
            txt = txt[txt.index("{"): txt.rindex("}") + 1]
        data = json.loads(txt)
        if data.get("needs_search"):
            queries = [q for q in (data.get("queries") or []) if isinstance(q, str) and q.strip()][:4]
    except Exception as e:
        slog.log_error(f"autonomous plan failed: {e!r}")

    if not queries:
        return []

    slog.log_tool_call("parallel_search", {"queries": queries})
    results = await asyncio.gather(
        *[search_semantic_scholar_bulk(q, limit=8) for q in queries],
        return_exceptions=True,
    )
    papers: list[dict] = []
    seen: set[str] = set()
    for r in results:
        if isinstance(r, Exception):
            continue
        for p in (r or []):
            t = (p.get("title") or "").strip().lower()
            if t and t not in seen:
                seen.add(t)
                papers.append(p)
    slog.log_tool_result("parallel_search", f"{len(papers)} unique papers from {len(queries)} queries")
    return papers


async def autonomous_gather(state: AgentState) -> dict:
    """Graph node: plan + parallel search ONCE for autonomous mode, BEFORE editor_agent.

    Running it as its own node (which completes and checkpoints its output) means it runs
    exactly once per turn — unlike editor_agent, which re-executes from the top on every
    Accept. Result lands in state['search_papers'] so editor_agent reads it deterministically
    across resumes. Not in _USER_FACING_NODES, so the plan JSON never leaks to chat."""
    model = state.get("model") or settings.heavy_model
    reasoning = resolve_reasoning_ctrl(state.get("reasoning"))
    papers = await _gather_papers(state, model, reasoning)
    return {"search_papers": papers or None}


def resolve_reasoning_ctrl(control: str | None) -> bool | None:
    """Local shim → reasoning override for the decide-step (plan)."""
    from app.services.openrouter_extras import resolve_reasoning
    return resolve_reasoning(control, decide=True)


def _build_human_message(state: AgentState, corpus_block: str, active_file: str) -> str:
    """Construct the single human turn. MUST be deterministic across resumes (it is
    rebuilt every time the node re-runs), so it reads only from checkpointed state."""
    from app.agent.graph import _build_conv_context

    parts: list[str] = []
    conv = _build_conv_context(state, max_messages=5)
    if conv:
        parts.append(conv)
    if corpus_block:
        parts.append(corpus_block.rstrip())
    parts.append(f"Active file (edit this unless the instruction names another): {active_file}")

    # Cheap document outline (titles + line ranges, no section bodies) so the loop
    # can decide whether to read a single section or the whole file. Built by
    # analyze_latex from main.tex.
    skeleton = (state.get("skeleton") or "").strip()
    if skeleton:
        parts.append(
            "Outline of main.tex (call read_section(path, title) to read one "
            f"section, read_file(path) for the whole file):\n{skeleton}"
        )

    sel = (state.get("selected_text") or "").strip()
    if sel:
        parts.append(f'Selected text:\n"""\n{sel}\n"""')
        sc = (state.get("selection_context") or "").strip()
        if sc and sc != sel:
            parts.append(f'Surrounding context:\n"""\n{sc}\n"""')

    if state.get("comment_line"):
        parts.append(
            f'A comment on line {state["comment_line"]}: "{state.get("comment_text", "")}"'
        )

    parts.append(f"Instruction: {state.get('user_instruction', '')}")

    # Inject PDF attachment text so the loop can edit against the attached document.
    # Reads only checkpointed state["attachments"], so the message stays deterministic
    # across resumes (this node re-runs from the top on every Accept/Reject interrupt).
    # Images are handled in editor_agent() as a multimodal HumanMessage. Mirrors the
    # proven pattern in answer_question / modify_latex.
    for att in (state.get("attachments") or []):
        if att.get("file_type") == "pdf":
            parts.append(
                f"Attached PDF ({att.get('filename', 'document')}):\n"
                f"```\n{att.get('content', '')[:8000]}\n```"
            )

    return "\n\n".join(parts)


async def editor_agent(state: AgentState) -> dict:
    owner_id = state["user_id"]
    project_id = state["project_id"]
    active_file = state.get("mentioned_file_path") or state.get("active_file_path") or "main.tex"

    # Bind editing-tool context. Re-runs on every resume (node re-executes from
    # the top), so the tools always have fresh owner/project/applied-set state.
    # Fold the run model into the Mode 2 paraphrase config so edit_file's second
    # pass uses the same model as the edit itself.
    _pp = state.get("paraphrase") or None
    if _pp and _pp.get("enabled"):
        _pp = {**_pp, "model": state.get("model") or settings.heavy_model}
    approval.set_run_context(owner_id, project_id, active_file, paraphrase=_pp)

    # Detect image attachments BEFORE picking the model: the cheap editor models
    # (e.g. deepseek-v4-flash) reject image input with a 404 "No endpoints found that
    # support image input", so an image forces the whole loop onto a vision-capable
    # model. Gemini Flash supports both image input and tool-calling for the ReAct loop.
    image_attachments = [
        a for a in (state.get("attachments") or [])
        if a.get("file_type") == "image" and a.get("content")
    ]
    model = settings.vision_model if image_attachments else (state.get("model") or settings.heavy_model)
    # 3-state reasoning control. One model for the whole ReAct loop, so decide=True →
    # on/hybrid reason, off disables CoT for speed.
    from app.services.openrouter_extras import resolve_reasoning
    reasoning = resolve_reasoning(state.get("reasoning"), decide=True)

    autonomous = state.get("edit_mode") == "autonomous"
    cite_tools: list = []
    if autonomous:
        # Papers were already gathered ONCE by the `autonomous_gather` node and checkpointed
        # into state['search_papers'] — read them here (deterministic across Accept resumes).
        # No search tools are exposed; the loop goes straight to BATCHED edits through the same
        # edit_file → interrupt → Accept delivery.
        papers = state.get("search_papers") or []
        corpus_block = _format_corpus(papers)
        mode_note = _AUTONOMOUS_NOTE if papers else _AUTONOMOUS_NOTE_NOSEARCH
        _ta._active_collection_ctx.set([])
        _ta._collection_widen_allowed.set(False)
        system_base = AUTONOMOUS_SYSTEM
    else:
        # ── Citation mode selection (mirrors tool_agent: collection > index-first > web) ──
        refs = state.get("collection_refs") or []
        corpus_block = ""
        if refs:
            block, pool = _ta._build_references_block(refs)
            corpus_block = f"{block}\n\n---"
            _ta._active_collection_ctx.set(pool)
            _ta._collection_widen_allowed.set(False)
            cite_tools = [_ta.paper_search, _ta.collection_search]
            mode_note = _COLLECTION_NOTE
        else:
            index_pool = await _ta._load_project_index(project_id) if project_id else []
            if index_pool:
                _ta._active_collection_ctx.set(index_pool)
                _ta._collection_widen_allowed.set(True)
                cite_tools = [_ta.paper_search, _ta.collection_search]
                mode_note = _INDEX_FIRST_NOTE
            else:
                _ta._active_collection_ctx.set([])
                _ta._collection_widen_allowed.set(False)
                cite_tools = [_ta.paper_search]
                mode_note = _WEB_NOTE
        system_base = EDITOR_SYSTEM
    _ta._index_project_id_ctx.set(project_id)

    llm = _build_llm(model, reasoning=reasoning)
    tools = approval.FILE_TOOLS + cite_tools
    system = f"{system_base}\n\n{mode_note}"
    react = create_react_agent(llm, tools=tools, prompt=SystemMessage(content=system))

    human = _build_human_message(state, corpus_block, active_file)

    # Seed the loop with a multimodal message when images are attached (text PDF
    # content is already folded into `human`). Same content shape ChatOpenAI already
    # accepts in answer_question / modify_latex. With no image attachments this is
    # exactly the prior HumanMessage(content=human), so non-attachment edits are
    # unchanged. Rebuilt deterministically from checkpointed state on every resume.
    if image_attachments:
        content_parts: list = [{"type": "text", "text": human}]
        for img in image_attachments:
            content_parts.append({"type": "image_url", "image_url": {"url": img["content"]}})
        human_message = HumanMessage(content=content_parts)
    else:
        human_message = HumanMessage(content=human)

    # Unified per-project trace → logs/editor/{project_id}.log. The request-scoped
    # SessionLogger (owned by _drive_run) collects this node, its react input/messages,
    # tool calls, and any failure into ONE file alongside the accept/reject decision.
    from app.agent.session_logger import get_session_logger
    elog = get_session_logger()
    elog.node("editor_agent")
    elog.log_react_input(system, human)
    logger.info(
        "editor_agent start: project=%s active=%s tools=%s",
        project_id, active_file, [t.name for t in tools],
    )

    # A mutating-tool interrupt propagates out of this await as a GraphInterrupt and
    # suspends the PARENT graph for review — so it MUST be re-raised, not caught.
    # Everything below runs ONLY on the final, non-interrupted pass. Genuine failures
    # are caught and returned as ONE clean message (a raw exception here would reach
    # the WS handler and surface as repeated "Something went wrong" errors).
    import asyncio as _asyncio
    from langgraph.errors import GraphInterrupt
    try:
        result = await react.ainvoke(
            {"messages": [human_message]},
            config={"recursion_limit": 50},
        )
    except GraphInterrupt:
        raise  # control flow: let the parent suspend for Accept/Reject
    except _asyncio.CancelledError:
        approval.clear_resolved(project_id)
        raise
    except Exception as e:
        logger.error("editor_agent react loop failed: %s", e, exc_info=True)
        try:
            elog.log_error(f"react loop failed: {e!r}")
        except Exception:
            pass
        approval.clear_resolved(project_id)
        msg = (
            "I hit an error partway through editing and had to stop. Any changes you "
            "already accepted were applied; please try again for the rest."
        )
        return {
            "response_message": msg,
            "messages": [AIMessage(content=msg)],
            "modified_latex": None, "diff": None, "raw_patches": None,
        }

    messages = result.get("messages", [])
    elog.log_react_messages(messages)

    # Bill every assistant message once (this pass holds the whole turn's history).
    from app.services.usage_tracker import track_llm_response
    for m in messages:
        if isinstance(m, AIMessage):
            try:
                await track_llm_response("writing", "editor_agent", model, m)
            except Exception:
                logger.warning("track_llm_response failed", exc_info=True)

    # Final assistant text → user-facing summary.
    final_text = ""
    for m in reversed(messages):
        if isinstance(m, AIMessage) and (m.content or "").strip():
            final_text = str(m.content)
            break
    if not final_text:
        final_text = "Done."

    # Carry over papers/queries collected this turn (for prior-turn context + UI).
    all_papers: list[dict] = []
    for m in messages:
        if getattr(m, "type", None) == "tool" and getattr(m, "content", None):
            try:
                parsed = json.loads(m.content)
                if isinstance(parsed, dict) and "papers" in parsed:
                    all_papers.extend(parsed["papers"])
            except (json.JSONDecodeError, TypeError):
                pass
    queries: list[str] = []
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in (getattr(m, "tool_calls", None) or []):
                if tc.get("name") in ("paper_search", "collection_search"):
                    q = (tc.get("args") or {}).get("query", "")
                    if q and q not in queries:
                        queries.append(q)

    logger.info("editor_agent done: %d papers, %d queries", len(all_papers), len(queries))
    # SessionLogger lifecycle (turn_end/close) is owned by _drive_run, not this node.
    # Run completed — drop this project's resolved-edits guard so the next turn starts fresh.
    approval.clear_resolved(project_id)

    return {
        "response_message": final_text,
        "messages": [AIMessage(content=final_text)],
        "search_papers": all_papers or None,
        "search_queries": queries or None,
        # Edits were applied live by the tools on Accept — no modified_latex/diff here.
        "modified_latex": None,
        "diff": None,
        "raw_patches": None,
    }
