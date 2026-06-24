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

import json
import logging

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

    # ── Citation mode selection (mirrors tool_agent: collection > index-first > web) ──
    refs = state.get("collection_refs") or []
    corpus_block = ""
    cite_tools: list = []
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
    _ta._index_project_id_ctx.set(project_id)

    # Detect image attachments BEFORE picking the model: the cheap editor models
    # (e.g. deepseek-v4-flash) reject image input with a 404 "No endpoints found that
    # support image input", so an image forces the whole loop onto a vision-capable
    # model. Gemini Flash supports both image input and tool-calling for the ReAct loop.
    image_attachments = [
        a for a in (state.get("attachments") or [])
        if a.get("file_type") == "image" and a.get("content")
    ]
    if image_attachments:
        model = settings.vision_model
    else:
        model = state.get("model") or settings.heavy_model
    llm = _build_llm(model)
    tools = approval.FILE_TOOLS + cite_tools
    system = f"{EDITOR_SYSTEM}\n\n{mode_note}"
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
