"""Approval-gated editing tools for the unified editor agent.

This is the toolbox for the single Claude-Code-style ReAct loop (see
`app/agent/nodes/editor_agent.py`). Capabilities are split into two classes:

* READ-ONLY tools (`list_project_files`, `read_file`, and the citation search
  tools contributed by `tool_agent`) auto-run — they have no side effects, so
  the loop calls them freely.
* MUTATING tools (`edit_file`, `apply_patch`, `create_file`, `generate_figure`) go
  through `_gated`, which SUSPENDS the run via LangGraph `interrupt()` and surfaces
  a diff for inline Accept/Reject. The loop only continues — to the next file/tool
  — after the user decides.

Two edit formats, same split opencode uses:
* `edit_file(path, old_string, new_string)` is the DEFAULT. Producing valid diff
  syntax is a hard generation task, and `services/str_replace.py` absorbs model
  sloppiness in the matcher instead of demanding precision in the format.
* `apply_patch(path, udiff)` remains for a batch of hunks against one file.

Both are gated by the read-before-edit observation policy (`_observe` /
`_observation_error` / `_check_stale`), which is mechanical rather than a prompt
request — this is a live CRDT document with other humans editing it, and an edit
computed against text that has since moved is how an agent silently overwrites
someone else's paragraph.

Re-run safety (the one LangGraph caveat): on resume, the interrupted node
re-executes from the top, so every line *before* `interrupt()` runs again. Each
mutating tool therefore does all of its PURE work (read current text, compute the
diff, derive a deterministic `edit_id`) before `interrupt()`, and performs the
SIDE EFFECT (mutating the live Y.Doc / S3) only after — so it runs exactly once.

INVARIANT: the agent emits at most one mutating tool call per assistant turn (see
the system prompt in editor_agent). That keeps interrupt resumption unambiguous
and the "N files → N sequential approvals" behaviour intact.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import json
import logging
import re

from langchain_core.tools import tool
from langgraph.types import interrupt
from pydantic import BaseModel, Field
from typing import Literal

from app.config import settings
from app.services import file_store
from app.services.collab_session import get_session
from app.services.diff import compute_diff

logger = logging.getLogger("agent.approval")

# ── Per-run context (set at node entry; re-set on resume because the node fn
#    re-runs from its top). ContextVars so concurrent agent runs don't collide. ──
_owner_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("_appr_owner_id")
_project_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("_appr_project_id")
_active_file_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "_appr_active_file", default=""
)
# AI Paraphraser Mode 2 config for this run: {"enabled": bool, "params": {...}} or
# None (disabled — zero-overhead bypass). Set at node entry, re-set on resume.
_paraphrase_ctx: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "_appr_paraphrase", default=None
)

# Edit-ids already resolved (accepted or rejected) for a run, keyed by project_id.
# MODULE-LEVEL on purpose: the editor_agent node re-executes from its top on every
# interrupt resume (re-running set_run_context and the tool calls), so a ContextVar
# would reset and an already-accepted edit would re-propose/re-apply on the next
# resume. This dict survives across resumes within a turn, so each mutating tool is
# resolved exactly once even when the model batches several edits into one turn.
# Cleared by clear_resolved() when the run completes.
_resolved_edits: dict[str, set[str]] = {}

# Mode 2 paraphrase is a non-deterministic LLM call, but `edit_file` re-runs from
# the top on every interrupt resume — so we MUST return the same paraphrased udiff
# each time or the derived edit_id would drift and the gate would re-fire. Cache the
# result keyed by (project_id, original-edit-id). Module-level (survives resumes);
# cleared by clear_resolved() when the run completes.
_paraphrased_udiffs: dict[str, dict[str, str]] = {}

# Rendered images awaiting (or past) their approval, keyed by project_id → edit_id.
# Same reason as _paraphrased_udiffs above, with sharper teeth: image generation is
# both non-deterministic AND expensive (~$0.04 a render), so re-running `generate_figure`
# on an interrupt resume would double-charge the user AND save a different picture than
# the one shown on the review card. Module-level so it survives resumes; cleared by
# clear_resolved() when the run completes.
_rendered_images: dict[str, dict[str, object]] = {}

# Renders ATTEMPTED this turn, per project. The one-mutating-call-per-turn invariant
# bounds how many edits land, not how many images are generated: a rejected figure
# re-proposed with a different prompt derives a different edit_id and renders again.
# Counted on cache MISS only, so an interrupt resume re-running the tool doesn't
# consume the budget twice. Cleared by clear_resolved().
_render_attempts: dict[str, int] = {}


# ── Read output shaping ───────────────────────────────────────────────────────
#
# Two problems with returning a file's raw text, both of which every mature
# harness solves the same way (opencode's read.txt / truncate.ts, dsh's `view`):
#
# 1. No positions. The model cannot say "line 212" or reason about ordering, and
#    it cannot tell whether the section it wants is above or below what it got.
# 2. No ceiling. One read_file on a thesis main.tex is a context bomb: it evicts
#    the conversation history (so standing instructions are forgotten) and is
#    re-sent on every subsequent LLM call in the loop.
#
# So reads are numbered `N: text` and capped. The cap is a HEAD slice with an
# explicit continuation hint rather than a silent truncation — a model that does
# not know it was cut writes confidently about content it never saw.
READ_MAX_LINES = 2000
READ_MAX_CHARS = 50_000

# The numbering costs something: the model may copy the `212: ` prefix into a
# unified diff, and that hunk will not anchor. It is warned in the tool
# descriptions and the system prompt, and `udiff._try_denumbered` catches the
# cases where it does it anyway.
_LINE_NO_WIDTH_HINT = 6


def number_lines(text: str, *, start: int = 1) -> str:
    """Prefix each line with its 1-based number, `N: content` (opencode's format).

    Right-aligned to a small width so the content column stays stable and the
    model can strip the prefix by eye as reliably as by rule.
    """
    out = []
    for i, line in enumerate(text.split("\n"), start):
        out.append(f"{str(i).rjust(_LINE_NO_WIDTH_HINT)}: {line}")
    return "\n".join(out)


def shape_read(
    text: str,
    path: str,
    *,
    start: int = 1,
    max_lines: int = READ_MAX_LINES,
    max_chars: int = READ_MAX_CHARS,
) -> str:
    """Number and cap a file read. Returns the text the model sees."""
    lines = text.split("\n")
    total = len(lines)
    truncated_by = None

    if total > max_lines:
        lines = lines[:max_lines]
        truncated_by = "lines"
    body = "\n".join(lines)
    if len(body) > max_chars:
        body = body[:max_chars]
        # Drop the trailing partial line so every numbered line is whole.
        if "\n" in body:
            body = body[: body.rindex("\n")]
        truncated_by = "chars"

    shown = len(body.split("\n"))
    numbered = number_lines(body, start=start)
    if truncated_by is None:
        return numbered

    next_line = start + shown
    return (
        f"{numbered}\n\n[TRUNCATED] Showed lines {start}-{next_line - 1} of {total} "
        f"in {path} (limit: {max_lines} lines / {max_chars} chars). This is NOT the "
        f"whole file — do not assume the rest is absent. Use grep(pattern, "
        f"path_glob='{path}') to find what you need, or read_section(path, title) "
        f"for one section."
    )


# Tool name classes — used by the system prompt + ws.py status labelling.
READ_ONLY_TOOLS = {
    "list_project_files", "read_file", "read_section", "grep",
    "check_references", "compile_check", "read_pdf", "remember_constraint", "todo_write",
    "paper_search", "collection_search", "get_papers", "collection_bibtex",
}
MUTATING_TOOLS = {"edit_file", "apply_patch", "create_file", "generate_figure"}


def set_run_context(owner_id: str, project_id: str, active_file_path: str | None = None,
                    paraphrase: dict | None = None) -> None:
    """Bind per-run context for the editing tools. Call at the TOP of the agent
    node so it re-binds on every resume."""
    _owner_id_ctx.set(owner_id)
    _project_id_ctx.set(project_id)
    _active_file_ctx.set(active_file_path or "")
    _paraphrase_ctx.set(paraphrase)


def clear_resolved(project_id: str) -> None:
    """Drop the resolved-edits guard for a project once its run completes, so the
    next turn starts fresh."""
    _resolved_edits.pop(project_id, None)
    _paraphrased_udiffs.pop(project_id, None)
    _rendered_images.pop(project_id, None)
    _render_attempts.pop(project_id, None)
    _compile_attempts.pop(project_id, None)
    _compiled_this_turn.discard(project_id)
    _pdf_looks.pop(project_id, None)
    _observed.pop(project_id, None)
    _staleness_cleared.pop(project_id, None)

    # Per-turn loop hygiene + plan state.
    from app.agent.tools import loop_guard, steering, todo

    loop_guard.clear(project_id)
    todo.clear(project_id)
    # Anything still queued belongs to the turn that just ended; carrying it
    # into the next one would deliver a redirection out of context.
    steering.clear(project_id)
    # The writing-mode turn boundary for deep_read's retrieval budget too. It has
    # to reset HERE and not in editor_agent: that node re-runs from the top on
    # every Accept/Reject resume, so resetting there would refill the budget on
    # each approval and make the per-turn cap unenforceable.
    from app.services.deep_read import reset_turn_budget

    reset_turn_budget(project_id)

    # Same boundary, same reasoning: the per-turn tool-result cache that keeps a
    # replayed deep_read / paper_search from re-charging the budget or re-hitting
    # the network. Clearing it in the node would defeat it entirely.
    from app.agent.tools import turn_cache

    turn_cache.clear(project_id)

    # NOTE: turn_metrics is deliberately NOT cleared here. This function runs at
    # the end of the editor_agent NODE, which is before _drive_run's `finally`
    # reads the counters to emit the METRICS line — clearing here would blank the
    # summary. The transport owns that teardown.


def stable_edit_id(tool_name: str, args: dict) -> str:
    """Deterministic id for an edit so the SAME proposal re-derives the SAME id on
    resume/reconnect — lets the frontend correlate a re-emitted review card with
    the one it already showed."""
    blob = json.dumps({"t": tool_name, "a": args}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# ── Current-text + apply helpers (live Y.Doc first, S3 fallback) ──────────────


async def _read_current_text(owner_id: str, project_id: str, path: str) -> str:
    """Authoritative current text for a file: the live Y.Text if the file is open
    in the collab session, else the S3 copy. The S3 read runs off the event loop."""
    sess = get_session(project_id)
    if sess is not None:
        txt = sess.materialize_file_text(path)
        if txt:
            return txt
    try:
        return await file_store.aread_file(owner_id, project_id, path)
    except Exception:
        return ""


async def _apply_edit_live(owner_id: str, project_id: str, path: str, udiff: str, original: str):
    """Apply an accepted udiff to the live doc as minimal, re-anchored splices
    (CRDT-safe) and broadcast. Falls back to S3 when no session is live. Returns
    the udiff ApplyResult so the caller can report unanchorable hunks."""
    sess = get_session(project_id)
    if sess is not None:
        update_bytes, result = sess.apply_udiff_to_file(path, udiff, fallback_text=original)
        if update_bytes:
            await sess.broadcast_update(update_bytes, exclude_ws=None)
            sess.schedule_snapshot()
        return result

    # No live session — apply against S3 content and write back.
    from app.agent.nodes.modify_latex import apply_response

    result, _ = apply_response(original, udiff)
    if result.document != original:
        await file_store.awrite_file(owner_id, project_id, path, result.document)
    return result


async def _replace_file_live(
    owner_id: str, project_id: str, path: str, new_text: str, original: str
):
    """Apply an already-computed full text to the live doc as minimal splices.

    The str-replace counterpart of `_apply_edit_live`. Deliberately NOT
    `replace_file_text`: that is a whole-file delete+insert, which swallows a
    collaborator's concurrent edit anywhere in the file.
    """
    sess = get_session(project_id)
    if sess is not None:
        update_bytes = sess.apply_text_to_file(path, new_text, fallback_text=original)
        if update_bytes:
            await sess.broadcast_update(update_bytes, exclude_ws=None)
            sess.schedule_snapshot()
        return
    await file_store.awrite_file(owner_id, project_id, path, new_text)


# ── Read-before-edit (the observation policy) ────────────────────────────────
#
# Ported in spirit from deepseek-harness's `fs-observation-policy`. Two rules,
# both previously enforced only by asking the prompt nicely:
#
#   FS_NOT_OBSERVED  — you have not read this file this turn, so your idea of
#                      its contents is a guess.
#   FS_STALE_VERSION — you read it, but it has changed since (a collaborator
#                      typed, or your own earlier edit landed).
#
# The second matters far more here than in a single-user CLI: this is a live
# CRDT document with other humans in it. An edit computed against text that has
# since moved is exactly how an agent silently overwrites someone's paragraph.
#
# Keyed by project, cleared at the turn boundary by clear_resolved(). Stores a
# hash, not the text — the text can be megabytes.
_observed: dict[str, dict[str, str]] = {}


def _content_hash(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


def _observe(project_id: str | None, path: str, content: str) -> None:
    """Record that the agent has seen `path` at this content."""
    if project_id:
        _observed.setdefault(project_id, {})[path] = _content_hash(content)


def _observation_error(project_id: str | None, path: str) -> str | None:
    """The refusal message when `path` has not been read this turn, else None.

    Only the not-observed half is checked synchronously here; the stale half
    needs the current text and is checked by `_check_stale` inside the tool,
    after the read it already performs.
    """
    if not project_id:
        return None
    if path in (_observed.get(project_id) or {}):
        return None
    return (
        f"FS_NOT_OBSERVED: you have not read {path} in this turn, so you cannot "
        f"know its current contents. Call read_section('{path}', '<section>') or "
        f"read_file('{path}') first, then retry the edit with text copied from "
        "what you read."
    )


# Edit-ids whose staleness gate has already passed, per project. See
# `_check_stale` for why re-checking on an interrupt resume would be wrong.
_staleness_cleared: dict[str, set[str]] = {}


def _check_stale(
    project_id: str | None, path: str, current: str, edit_id: str | None = None
) -> str | None:
    """The refusal message when `path` changed since it was read, else None.

    Scoped to the PROPOSAL, not the apply, and this distinction is load-bearing.

    The case worth refusing is: the agent read the file, the file then moved, and
    the agent is now computing an edit against text that no longer exists. That
    edit can land in the wrong place.

    The case that must NOT be refused is a collaborator typing during the
    review window. `apply_udiff_to_file` / `apply_text_to_file` re-anchor
    against the CURRENT live text and splice only changed spans, so both edits
    survive — that is a deliberate feature of the CRDT apply path, and there is
    a test asserting it. But the node re-runs its whole pure prefix on every
    interrupt resume, so a naive check here would see the collaborator's change
    and refuse an edit the system can apply perfectly well.

    Hence `edit_id`: once a proposal has cleared the gate, it stays cleared for
    the rest of the turn.

    The agent's own accepted edits never trip this, because `_observe` re-records
    the hash when an edit applies.
    """
    if not project_id:
        return None
    if edit_id:
        cleared = _staleness_cleared.setdefault(project_id, set())
        if edit_id in cleared:
            return None
    seen = (_observed.get(project_id) or {}).get(path)
    if seen is None or seen == _content_hash(current):
        if edit_id:
            _staleness_cleared.setdefault(project_id, set()).add(edit_id)
        return None
    return (
        f"FS_STALE_VERSION: {path} has changed since you read it — either a "
        "collaborator edited it or one of your own edits landed. Re-read it and "
        "recompute the edit against the current text; applying this one could "
        "land in the wrong place."
    )


async def _create_file_live(owner_id: str, project_id: str, path: str, content: str) -> None:
    """Create a new file on Accept: write S3 (durable + file tree), insert into the
    live Y.Map, and notify peers so the tree refreshes."""
    await file_store.awrite_file(owner_id, project_id, path, content)
    sess = get_session(project_id)
    if sess is not None:
        update_bytes = sess.replace_file_text(path, content)
        if update_bytes:
            await sess.broadcast_update(update_bytes, exclude_ws=None)
        await sess.broadcast_json({"type": "file_created", "path": path})
        sess.schedule_snapshot()


async def _create_binary_file_live(owner_id: str, project_id: str, path: str, data: bytes) -> None:
    """Create a BINARY project file (an image) on Accept.

    Deliberately not `_create_file_live`: that seeds a Y.Text so collaborators can
    edit the new file, which is meaningless for a PNG — and the frontend refuses to
    open a binary into the collab doc anyway (EditorPanel guards on
    isOpenableTextFile). So this writes S3 and announces the file for the tree
    refresh, and stops there. The compile path picks it up on its own: sync_to_cache
    copies the whole S3 prefix byte-for-byte, so \\includegraphics resolves.
    """
    await file_store.awrite_file_bytes(owner_id, project_id, path, data)
    sess = get_session(project_id)
    if sess is not None:
        await sess.broadcast_json({"type": "file_created", "path": path})


# ── The approval gate ─────────────────────────────────────────────────────────


async def _gated(review: dict, apply_fn) -> str:
    """Shared mutating-tool gate: SUSPEND with the review payload, then on Accept
    run `apply_fn` (an async 0-arg callable returning a result string) exactly once.

    `review` MUST be built from pure inputs so the tool re-running on resume
    reproduces it (and the same `edit_id`).
    """
    edit_id = review["edit_id"]
    fp = review.get("file_path", "the file")
    resolved = _resolved_edits.setdefault(_project_id_ctx.get(None) or "", set())

    # CHECK BEFORE interrupt(): if this edit was already accepted/rejected in an
    # earlier segment of this run, short-circuit WITHOUT re-suspending. This is
    # what makes multi-edit turns safe — when the node re-runs on a later resume,
    # already-resolved edits don't re-fire interrupts (so the interrupt that DOES
    # fire is unambiguously the next pending one) and never double-apply.
    if edit_id in resolved:
        return f"The change to {fp} was already handled earlier in this turn."

    decision = interrupt(review)
    dec = decision.get("decision") if isinstance(decision, dict) else decision
    resolved.add(edit_id)  # mark resolved on accept OR reject

    if dec == "reject":
        return (
            f"The user REJECTED the proposed change to {fp}. Do NOT re-apply the "
            "same edit. Either try a materially different approach if that's what "
            "they want, or stop and briefly explain what you would have changed."
        )
    return await apply_fn()


# ── Tool-activity streaming ───────────────────────────────────────────────────


async def _emit_status(step: str, message: str, color: str = "var(--accent-2)") -> None:
    """Push a tool_status frame to the chat's tool timeline (the dotted-line event
    list), so the user SEES the agent reading/searching/editing in real time. Reads
    the live WebSocket from the ws_ctx ContextVar set by the ws handler; a no-op if
    there's no socket (e.g. in tests)."""
    try:
        from app.routers.ws import ws_ctx

        ws = ws_ctx.get()
        if ws is not None:
            await ws.send_text(json.dumps({
                "type": "tool_status", "step": step, "message": message, "color": color,
            }))
    except Exception:
        pass


# ── Read-only tools ───────────────────────────────────────────────────────────


@tool
async def list_project_files() -> str:
    """List all files in the current LaTeX project. Returns a JSON array of
    objects with 'path' and 'size_bytes'. Use this to discover file names before
    reading or editing."""
    await _emit_status("Files", "Scanning project files", "var(--accent-3)")
    files = await file_store.alist_files(_owner_id_ctx.get(), _project_id_ctx.get())
    return json.dumps(files)


@tool
async def read_file(path: str) -> str:
    """Read a project file. Use this for the preamble, edits spanning multiple
    sections, or small / unstructured files. For a targeted edit to one known
    section of a large file, prefer read_section. To find something in a large
    file, prefer grep.

    Lines come back numbered as `<line>: <content>`. The number and the `: ` are
    DISPLAY ONLY — never copy them into a unified diff, or the hunk will not
    anchor. Everything after the `: ` is the real file content.

    Long files are truncated to the first 2000 lines / 50000 chars and say so
    explicitly; a truncated read is not evidence that the rest of the file is
    empty.
    """
    await _emit_status("Read", f"Reading {path}", "var(--accent-3)")
    try:
        text = await _read_current_text(_owner_id_ctx.get(), _project_id_ctx.get(), path)
    except Exception as e:  # pragma: no cover - defensive
        return f"Error reading {path}: {e}"
    if not text:
        return f"{path} is empty or could not be read."
    # Record the observation: this is what makes the read-before-edit policy
    # mechanical rather than a prompt request.
    _observe(_project_id_ctx.get(None), path, text)
    return shape_read(text, path)


@tool
async def read_section(path: str, section_title: str) -> str:
    """Read just ONE section of a .tex file (cheaper than read_file for a targeted
    edit to a large document).

    Lines come back numbered as `<line>: <content>`, numbered by their real
    position in the file. The number and the `: ` are DISPLAY ONLY — copy only
    what follows them into your unified diff, or the hunk will not anchor.

    `section_title` is matched case-insensitively against the document outline; on
    a miss you get the list of available sections so you can retry or fall back to
    read_file.
    """
    await _emit_status("Read", f"Reading section “{section_title}” of {path}", "var(--accent-3)")
    try:
        content = await _read_current_text(_owner_id_ctx.get(), _project_id_ctx.get(), path)
    except Exception as e:  # pragma: no cover - defensive
        return f"Error reading {path}: {e}"
    if not content:
        return f"{path} is empty or could not be read."

    from app.utils.latex_parser import parse_latex

    structure = parse_latex(content)
    lines = content.split("\n")
    target = section_title.lower().strip()
    # Same case-insensitive partial match the old extract_sections used.
    for sec in structure.sections:
        title_l = sec.title.lower()
        if target in title_l or title_l in target:
            start = max(1, sec.start_line - 2)  # 2 lines of leading context
            end = sec.end_line or structure.document_end or len(lines)
            # A section read observes the WHOLE file: the edit tool diffs
            # against full text, and requiring a full read to edit one section
            # would defeat the point of read_section.
            _observe(_project_id_ctx.get(None), path, content)
            # Numbered from the section's REAL first line, not 1 — a relative
            # number would be worse than none (it looks authoritative and is wrong).
            return shape_read("\n".join(lines[start - 1:end]), path, start=start)

    titles = ", ".join(s.title for s in structure.sections) or "(no \\section{} found)"
    return (
        f"Section '{section_title}' not found in {path}. Available sections: {titles}. "
        f"Call read_file('{path}') to read the whole file instead."
    )


# ── Search ────────────────────────────────────────────────────────────────────
#
# The toolbox had no way to search: only list / read-whole-file / read-one-section.
# That forced the loop to pull entire files into context and eyeball them, which
# is slow, expensive, and simply fails on a large document. Every citation task
# is a search task — "does references.bib already have smith2020", "where is
# \bibliography", "which \ref has no \label" — so this is the tool that most
# changes what the agent can actually finish.

# Never searched: binary, and a match inside one is meaningless anyway.
_GREP_SKIP_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".eps", ".ps",
    ".zip", ".gz", ".tar", ".ttf", ".otf", ".woff", ".woff2", ".synctex",
}
_GREP_MAX_RESULTS = 60
_GREP_MAX_LINE_CHARS = 300


# Regex metacharacters a model habitually backslash-escapes when it means them
# literally. LaTeX command letters (\c in \cite, \s in \section, \l in \label)
# are deliberately NOT here — stripping those would corrupt the pattern.
_REDUNDANT_ESCAPE_RE = re.compile(r"\\([{}()\[\].*+?^$|])")


def _grep_matcher(pattern: str, case_sensitive: bool):
    """Compile `pattern` as a regex, falling back to a literal search.

    The fallback is not a nicety: LaTeX search patterns are full of backslashes,
    and `re.compile(r"\\cite{")` raises "bad escape \\c". Without it the single
    most useful query the agent can make would always error.

    Returns (compiled, mode) for the PRIMARY interpretation; `grep` consults
    `_grep_candidates` for the rest.
    """
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        return re.compile(pattern, flags), "regex"
    except re.error:
        return re.compile(re.escape(pattern), flags), "literal"


def _grep_candidates(pattern: str, case_sensitive: bool) -> list[tuple]:
    """Interpretations of `pattern`, best-guess first, as (compiled, mode).

    The third one earns its place from a live run: asked to find `\\cite{`, the
    model sent `\\cite\\{` — regex-escaping habit — and the literal search then
    hunted for a backslash before the brace that no document contains. It
    reported "not there", the model distrusted the tool, and the turn degraded
    into reading every file one by one. Stripping redundant escapes and
    retrying costs nothing and removes a whole class of silent miss.
    """
    flags = 0 if case_sensitive else re.IGNORECASE
    out: list[tuple] = []
    seen: set[str] = set()

    def _add(source: str, mode: str, *, literal: bool) -> None:
        key = f"{mode}:{source}"
        if not source or key in seen:
            return
        seen.add(key)
        try:
            out.append((re.compile(re.escape(source) if literal else source, flags), mode))
        except re.error:
            pass

    try:
        re.compile(pattern, flags)
        _add(pattern, "regex", literal=False)
    except re.error:
        pass
    _add(pattern, "literal", literal=True)

    deescaped = _REDUNDANT_ESCAPE_RE.sub(r"\1", pattern or "")
    if deescaped != pattern:
        _add(deescaped, "literal (redundant escapes removed)", literal=True)
    return out


@tool
async def grep(
    pattern: str,
    path_glob: str = "*",
    case_sensitive: bool = False,
    max_results: int = _GREP_MAX_RESULTS,
) -> str:
    """Search the project's text files for a pattern. Returns `path:line: content`
    for each match — the fast way to locate something without reading whole files.

    Use it constantly, and especially before citing or fixing references:
    - `grep('\\\\cite{')` — every citation in the project
    - `grep('smith2020', 'references.bib')` — does this bibkey already exist?
    - `grep('\\\\bibliography')` — is the bibliography loaded at all?
    - `grep('\\\\label{fig:')` — every figure label
    - `grep('\\\\section')` — section headings across files

    `pattern` is tried as a regular expression and, if that is not valid regex,
    as a literal string — so LaTeX patterns like `\\cite{` just work. The result
    says which interpretation was used.

    Args:
        pattern: Regex or literal text to find.
        path_glob: Shell glob over project-relative paths ("*" = all text files,
            "*.tex", "chapters/*.tex", "references.bib").
        case_sensitive: Default False.
        max_results: Matches to return before truncating (default 60).
    """
    import fnmatch

    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    await _emit_status("Search", f"grep {pattern!r} in {path_glob}", "var(--accent-3)")

    candidates = _grep_candidates(pattern, case_sensitive) or [
        _grep_matcher(pattern, case_sensitive)
    ]

    try:
        files = await file_store.alist_files(owner_id, project_id)
    except Exception as e:  # pragma: no cover - defensive
        return f"Could not list project files: {e}"

    paths = []
    for f in files:
        p = f.get("path") if isinstance(f, dict) else None
        if not p:
            continue
        if any(p.lower().endswith(ext) for ext in _GREP_SKIP_EXTS):
            continue
        # Match the glob against the full path and the basename, so "*.tex"
        # finds chapters/intro.tex the way a user would expect.
        base = p.rsplit("/", 1)[-1]
        if path_glob in ("*", "") or fnmatch.fnmatch(p, path_glob) or fnmatch.fnmatch(base, path_glob):
            paths.append(p)

    if not paths:
        return (
            f"No text files matched path_glob={path_glob!r}. Call list_project_files "
            "to see what exists."
        )

    # Read every candidate file ONCE, then try each pattern interpretation over
    # the same text. Reading per-interpretation would triple the Y.Doc reads.
    contents: list[tuple[str, str]] = []
    for p in sorted(paths):
        # Live Y.Doc first (same source as read_file / edit_file). Searching the
        # S3 copy would report lines that no longer exist, and miss ones that do.
        try:
            content = await _read_current_text(owner_id, project_id, p)
        except Exception:
            continue
        if content:
            contents.append((p, content))
    searched = len(contents)

    hits: list[str] = []
    truncated = False
    mode = candidates[0][1]
    for matcher, cand_mode in candidates:
        hits, truncated = [], False
        for p, content in contents:
            for i, line in enumerate(content.split("\n"), 1):
                if matcher.search(line):
                    shown = (
                        line if len(line) <= _GREP_MAX_LINE_CHARS
                        else line[:_GREP_MAX_LINE_CHARS] + " …"
                    )
                    hits.append(f"{p}:{i}: {shown}")
                    if len(hits) >= max(1, max_results):
                        truncated = True
                        break
            if truncated:
                break
        if hits:
            mode = cand_mode
            break

    mode_note = "" if mode == "regex" else f" (matched as {mode})"
    if not hits:
        tried = ", ".join(sorted({m for _, m in candidates}))
        return (
            f"No match for {pattern!r} in {searched} file(s) matching "
            f"{path_glob!r}. Tried: {tried}. It genuinely is not there — do not "
            "assume otherwise, and do not fall back to reading every file."
        )

    header = f"{len(hits)} match(es) for {pattern!r}{mode_note} across {searched} file(s):"
    body = "\n".join(hits)
    if truncated:
        body += (
            f"\n\n[TRUNCATED at {max_results} matches] Narrow the pattern or "
            "path_glob to see the rest."
        )
    return f"{header}\n{body}"


# ── Verification ──────────────────────────────────────────────────────────────
#
# The loop could edit but never check. Its edit results said "Applied the
# accepted edit to main.tex." and nothing else, so it could not learn that the
# \cite it just wrote has no BibTeX entry, that \bibliography is missing
# entirely, or that a \ref points nowhere — all invisible in the .tex and
# visible only as [?] and ?? in the compiled PDF.
#
# This is the LaTeX analogue of the LSP diagnostics opencode appends to its edit
# tool output, and it is the difference between "I added the citations" and
# citations that actually render.


async def _project_text_files(owner_id: str, project_id: str) -> dict[str, str]:
    """Every .tex/.bib in the project, read from the LIVE doc where open."""
    try:
        listed = await file_store.alist_files(owner_id, project_id)
    except Exception:
        return {}
    out: dict[str, str] = {}
    for f in listed:
        p = f.get("path") if isinstance(f, dict) else None
        if not p or not p.lower().endswith((".tex", ".bib")):
            continue
        try:
            text = await _read_current_text(owner_id, project_id, p)
        except Exception:
            continue
        if text:
            out[p] = text
    return out


@tool
async def check_references() -> str:
    """Verify that every citation and cross-reference in the project actually
    resolves. Run this after editing citations, and before you report that you
    added them.

    Checks the things that are silent in the editor and only show up as [?] or ??
    in the compiled PDF:
    - \\cite keys with no BibTeX entry in any .bib file
    - a document that cites but never loads a bibliography
    - \\bibliography{X} naming a file that does not exist
    - \\ref with no matching \\label
    - \\label defined more than once

    Returns PASS, or a numbered list of problems each with its remedy. This reads
    the project; it changes nothing and needs no approval.
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    await _emit_status("Check", "Verifying citations and cross-references", "var(--accent-3)")

    from app.services.citation_lint import analyze, format_report

    files = await _project_text_files(owner_id, project_id)
    if not files:
        return "No .tex or .bib files found in the project, so there is nothing to check."
    report = format_report(analyze(files))
    await _emit_status(
        "Check",
        "References OK" if report.startswith("PASS") else "Reference problems found",
        "var(--ok)" if report.startswith("PASS") else "var(--warn)",
    )
    return report


async def _post_edit_diagnostics(owner_id: str, project_id: str, path: str) -> str:
    """Citation/reference health AFTER an accepted edit, appended to the tool
    result. This is the LaTeX analogue of the LSP block opencode appends to its
    edit tool output, and it is what closes the loop: the agent previously got
    back only "Applied the accepted edit to main.tex." and so could not discover
    that the \\cite it had just written resolves to nothing.

    Cheap and static — no compile. Silent when everything is fine, so a healthy
    edit costs no tokens; only problems are reported.
    """
    # Only .tex/.bib edits can change citation health; skip anything else.
    if not path.lower().endswith((".tex", ".bib")):
        return ""
    try:
        from app.services.citation_lint import analyze, format_report

        files = await _project_text_files(owner_id, project_id)
        if not files:
            return ""
        report = analyze(files)
        if report.ok:
            return ""
        # verbose=False keeps the healthy-but-noteworthy notes out; we only want
        # the actionable problems here.
        return "\n\n" + format_report(report)
    except Exception:  # never let a diagnostic failure break an applied edit
        logger.warning("post-edit diagnostics failed", exc_info=True)
        return ""


async def _flush_live_text_to_s3(owner_id: str, project_id: str) -> None:
    """Persist every live .tex/.bib to S3 before compiling.

    `_apply_edit_live` splices an accepted edit into the Y.Doc and only
    *schedules* a debounced S3 snapshot, but `compile_latex` builds its cache
    from S3. Without this flush compile_check would compile the text as it was
    ~5 seconds ago and report errors the agent had already fixed — worse than no
    diagnostics at all, because the model would chase phantoms.
    """
    sess = get_session(project_id)
    if sess is None:
        return  # nothing live; S3 is already authoritative
    try:
        listed = await file_store.alist_files(owner_id, project_id)
    except Exception:
        return
    for f in listed:
        p = f.get("path") if isinstance(f, dict) else None
        if not p or not p.lower().endswith((".tex", ".bib")):
            continue
        live = sess.materialize_file_text(p)
        if not live:
            continue
        try:
            stored = await file_store.aread_file(owner_id, project_id, p)
        except Exception:
            stored = None
        if stored != live:
            try:
                await file_store.awrite_file(owner_id, project_id, p, live)
            except Exception:
                logger.warning("compile_check: could not flush %s", p, exc_info=True)


_COMPILE_MAX_ERRORS = 12

# Compiles ATTEMPTED this turn, per project. A compile is seconds of server CPU,
# and a loop that has decided compiling is the answer will do it after every
# hunk. Counted here rather than trusting the prompt's "verify finished work"
# guidance. Cleared by clear_resolved() at the turn boundary.
_compile_attempts: dict[str, int] = {}
COMPILE_MAX_PER_TURN = 4

# Projects that produced a PDF THIS turn. read_pdf reads whatever PDF is on disk,
# which may be from a previous turn and therefore predate the edits just applied —
# looking at a stale page and "fixing" what it shows is worse than not looking.
# Cleared by clear_resolved() at the turn boundary, like _compile_attempts.
_compiled_this_turn: set[str] = set()

# Vision passes per turn. Each one renders pages and calls a vision model, so it
# is the most expensive read-only tool in the box.
_pdf_looks: dict[str, int] = {}
READ_PDF_MAX_PER_TURN = 3


@tool
async def compile_check(clean: bool = False) -> str:
    """Compile the document and report what LaTeX itself says: real errors with
    file and line, any citations or references it could not resolve, and the
    PAGE COUNT.

    Run it after a substantive edit and before telling the user you are done.
    This is the only check that is authoritative — the .tex can look perfect and
    still produce [?] citations or overflow a page limit.

    Set clean=true for a HARD COMPILE: the build cache is thrown away and every
    file redownloaded before compiling. Use it when the result contradicts the
    source — an edit you made is not in the PDF, a file that exists is reported
    missing, the bibliography will not update, or the page count never changes.
    Do not use it routinely; it is markedly slower.

    Nothing is modified and no approval is needed. A compile takes a few seconds,
    so use it to verify finished work rather than after every small hunk.
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    active = _active_file_ctx.get() or "main.tex"

    used = _compile_attempts.get(project_id or "", 0)
    if used >= COMPILE_MAX_PER_TURN:
        return (
            f"Compile limit reached for this turn ({COMPILE_MAX_PER_TURN}). Do not "
            "call compile_check again — finish from what the last compile told you, "
            "or use check_references, which is free."
        )
    _compile_attempts[project_id or ""] = used + 1

    await _emit_status(
        "Compile",
        (f"Recompiling from scratch ({used + 1}/{COMPILE_MAX_PER_TURN})" if clean
         else f"Compiling to check for errors ({used + 1}/{COMPILE_MAX_PER_TURN})"),
        "var(--accent-2)",
    )

    from app.services.compiler import compile_latex, parse_undefined

    await _flush_live_text_to_s3(owner_id, project_id)
    try:
        result = await compile_latex(owner_id, project_id, file_path=active, clean=bool(clean))
    except Exception as e:
        logger.error("compile_check failed", exc_info=True)
        return f"Could not run the compile: {e}. Treat the document as unverified."
    # read_pdf needs to know whether the PDF on disk predates this turn's edits.
    if result.success:
        _compiled_this_turn.add(project_id or "")

    undef_cites, undef_refs = parse_undefined(result.log or "")
    parts: list[str] = []

    if result.success:
        pages = f"{result.pages} page(s)" if result.pages is not None else "page count unknown"
        parts.append(f"COMPILED OK — {pages}.")
    else:
        parts.append("COMPILE FAILED.")
        shown = result.errors[:_COMPILE_MAX_ERRORS]
        for e in shown:
            loc = f"{e.file}:{e.line}" if e.file and e.line else (f"line {e.line}" if e.line else "")
            parts.append(f"  ERROR {loc}: {e.message}" if loc else f"  ERROR: {e.message}")
        if len(result.errors) > _COMPILE_MAX_ERRORS:
            parts.append(f"  … and {len(result.errors) - _COMPILE_MAX_ERRORS} more error(s).")
        parts.append("Fix the FIRST error before the others — later ones are often knock-on.")

    # LaTeX's own verdict on linking, which beats any static check: these keys
    # are literally what will render as [?] / ?? in the PDF.
    if undef_cites:
        parts.append(
            f"UNDEFINED CITATIONS ({len(undef_cites)}) — these render as [?]: "
            f"{', '.join(undef_cites[:20])}. Each needs a BibTeX entry with that exact "
            "key, and the document must load the .bib. Use check_references for the "
            "specific remedy."
        )
    if undef_refs:
        parts.append(
            f"UNDEFINED REFERENCES ({len(undef_refs)}) — these render as ??: "
            f"{', '.join(undef_refs[:20])}. Each needs a matching \\label."
        )
    if result.success and not undef_cites and not undef_refs:
        parts.append("No undefined citations or references.")

    await _emit_status(
        "Compile",
        "Compiled OK" if result.success and not undef_cites else "Problems found",
        "var(--ok)" if result.success and not undef_cites else "var(--warn)",
    )
    if result.success:
        parts.append(
            "The PDF is now on disk — call read_pdf() to check how the pages "
            "actually came out."
        )
    return "\n".join(parts)


async def _load_compiled_pdf(owner_id: str, project_id: str, active: str) -> bytes | None:
    """Bytes of the PDF for `active`, from the compile cache, falling back to S3
    (the cache is empty after a restart or on a fresh replica)."""
    import os

    from app.services.compiler import get_cache_dir

    rel_pdf = os.path.splitext(active)[0] + ".pdf"
    local = os.path.join(get_cache_dir(owner_id, project_id), rel_pdf)
    if os.path.exists(local):
        return await asyncio.to_thread(_read_bytes, local)
    try:
        from app.services.s3_store import read_file as s3_read_file

        return await asyncio.to_thread(s3_read_file, owner_id, project_id, rel_pdf)
    except Exception:
        return None


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


@tool
async def read_pdf(pages: list[int] | None = None, question: str | None = None) -> str:
    """LOOK at the compiled PDF — the pages a reader or reviewer will see.

    This is the only check that sees the OUTPUT rather than the source. It reports
    two different kinds of thing, and the distinction matters:
    - EXACT findings read off the rendered page: citations printed as a literal
      [?], \\refs printed as ??, blank pages, content crossing the page edge.
    - A VISUAL CHECK where a vision model looks at the page images: figures
      overflowing or out of scale, tables running off the column, overlapping
      text, a caption stranded from its float, math that rendered wrong. Treat
      this half as a lead to verify, not as fact.

    Call it AFTER compile_check succeeds — it reads the PDF that compile produced,
    and will tell you if the file on disk predates this turn's edits. Use it when
    the request concerns how the document LOOKS (layout, figures, tables, a page
    limit), when compile_check passed but something still seems off, and before
    reporting that a visual problem is fixed.

    `pages` selects 1-based page numbers; omit it to let the tool pick (pages with
    detected problems first, then from the front). `question` aims the visual
    check at something specific, e.g. "does Figure 2 fit inside the column?".

    Read-only: it changes nothing and needs no approval.
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    active = _active_file_ctx.get() or "main.tex"
    if not active.lower().endswith(".tex"):
        active = "main.tex"

    used = _pdf_looks.get(project_id or "", 0)
    if used >= READ_PDF_MAX_PER_TURN:
        return (
            f"read_pdf limit reached for this turn ({READ_PDF_MAX_PER_TURN}). Work from "
            "what the previous look told you, or say what you would still need to see."
        )
    _pdf_looks[project_id or ""] = used + 1

    await _emit_status("Look", "Looking at the compiled PDF", "var(--accent-3)")

    pdf_bytes = await _load_compiled_pdf(owner_id, project_id, active)
    if not pdf_bytes:
        return (
            f"There is no compiled PDF for {active} to look at. Run compile_check() "
            "first; if it fails, fix the errors it reports — a document that does not "
            "compile has no pages to inspect."
        )

    from app.services import pdf_inspect

    try:
        report = await asyncio.to_thread(pdf_inspect.analyze, pdf_bytes)
    except Exception as e:
        logger.error("read_pdf: analysis failed", exc_info=True)
        return f"Could not read the PDF ({e}). Treat its appearance as unverified."

    # Honesty about WHAT is being looked at. Without this the loop happily
    # inspects last turn's PDF and reports the edits it just made as unapplied.
    stale = ""
    if (project_id or "") not in _compiled_this_turn:
        stale = (
            "NOTE: this PDF is from an earlier compile, so it does NOT include any "
            "edit made this turn. Run compile_check() and look again before drawing "
            "conclusions about your own changes."
        )

    chosen = pdf_inspect.select_pages(report, pages)
    visual = ""
    if chosen:
        try:
            images = await asyncio.to_thread(pdf_inspect.render_pages, pdf_bytes, chosen)
            visual = await pdf_inspect.visual_review(images, chosen, question)
        except Exception as e:
            logger.warning("read_pdf: visual review failed", exc_info=True)
            visual = f"(The visual check could not run: {e}. The exact findings above still hold.)"

    out = pdf_inspect.format_report(report, chosen, visual, staleness_note=stale)
    await _emit_status(
        "Look",
        f"Read {len(chosen)} page(s) of the PDF",
        "var(--ok)" if not report.problem_pages else "var(--warn)",
    )
    return out


class TodoItem(BaseModel):
    """One item on the agent's plan.

    Typed explicitly because `todos: list` generated `{"items": {}}` — an array
    with no item schema. That gives the model nothing to go on and strict
    function-calling validators reject it, so BOTH deepseek-v4-flash and
    claude-sonnet-5 silently declined to call the tool at all. An untyped
    collection parameter is an unusable tool, not a lenient one.
    """

    task: str = Field(description="What to do, one short imperative phrase.")
    status: Literal["pending", "in_progress", "completed"] = Field(
        default="pending",
        description="pending | in_progress | completed. Exactly one item may be in_progress.",
    )


@tool
async def todo_write(todos: list[TodoItem]) -> str:
    """Record or update your plan for a MULTI-STEP request, so the user can see
    progress and you do not lose track of later steps.

    Use it when the request has three or more distinct pieces of work (e.g. "add
    a related work section, cite three papers, and fix the bibliography"), and
    update it as you go. Skip it for a single edit — a one-item checklist is
    noise.

    Pass the WHOLE list every time, with each item's current status. Exactly one
    item may be `in_progress`; mark an item `completed` as soon as it is done
    rather than batching completions at the end.

    Args:
        todos: A list of {"task": str, "status": "pending"|"in_progress"|"completed"}.
    """
    from app.agent.tools import todo as _todo

    project_id = _project_id_ctx.get(None)
    # The tool may hand us TodoItem models or plain dicts depending on how the
    # provider serialised the call; normalise before validating.
    raw = [
        t.model_dump() if isinstance(t, BaseModel) else t
        for t in (todos or [])
    ]
    items, err = _todo.set_items(project_id, raw)
    if err:
        return f"Could not update the todo list: {err}"
    await _todo.emit(project_id, items)
    done = sum(1 for i in items if i["status"] == "completed")
    return (
        f"Todo list updated ({done}/{len(items)} complete):\n{_todo.render(items)}"
    )


@tool
async def remember_constraint(constraints: list[str]) -> str:
    """Record STANDING rules the user has set for this paper, so they survive
    the conversation and apply to every future turn and chat.

    Use it the moment the user states a durable requirement — a page or word
    limit, a target venue, a citation style, a tone, something to always or
    never do. Do NOT use it for one-off instructions ("add a section here"),
    for facts about the document, or for your own inferences: only for rules the
    user actually asked for.

    PASS EVERY RULE IN ONE CALL. "Keep it under 6 pages and use IEEE style" is
    TWO rules, so pass a list of two — one per element, each a short imperative
    line. Do not merge them into one string: a combined line is harder to follow
    later and impossible to remove individually.

    Constraints live in CONSTRAINTS.md at the project root, which the user can
    read and edit like any other file. This writes immediately and needs no
    approval — nothing in the document changes.

    Args:
        constraints: One short imperative line per rule, e.g.
            ["Keep the whole paper under 6 pages", "Use IEEE citation style"].
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    from app.services import constraints as _c

    # A list parameter rather than a single string because models reliably make
    # ONE tool call for a compound statement: told "one call per rule", both
    # deepseek-v4-flash and the prompt-strengthened retry still recorded only
    # one of two rules stated together. Aligning the tool with how models
    # actually behave beats nagging them into splitting the call.
    # The typed schema rejects a bare string before we get here, so this guard
    # is for direct callers only — without it a string would be iterated
    # character by character.
    items = [constraints] if isinstance(constraints, str) else list(constraints or [])
    if not items:
        return "Nothing to remember — no constraints were given."

    saved, skipped = [], []
    for raw in items:
        changed, message = await _c.append(owner_id, project_id, str(raw))
        (saved if changed else skipped).append(message)

    if saved:
        await _emit_status(
            "Remember", f"Saved {len(saved)} rule(s)", "var(--ok)"
        )
    return "\n".join(saved + skipped)


# ── Mutating tools (approval-gated) ───────────────────────────────────────────


@tool
async def edit_file(
    path: str, old_string: str, new_string: str, replace_all: bool = False
) -> str:
    """Replace exact text in an EXISTING file, then PAUSE for the user to Accept
    or Reject. THIS IS THE DEFAULT WAY TO EDIT — prefer it over apply_patch.

    `old_string` must be text that actually appears in the file. Read the file
    first (read_section / read_file) and copy the text, WITHOUT the `  12: `
    line-number prefix the read adds. Whitespace and indentation drift are
    tolerated; inventing text is not.

    `old_string` must identify ONE place in the file. If it appears more than
    once you get an explicit error — include more surrounding lines to make it
    unique, or set `replace_all=true` to change every occurrence (use that for
    renaming a command or a bibkey throughout).

    To DELETE text, pass the text as `old_string` and "" as `new_string`. To
    INSERT, make `old_string` a unique nearby line and `new_string` that same
    line plus your addition.

    Args:
        path: Project-relative file path, e.g. "main.tex" or "chapters/intro.tex".
        old_string: The exact text to replace.
        new_string: What to replace it with ("" deletes).
        replace_all: Replace every occurrence instead of requiring uniqueness.
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()

    stale = _observation_error(project_id, path)
    if stale:
        return stale

    # ── PURE prefix (safe to re-run on interrupt resume) ──
    original = await _read_current_text(owner_id, project_id, path)
    if not original:
        return (
            f"{path} is empty or does not exist. Use create_file for a new file, "
            "or list_project_files to check the path."
        )
    _eid = stable_edit_id(
        "edit_file",
        {"path": path, "old": old_string, "new": new_string, "all": replace_all},
    )
    stale = _check_stale(project_id, path, original, edit_id=_eid)
    if stale:
        return stale

    from app.services import str_replace

    # Mode 2 paraphrase applies to the ADDED prose, before anything downstream
    # sees it, and is cached so an interrupt resume reproduces the same edit_id.
    pp = _paraphrase_ctx.get()
    if pp and pp.get("enabled") and new_string.strip():
        from app.agent.nodes.paraphrase import paraphrase_text

        key = stable_edit_id("edit_file.pp", {"path": path, "new": new_string})
        cache = _paraphrased_udiffs.setdefault(project_id, {})
        if key not in cache:
            try:
                cache[key] = await paraphrase_text(
                    new_string, None, pp.get("params") or {}, pp.get("model")
                )
            except Exception as e:
                logger.warning("edit_file paraphrase skipped: %s", e)
                cache[key] = new_string
        new_string = cache[key]

    try:
        proposed, strategy = str_replace.replace(
            original, old_string, new_string, replace_all
        )
    except str_replace.ReplaceError as e:
        # Distinct, actionable failures: "not found" and "ambiguous" need
        # opposite responses, and the old udiff path collapsed both into a
        # vague "that produced no change".
        return f"Could not edit {path}: {e}"

    if proposed == original:
        return f"That replacement leaves {path} unchanged — nothing to review."

    # No `await` may precede interrupt() (see the note in apply_patch).
    review = {
        "kind": "edit_review",
        "tool": "edit_file",
        "edit_id": stable_edit_id(
            "edit_file",
            {"path": path, "old": old_string, "new": new_string, "all": replace_all},
        ),
        "file_path": path,
        "udiff": None,
        "diff": compute_diff(original, proposed),
        "original": original,
        "proposed": proposed,
        "is_new": False,
        "failed_hunks": None,
    }

    async def _apply():
        await _replace_file_live(owner_id, project_id, path, proposed, original)
        _observe(project_id, path, proposed)
        note = "" if strategy == "simple" else (
            f" (matched by `{strategy}` — your old_string was not byte-exact, so "
            "re-read before the next edit to that file)"
        )
        return (
            f"Applied the accepted edit to {path}.{note}"
            + await _post_edit_diagnostics(owner_id, project_id, path)
        )

    return await _gated(review, _apply)


@tool
async def apply_patch(path: str, udiff: str) -> str:
    """Propose an edit to an EXISTING file as a unified diff, then PAUSE for the
    user to Accept or Reject before anything is applied.

    Use this ONLY for a batch of several changes to the SAME file in one go — a
    single diff may carry many hunks. For one targeted change, `edit_file` is
    easier to get right and gives better errors.

    `udiff` must be a standard unified diff with `--- <path>` / `+++ <path>`
    headers and `@@ ... @@` hunks (omit line numbers — they're ignored). Provide a
    few unchanged context lines around each change so it anchors. Call read_file
    first.
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()

    stale = _observation_error(project_id, path)
    if stale:
        return stale

    # ── Mode 2: paraphrase the added (`+`) prose of the diff (precise second pass)
    #    BEFORE anything downstream uses it, so the previewed AND applied change are
    #    the same text. Cached by the original udiff's edit-id so re-runs on resume
    #    are deterministic (a fresh LLM call would drift edit_id and re-fire the gate).
    pp = _paraphrase_ctx.get()
    if pp and pp.get("enabled"):
        from app.agent.nodes.paraphrase import paraphrase_udiff_additions

        orig_key = stable_edit_id("apply_patch", {"path": path, "udiff": udiff})
        cache = _paraphrased_udiffs.setdefault(project_id, {})
        if orig_key not in cache:
            try:
                cache[orig_key] = await paraphrase_udiff_additions(
                    udiff, pp.get("params") or {}, pp.get("model")
                )
            except Exception as e:
                logger.warning("apply_patch paraphrase skipped: %s", e)
                cache[orig_key] = udiff
        udiff = cache[orig_key]

    # ── PURE prefix (safe to re-run on resume) ──
    original = await _read_current_text(owner_id, project_id, path)
    stale = _check_stale(
        project_id, path, original,
        edit_id=stable_edit_id("apply_patch", {"path": path, "udiff": udiff}),
    )
    if stale:
        return stale
    from app.agent.nodes.modify_latex import apply_response

    result, _hunks = apply_response(original, udiff)
    proposed = result.document
    if proposed == original:
        return (
            f"That diff produced no change to {path} — its hunks did not anchor to "
            "the current text (it may already be applied). Re-read the file and try "
            "again with accurate context lines, or move on."
        )

    # NOTE: no `await` may precede interrupt() here. An await yields control and
    # lets the ToolNode start a second batched mutating call concurrently, creating
    # two simultaneous interrupts whose single-value resume is fragile. Keep this
    # tool's pre-interrupt prefix fully synchronous; the review card is the signal.
    review = {
        "kind": "edit_review",
        "tool": "apply_patch",
        "edit_id": stable_edit_id("apply_patch", {"path": path, "udiff": udiff}),
        "file_path": path,
        "udiff": udiff,
        "diff": compute_diff(original, proposed),
        "original": original,
        "proposed": proposed,
        "is_new": False,
        "failed_hunks": len(result.failed) or None,
    }

    async def _apply():
        res = await _apply_edit_live(owner_id, project_id, path, udiff, original)
        if getattr(res, "failed", None):
            msg = (
                f"Applied the accepted edit to {path}, but {len(res.failed)} hunk(s) "
                "could not be anchored to the current text and were skipped."
            )
        else:
            msg = f"Applied the accepted edit to {path}."
        _observe(project_id, path, getattr(res, "document", None) or "")
        # Tell the agent what the edit left broken, unprompted.
        return msg + await _post_edit_diagnostics(owner_id, project_id, path)

    return await _gated(review, _apply)


@tool
async def create_file(path: str, content: str = "") -> str:
    """Propose creating a NEW file (e.g. 'references.bib' or 'chapters/intro.tex')
    with the given content, then PAUSE for Accept/Reject. The file is only written
    on Accept. Use standard BibTeX (@article{key, ...}) for .bib files and valid
    LaTeX for .tex files."""
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    edit_id = stable_edit_id("create_file", {"path": path, "content": content})

    # ── PURE prefix (safe to re-run on resume; same pattern as edit_file) ──
    # create_file writes unconditionally, so a create over an existing file DESTROYS it
    # — and the review card would show a diff against "" (is_new: True), hiding the loss
    # from the user. Refuse instead: an agent building references.bib incrementally
    # across turns must append via edit_file, not re-create and drop earlier entries.
    # Skipped for an edit already resolved earlier in this run: the file exists precisely
    # BECAUSE we just created it, and _gated's short-circuit must produce the result.
    resolved = _resolved_edits.get(_project_id_ctx.get(None) or "") or set()
    if edit_id not in resolved:
        existing = await _read_current_text(owner_id, project_id, path)
        if existing.strip():
            return (
                f"{path} ALREADY EXISTS and create_file would overwrite it, losing its "
                f"current contents ({len(existing)} chars). Call read_file('{path}') and "
                "then edit_file with a unified diff that ADDS to it — e.g. append new "
                "BibTeX entries while keeping the existing ones. Only use create_file for "
                "a genuinely new path."
            )

    # No `await` may precede interrupt() from here (see edit_file note) — keep it sync.
    review = {
        "kind": "edit_review",
        "tool": "create_file",
        "edit_id": edit_id,
        "file_path": path,
        "udiff": None,
        "diff": compute_diff("", content),
        "original": "",
        "proposed": content,
        "is_new": True,
        "failed_hunks": None,
    }

    async def _apply():
        await _create_file_live(owner_id, project_id, path, content)
        msg = f"Created and accepted {path} ({len(content)} chars)."
        return msg + await _post_edit_diagnostics(owner_id, project_id, path)

    return await _gated(review, _apply)


# ── Image generation (approval-gated) ─────────────────────────────────────────

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_DEFAULT_FIGURE_DIR = "figures"


def _normalize_figure_path(path: str) -> str:
    """Coerce whatever the model passed into a safe, image-suffixed project path.

    Models are loose here — they pass 'diagram', 'figures/diagram', or a full
    'figures/diagram.png'. Normalising rather than rejecting keeps a whole retry
    round-trip (and a wasted render) off the table.
    """
    path = (path or "").strip().strip("/").replace("\\", "/")
    # Drop traversal and no-op segments HERE rather than leaning on file_store's
    # validation: that only runs on the write, which is after the render is paid
    # for. Cheaper to sanitize than to refuse post-hoc.
    path = "/".join(p for p in path.split("/") if p not in ("", ".", ".."))
    if not path:
        path = "figure"
    stem, dot, ext = path.rpartition(".")
    if not dot or f".{ext.lower()}" not in _IMAGE_EXTS:
        path = f"{path}.png"
    if "/" not in path:
        path = f"{_DEFAULT_FIGURE_DIR}/{path}"
    return path


async def _bill_render(gen) -> None:
    """Charge a render against the run's billing context.

    The image bills as ordinary tokens — the picture IS the completion tokens
    (~1290 for 1024×1024) — so the normal MODEL_PRICING path prices it correctly
    with no per-image special case. Never fatal: a billing miss must not lose the
    user an image they already paid the provider for.
    """
    try:
        from app.services import usage_tracker as ut

        user_id = ut.usage_user_id_ctx.get()
        if not user_id:
            return
        usage = gen.usage or {}
        await ut.record_usage(
            user_id,
            ut.usage_project_id_ctx.get(),
            "writing",
            "generate_figure",
            gen.model,
            int(usage.get("prompt_tokens") or 0),
            int(usage.get("completion_tokens") or 0),
            billed_user_id=ut.usage_billed_user_id_ctx.get(),
        )
    except Exception:
        logger.warning("failed to record image-generation usage", exc_info=True)


@tool
async def generate_figure(prompt: str, path: str, caption: str = "") -> str:
    """Generate an academic FIGURE from a text description, then PAUSE for the
    user to Accept or Reject it. Nothing is saved until they accept.

    Use for the diagram types a paper or deck actually needs: a proposed
    approach / pipeline, a system or model architecture, a concept or mechanism,
    a taxonomy or related-work map (clustered by approach, categories labelled),
    a side-by-side comparison, or slide artwork.

    Do NOT use it for plots of data, charts, experimental results, or a figure
    reproduced from a cited paper — write real data as TikZ/pgfplots. An image
    model invents convincing numbers and axis labels; in a paper that is
    fabricated evidence.

    `prompt` is a full visual brief for an image model that cannot see your
    document: subject, layout, every label, and style. Keep labels to 1-3 words —
    image models misspell long text. `path` is where the file will live, e.g.
    'figures/proposed-pipeline.png'. `caption` is the LaTeX caption you intend to
    use, shown to the user on the approval card.

    On Accept the file is written to the project; you must then insert the
    \\includegraphics yourself in a LATER turn.
    """
    owner_id = _owner_id_ctx.get()
    project_id = _project_id_ctx.get()
    path = _normalize_figure_path(path)
    edit_id = stable_edit_id("generate_figure", {"prompt": prompt, "path": path})

    cache = _rendered_images.setdefault(project_id or "", {})
    resolved = _resolved_edits.get(project_id or "") or set()
    entry = cache.get(edit_id)

    # ── PURE prefix. Ordering here is the whole correctness story: the node
    # re-runs from its top on every interrupt resume, so we must reach the cache
    # (or the resolved short-circuit) BEFORE spending money on another render. ──
    if entry is None:
        if edit_id in resolved:
            # Decided in an earlier segment of this run; _gated would short-circuit
            # anyway, and there is nothing left to preview.
            return f"The figure {path} was already handled earlier in this turn."

        # Overwrite guard, before rendering — cheaper to refuse than to pay and
        # then refuse. (read_file can't be used: it swallows the UTF-8 decode
        # failure on a PNG and returns "", so an existing image looks absent.)
        try:
            existing = await file_store.alist_files(owner_id, project_id)
            if any(f.get("path") == path for f in existing):
                return (
                    f"{path} already exists. Choose a different filename — "
                    "generate_figure never overwrites an existing image."
                )
        except Exception:  # pragma: no cover - listing failure shouldn't block
            pass

        cap = settings.image_gen_max_per_turn
        used = _render_attempts.get(project_id or "", 0)
        if used >= cap:
            return (
                f"Figure limit reached for this turn ({cap}). Do not call "
                "generate_figure again — finish the edit with the figures you have, "
                "or say which further figure you would have made."
            )
        _render_attempts[project_id or ""] = used + 1

        await _emit_status("Figure", f"Generating {path} ({used + 1}/{cap})", "var(--accent-2)")
        from app.services import image_gen

        try:
            gen = await image_gen.generate(prompt)
        except image_gen.ImageGenUnavailable as e:
            return f"Could not generate the image: {e}"

        await _bill_render(gen)
        entry = {"data": gen.data, "mime": gen.mime}
        cache[edit_id] = entry

    data: bytes = entry["data"]  # type: ignore[assignment]
    mime: str = entry["mime"]  # type: ignore[assignment]
    preview = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"

    review = {
        "kind": "edit_review",
        "tool": "generate_figure",
        "edit_id": edit_id,
        "file_path": path,
        "udiff": None,
        "diff": None,
        "original": "",
        "proposed": "",
        "is_new": True,
        "failed_hunks": None,
        "preview_image": preview,
        "caption": caption or "",
    }

    async def _apply():
        await _create_binary_file_live(owner_id, project_id, path, data)
        return (
            f"The image was accepted and saved to {path} ({len(data) // 1024}KB). "
            f"In your NEXT turn, add it to the document with edit_file — "
            f"\\includegraphics{{{path}}} — and make sure the preamble loads graphicx."
        )

    return await _gated(review, _apply)


# File-editing toolset (citation search tools are added by editor_agent).
# The read-only half, shared by PLAN MODE and the answer path. Kept as its own
# list so "read-only" is a property of the binding rather than of the prompt:
# a mode whose safety depends on the model choosing not to call a bound edit
# tool is not read-only.
READ_ONLY_FILE_TOOLS = [
    list_project_files, grep, read_file, read_section,
    check_references, compile_check, read_pdf, remember_constraint, todo_write,
]

FILE_TOOLS = READ_ONLY_FILE_TOOLS + [edit_file, apply_patch, create_file]

# Appended only when the caller's plan includes image generation (see editor_agent).
IMAGE_TOOLS = [generate_figure]
