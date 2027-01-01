import asyncio
import contextvars
import json
import re
import time
import traceback
from weakref import WeakValueDictionary
from collections import defaultdict

import sentry_sdk
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from langchain_core.messages import HumanMessage
from sqlalchemy import select

import app.agent.graph as agent_module
from app.agent.attachments import prepare_attachments
from app.agent.utils import extract_chunk_text
from app.db import AsyncSessionLocal
from app.models.user import Project
from app.models.research import ResearchPaper, ResearchConversation
from app.services.document_store import aread_primary_document
from app.services import entitlements
from app.services.auth import decode_token
from app.services.collab_session import (
    get_or_create_session,
    get_session,
    schedule_eviction,
    CollabClient,
    CollabSession,
    MAX_CLIENTS_PER_PROJECT,
    COLLAB_KINDS,
)
from app.services.collaboration import get_member_role
from app.services.deep_read import reset_turn_budget
from app.services.diff import compute_diff
from app.services.run_state import LiveRun, RunStalled, with_stall_limit
from app.utils.slug import slugify
from app.config import settings
from langgraph.types import Command

# Context var for passing WebSocket to tool_agent (so it can send progress events)
ws_ctx: contextvars.ContextVar[WebSocket | None] = contextvars.ContextVar("ws_ctx", default=None)

router = APIRouter()

# In-memory room registry: project_id → set of WebSocket connections
_project_rooms: dict[str, set[WebSocket]] = defaultdict(set)

# Active research agent tasks — keyed by project_id for cancellation via stop_research
_active_research_tasks: dict[str, asyncio.Task] = {}
# What each of those runs has emitted so far, plus how the last one ended — kept after
# the run so a client that was disconnected at the end can find out what happened.
_research_runs: dict[str, LiveRun] = {}


def _awaiting_answer(rkey: str) -> bool:
    """The run is live and its answer hasn't been delivered yet."""
    task = _active_research_tasks.get(rkey)
    run = _research_runs.get(rkey)
    return bool(task and not task.done() and (run is None or run.ended is None))


def research_run_status(project_id: str, user_id: str) -> dict:
    """Snapshot for a (re)connecting research client: ITS live runs and past endings.

    Only the caller's own: a run's events go to whoever started it, so telling a
    collaborator it is live would lock their composer with no ending ever to come."""
    prefix = f"{project_id}:"
    runs, ended = {}, {}
    for rkey, run in _research_runs.items():
        if not rkey.startswith(prefix) or run.user_id != user_id:
            continue
        cid = rkey[len(prefix):]
        if _awaiting_answer(rkey):
            runs[cid] = run.snapshot()
        else:
            ended[cid] = run.ended or "failed"
    return {"runs": runs, "ended": ended}

# Thread ids whose in-flight turn the user abandoned via Stop. Stop hard-cancels
# by rolling the thread back to the last completed turn (see the cancel_chat
# handler); this set is a belt-and-suspenders guard so a pending card can't
# re-surface (via get_chat_status) in the window before the next instruction
# reconciles. It self-clears on that next instruction.
_cancelled_proposals: set[str] = set()

# asyncio holds only weak references to tasks; a fire-and-forget one needs an owner.
_background_tasks: set[asyncio.Task] = set()


class _MutedWS:
    """A no-op stand-in for a WebSocket. Lets a graph drain (resume-with-reject)
    run to completion without streaming any tokens or cards to the real client —
    used when the user pressed Stop and we just need to clear the suspended
    interrupt from the checkpoint silently."""

    async def send_text(self, *_args, **_kwargs) -> None:
        return None


async def broadcast_to_project(project_id: str, payload: dict) -> None:
    """Send a JSON message to every connected WebSocket in a project room."""
    stale = set()
    for ws in list(_project_rooms.get(project_id, [])):
        try:
            await ws.send_text(json.dumps(payload))
        except Exception:
            stale.add(ws)
    _project_rooms[project_id] -= stale


# ── Unified editor-agent (Claude-Code-style HITL) plumbing ────────────────────
# Nodes whose streamed tokens are user-facing chat content. Others (e.g. the
# parse_instruction classifier) emit JSON that must never leak to the chat UI.
_USER_FACING_NODES = {
    "modify_latex", "tool_agent", "analyze_latex",
    "answer_question", "respond_to_user", "editor_agent",
}
_NODE_STATUS_NAMES = {
    "compile_pdf", "modify_latex", "parse_instruction", "analyze_latex",
    "answer_question", "tool_agent", "editor_agent",
}
# Keys forwarded from an interrupt() payload to the frontend edit_review card.
# Whitelist, not a passthrough — a key missing here is silently dropped.
# preview_image/caption carry a generate_figure render (a data: URL) so the user
# approves the actual picture rather than a filename.
_REVIEW_FIELDS = (
    "edit_id", "tool", "file_path", "udiff", "diff",
    "original", "proposed", "is_new", "failed_hunks",
    "preview_image", "caption",
    # note: a line the user should read before accepting. question/options: ask_user.
    # files: {path: text before the change} when one card changes several files.
    "note", "question", "options", "files",
)


def _is_user_facing(meta: dict) -> bool:
    """Whether a model-stream event's tokens are user-facing chat content.

    editor_agent runs the model inside a nested ReAct subgraph, so its stream
    events carry langgraph_node='agent' — but their checkpoint namespace is
    'editor_agent:...|agent:...'. Match on the OUTER namespace segment so the
    unified agent's narration streams while the parse_instruction classifier
    (whose JSON must never leak) stays filtered out.
    """
    node = meta.get("langgraph_node", "")
    # A model call made BY a tool (a diagram's TikZ, a figure brief, a review) is
    # that tool's working material. It shares the agent's outer namespace, so
    # without this it streams into the chat as if the assistant had said it.
    if node == "tools":
        return False
    if node in _USER_FACING_NODES:
        return True
    ns = meta.get("langgraph_checkpoint_ns", "") or ""
    outer = ns.split(":", 1)[0] if ns else ""
    return outer in _USER_FACING_NODES


async def _stream_graph_events(ws: WebSocket, graph, stream_input, config) -> dict | None:
    """Stream one astream_events pass to the client. Returns the captured
    final_state (None/partial when the run suspends on an interrupt)."""
    final_state = None
    async for event in with_stall_limit(
        graph.astream_events(stream_input, config, version="v2"), settings.run_stall_timeout_s
    ):
        kind = event.get("event")
        if kind == "on_chat_model_stream":
            if not _is_user_facing(event.get("metadata", {})):
                continue
            chunk = event.get("data", {}).get("chunk")
            if chunk:
                reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content")
                if reasoning:
                    try:
                        await ws.send_text(json.dumps({"type": "agent_reasoning_delta", "content": reasoning}))
                    except Exception:
                        return final_state
                if hasattr(chunk, "content"):
                    text = extract_chunk_text(chunk.content)
                    if text:
                        try:
                            await ws.send_text(json.dumps({"type": "agent_message_delta", "content": text}))
                        except Exception:
                            return final_state
        elif kind == "on_chat_model_end":
            # Only now is it known that this text led to a tool call, so it was
            # working-out and not the answer: the client moves it into the thinking box.
            said = event.get("data", {}).get("output")
            if getattr(said, "tool_calls", None) and _is_user_facing(event.get("metadata", {})):
                try:
                    await ws.send_text(json.dumps({"type": "agent_working"}))
                except Exception:
                    return final_state
        elif kind == "on_chain_start":
            name = event.get("name", "")
            if name in _NODE_STATUS_NAMES:
                try:
                    await ws.send_text(json.dumps({"type": "compile_status", "status": name}))
                except Exception:
                    return final_state
        elif kind == "on_chain_end":
            output = event.get("data", {}).get("output")
            if isinstance(output, dict) and "response_message" in output:
                final_state = output
            elif isinstance(output, dict) and "modified_latex" in output:
                if final_state is None:
                    final_state = {}
                final_state.update(output)
            if isinstance(output, dict) and output.get("search_papers"):
                papers = output["search_papers"]
                try:
                    await ws.send_text(json.dumps({
                        "type": "tool_status", "tool": "scholar",
                        "message": f"Found {len(papers)} relevant papers",
                        "paper_count": len(papers),
                    }))
                except Exception:
                    pass
    return final_state


async def _drive_run(ws: WebSocket, graph, stream_input, config, project_id: str, auto_accept: bool = False):
    """Run/resume the unified agent. Returns (suspended_payload, final_state):
    on a mutating-tool interrupt → (payload, None); on completion → (None, values).
    With auto_accept, interrupts are resumed automatically (still emitting
    edit_applied) until the run finishes."""
    # Unified per-project debug log (DEBUG_LOG). Own its lifecycle here so a single
    # file spans the run AND every accept/reject resume — both transports (WS + SSE)
    # and both new-turn and resume route through _drive_run. Set the ContextVar +
    # point paper_search's tool logger at it so node + tool events land in one file.
    from app.agent import turn_metrics
    from app.agent.session_logger import SessionLogger, session_log_ctx
    from app.services.paper_search import set_tool_logger
    slog = SessionLogger("editor", project_id or "unknown")
    session_log_ctx.set(slog)
    set_tool_logger(slog)
    _resume = isinstance(stream_input, Command)
    if _resume:
        _rv = getattr(stream_input, "resume", None) or {}
        slog.decision(_rv.get("decision", "?"), _rv.get("edit_id"))
        turn_metrics.decision(project_id, _rv.get("decision", ""))
    elif isinstance(stream_input, dict):
        slog.turn_start("TURN", model=stream_input.get("model") or "", query=stream_input.get("user_instruction", ""))
        # New instruction → new turn. A resume continues the turn already running,
        # so its counters must NOT be reset here.
        turn_metrics.start(project_id)
    _completed = False
    try:
        while True:
            _t0 = time.monotonic()
            stream_input = await _answer_one(graph, config, stream_input)
            final_state = await _stream_graph_events(ws, graph, stream_input, config)
            _t1 = time.monotonic()
            # Fast path: a completed run produced a terminal response_message, so it
            # did NOT suspend on an interrupt. Return that captured output directly and
            # SKIP the extra aget_state — re-reading the (often large) checkpointed
            # state was adding a noticeable lag after simple answers before the spinner
            # cleared.
            if final_state and final_state.get("response_message") is not None:
                print(f"[DRIVE] done in {_t1 - _t0:.2f}s (fast path, no aget_state)")
                _completed = True
                return None, final_state
            snap = await graph.aget_state(config)
            _t2 = time.monotonic()
            interrupts = getattr(snap, "interrupts", None) if snap else None
            print(f"[DRIVE] stream={_t1 - _t0:.2f}s aget_state={_t2 - _t1:.2f}s interrupt={bool(interrupts)}")
            if interrupts:
                payload = getattr(interrupts[0], "value", None) or {}
                # Time-to-first-review-card is the latency the user actually feels
                # (only the first is recorded; see turn_metrics.review_card).
                turn_metrics.review_card(project_id)
                # Some cards are never answered on the user's behalf, even after
                # "accept all": a question, or deleting a file.
                if auto_accept and not payload.get("always_ask"):
                    await broadcast_to_project(project_id, {
                        "type": "edit_applied", "edit_id": payload.get("edit_id"),
                        "file_path": payload.get("file_path"), "auto": True,
                        "tool": payload.get("tool"),
                    })
                    slog.decision("accept", payload.get("edit_id"))
                    # Count it here too: the auto path resumes INSIDE this loop
                    # and never re-enters _drive_run with a Command, so the
                    # decision() call at the top never fires. Without this an
                    # autonomous turn reports accepts=0 while applying edits,
                    # which makes node_runs == 1 + decisions look violated.
                    turn_metrics.decision(project_id, "accept")
                    stream_input = Command(resume={"decision": "accept", "edit_id": payload.get("edit_id")})
                    continue
                return payload, None
            _completed = True
            return None, (dict(snap.values) if snap else {})
    finally:
        if _completed:
            # Read the counters, emit, THEN end the turn. clear_resolved (in the
            # node) deliberately leaves them alone so they survive to this point.
            _m = turn_metrics.get(project_id)
            _summary = _m.summary() if _m else ""
            slog.turn_end(_summary)
            if _summary:
                print(f"[METRICS] project={project_id} {_summary}")
            turn_metrics.clear(project_id)
        slog.close()


async def _send_edit_review(ws: WebSocket, payload: dict) -> None:
    """Surface a pending mutating-tool proposal as an inline review card."""
    msg = {"type": "edit_review"}
    for k in _REVIEW_FIELDS:
        msg[k] = payload.get(k)
    try:
        await ws.send_text(json.dumps(msg))
    except Exception:
        pass


async def _finalize_unified(ws: WebSocket, graph, project_id: str, user_id: str, config, final_state: dict | None, message_id: str | None = None) -> None:
    """Terminal handling for a COMPLETED unified run: the edits were already
    applied live by the tools on Accept, so just send the summary, mark done,
    and kick off background memory summarization."""
    final_state = final_state or {}
    try:
        await ws.send_text(json.dumps({
            "type": "agent_response",
            "message": final_state.get("response_message", ""),
            "reasoning": final_state.get("response_reasoning"),
            "previews": final_state.get("response_previews"),
            # Set when the server already saved this answer; the client then must not.
            "message_id": message_id,
            "latex_content": None,
            "diff": None,
            "pdf_url": None,
            "compilation": None,
            "file_edits_diff": None,
        }))
    except Exception:
        return
    await broadcast_to_project(project_id, {"type": "ai_done", "user_id": user_id})

    from app.agent.nodes.summarize_memory import summarize_memory

    async def _bg_summarize():
        try:
            snap = await graph.aget_state(config)
            if snap and snap.values:
                res = await summarize_memory(dict(snap.values))
                # Persist WHATEVER the node returned. Below the summarize trigger it
                # returns only the incremented {"turn_count": n} — gating this write on
                # `conversation_summary` meant that increment was never written back, so
                # turn_count sat at 0 forever, the trigger never fired, and the rolling
                # summary was dead code. See test_memory_summary.py.
                if res:
                    await graph.aupdate_state(config, res)
        except Exception as e:
            print(f"[MEMORY] Background summarization failed: {e}")

    asyncio.create_task(_bg_summarize())


async def _answer_one(graph, config, stream_input):
    """Address a decision to the edit it is about.

    The agent can propose several edits in one step, and then they all wait at
    once. LangGraph refuses a bare answer in that case, which used to end the turn
    with an error. Answer one; the others come back as the next review cards.
    """
    decision = getattr(stream_input, "resume", None) if isinstance(stream_input, Command) else None
    if not isinstance(decision, dict) or "decision" not in decision:
        return stream_input
    snap = await graph.aget_state(config)
    waiting = list(getattr(snap, "interrupts", None) or [])
    if len(waiting) < 2:
        return stream_input
    about = next((i for i in waiting if (i.value or {}).get("edit_id") == decision.get("edit_id")), waiting[0])
    return Command(resume={about.id: decision})


async def _drain_reject(ws: WebSocket, graph, config, edit_id: str) -> None:
    """Abandon a pending proposal: resume with reject and run to a clean stop
    (bounded — the reject instruction tells the agent not to retry)."""
    stream_input = Command(resume={"decision": "reject", "edit_id": edit_id})
    for _ in range(12):
        stream_input = await _answer_one(graph, config, stream_input)
        await _stream_graph_events(ws, graph, stream_input, config)
        snap = await graph.aget_state(config)
        interrupts = getattr(snap, "interrupts", None) if snap else None
        if not interrupts:
            return
        edit_id = (getattr(interrupts[0], "value", None) or {}).get("edit_id")
        stream_input = Command(resume={"decision": "reject", "edit_id": edit_id})


def _serialize_paper(p: ResearchPaper) -> dict:
    """Project a ResearchPaper row into the JSON-serializable shape the agent reads."""
    return {
        "id": str(p.id),
        "title": p.title,
        "authors": p.authors,
        "year": p.year,
        "venue": p.venue,
        "abstract": p.abstract,
        "doi": p.doi,
        "citations": p.citations or 0,
    }


_RESEARCH_MENTION_RE = re.compile(r"/research/([a-z0-9][a-z0-9-]*)(?:/([a-z0-9][a-z0-9-]*))?")


async def _refs_from_text(content: str, user_id: str, db) -> list[dict]:
    """Recover /research/... mentions that arrived as plain text.

    The composer only attaches structured {project_id, paper_id} when the user picks a
    row from the autocomplete dropdown. A mention that was typed, pasted, or left
    half-finished (drilled into a collection but no paper chosen) would otherwise reach
    the agent as a bare string, which it reads as a file path — it then reports the
    collection "doesn't exist" instead of citing from it.

    Slugs are display-only, so we re-derive them with the same slugify() the
    autocomplete endpoint uses. Unresolvable slugs are ignored rather than errored:
    prose that merely looks like a mention must not fail the turn. Returns raw refs for
    _resolve_collection_refs, which still does the ownership check and hydration.
    """
    matches = _RESEARCH_MENTION_RE.findall(content or "")
    if not matches:
        return []

    projects_result = await db.execute(
        select(Project).where(Project.user_id == user_id, Project.source == "research")
    )
    by_slug = {slugify(p.name): p for p in projects_result.scalars().all()}

    refs: list[dict] = []
    seen: set[tuple[str, str | None]] = set()
    for proj_slug, paper_slug in matches:
        proj = by_slug.get(proj_slug)
        if not proj:
            continue
        # An unresolvable paper slug degrades to the whole collection rather than
        # dropping the mention — the user still meant "cite from here".
        paper_id: str | None = None
        if paper_slug:
            papers_result = await db.execute(
                select(ResearchPaper).where(ResearchPaper.project_id == proj.id)
            )
            for p in papers_result.scalars().all():
                if slugify(p.title) == paper_slug:
                    paper_id = str(p.id)
                    break
        key = (str(proj.id), paper_id)
        if key in seen:
            continue
        seen.add(key)
        ref: dict = {"project_id": str(proj.id)}
        if paper_id:
            ref["paper_id"] = paper_id
        refs.append(ref)
    return refs


async def _resolve_collection_refs(
    raw_refs: list[dict],
    user_id: str,
    db,
) -> tuple[list[dict] | None, str | None]:
    """Validate /research/... mentions against the DB.

    Returns (resolved, error). Each resolved entry has the project metadata plus the
    hydrated paper rows the agent will use as a closed corpus. Returns an error string
    if any ref fails ownership or source check — caller surfaces it to the client.
    """
    if not raw_refs:
        return None, None

    project_ids: set[str] = set()
    for r in raw_refs:
        pid = (r or {}).get("project_id")
        if not pid:
            return None, "collection_refs: missing project_id"
        project_ids.add(pid)

    projects_result = await db.execute(
        select(Project).where(Project.id.in_(project_ids), Project.user_id == user_id)
    )
    projects = {str(p.id): p for p in projects_result.scalars().all()}
    for pid in project_ids:
        proj = projects.get(pid)
        if not proj:
            return None, f"collection_refs: project {pid} not found or not yours"
        if proj.source != "research":
            return None, f"collection_refs: project {pid} is not a research project"

    # Single query for all referenced papers across all projects
    papers_result = await db.execute(
        select(ResearchPaper).where(ResearchPaper.project_id.in_(project_ids))
    )
    all_papers = papers_result.scalars().all()
    by_project: dict[str, list[ResearchPaper]] = {pid: [] for pid in project_ids}
    by_id: dict[str, ResearchPaper] = {}
    for p in all_papers:
        by_project[str(p.project_id)].append(p)
        by_id[str(p.id)] = p

    resolved: list[dict] = []
    for r in raw_refs:
        pid = r["project_id"]
        paper_id = r.get("paper_id")
        proj = projects[pid]
        if paper_id:
            paper = by_id.get(paper_id)
            if not paper or str(paper.project_id) != pid:
                return None, f"collection_refs: paper {paper_id} not in project {pid}"
            papers = [paper]
            is_full = False
        else:
            papers = by_project[pid]
            is_full = True
        resolved.append({
            "project_id": pid,
            "project_name": proj.name,
            "is_full_collection": is_full,
            "papers": [_serialize_paper(p) for p in papers],
        })
    return resolved, None


@router.websocket("/ws")
async def websocket_endpoint(
    ws: WebSocket,
    project_id: str = Query(default=""),
):
    # Auth moved out of the URL query string (audit C4). The client sends two
    # subprotocols on the WS handshake: ["scholarsk.jwt.v1", "<jwt>"]. We pick
    # the first as the negotiated protocol (echoed back to the client per RFC
    # 6455) and validate the JWT from the second. This keeps tokens out of
    # browser history, Referer headers, proxy logs, and Sentry breadcrumbs.
    raw_protocols = ws.headers.get("sec-websocket-protocol", "")
    protocols = [p.strip() for p in raw_protocols.split(",") if p.strip()]
    token = ""
    if len(protocols) >= 2 and protocols[0] == "scholarsk.jwt.v1":
        token = protocols[1]

    # Accept FIRST so we can deliver application-defined close codes (4001 / 4002)
    # to the browser. If we close before accept(), the browser reports
    # event.code === 1006 with no application code, and the FE handler in
    # useWebSocket.ts can't distinguish "auth failed" from "network blip" — it
    # would hot-loop reconnects instead of forcing a logout/redirect.
    await ws.accept(subprotocol="scholarsk.jwt.v1")

    payload = decode_token(token) if token else None
    if not payload or "sub" not in payload:
        # Application close codes (4000-4999 range, per RFC 6455). 4001 is the
        # convention used by the existing FE auth-fail branch.
        await ws.close(code=4001, reason="Unauthorized")
        return
    if not project_id:
        await ws.close(code=4002, reason="Missing project_id")
        return

    user_id = payload["sub"]

    # Look up the project owner once so all S3 ops use the correct prefix.
    # Also resolve the user's project-specific role for collab authorization —
    # the JWT-embedded "role" is global and not authoritative for per-project
    # access, so we fetch it from the membership tables.
    # And fetch the user's actual display name: the JWT only carries `sub` (a
    # UUID), so without this query the presence stack would show truncated
    # UUIDs instead of names.
    from app.models.user import User
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Project).where(Project.id == project_id))
        project = result.scalar_one_or_none()
        owner_id = str(project.user_id) if project else user_id
        user_role = await get_member_role(db, project_id, user_id) or "viewer"
        user_row = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        user_name = (user_row.name if user_row and user_row.name else
                     user_row.email if user_row and user_row.email else user_id)
        # Caller's own plan — gates which models they may SELECT (loaded once
        # per connection so the message loop doesn't re-query per chat).
        caller_plan = user_row.plan if user_row else "free"

    # Lazy-create the collaborative editing session (shared Y.Doc). Cap room
    # size on the LaTeX session as the canonical room — if it's full we
    # reject before paying for any research-side bookkeeping.
    latex_session = await get_or_create_session(project_id, owner_id, kind="latex")
    if len(latex_session.clients) >= MAX_CLIENTS_PER_PROJECT:
        await ws.close(code=4003, reason="session_full")
        return
    latex_client = CollabClient(
        ws=ws, user_id=user_id, user_name=user_name, user_role=user_role
    )
    latex_session.add_client(latex_client)

    # Per-connection registry of (kind → session) so binary frames and
    # awareness JSON can be dispatched to the right Y.Doc. The 'latex'
    # session is always active; 'research' is created lazily when the client
    # sends a `subscribe_collab` message (research-mode tab opened).
    sessions_by_kind: dict[str, CollabSession] = {"latex": latex_session}

    # Keep `session` as a back-compat alias for the legacy LaTeX code paths
    # below that still reference it by that name (compile, sync_step_1/update,
    # finally-block cleanup). Anywhere new should read from sessions_by_kind.
    session = latex_session

    # Unified-agent HITL: handle to the run currently suspended awaiting an
    # Accept/Reject. None when idle. The run itself lives in the Postgres
    # checkpoint (keyed by thread_id); this is just how a later `edit_decision`
    # frame finds and resumes it. Lifted to connection scope so it survives
    # across receive-loop iterations.
    pending_run: dict | None = None
    # The in-flight quota reservation for the current message. Lifted to
    # connection scope so the teardown finally can flush it even when an
    # exception in the per-message setup (before the inner try blocks) escapes
    # the receive loop — otherwise the pending hold leaks and inflates the
    # user's counted usage until the sweeper makes it a permanent charge.
    reservation_id: str | None = None
    # The agent run currently executing for this connection (chat_message or
    # an edit_decision resume), dispatched as a task so the receive loop keeps
    # draining frames — compile_request used to sit unread until the agent
    # finished ("compile does nothing" during AI runs). One run at a time per
    # connection: a second request while busy gets a friendly error, which
    # preserves the previous inline-serial semantics.
    agent_task: asyncio.Task | None = None

    _project_rooms[project_id].add(ws)

    # Replay the current roster to the newcomer — without this, the second user
    # to join sees an empty presence stack until each peer next moves their
    # cursor. Send before broadcasting our own join so the newcomer doesn't
    # see themselves in the list.
    for c in session.clients:
        if c.ws is ws:
            continue
        try:
            await ws.send_text(json.dumps({
                "type": "presence_join",
                "user_id": c.user_id,
                "name": c.user_name,
                "role": c.user_role,
            }))
        except Exception:
            pass

    # Notify others that this user joined
    await broadcast_to_project(project_id, {
        "type": "presence_join",
        "user_id": user_id,
        "name": user_name,
        "role": user_role,
    })

    # Replay current awareness state to the newcomer so they see existing cursors
    # immediately (otherwise they'd see nothing until each peer next moves).
    for c in session.clients:
        if c.ws is ws or not c.awareness:
            continue
        try:
            await ws.send_text(json.dumps({
                "type": "awareness_update",
                "user_id": c.user_id,
                "state": c.awareness,
            }))
        except Exception:
            pass

    try:
        while True:
            try:
                message = await ws.receive()
            except RuntimeError:
                # Client disconnected before receive could complete (Starlette
                # raises RuntimeError instead of WebSocketDisconnect in this case)
                break

            # ── Binary frames: Yjs sync protocol ─────────────────────────
            # Frame layout: first byte is the message type tag, remainder is
            # the Yjs payload. Tag ranges are per-kind so a single byte routes
            # to the right Y.Doc:
            #   0x01 = latex sync_update      0x11 = research sync_update
            #   0x03 = latex sync_step_1      0x13 = research sync_step_1
            # (0x02 / 0x12 are server→client sync_step_2 replies; never
            # received here.)
            if "bytes" in message and message["bytes"] is not None:
                raw_bytes = message["bytes"]
                if not raw_bytes:
                    continue
                tag = raw_bytes[0]
                payload_bytes = raw_bytes[1:]

                # Map tag to (kind, op). Unknown tags fall through and are
                # silently dropped — matches the legacy behaviour.
                if tag in (0x01, 0x03):
                    target_kind = "latex"
                elif tag in (0x11, 0x13):
                    target_kind = "research"
                else:
                    continue

                target_session = sessions_by_kind.get(target_kind)
                if target_session is None:
                    # Client sent a research frame before subscribing.
                    # Skip — the client will retry after subscribe.
                    continue

                # sync_step_1 (state vector → server replies with diff)
                if tag in (0x03, 0x13):
                    print(f"[COLLAB] sync_step_1[{target_kind}] from {user_id[:8]} vec={len(payload_bytes)}B role={user_role}")
                    await target_session.send_sync_step_2(ws, payload_bytes)
                    continue

                # sync_update (apply + broadcast)
                if tag in (0x01, 0x11):
                    # Viewers/commenters cannot write to either doc — same
                    # gate as before, applied per session.
                    if user_role in ("viewer", "commenter"):
                        continue
                    try:
                        target_session.apply_update(payload_bytes)
                    except Exception as e:
                        # Malformed CRDT update — log and drop, don't propagate.
                        print(f"[COLLAB] bad sync_update[{target_kind}] from {user_id[:8]}: {e!r}")
                        continue
                    await target_session.broadcast_update(payload_bytes, exclude_ws=ws)
                    target_session.schedule_snapshot()
                    continue

                continue

            # ── Text frames: existing JSON protocol ──────────────────────
            raw = message.get("text") if isinstance(message, dict) else None
            if raw is None:
                # disconnect or unknown frame
                continue
            data = json.loads(raw)

            msg_type = data.get("type", "")

            # ── Subscribe to an additional collab kind (e.g. research) ───
            # The latex session is created at connect time. Research is
            # opt-in — the client sends this when the user opens the
            # research-notes tab. Idempotent; safe to call repeatedly.
            if msg_type == "subscribe_collab":
                sub_kind = data.get("kind", "latex")
                if sub_kind not in COLLAB_KINDS:
                    continue
                if sub_kind in sessions_by_kind:
                    continue  # already subscribed
                sub_session = await get_or_create_session(project_id, owner_id, kind=sub_kind)
                if len(sub_session.clients) >= MAX_CLIENTS_PER_PROJECT:
                    # Soft-fail; the user can still use the latex session.
                    await ws.send_text(json.dumps({
                        "type": "error",
                        "code": "collab_full",
                        "kind": sub_kind,
                        "message": f"Too many collaborators on the {sub_kind} doc.",
                    }))
                    continue
                sub_client = CollabClient(
                    ws=ws, user_id=user_id, user_name=user_name, user_role=user_role
                )
                sub_session.add_client(sub_client)
                sessions_by_kind[sub_kind] = sub_session
                # Replay existing peers' awareness on this kind so the
                # newcomer sees their cursors immediately. (Presence join is
                # global, already broadcast at connect.)
                for c in sub_session.clients:
                    if c.ws is ws or not c.awareness:
                        continue
                    try:
                        await ws.send_text(json.dumps({
                            "type": "awareness_update",
                            "kind": sub_kind,
                            "user_id": c.user_id,
                            "state": c.awareness,
                        }))
                    except Exception:
                        pass
                continue

            # ── Yjs awareness (cursors / selections / colors) ────────────
            if msg_type == "awareness_update":
                # Even viewers can broadcast their cursor — others see them
                # reading. State is ephemeral (never persisted). `kind`
                # selects which Y.Doc this cursor belongs to; missing field
                # defaults to latex for backward compat.
                state = data.get("state") or {}
                aware_kind = data.get("kind", "latex")
                target = sessions_by_kind.get(aware_kind)
                if target is None:
                    continue
                await target.set_awareness(ws, state)
                continue

            # ── Compile request (broadcast result to all collaborators) ──
            if msg_type == "compile_request":
                if user_role in ("viewer", "commenter"):
                    try:
                        await ws.send_text(json.dumps({
                            "type": "error",
                            "message": "Commenters and viewers cannot compile.",
                        }))
                    except Exception:
                        pass
                    continue
                # file_path selects which file in the latex Y.Map to compile —
                # the triggering client's active editor file. Missing or empty
                # falls back to main.tex on the backend (legacy clients).
                req_file_path = data.get("file_path") or None
                # The triggering client's live editor buffer. Used as the
                # authoritative compile source so the PDF reflects exactly what
                # the user sees, regardless of Yjs sync state. Empty/missing
                # falls back to the server Y.Doc / S3 (legacy clients).
                req_content = data.get("content") or None
                # Hard compile: discard the build cache and redownload from S3
                # first. The client asks for this explicitly ("Recompile from
                # scratch"); absent/false is the normal incremental build.
                req_clean = bool(data.get("clean"))
                # Import lazily to avoid a circular import (compile.py imports
                # from collab_session, which is fine; but compile.py also wants
                # broadcast_to_project from this module).
                from app.routers.compile import run_collab_compile
                asyncio.create_task(
                    run_collab_compile(
                        project_id=project_id,
                        owner_id=owner_id,
                        triggered_by=user_id,
                        triggered_by_name=user_name,
                        file_path=req_file_path,
                        client_content=req_content,
                        clean=req_clean,
                    )
                )
                continue

            # ── Role gate for ALL AI messages ─────────────────────────────
            # Centralized check so a malicious client can't bypass the UI hide
            # and burn the owner's credits by hand-crafting a WS frame. The
            # capabilities() function in entitlements applies the role × mode
            # matrix: viewer/commenter never have AI; commenter only exists in
            # writing mode (degraded to viewer in review/research at invite time).
            # `chat_message` is the writing-mode AI handler; the other two
            # carry their own mode names. We key off project.source (the actual
            # mode of the room) so any future role/mode combos route correctly.
            if msg_type in (
                "chat_message", "review_chat_message", "research_chat_message", "paraphrase_request",
                "answer_from_collection", "stop_research", "answer_now",
            ):
                from app.services.entitlements import capabilities
                project_mode = project.source if project else "writing"
                caps = capabilities(user_role, project_mode)
                if not caps.can_use_ai:
                    await ws.send_text(json.dumps({
                        "type": "error",
                        "code": "role_blocked",
                        "message": "Your role on this project doesn't include AI features.",
                    }))
                    continue

            # ── Review chat message ──────────────────────────────────────
            if msg_type == "review_chat_message":
                await _handle_review_chat(ws, data, user_id)
                continue

            # ── Research chat message ─────────────────────────────────────
            if msg_type == "research_chat_message":
                await _handle_research_chat(ws, data, user_id, project_id, caller_plan)
                continue

            # ── Pause-card "A) Write the analysis": tool-less synthesis over
            #    the existing collection. Distinct from research_chat_message
            #    so it can never spawn a search-capable ReAct loop. ──
            if msg_type == "answer_from_collection":
                await _handle_answer_from_collection(ws, data, user_id, project_id, caller_plan)
                continue

            # ── AI Paraphraser, Mode 1 (on-demand): rephrase a selection. A
            #    dedicated one-shot streaming call — not the agent loop. ──
            if msg_type == "paraphrase_request":
                await _handle_paraphrase_request(ws, data, user_id, project_id, caller_plan)
                continue

            # ── Research status query (used by ResearchChat on mount to
            #    re-surface a ghost run after a page reload — the new WS has
            #    no awareness of a task that's still streaming against the
            #    old socket, so the user would be locked out by the
            #    research_in_progress guard with no visible Stop button.) ──
            if msg_type == "get_research_status":
                # Report EVERY running chat, not just one: the client needs to badge
                # the right tab and must not lock the composer of a quiet chat just
                # because a sibling is mid-run.
                running = [
                    k.split(":", 1)[1] if ":" in k else ""
                    for k, t in _active_research_tasks.items()
                    if (k == project_id or k.startswith(f"{project_id}:")) and t and not t.done()
                ]
                requested_cid = data.get("conversation_id") or ""
                await ws.send_text(json.dumps({
                    "type": "research_status",
                    # Back-compat: pre-conversations clients read this as "is the
                    # project busy". With an id, it answers for THAT chat.
                    "in_progress": bool(requested_cid in running) if requested_cid else bool(running),
                    "running_conversation_ids": [c for c in running if c],
                }))
                continue

            # ── Stop research agent ───────────────────────────────────────
            if msg_type == "stop_research":
                from app.agent.nodes.research_agent import set_cancel_flag, run_key as _rkf
                stop_cid = data.get("conversation_id") or ""
                stop_key = _rkf(project_id, stop_cid)
                set_cancel_flag(stop_key)  # cooperative: tools check this flag and stop themselves
                task = _active_research_tasks.get(stop_key)
                if task and not task.done():
                    task.cancel()            # also cancel outer task
                continue

            # ── Answer Now: stop tool loop, synthesise from current state ─
            if msg_type == "answer_now":
                from app.agent.nodes.research_agent import set_answer_now_flag, run_key as _rkf
                set_answer_now_flag(_rkf(project_id, data.get("conversation_id") or ""))
                # Don't cancel the outer task — the synthesis handler runs inside it.
                continue

            # ── Unified agent: Accept/Reject decision on a pending edit ───
            # Resumes the suspended run via Command(resume=...). The run lives in
            # the checkpoint; `pending_run` is the local handle.
            if msg_type == "edit_decision":
                # Dispatched as a task (see agent_task) so an Accept that
                # resumes a long agent run doesn't block the receive loop.
                async def _run_edit_decision(data: dict = data) -> None:
                    nonlocal pending_run
                    incoming_edit_id = data.get("edit_id")
                    # When the in-memory handle is missing or doesn't match the incoming
                    # edit — e.g. the decision arrived on a freshly reconnected socket whose
                    # pending_run hasn't been rebuilt yet, or the client auto-flushed a
                    # decision it made during a reconnect gap — recover from the durable
                    # checkpoint instead of erroring. The suspended interrupt is the source
                    # of truth; this mirrors the get_chat_status re-surface path. Without
                    # this, a decision sent on a new connection is dropped with a scary
                    # error and the run stays stuck until a full page reload.
                    if pending_run is None or incoming_edit_id != pending_run["edit_id"]:
                        graph = agent_module.agent_graph
                        tid = f"{user_id}_{project_id}"
                        cfg = {"configurable": {"thread_id": tid}}
                        snap = await graph.aget_state(cfg) if graph is not None else None
                        interrupts = getattr(snap, "interrupts", None) if snap else None
                        cp_payload = (getattr(interrupts[0], "value", None) or {}) if interrupts else {}
                        if (
                            interrupts
                            and cp_payload.get("edit_id") == incoming_edit_id
                            and tid not in _cancelled_proposals
                        ):
                            # Rebuild the handle from the checkpoint, then fall through to
                            # the normal resume below. Reservation was already voided on the
                            # prior connection's teardown; the resumed apply is cheap.
                            pending_run = {
                                "config": cfg, "project_id": project_id, "reservation_id": None,
                                "edit_id": cp_payload.get("edit_id"),
                                "file_path": cp_payload.get("file_path"),
                                "auto_accept": False,
                            }
                        elif pending_run is None:
                            await ws.send_text(json.dumps({
                                "type": "error", "code": "no_pending_edit",
                                "message": "No edit is awaiting review.",
                            }))
                            return
                        else:
                            # Stale (multi-tab / double-click / already-resolved).
                            await ws.send_text(json.dumps({
                                "type": "error", "code": "stale_edit",
                                "message": "That edit is no longer pending.",
                            }))
                            return
                    from app.services.usage_tracker import void_reservation
                    decision = data.get("decision", "reject")
                    if decision == "accept_all":
                        pending_run["auto_accept"] = True
                        decision = "accept"
                    graph = agent_module.agent_graph
                    cfg = pending_run["config"]
                    pr_project = pending_run["project_id"]
                    pr_reservation = pending_run.get("reservation_id")
                    resolved_edit_id = pending_run["edit_id"]
                    ws_ctx.set(ws)
                    try:
                        suspended, final_state = await _drive_run(
                            ws, graph,
                            Command(resume={
                                "decision": decision, "edit_id": resolved_edit_id,
                                "feedback": str(data.get("feedback") or "")[:4000],
                            }),
                            cfg, pr_project, auto_accept=pending_run.get("auto_accept", False),
                        )
                    except WebSocketDisconnect:
                        if pr_reservation:
                            await void_reservation(pr_reservation)
                        pending_run = None
                        return
                    except Exception as e:
                        sentry_sdk.capture_exception(e)
                        traceback.print_exc()
                        try:
                            await ws.send_text(json.dumps({
                                "type": "error", "message": "Something went wrong applying the edit.",
                            }))
                        except Exception:
                            pass
                        if pr_reservation:
                            await void_reservation(pr_reservation)
                        pending_run = None
                        return
                    # Tell the client the card's outcome (Y.Doc already converged via
                    # the tool's own broadcast on accept).
                    await ws.send_text(json.dumps({
                        "type": ("edit_applied" if decision != "reject" else "edit_rejected"),
                        "edit_id": resolved_edit_id,
                        "file_path": pending_run.get("file_path"),
                    }))
                    if suspended is not None:
                        pending_run["edit_id"] = suspended.get("edit_id")
                        pending_run["file_path"] = suspended.get("file_path")
                        await _send_edit_review(ws, suspended)
                        return
                    await _finalize_unified(ws, graph, pr_project, user_id, cfg, final_state)
                    if pr_reservation:
                        await void_reservation(pr_reservation)
                    pending_run = None
                    return
                if agent_task is not None and not agent_task.done():
                    await ws.send_text(json.dumps({
                        "type": "error", "code": "agent_busy",
                        "message": "The AI is still working — wait for it to finish first.",
                    }))
                    continue
                agent_task = asyncio.create_task(_run_edit_decision())
                continue

            # ── Unified agent: user pressed Stop — hard-cancel the aborted turn ──
            # Stop closes the socket and reconnects; this fires on the reconnect.
            # We do a full discard: roll the thread back to the end of the last
            # COMPLETED turn and fork a fresh HEAD there. This drops the aborted
            # turn entirely — no model re-run (the old resume-with-reject kept the
            # agent working in the background and blocked compiles), no leftover
            # proposal, and no half-finished node for the next instruction to trip
            # over — while keeping every prior turn, so the next message is a clean,
            # independent turn.
            if msg_type == "cancel_chat":
                tid = f"{user_id}_{project_id}"
                cfg = {"configurable": {"thread_id": tid}}
                graph = agent_module.agent_graph
                # Safety net regardless of the rollback below: suppress any pending
                # card from re-surfacing (get_chat_status) until the next instruction
                # reconciles. Self-clears on that next instruction.
                _cancelled_proposals.add(tid)
                if graph is not None:
                    try:
                        # Roll back to where the previous turn finished: newest-first,
                        # the first checkpoint with next == () and no pending
                        # interrupt. Fork a new HEAD there (empty update = no state
                        # change; re-applying values would duplicate messages via the
                        # add-reducer) so the aborted branch is orphaned and the next
                        # instruction starts clean from the entry node.
                        target = None
                        async for snap in graph.aget_state_history(cfg, limit=25):
                            if not getattr(snap, "interrupts", None) and snap.next == ():
                                target = snap
                                break
                        if target is not None:
                            await graph.aupdate_state(target.config, {})
                    except Exception:
                        # Degrades gracefully: the flag above + the next instruction's
                        # drain still clear any lingering interrupt.
                        traceback.print_exc()
                # Clear the module-level resolved-edits guard for this project. The
                # aborted turn never reached run completion (where clear_resolved
                # normally fires), so without this an edit accepted/rejected in the
                # abandoned turn would leak its edit_id and silently suppress an
                # identical re-proposal in the next turn as "already handled".
                from app.agent.tools.approval import clear_resolved
                clear_resolved(project_id)
                pending_run = None
                await ws.send_text(json.dumps({"type": "chat_status", "in_progress": False}))
                continue

            # ── Unified agent: reconnect status (re-surface a pending card) ──
            if msg_type == "get_chat_status":
                graph = agent_module.agent_graph
                tid = f"{user_id}_{project_id}"
                cfg = {"configurable": {"thread_id": tid}}
                snap = await graph.aget_state(cfg) if graph is not None else None
                interrupts = getattr(snap, "interrupts", None) if snap else None
                # A proposal the user abandoned via Stop still lingers in the
                # checkpoint until their next instruction drains it — don't
                # resurrect its card on an unrelated (e.g. network-drop) reconnect.
                if interrupts and tid not in _cancelled_proposals:
                    payload = getattr(interrupts[0], "value", None) or {}
                    # Reservation was voided on disconnect; the resumed apply is
                    # cheap, so re-attach without a new reservation.
                    pending_run = {
                        "config": cfg, "project_id": project_id, "reservation_id": None,
                        "edit_id": payload.get("edit_id"), "file_path": payload.get("file_path"),
                        "auto_accept": False,
                    }
                    await _send_edit_review(ws, payload)
                else:
                    await ws.send_text(json.dumps({"type": "chat_status", "in_progress": False}))
                continue

            if msg_type != "chat_message":
                continue

            # Run the whole agent turn as a task so the receive loop keeps
            # draining frames (compile_request, awareness, Yjs sync) while the
            # model streams — an inline await here starved compiles for the
            # duration of every AI run. One run at a time per connection.
            if agent_task is not None and not agent_task.done():
                # STEERING: a message typed mid-run is QUEUED, not refused. The
                # loop drains it at its next tool boundary (see
                # compaction.make_pre_model_hook), which is the only safe point
                # to change course — mid-tool would mean interrupting a pending
                # approval or a compile. Refusing here was the "no mid-run
                # steering" gap: the only way to redirect a turn was Stop and
                # retype, and a live run showed a caller waiting forever on a
                # response the server had already refused.
                from app.agent.tools import steering as _steering

                _queued, _reply = _steering.queue(project_id, data.get("content", ""))
                await ws.send_text(json.dumps({
                    "type": "steering_queued" if _queued else "error",
                    "code": None if _queued else "agent_busy",
                    "message": _reply,
                    "pending": _steering.pending(project_id),
                }))
                continue

            async def _run_chat_turn(data: dict = data) -> None:
                nonlocal pending_run, reservation_id
                content = data.get("content", "")
                context = data.get("context", {})

                # `/skills <name>` — sticky skill switch. Persist the selection, strip
                # the command line, and short-circuit if the message was only the command.
                from app.services.skills_catalog import parse_skill_command, apply_skill_command
                _is_cmd, _arg, _rest = parse_skill_command(content)
                if _is_cmd:
                    async with AsyncSessionLocal() as sdb:
                        skill_result = await apply_skill_command(sdb, user_id, _arg)
                    content = _rest
                    if not content and not context.get("attachments"):
                        await ws.send_text(json.dumps({"type": "skill_command", **skill_result}))
                        return

                # Gate the user-selected model to the caller's plan (Sonnet 5 = Pro,
                # mid-tier = Plus+); a disallowed pick is downgraded, not errored.
                model = entitlements.gate_model(caller_plan, data.get("model"))
                raw_collection_refs = data.get("collection_refs") or []

                # Detect @tool shortcuts — anywhere in the message.
                # @scholar is the current label; @google_scholar kept as alias for
                # backward compatibility with already-saved chat history and external links.
                tool_shortcut = None
                if "@scholar" in content or "@google_scholar" in content:
                    tool_shortcut = "scholar"
                    content = content.replace("@google_scholar", "").replace("@scholar", "").strip()

                # Resolve /research/... mentions to paper rows. The client sends only
                # {project_id, paper_id?} — we hydrate so the agent never re-resolves by
                # fuzzy name and ownership is checked once, here.
                collection_refs: list[dict] | None = None
                if not raw_collection_refs and "/research/" in content:
                    # Typed / pasted / half-finished mention — recover it from the text.
                    async with AsyncSessionLocal() as ref_db:
                        raw_collection_refs = await _refs_from_text(content, user_id, ref_db)
                if raw_collection_refs:
                    async with AsyncSessionLocal() as ref_db:
                        collection_refs, ref_err = await _resolve_collection_refs(
                            raw_collection_refs, user_id, ref_db,
                        )
                    if ref_err:
                        await ws.send_text(json.dumps({"type": "error", "message": ref_err}))
                        return

                print(f"\n{'='*60}")
                print(f"[CHAT] User: {user_id[:8]}... | Project: {project_id[:8]}...")
                print(f"[CHAT] Model: {model or 'default'}")
                if tool_shortcut:
                    print(f"[CHAT] Tool shortcut: @{tool_shortcut}")
                print(f"[CHAT] Instruction: {content[:100]}{'...' if len(content) > 100 else ''}")
                if context.get("selected_text"):
                    print(f"[CHAT] Selection: {context['selected_text'][:80]}...")
                if context.get("attachments"):
                    print(f"[CHAT] Attachments: {len(context['attachments'])} ({', '.join(a.get('file_type', '?') for a in context['attachments'])})")
                print(f"{'='*60}")

                # Check quota before running agent. Returns a pending reservation
                # that gates concurrent same-user requests via an advisory lock;
                # the finally below voids it once the real usage rows have landed.
                from app.services.usage_tracker import (
                    check_quota,
                    void_reservation,
                    usage_user_id_ctx,
                    usage_project_id_ctx,
                    usage_billed_user_id_ctx,
                )
                # project_id is the room the WS is bound to. check_quota resolves
                # the project owner and bills credits against THEM, not the caller —
                # so editors invited to A's project consume A's credits.
                allowed, remaining, reason, reservation_id, billed_uid = await check_quota(user_id, project_id=project_id)
                if not allowed:
                    # `code` is the stable, machine-readable trigger the frontend
                    # branches on. `reason` is preserved for telemetry. Self-payable
                    # rejections (no_coupon/exhausted) flow to /billing; owner_not_paid
                    # surfaces as a toast to the collaborator who can't fix it.
                    if reason == "owner_not_paid":
                        code = "owner_no_credits"
                        msg = "Project owner is out of credits — they need to top up. AI is paused for everyone in this project."
                    elif reason == "no_coupon":
                        code = "out_of_credits"
                        msg = "You're out of credits. Redeem a coupon or pick a plan to keep using AI."
                    else:
                        code = "out_of_credits"
                        msg = "You've used all your credits. Top up or enter a new coupon code to continue."
                    await ws.send_text(json.dumps({"type": "error", "code": code, "reason": reason, "message": msg}))
                    return

                # Set context vars for usage tracking in agent nodes. `billed_user_id`
                # flows into TokenUsage rows written by stream_with_tracking.
                usage_user_id_ctx.set(user_id)
                usage_project_id_ctx.set(project_id)
                usage_billed_user_id_ctx.set(billed_uid)

                # Read the project's PRIMARY .tex from S3 (owner's prefix, off the loop).
                # Prefer the caller's open/active file so a renamed entrypoint (e.g.
                # resume.tex) works instead of hardcoding main.tex.
                latex_content, _, primary_path = await aread_primary_document(
                    owner_id, project_id, context.get("active_file_path")
                )
                print(f"[DOC] Loaded {primary_path} ({len(latex_content)} chars)")

                # Autonomous mode is no-human-in-the-loop: it implies auto-apply.
                # `auto_accept` remains as an explicit override for a manual-mode
                # caller that wants the same thing. Plan mode can never auto-apply
                # because it binds no mutating tool at all.
                _edit_mode = data.get("edit_mode") or "manual"
                _auto_apply = (
                    bool(data.get("auto_accept")) or _edit_mode == "autonomous"
                ) and not bool(data.get("plan_mode"))

                # Broadcast ai_thinking to all project members
                await broadcast_to_project(project_id, {
                    "type": "ai_thinking",
                    "user_id": user_id,
                    "user_name": user_name,
                })

                # Resolve the CALLER's active writing-mode skill (account-wide) into an
                # injectable, precedence-wrapped prompt. None → no skill (zero-overhead default).
                from app.services.skills_catalog import resolve_active_skill_prompt
                async with AsyncSessionLocal() as skill_db:
                    active_skill_prompt = await resolve_active_skill_prompt(skill_db, user_id)

                # Build initial state as a partial delta. Persistent memory fields
                # (conversation_summary, turn_count, search_papers, search_queries,
                # venue_preference, search_session_summary) are intentionally OMITTED
                # so LangGraph hydrates them from the PostgresSaver checkpoint via
                # thread_id below. Setting them to None would overwrite the checkpoint
                # because only `messages` has a reducer in AgentState — every other
                # field uses the default LastValue reducer.
                # Turn start is the only boundary EVERY turn crosses. approval's
                # clear_resolved() also resets this, but it only runs when the turn
                # reached editor_agent — a turn routed to answer_question/modify_latex
                # would otherwise leak its spend forward and drain the project's budget.
                # Resumes don't come through here (they use the edit_decision handler),
                # so this stays once-per-turn rather than once-per-approval.
                reset_turn_budget(project_id)

                # Retrieve inside any ingested PDF attachment ONCE, here, against what
                # the user actually asked. Every node then reads passages out of
                # checkpointed state, so the single-shot nodes benefit without needing
                # deep_read bound, and interrupt resumes replay identical prompts.
                prepared_attachments = await prepare_attachments(
                    context.get("attachments"), content, budget_key=project_id,
                )

                initial_state: dict = {
                    # Per-turn inputs (must update each turn)
                    "messages": [HumanMessage(content=content)],
                    "latex_content": latex_content,
                    "user_instruction": content,
                    "selected_text": context.get("selected_text"),
                    "selection_range": context.get("selection_range"),
                    "selection_context": context.get("selection_context"),
                    "comment_line": context.get("comment_line"),
                    "comment_text": context.get("comment_text"),
                    # AI Paraphraser Mode 2 flag (absent/None → disabled bypass).
                    "paraphrase": context.get("paraphrase"),
                    # Writing-mode skill (resolved + precedence-wrapped; None → no skill).
                    "active_skill_prompt": active_skill_prompt,
                    "user_id": owner_id,
                    "project_id": project_id,
                    "model": model,
                    # Edit mode (manual | autonomous) + 3-state reasoning control (on|off|hybrid).
                    "edit_mode": _edit_mode,
                    "plan_mode": bool(data.get("plan_mode")),
                    # Depth: "min" (chat + editing, no literature tools) | "medium"
                    # (abstracts) | "max" (deep_read bound).
                    "effort": data.get("effort") or "medium",
                    "reasoning": data.get("reasoning") or "hybrid",
                    "attachments": prepared_attachments,
                    # Plan gate for generate_figure, resolved here (the node has no DB).
                    "can_generate_images": entitlements.has_feature(caller_plan, "image_generation"),
                    "tool_shortcut": tool_shortcut,
                    "collection_refs": collection_refs,
                    # Per-turn ephemerals — legitimately reset each turn (pipeline outputs)
                    "classification": None,
                    "skeleton": None,
                    "ref_map_summary": None,
                    "ref_health": None,
                    "modified_latex": None,
                    "raw_patches": None,
                    "diff": None,
                    "compilation_result": None,
                    "response_message": None,
                    "response_reasoning": None,
                    "response_previews": None,
                    "retry_count": 0,
                    # Multi-file editing
                    "active_file_path": context.get("active_file_path") or primary_path,
                    "pending_file_edits": None,
                    "created_files": None,
                }

                thread_id = f"{user_id}_{project_id}"
                config = {"configurable": {"thread_id": thread_id}}
                print(f"[THREAD] {thread_id[:20]}...")

                # ── Unified agent path (Claude-Code-style interrupt/resume loop) ──
                if settings.unified_agent:
                    graph = agent_module.agent_graph
                    if graph is None:
                        await ws.send_text(json.dumps({
                            "type": "error",
                            "message": "Agent not initialized yet. Please wait and try again.",
                        }))
                        await void_reservation(reservation_id)
                        return

                    # A new instruction abandons any pending proposal (reject + drain)
                    # so the graph starts from a clean state. This covers BOTH a card
                    # still live on this connection (pending_run) AND a proposal the
                    # user abandoned via Stop that only lingers in the checkpoint
                    # (pending_run is None after the reconnect). Draining here — at the
                    # start of the user's next request — is the right place to pay the
                    # cost, rather than silently re-running the agent on Stop.
                    _cancelled_proposals.discard(thread_id)
                    stale_snap = await graph.aget_state(config)
                    stale_interrupts = getattr(stale_snap, "interrupts", None) if stale_snap else None
                    if pending_run is not None or stale_interrupts:
                        drain_edit_id = (
                            pending_run["edit_id"] if pending_run is not None
                            else (getattr(stale_interrupts[0], "value", None) or {}).get("edit_id")
                        )
                        try:
                            await _drain_reject(_MutedWS(), graph, config, drain_edit_id)
                        except Exception:
                            traceback.print_exc()
                        if pending_run is not None:
                            await ws.send_text(json.dumps({
                                "type": "edit_rejected", "edit_id": pending_run["edit_id"],
                                "file_path": pending_run.get("file_path"),
                            }))
                            if pending_run.get("reservation_id"):
                                await void_reservation(pending_run["reservation_id"])
                        pending_run = None

                    await ws.send_text(json.dumps({"type": "agent_thinking", "content": "Processing..."}))
                    ws_ctx.set(ws)
                    try:
                        suspended, final_state = await _drive_run(
                            ws, graph, initial_state, config, project_id,
                            # AUTONOMOUS = no human in the loop. The mode used to batch
                            # edits but still raise an Accept card for each, which made it
                            # "fewer approvals" rather than autonomous. It now implies
                            # auto-accept: every proposal is applied as it is produced.
                            #
                            # What replaces human review:
                            #   * the Sprint 1 verification loop — every accepted edit
                            #     returns its citation/reference diagnostics, and the
                            #     prompt requires check_references / compile_check before
                            #     the agent may report success;
                            #   * the rewind snapshot — `edit_applied` (broadcast on the
                            #     auto path too) marks the turn, so agent_response still
                            #     saves an undo point to before the turn;
                            #   * the per-turn caps — 4 compiles, image_gen_max_per_turn
                            #     renders — so an unsupervised loop cannot run away on cost.
                            auto_accept=_auto_apply,
                        )
                    except WebSocketDisconnect:
                        await void_reservation(reservation_id)
                        return
                    except Exception as e:
                        sentry_sdk.capture_exception(e)
                        traceback.print_exc()
                        try:
                            await ws.send_text(json.dumps({
                                "type": "error", "message": "Something went wrong. Please try again later.",
                            }))
                        except Exception:
                            pass
                        await void_reservation(reservation_id)
                        return

                    if suspended is not None:
                        # Suspended awaiting Accept/Reject. Release the concurrency
                        # reservation during the (possibly long) human review wait —
                        # token usage is billed separately by the agent on completion,
                        # and holding the gate would block the user's next action.
                        await void_reservation(reservation_id)
                        pending_run = {
                            "config": config, "project_id": project_id,
                            "reservation_id": None,
                            "edit_id": suspended.get("edit_id"),
                            "file_path": suspended.get("file_path"),
                            "auto_accept": _auto_apply,
                        }
                        await _send_edit_review(ws, suspended)
                        return

                    await _finalize_unified(ws, graph, project_id, user_id, config, final_state)
                    await void_reservation(reservation_id)
                    return

                try:
                    graph = agent_module.agent_graph
                    if graph is None:
                        raise RuntimeError("Agent not initialized yet. Please wait and try again.")

                    await ws.send_text(
                        json.dumps({"type": "agent_thinking", "content": "Processing..."})
                    )

                    final_state = None
                    ws_ctx.set(ws)  # Make WebSocket available to tool_agent via contextvars
                    async for event in graph.astream_events(initial_state, config, version="v2"):
                        kind = event.get("event")

                        if kind == "on_chat_model_stream":
                            # Only stream tokens from user-facing nodes. Internal nodes like
                            # parse_instruction emit JSON classifier output that must not leak
                            # into the chat UI.
                            node_name = event.get("metadata", {}).get("langgraph_node", "")
                            USER_FACING_NODES = {"modify_latex", "tool_agent", "analyze_latex", "answer_question", "respond_to_user"}
                            if node_name and node_name not in USER_FACING_NODES:
                                continue

                            chunk = event.get("data", {}).get("chunk")
                            if chunk:
                                # Stream reasoning tokens (DeepSeek V4 Pro)
                                reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content")
                                if reasoning:
                                    try:
                                        await ws.send_text(json.dumps({
                                            "type": "agent_reasoning_delta",
                                            "content": reasoning,
                                        }))
                                    except Exception:
                                        return
                                # Stream content tokens
                                if hasattr(chunk, "content"):
                                    text = extract_chunk_text(chunk.content)
                                    if text:
                                        try:
                                            await ws.send_text(json.dumps({
                                                "type": "agent_message_delta",
                                                "content": text,
                                            }))
                                        except Exception:
                                            return

                        elif kind == "on_chain_start":
                            name = event.get("name", "")
                            if name in ("compile_pdf", "modify_latex", "parse_instruction", "analyze_latex", "answer_question", "tool_agent"):
                                print(f"[STREAM] {time.strftime('%H:%M:%S')} | Node: {name}")
                                try:
                                    await ws.send_text(json.dumps({
                                        "type": "compile_status",
                                        "status": name,
                                    }))
                                except Exception:
                                    return

                        elif kind == "on_chain_end":
                            output = event.get("data", {}).get("output")
                            if isinstance(output, dict) and "response_message" in output:
                                final_state = output
                            elif isinstance(output, dict) and "modified_latex" in output:
                                if final_state is None:
                                    final_state = dict(initial_state)
                                final_state.update(output)
                            # Stream tool_status if the tool agent returned papers
                            if isinstance(output, dict) and output.get("search_papers"):
                                papers = output["search_papers"]
                                print(f"[TOOL] Found {len(papers)} papers")
                                try:
                                    await ws.send_text(json.dumps({
                                        "type": "tool_status",
                                        "tool": "scholar",
                                        "message": f"Found {len(papers)} relevant papers",
                                        "paper_count": len(papers),
                                    }))
                                except Exception:
                                    pass

                    if final_state is None:
                        state_snapshot = await graph.aget_state(config)
                        final_state = dict(state_snapshot.values) if state_snapshot else initial_state

                    print(f"[DONE] {time.strftime('%H:%M:%S')}")

                    # Push the AI's modified text into the live Y.Doc so every
                    # connected editor sees it immediately via the Yjs broadcast.
                    # Without this, the PDF would update (compile_pdf writes to the
                    # local cache) while CodeMirror — bound to Y.Text via yCollab —
                    # stays at the old content until the user reloads the page and
                    # re-hydrates the session from Postgres / S3.
                    #
                    # No-op short-circuit inside replace_text() when the agent
                    # returned the same text (e.g. answer_question, clarifications).
                    modified_latex_out = final_state.get("modified_latex")
                    if modified_latex_out:
                        try:
                            sess = get_session(project_id)
                            if sess is not None:
                                update_bytes = sess.replace_text(modified_latex_out)
                                if update_bytes:
                                    # Broadcast to ALL clients including the one
                                    # that triggered the edit (exclude_ws=None) —
                                    # their local Y.Doc has no record of this
                                    # update because the mutation happened server-
                                    # side, so they need the delta too.
                                    await sess.broadcast_update(update_bytes, exclude_ws=None)
                                    sess.schedule_snapshot()
                                    print(f"[AI-SYNC] Broadcast {len(update_bytes)}B update to {len(sess.clients)} client(s)")
                        except Exception as e:
                            # Don't fail the user's request because of a sync hiccup;
                            # the chat response still arrives and a reload recovers.
                            print(f"[AI-SYNC] replace_text failed: {e!r}")

                    # Apply multi-file edits from file_editor_agent. Each entry in
                    # pending_file_edits is pushed into the Yjs Y.Map so all connected
                    # editors converge immediately — same broadcast pattern as replace_text.
                    # We also capture originals + compute per-file diffs so the frontend
                    # can show a review banner (accept / reject) for each changed file.
                    pending_edits = final_state.get("pending_file_edits") or {}
                    file_edits_diff: list[dict] = []
                    if pending_edits:
                        try:
                            sess = get_session(project_id)
                            if sess is not None:
                                created_files = set(final_state.get("created_files") or [])
                                for fpath, new_content in pending_edits.items():
                                    original = sess.materialize_file_text(fpath)
                                    update_bytes = sess.replace_file_text(fpath, new_content)
                                    if update_bytes:
                                        await sess.broadcast_update(update_bytes, exclude_ws=None)
                                        diff = compute_diff(original, new_content)
                                        file_edits_diff.append({
                                            "file_path": fpath,
                                            "original": original,
                                            "diff": diff,
                                            "is_new": fpath in created_files,
                                        })
                                sess.schedule_snapshot()
                                print(f"[AI-SYNC] Applied file edits to: {list(pending_edits.keys())}")
                        except Exception as e:
                            print(f"[AI-SYNC] replace_file_text failed: {e!r}")

                    # Notify all clients of newly created files so the file tree refreshes.
                    for fpath in (final_state.get("created_files") or []):
                        await broadcast_to_project(project_id, {
                            "type": "file_created",
                            "path": fpath,
                        })

                    response = {
                        "type": "agent_response",
                        "message": final_state.get("response_message", ""),
                        "reasoning": final_state.get("response_reasoning"),
                        "previews": final_state.get("response_previews"),
                        # Only include latex_content when the agent actually modified main.tex
                        # (modified_latex is set). Sending the original latex_content for
                        # non-modifying paths (file_editor_agent, answer_question) causes
                        # the frontend to trigger review mode with the wrong content when
                        # the user has a non-main.tex file open (store.latexContent is
                        # the active file's content, not main.tex).
                        "latex_content": final_state.get("modified_latex"),
                        "diff": final_state.get("diff"),
                        "pdf_url": (final_state.get("compilation_result") or {}).get("pdf_url"),
                        "compilation": final_state.get("compilation_result"),
                        # Per-file diffs for file_editor_agent edits (non-empty only).
                        # Frontend uses this to show a per-file review banner.
                        "file_edits_diff": file_edits_diff if file_edits_diff else None,
                    }

                    try:
                        await ws.send_text(json.dumps(response))
                    except Exception:
                        return

                    # Notify all project members that AI is done
                    await broadcast_to_project(project_id, {
                        "type": "ai_done",
                        "user_id": user_id,
                    })

                    # Run memory summarization in background (doesn't block response).
                    # `asyncio` is already imported at module top — DO NOT re-import
                    # here, or Python will scope it as function-local across the
                    # entire handler and any earlier `asyncio.*` reference raises
                    # UnboundLocalError.
                    from app.agent.nodes.summarize_memory import summarize_memory
                    async def _bg_summarize():
                        try:
                            state_snapshot = await graph.aget_state(config)
                            if state_snapshot and state_snapshot.values:
                                current_state = dict(state_snapshot.values)
                                result = await summarize_memory(current_state)
                                # Persist whatever came back — below the trigger that is
                                # just the incremented turn_count, and dropping it is what
                                # kept the counter pinned at 0 (see _finalize_unified).
                                if result:
                                    await graph.aupdate_state(config, result)
                                    if result.get("conversation_summary"):
                                        print(f"[MEMORY] Background summary saved")
                        except Exception as e:
                            print(f"[MEMORY] Background summarization failed: {e}")
                    asyncio.create_task(_bg_summarize())

                except WebSocketDisconnect:
                    print(f"[WS] Client disconnected during processing")
                    # Partial usage for any LLM call mid-flight has already been
                    # written by node-level finally blocks (graph.py, modify_latex.py).
                    # Void the placeholder reservation so the user isn't held against it.
                    await void_reservation(reservation_id)
                    return
                except Exception as e:
                    sentry_sdk.capture_exception(e)
                    traceback.print_exc()
                    print(f"[ERROR] {e}")
                    try:
                        await ws.send_text(json.dumps({
                            "type": "error",
                            "message": "Something went wrong. Please try again later.",
                        }))
                    except Exception:
                        pass
                    await void_reservation(reservation_id)
                    return
                else:
                    await void_reservation(reservation_id)

            agent_task = asyncio.create_task(_run_chat_turn())
            continue

    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        # The socket is gone — cancel any in-flight agent run dispatched from
        # this connection. Node-level finally blocks persist partial usage;
        # the reservation void below covers the hold.
        if agent_task is not None and not agent_task.done():
            agent_task.cancel()
        from app.services.usage_tracker import void_reservation as _void
        # Safety net: flush the current message's reservation. If an exception in
        # the per-message setup (aread_document / broadcast / aget_state, which
        # run before the inner try blocks) escaped the receive loop, the inline
        # void was skipped and the hold would otherwise leak. void_reservation
        # deletes by id and is idempotent, so re-voiding an already-released hold
        # on the normal path is a harmless no-op.
        try:
            await _void(reservation_id)
        except Exception:
            pass
        # Disconnected with a unified-agent proposal still pending — void its
        # held reservation (the suspended run stays in the checkpoint and can be
        # re-surfaced via get_chat_status on reconnect).
        if pending_run is not None and pending_run.get("reservation_id"):
            try:
                await _void(pending_run["reservation_id"])
            except Exception:
                pass

        _project_rooms[project_id].discard(ws)

        # Collab cleanup: clear this user's awareness from peers, drop from
        # every session they were in (latex always; research only if they
        # subscribed), and schedule eviction on whichever rooms are now
        # empty. Use sessions_by_kind from this connection so we touch only
        # the sessions this WS actually joined.
        # Only broadcast presence_leave if THIS user_id has no other active
        # connections to the LATEX session — that's the canonical room used
        # for presence. A strict-mode double-mount or a second tab keeps
        # the user in presence until their last connection closes.
        user_has_other_sessions = False
        try:
            for sess in sessions_by_kind.values():
                try:
                    await sess.clear_awareness(ws)
                except Exception:
                    pass
                remaining = sess.remove_client(ws)
                if sess.kind == "latex":
                    user_has_other_sessions = any(c.user_id == user_id for c in sess.clients)
                if remaining == 0:
                    schedule_eviction(sess)
        except Exception:
            pass

        # Notify others that user left — only if they truly left.
        if not user_has_other_sessions:
            await broadcast_to_project(project_id, {
                "type": "presence_leave",
                "user_id": user_id,
            })


# ── Review Chat Handler ──────────────────────────────────────────────────────

async def _handle_review_chat(ws: WebSocket, data: dict, user_id: str) -> None:
    """Handle a review_chat_message WebSocket event."""
    from app.models.review import Review, ReviewChatMessage
    from app.review.chat_agent import run_review_chat_stream
    from uuid import uuid4

    review_id = data.get("review_id", "")
    content = data.get("content", "")

    if not review_id or not content:
        await ws.send_text(json.dumps({"type": "error", "message": "Missing review_id or content"}))
        return

    # Quota gate. Without this, an exhausted user could chat with the review AI
    # indefinitely. Review chat bills the caller (no project_id), matching how
    # run_review_chat_stream records its own usage. Reserve a worst-case slice;
    # released in the finally once the real usage rows are written.
    from app.services.usage_tracker import (
        check_quota,
        void_reservation,
        usage_user_id_ctx,
        usage_billed_user_id_ctx,
    )
    allowed, _, reason, reservation_id, billed_uid = await check_quota(user_id)
    if not allowed:
        code = "no_coupon" if reason == "no_coupon" else "out_of_credits"
        msg = (
            "You're out of credits. Redeem a coupon or pick a plan to keep using review chat."
            if reason == "no_coupon"
            else "You've used all your credits. Top up or enter a new coupon code to continue."
        )
        await ws.send_text(json.dumps({"type": "error", "code": code, "reason": reason, "message": msg}))
        return
    usage_user_id_ctx.set(user_id)
    usage_billed_user_id_ctx.set(billed_uid)

    print(f"\n[review-chat] User: {user_id[:8]}... | Review: {review_id[:8]}...")
    print(f"[review-chat] Query: {content[:100]}")

    try:
        # Notify client that we're processing
        await ws.send_text(json.dumps({"type": "review_chat_thinking"}))

        # Retrieval pass over PDF attachments, same as writing chat (ws.py:1111).
        # budget_key=None deliberately: review has no reset_turn_budget hook, so a
        # real key would accumulate spend across turns forever; None still gets
        # the bounded per-call default.
        prepared_attachments = await prepare_attachments(data.get("attachments"), content, budget_key=None)

        # Load review from DB
        async with AsyncSessionLocal() as db:
            review = await db.get(Review, review_id)
            if not review:
                await ws.send_text(json.dumps({"type": "error", "message": "Review not found"}))
                return

            # Load knowledge base
            kb = json.loads(review.knowledge_base_json) if review.knowledge_base_json else {}
            if not kb:
                await ws.send_text(json.dumps({
                    "type": "error",
                    "message": "Knowledge base not built yet. Please wait for the review to complete.",
                }))
                return

            # Build review_data for @mention resolution
            review_data = {
                "findings": json.loads(review.findings_json or "[]"),
                "strengths": json.loads(review.strengths_json or "[]"),
                "benchmarks": json.loads(review.benchmarks_json or "[]"),
            }

            review_summary = kb.get("review_summary", "")

            # Load conversation history
            history_result = await db.execute(
                select(ReviewChatMessage)
                .where(ReviewChatMessage.review_id == review_id)
                .order_by(ReviewChatMessage.created_at.asc())
            )
            history_msgs = history_result.scalars().all()

            from langchain_core.messages import HumanMessage as HM, AIMessage as AM
            history = []
            for m in history_msgs[-16:]:  # last 16 messages = 8 turns
                if m.role == "user":
                    history.append(HM(content=m.content))
                else:
                    history.append(AM(content=m.content))

            # Save user message
            user_msg = ReviewChatMessage(
                id=str(uuid4()),
                review_id=review_id,
                user_id=user_id,
                role="user",
                content=content,
            )
            db.add(user_msg)
            await db.commit()

        # Stream response
        async def on_token(token: str):
            try:
                await ws.send_text(json.dumps({
                    "type": "review_chat_delta",
                    "content": token,
                }))
            except Exception:
                pass

        full_response = await run_review_chat_stream(
            review_id=review_id,
            user_id=user_id,
            user_message=content,
            knowledge_base=kb,
            review_data=review_data,
            review_summary=review_summary,
            history=history,
            on_token=on_token,
            attachments=prepared_attachments,
        )

        # Save assistant response
        async with AsyncSessionLocal() as db:
            assistant_msg = ReviewChatMessage(
                id=str(uuid4()),
                review_id=review_id,
                user_id=user_id,
                role="assistant",
                content=full_response,
            )
            db.add(assistant_msg)
            await db.commit()

        # Send completion event
        await ws.send_text(json.dumps({
            "type": "review_chat_response",
            "content": full_response,
        }))

        print(f"[review-chat] Response: {len(full_response)} chars")

    except Exception as e:
        sentry_sdk.capture_exception(e)
        print(f"[review-chat] Error: {e}")
        traceback.print_exc()
        try:
            await ws.send_text(json.dumps({
                "type": "error",
                "message": "Something went wrong. Please try again later.",
            }))
        except Exception:
            pass
    finally:
        # Release the worst-case hold. Real usage rows are written by
        # run_review_chat_stream; this just removes the reservation.
        await void_reservation(reservation_id)


# ── Research Chat Handler ────────────────────────────────────────────────────

# NOTE: `_handle_paper_chat` lived here until selections became SCOPE rather than
# ROUTE. It answered questions about exactly one paper with a single streamed
# completion and no tools — which is why a figure could never be drawn there, and
# why asking across several papers was impossible. `run_research_agent` now covers
# that case: the selection scopes the collection and its passages are pre-fetched
# into the opening message, so one paper costs roughly what the old path cost.
# Its [Sn] jump-to-page anchors are NOT yet reproduced in the loop (see
# build_answer_sources, still used by the Ask-with-AI endpoint in research.py).


async def _handle_research_chat(ws: WebSocket, data: dict, user_id: str, project_id: str, caller_plan: str = "free") -> None:
    """Handle a research_chat_message WebSocket event."""
    from app.agent.nodes.research_agent import run_research_agent
    from app.services.usage_tracker import (
        check_quota,
        void_reservation,
        usage_user_id_ctx,
        usage_project_id_ctx,
        usage_billed_user_id_ctx,
    )

    content = data.get("content", "")
    # Gate the user-selected model to the caller's plan (Pro-only Sonnet etc.).
    model = entitlements.gate_model(caller_plan, data.get("model"))
    editor_content = data.get("editor_content")
    chat_history_raw = data.get("chat_history")
    try:
        chat_history = json.loads(chat_history_raw) if chat_history_raw else None
    except json.JSONDecodeError:
        chat_history = None

    # Papers the user picked with /papers/ this turn. `paper_ids` is the current
    # field; `paper_id` is the single-paper form older clients send.
    #
    # These used to ROUTE: one paper went to a separate tool-less handler, which is
    # why "explain this paper with a figure" could never draw one and why asking
    # across several papers was impossible. Now they SCOPE instead — every selection
    # runs the normal loop, restricted to the chosen papers, with their passages
    # pre-fetched into the opening message so one paper costs what it used to.
    raw_ids = data.get("paper_ids")
    if not isinstance(raw_ids, list):
        raw_ids = []
    single = data.get("paper_id")
    if single and single not in raw_ids:
        raw_ids = [*raw_ids, single]
    paper_ids = [str(p) for p in raw_ids if p]

    if not content:
        return

    conversation_id = await _resolve_research_conversation(project_id, data.get("conversation_id"), user_id)

    # Retrieval pass over PDF attachments, same as writing chat (ws.py:1111).
    # budget_key=None deliberately: run_research_agent resets its OWN turn budget
    # key (conversation-scoped _rk) after this point, so charging project_id here
    # would poke the writing-mode key instead; None still gets the bounded
    # per-call default.
    prepared_attachments = await prepare_attachments(data.get("attachments"), content, budget_key=None)

    # The caller's active RESEARCH skill (account-wide, independent of the writing
    # pointer). When one resolves, run_research_agent skips the planner meta-prompt
    # and follows the skill's method/output contract instead.
    from app.services.skills_catalog import resolve_active_research_skill
    skill_name = skill_prompt = None
    async with AsyncSessionLocal() as skill_db:
        _resolved_skill = await resolve_active_research_skill(skill_db, user_id)
        if _resolved_skill:
            skill_name, skill_prompt = _resolved_skill

    await _spawn_research_task(
        ws, user_id, project_id,
        runner=lambda: run_research_agent(
            project_id=project_id,
            user_instruction=content,
            model=model,
            editor_content=editor_content,
            chat_history=chat_history,
            # Explicit deep-research mode flag (None if the client doesn't send it,
            # in which case the agent falls back to detecting deep mode by model id).
            deep_research=data.get("deep_research"),
            # Data source: "papers" (default) or "patent" (Google Patents).
            data_source=data.get("data_source"),
            conversation_id=conversation_id,
            # Effort tier: "min" | "medium" | "high" (retired) | "max". "min" is
            # plain chat (no tools); only "max" force-binds deep_read; lower tiers
            # get it when the chat already has an indexed paper (see run_research_agent).
            effort=data.get("effort"),
            # Plan gate for generate_illustration — the agent has no user row.
            can_generate_images=entitlements.has_feature(caller_plan, "image_generation"),
            # /papers/ selection — scopes the run and seeds the opening message.
            paper_ids=paper_ids,
            # Per-message file uploads (retrieval-prepared above) — injected into
            # the prompt on every effort tier, including min.
            attachments=prepared_attachments,
            # Active research skill — replaces the planner meta-prompt (min ignores it).
            skill_prompt=skill_prompt,
            skill_name=skill_name,
        ),
        log_label=f"Query: {content[:100]}",
        conversation_id=conversation_id,
        title_seed=content,
    )


async def _handle_answer_from_collection(ws: WebSocket, data: dict, user_id: str, project_id: str, caller_plan: str = "free") -> None:
    """Handle an `answer_from_collection` WebSocket event — the pause-card
    "A) Write the analysis" button.

    Routes to the tool-less `synthesize_from_collection`, which has NO search
    tools bound and therefore cannot search. This is distinct from
    `research_chat_message`, which would spawn a fresh ReAct loop that can
    search again.
    """
    from app.agent.nodes.research_agent import synthesize_from_collection

    model = entitlements.gate_model(caller_plan, data.get("model"))
    chat_history_raw = data.get("chat_history")
    try:
        chat_history = json.loads(chat_history_raw) if chat_history_raw else None
    except json.JSONDecodeError:
        chat_history = None
    instruction = data.get("content") or "Write the analysis from the papers already in the collection."

    conversation_id = await _resolve_research_conversation(project_id, data.get("conversation_id"), user_id)

    await _spawn_research_task(
        ws, user_id, project_id,
        runner=lambda: synthesize_from_collection(
            project_id=project_id,
            user_instruction=instruction,
            model=model,
            chat_history=chat_history,
            conversation_id=conversation_id,
        ),
        log_label="Answer from collection (tool-less synthesis)",
        conversation_id=conversation_id,
        title_seed=instruction,
    )


async def _handle_paraphrase_request(ws: WebSocket, data: dict, user_id: str, project_id: str, caller_plan: str = "free") -> None:
    """Mode 1 — on-demand paraphrase of a selection. Quota-checked, billed to the
    project owner, streamed back as `paraphrase_delta` → `paraphrase_done`."""
    from app.agent.nodes.paraphrase import paraphrase_stream
    from app.services.usage_tracker import (
        check_quota,
        void_reservation,
        usage_user_id_ctx,
        usage_project_id_ctx,
        usage_billed_user_id_ctx,
    )

    request_id = data.get("request_id") or ""
    text = data.get("text") or ""
    if not text.strip():
        return
    context_text = data.get("context")
    params = data.get("params") or {}
    requested_model = data.get("model")
    model = entitlements.gate_model(caller_plan, requested_model)
    if requested_model and model != requested_model:
        # The user's plan can't select the requested model — gate_model downgraded it
        # (same rule the chat path uses). Log it so the substitution isn't a mystery.
        print(f"[PARAPHRASE] Mode 1 model gated: requested={requested_model} → {model} (plan={caller_plan})")
    print(f"[PARAPHRASE] Mode 1 request_id={request_id} model={model} chars={len(text)}")

    allowed, _, reason, reservation_id, billed_uid = await check_quota(user_id, project_id=project_id)
    if not allowed:
        code = "owner_no_credits" if reason == "owner_not_paid" else "out_of_credits"
        await ws.send_text(json.dumps({
            "type": "paraphrase_error", "request_id": request_id, "code": code,
            "message": "Out of credits — paraphrasing is paused.",
        }))
        return

    usage_user_id_ctx.set(user_id)
    usage_project_id_ctx.set(project_id)
    usage_billed_user_id_ctx.set(billed_uid)

    async def _run():
        try:
            await paraphrase_stream(ws, request_id, text, context_text, params, model)
        except Exception as e:  # safety net — the stream already sends its own error
            sentry_sdk.capture_exception(e)
        finally:
            await void_reservation(reservation_id)

    # Fire-and-forget so the WS read loop stays responsive while tokens stream.
    asyncio.create_task(_run())


async def _resolve_research_conversation(
    project_id: str, conversation_id: str | None, user_id: str
) -> str:
    """Chat id for a research turn, tolerantly.

    Unlike the REST endpoints this never raises: a WS turn arriving with a stale or
    missing conversation id should still produce an answer (in the project's default
    chat) rather than dying mid-socket. Returns "" only if even the default can't be
    resolved, which degrades the run to the old project-wide behaviour.
    """
    from app.services import research_conversations as convs

    try:
        async with AsyncSessionLocal() as db:
            conv = await convs.resolve_conversation(
                db, project_id, conversation_id, created_by=user_id
            )
            return str(conv.id)
    except convs.ConversationNotFound:
        try:
            async with AsyncSessionLocal() as db:
                conv = await convs.get_or_create_default(db, project_id, created_by=user_id)
                return str(conv.id)
        except Exception as e:
            print(f"[research-chat] could not resolve default conversation: {e!r}")
            return ""
    except Exception as e:
        print(f"[research-chat] conversation resolve failed: {e!r}")
        return ""


class _ConvTaggedWS:
    """WebSocket proxy that stamps `conversation_id` onto every JSON frame.

    The research agent emits status through the socket it finds in `ws_ctx`, so
    wrapping once here tags every event a run produces without touching the dozens of
    `send_text` call sites inside the agent. The client uses the tag to drop events for
    chats it isn't displaying — otherwise a background run's tokens would stream into
    whatever chat is on screen.

    Only `send_text` is intercepted; everything else delegates, so this stands in for a
    real WebSocket anywhere the agent uses one.
    """

    __slots__ = ("_ws", "_cid", "_run")

    def __init__(self, ws, conversation_id: str, run: LiveRun | None = None):
        self._ws = ws
        self._cid = conversation_id
        self._run = run

    async def send_text(self, data: str) -> None:
        try:
            payload = json.loads(data)
            if isinstance(payload, dict):
                payload.setdefault("conversation_id", self._cid)
                data = json.dumps(payload)
                if self._run is not None:
                    self._run.record(payload)
        except Exception:
            # Not JSON (shouldn't happen on this path) — forward untouched rather
            # than dropping a frame.
            pass
        await self._ws.send_text(data)

    def __getattr__(self, name):
        return getattr(self._ws, name)


async def _maybe_title_conversation(
    ws, user_id: str, project_id: str, conversation_id: str, user_message: str, answer: str,
) -> None:
    """Give an untitled chat a short LLM-generated name, then tell the client.

    Billed to the same payer as the run (the ctx vars are already set) using the cheap
    `light_model`. Fully best-effort: any failure leaves the chat named "New chat".
    """
    from app.services import research_conversations as convs
    from app.services.usage_tracker import record_usage, usage_billed_user_id_ctx

    try:
        async with AsyncSessionLocal() as db:
            conv = await db.get(ResearchConversation, conversation_id)
            if conv is None or conv.title_generated:
                return
            title, usage = await convs.generate_conversation_title(user_message, answer)
            await convs.set_title(db, conversation_id, title)
        try:
            await record_usage(
                user_id, project_id, "research", "conversation_title",
                settings.light_model, usage.get("input", 0), usage.get("output", 0),
                billed_user_id=usage_billed_user_id_ctx.get(),
            )
        except Exception as bill_err:
            print(f"[research-chat] title usage bill failed: {bill_err}")
        await ws.send_text(json.dumps({
            "type": "research_conversation_titled",
            "conversation_id": conversation_id,
            "title": title,
        }))
    except Exception as e:
        print(f"[research-chat] title generation skipped: {e!r}")


# One start at a time per project: the slot check and the registration are separated by
# awaits (the quota query), so two quick sends could both find the slot free.
_research_start_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


async def _spawn_research_task(ws: WebSocket, user_id: str, project_id: str, runner, **kwargs) -> None:
    lock = _research_start_locks.get(project_id)
    if lock is None:
        lock = _research_start_locks[project_id] = asyncio.Lock()
    async with lock:
        await _start_research_task(ws, user_id, project_id, runner, **kwargs)


async def _start_research_task(
    ws: WebSocket,
    user_id: str,
    project_id: str,
    runner,
    log_label: str = "",
    conversation_id: str = "",
    title_seed: str = "",
) -> None:
    """Shared scaffolding for research background runs (full ReAct loop and
    tool-less synthesis alike): in-flight guard, owner-billed quota reservation,
    usage context vars, a fire-and-forget task that runs `runner()` and emits the
    `research_chat_response`, and reservation release in the finally.

    `runner` is a zero-arg async callable returning {response_message, citations}.

    `conversation_id` scopes EVERYTHING per chat: the in-flight guard (so two chats
    don't share one slot), the cancel flag, the prune, and the conversation_id stamped
    on every event so the client can drop events belonging to a chat it isn't showing.
    `title_seed` is the user's message, used to name an as-yet-untitled chat.
    """
    from app.services.usage_tracker import (
        check_quota,
        void_reservation,
        usage_user_id_ctx,
        usage_project_id_ctx,
        usage_billed_user_id_ctx,
    )

    from app.agent.nodes.research_agent import run_key as _run_key

    rkey = _run_key(project_id, conversation_id)

    # A run that has already delivered its answer is only tidying up (pruning uncited
    # papers). The user sees an unlocked composer, so a quick follow-up is legitimate:
    # wait the moment out rather than reject it. Rejecting it was worse than rude —
    # the client locked itself waiting for a run that had nothing left to send.
    tidying = {
        t for k, t in _active_research_tasks.items()
        if k.startswith(f"{project_id}:") and t and not t.done() and not _awaiting_answer(k)
    }
    if tidying:
        await asyncio.wait(tidying, timeout=30)

    # Reject if a run is already in flight for THIS chat. Without this, two rapid
    # messages spawn parallel agent runs that race on research_papers inserts
    # (deadlock). `task.done()` covers crashed/cancelled prior tasks, so it self-heals.
    existing_task = _active_research_tasks.get(rkey)
    if existing_task and not existing_task.done():
        await ws.send_text(json.dumps({
            "type": "error",
            "code": "research_in_progress",
            "conversation_id": conversation_id or None,
            "busy_conversation_id": conversation_id or None,
            "message": "This chat already has a research run in progress. Stop it first to start a new one.",
        }))
        return

    # Cap concurrent runs per project. Defaults to 1, which reproduces the old
    # one-run-per-project serialization exactly while all the plumbing above is
    # already per-chat — raising the cap later is a config change, not a rewrite.
    live = [k for k, t in _active_research_tasks.items()
            if k.startswith(f"{project_id}:") and t and not t.done()]
    if len(live) >= max(1, settings.research_max_concurrent_runs_per_project):
        busy_title = ""
        try:
            async with AsyncSessionLocal() as _db:
                busy_cid = live[0].split(":", 1)[1]
                busy = await _db.get(ResearchConversation, busy_cid)
                busy_title = busy.title if busy else ""
        except Exception:
            busy_title = ""
        await ws.send_text(json.dumps({
            "type": "error",
            "code": "research_in_progress",
            "conversation_id": conversation_id or None,
            "busy_conversation_id": live[0].split(":", 1)[1],
            "message": (
                f'"{busy_title}" is still running. Stop it first to start another chat.'
                if busy_title else
                "Another chat in this project is still running. Stop it first."
            ),
        }))
        return

    # Quota check — bills the project owner (research project owner pays for
    # invited researchers' AI calls). Holds a worst-case reservation while
    # the agent runs.
    allowed, _, reason, reservation_id, billed_uid = await check_quota(user_id, project_id=project_id)
    if not allowed:
        if reason == "owner_not_paid":
            code = "owner_no_credits"
            msg = "Project owner is out of credits — they need to top up. Research AI is paused."
        elif reason == "no_coupon":
            code = "out_of_credits"
            msg = "You're out of credits. Redeem a coupon or pick a plan to keep using research."
        else:
            code = "out_of_credits"
            msg = "You've used all your credits. Top up or enter a new coupon code to continue."
        await ws.send_text(json.dumps({"type": "error", "code": code, "reason": reason, "message": msg}))
        return

    print(f"\n[research-chat] User: {user_id[:8]}... | Project: {project_id[:8]}...")
    if log_label:
        print(f"[research-chat] {log_label}")

    await ws.send_text(json.dumps({"type": "agent_thinking", "content": "Researching..."}))

    # Set context vars for usage tracking. Python's Context inheritance copies these
    # into any task created with asyncio.create_task below, so the agent sees them.
    usage_user_id_ctx.set(user_id)
    usage_project_id_ctx.set(project_id)
    usage_billed_user_id_ctx.set(billed_uid)
    # Stamp conversation_id on EVERY frame this run emits. One wrapper covers
    # agent_thinking / tool_status / agent_message_delta / research_chat_response /
    # research_paused / research_stopped / error, because the agent's _send_status
    # reads the socket back out of ws_ctx. Without it, a background chat's tokens
    # would stream into whichever chat the user is currently looking at.
    run = _research_runs[rkey] = LiveRun(user_id)
    tagged_ws = _ConvTaggedWS(ws, conversation_id, run) if conversation_id else ws
    ws_ctx.set(tagged_ws)
    ws = tagged_ws

    # Fire-and-forget: run the agent in a background task and return immediately.
    # If we awaited here, the WebSocket main loop would be blocked for the entire
    # duration of the agent run (often 30-90s) — meaning a stop_research message
    # from the client could not be read until the agent finished. The task itself
    # owns sending the final response over the same socket.
    async def _run_and_respond():
        from app.agent.nodes.research_agent import clear_cancel_flag, prune_uncited_papers
        from app.services.research_transcript import record_answer
        try:
            result = await runner()
            # A paused run already delivered its card via a `research_paused` event;
            # echoing response_message here too is what showed the pause card TWICE.
            if result.get("paused"):
                print("[research-chat] paused — card already sent, skipping echo")
                await record_answer(project_id, conversation_id, title_seed, result)
                return
            # Saved BEFORE it is announced: a client that misses the event is told
            # "answered" on reconnect and goes straight to the transcript.
            mid = await record_answer(project_id, conversation_id, title_seed, result)
            await ws.send_text(json.dumps({
                "type": "research_chat_response",
                "message": result.get("response_message", ""),
                "message_id": mid,
                # number→paper_id map so the client resolves [n] citations to the
                # exact paper instead of fuzzy-matching author+year.
                "citations": result.get("citations", []),
                # [{path, caption}] for illustrations drawn this run. The answer's
                # markdown references them as `figure:<path>`; the client resolves
                # each through an authenticated blob fetch.
                "images": result.get("images", []),
                # [Sn] passage anchors, each with its own paper_id so a click opens
                # the right PDF at the right page.
                "sources": result.get("sources", []),
            }))
            print(f"[research-chat] Response: {len(result.get('response_message', ''))} chars")
            # Background prune AFTER the answer is sent — zero added latency. Drops
            # this run's uncited papers (protected ones survive); only on a real
            # answer (the pause-card return omits "prune").
            if result.get("prune"):
                pruned = await prune_uncited_papers(
                    project_id, result.get("response_message", ""), conversation_id or None
                )
                if pruned:
                    # SAY SO. The library refetches and the papers the answer did
                    # not cite vanish from it — which, unannounced, reads as the
                    # collection losing papers on its own. Reported as exactly
                    # that: "papers show and then disappear". The removal is
                    # intended (uncited finds from THIS run, protected papers
                    # exempt), so the fix is to make it a visible action rather
                    # than to stop doing it.
                    await ws.send_text(json.dumps({
                        "type": "tool_status",
                        "step": "Collection",
                        "message": (
                            f"Removed {pruned} paper{'s' if pruned != 1 else ''} this "
                            "search found but the answer didn't cite"
                        ),
                        "color": "var(--ink-3)",
                    }))
                    await ws.send_text(json.dumps({"type": "research_papers_updated"}))
                # Name the chat from its first exchange. After the answer, so it adds no
                # latency, and inside the existing reservation so there's no second
                # quota check. Never fatal — an unnamed chat is cosmetic.
                # Its own task: it is an LLM call, and awaiting it here kept the chat's
                # run slot occupied for seconds after the user already had the answer.
                if conversation_id and title_seed:
                    title_task = asyncio.create_task(_maybe_title_conversation(
                        ws, user_id, project_id, conversation_id, title_seed,
                        result.get("response_message", ""),
                    ))
                    _background_tasks.add(title_task)
                    title_task.add_done_callback(_background_tasks.discard)
        except asyncio.CancelledError:
            try:
                await ws.send_text(json.dumps({"type": "research_stopped", "message": "Research stopped."}))
            except Exception:
                pass
        except Exception as e:
            sentry_sdk.capture_exception(e)
            print(f"[research-chat] Error: {e}")
            traceback.print_exc()
            try:
                await ws.send_text(json.dumps({"type": "error", "message": "Something went wrong. Please try again later."}))
            except Exception:
                pass
        finally:
            run.finish("failed")  # no-op if it already ended properly
            if _active_research_tasks.get(rkey) is asyncio.current_task():
                _active_research_tasks.pop(rkey, None)
            clear_cancel_flag(rkey)
            # Release the reservation. Real usage rows (including partial bills
            # from the agent's own CancelledError handler) are already written
            # by the agent itself.
            await void_reservation(reservation_id)

    task = asyncio.create_task(_run_and_respond())
    _active_research_tasks[rkey] = task
