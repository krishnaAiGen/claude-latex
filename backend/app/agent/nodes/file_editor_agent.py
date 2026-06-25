"""File editor agent — Cursor-like tool-use for multi-file LaTeX projects.

Used when the user's active file is not main.tex, or when the instruction
implies bib/citation work. Provides 4 tools (list, read, edit, create) so
the LLM can autonomously navigate the project and make precise edits.

Edits are queued into `pending_file_edits` and applied to the Yjs Y.Doc
by the ws.py handler after the graph run completes — no ReviewBanner,
changes go live immediately for all collaborators.
"""
from __future__ import annotations

import contextvars
import json
import logging

from langchain_core.messages import AIMessage, SystemMessage, HumanMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent

from app.agent.state import AgentState
from app.config import settings
from app.services import file_store

logger = logging.getLogger("agent.file_editor")

# Context vars — set at node entry, read by tool closures.
# ContextVar prevents concurrent agent runs from trampling each other.
_project_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("_fea_project_id")
_owner_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("_fea_owner_id")
# Mutable containers passed by reference so tool calls accumulate.
_pending_edits_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("_fea_pending_edits")
_created_files_ctx: contextvars.ContextVar[list] = contextvars.ContextVar("_fea_created_files")


@tool
def list_project_files() -> str:
    """List all files in the current LaTeX project. Returns JSON array of objects with 'path' and 'size_bytes'."""
    files = file_store.list_files(_owner_id_ctx.get(), _project_id_ctx.get())
    return json.dumps(files)


@tool
def read_file(path: str) -> str:
    """Read the full text content of a project file. Call this before editing so you know the current content."""
    try:
        return file_store.read_file(_owner_id_ctx.get(), _project_id_ctx.get(), path)
    except Exception as e:
        return f"Error reading {path}: {e}"


@tool
def apply_edit(path: str, new_content: str) -> str:
    """Replace the ENTIRE content of a file with new_content. Always call read_file first
    so you make a surgical edit rather than rewriting from scratch. If called multiple
    times for the same path, the last call wins."""
    _pending_edits_ctx.get()[path] = new_content
    return f"Edit queued for '{path}' ({len(new_content)} chars)"


@tool
def create_file(path: str, content: str = "") -> str:
    """Create a new file in the project. 'path' is relative (e.g. 'chapters/intro.tex' or 'references.bib').
    The file is created immediately in S3 and will appear in the file tree."""
    try:
        file_store.write_file(_owner_id_ctx.get(), _project_id_ctx.get(), path, content)
        _created_files_ctx.get().append(path)
        # Also queue the content so the Yjs Y.Doc gets updated alongside S3.
        _pending_edits_ctx.get()[path] = content
        return f"Created '{path}' ({len(content)} chars)"
    except Exception as e:
        return f"Error creating {path}: {e}"


_SYSTEM_PROMPT = """You are a LaTeX file editor with direct access to a multi-file LaTeX project.

Workflow:
1. Call list_project_files to understand the project structure.
2. Call read_file on any file you need to inspect before editing — never guess its content.
3. Call apply_edit with the FULL new content of the file (not a patch or diff).
4. Call create_file to create brand-new files when the user requests them.

Rules:
- Always read before editing. Missing this step leads to broken LaTeX.
- apply_edit replaces the entire file — include all unchanged lines too.
- Keep LaTeX valid: preserve \\documentclass, \\begin{document}, \\end{document} in .tex files.
- For .bib files, use standard BibTeX format (@article{key, ...}).
- You may edit multiple files in a single turn by calling apply_edit multiple times.
- After all edits, write a brief summary (1-3 sentences) of what you changed and why."""


async def file_editor_agent(state: AgentState) -> dict:
    pending_edits: dict = {}
    created: list[str] = []

    _project_id_ctx.set(state["project_id"])
    _owner_id_ctx.set(state["user_id"])
    _pending_edits_ctx.set(pending_edits)
    _created_files_ctx.set(created)

    model = state.get("model") or settings.heavy_model
    from app.services.openrouter_extras import openrouter_extra_body
    extras = openrouter_extra_body(model)
    llm_kwargs: dict = {}
    if extras:
        llm_kwargs["extra_body"] = extras
    llm = ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=32_768,
        **llm_kwargs,
    )

    _tools = [list_project_files, read_file, apply_edit, create_file]
    react = create_react_agent(llm, tools=_tools)

    # Build user message — include active file hint if available. A file named
    # in the instruction (e.g. "edit conference.tex") takes precedence over the
    # editor's active file, so the agent targets the file the user asked for.
    active_path = state.get("mentioned_file_path") or state.get("active_file_path") or ""
    instruction = state.get("user_instruction", "")
    if active_path:
        human_text = f"Active file: {active_path}\n\n{instruction}"
    else:
        human_text = instruction

    # Inject conversation context if available
    conv_summary = state.get("conversation_summary") or ""
    if conv_summary:
        human_text = f"Context from earlier in this conversation:\n{conv_summary}\n\n{human_text}"

    messages_in = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=human_text)]

    # Unified per-project trace (owned by _drive_run) — this multi-file node was
    # previously invisible in the logs.
    from app.agent.session_logger import get_session_logger
    slog = get_session_logger()
    slog.node("file_editor_agent")
    slog.log_react_input(_SYSTEM_PROMPT, human_text)

    try:
        result = await react.ainvoke({"messages": messages_in})
    except Exception as e:
        logger.error("file_editor_agent failed: %s", e)
        slog.log_error(f"file_editor_agent failed: {e!r}")
        response_text = f"I encountered an error while editing the files: {e}"
        return {
            "response_message": response_text,
            "messages": [AIMessage(content=response_text)],
        }

    slog.log_react_messages(result.get("messages", []))

    # Extract the final AI message text
    response_text = ""
    for msg in reversed(result.get("messages", [])):
        if isinstance(msg, AIMessage) and msg.content:
            response_text = str(msg.content)
            break

    logger.info(
        "file_editor_agent done: %d edit(s), %d new file(s)",
        len(pending_edits),
        len(created),
    )

    return {
        "pending_file_edits": pending_edits or None,
        "created_files": created or None,
        "response_message": response_text,
        "messages": [AIMessage(content=response_text)],
    }
