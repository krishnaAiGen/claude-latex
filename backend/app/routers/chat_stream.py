"""HTTP + SSE transport for writing-mode AI chat (hybrid migration, Phase 2).

The agent run is DECOUPLED from the connection:
  • POST /chat/run      starts the run as a background task keyed by thread_id.
  • GET  /chat/stream   is a long-lived SSE viewport onto that run.
  • POST /chat/decision drives the human-in-the-loop Accept/Reject (resume).
  • POST /chat/stop      cancels the turn.

A dropped/reopened stream loses nothing: the run lives in the LangGraph checkpoint
(keyed by thread_id), and /chat/stream replays the pending interrupt on connect.

REUSE, not reimplementation: the WS driver functions in ws.py (_drive_run,
_finalize_unified, _send_edit_review) only ever call `ws.send_text(json)`. We pass
them a `_PublisherWS` shim whose send_text publishes to an in-process broker, so the
exact same tested logic drives SSE. The WebSocket chat path in ws.py is left
completely untouched — `settings.chat_sse` selects which transport the frontend uses,
so the WS path remains the rollback.

Single-worker broker: events fan out through an in-process asyncio registry keyed by
thread_id. To scale across uvicorn workers, swap _publish/_subscribe for Redis pub/sub
on channel `chat:{thread_id}` (the collab Y.Doc backplane is the related follow-up).
"""
from __future__ import annotations

import asyncio
import json
import traceback

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.messages import HumanMessage, AIMessage
from langgraph.types import Command
from pydantic import BaseModel
from sqlalchemy import select

import app.agent.graph as agent_module
from app.config import settings
from app.db import AsyncSessionLocal
from app.middleware.auth import get_current_user
from app.models.user import Project, User, ChatMessage
from app.models.chat_conversation import Chat
from app.routers.ws import (
    _MutedWS,
    _REVIEW_FIELDS,
    _active_research_tasks,
    _cancelled_proposals,
    _drain_reject,
    _drive_run,
    _finalize_unified,
    _handle_research_chat,
    _handle_review_chat,
    _resolve_collection_refs,
    _send_edit_review,
    broadcast_to_project,
    ws_ctx,
)
from app.services import entitlements
from app.services.collaboration import get_member_role
from app.services.document_store import aread_document
from app.services.entitlements import capabilities
from app.services.usage_tracker import (
    check_quota,
    usage_billed_user_id_ctx,
    usage_project_id_ctx,
    usage_user_id_ctx,
    void_reservation,
)

router = APIRouter()


# ── In-process event broker (single worker). Keyed by thread_id. ──────────────
_subscribers: dict[str, set[asyncio.Queue]] = {}
# One active run-segment task per thread (initial run or a resume).
_run_tasks: dict[str, asyncio.Task] = {}


def _subscribe(thread_id: str) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers.setdefault(thread_id, set()).add(q)
    return q


def _unsubscribe(thread_id: str, q: asyncio.Queue) -> None:
    subs = _subscribers.get(thread_id)
    if subs is not None:
        subs.discard(q)
        if not subs:
            _subscribers.pop(thread_id, None)


def _publish(thread_id: str, event: dict) -> None:
    for q in list(_subscribers.get(thread_id, ())):
        try:
            q.put_nowait(event)
        except Exception:
            pass


class _PublisherWS:
    """Quacks like the WebSocket the agent driver expects, but every `send_text`
    publishes to the in-process broker for this thread. This is what lets us reuse
    ws.py's _drive_run / _finalize_unified / _send_edit_review verbatim for SSE."""

    def __init__(self, thread_id: str):
        self.thread_id = thread_id

    async def send_text(self, text: str) -> None:
        try:
            event = json.loads(text)
        except Exception:
            return
        _publish(self.thread_id, event)

    async def send_bytes(self, _data: bytes) -> None:  # pragma: no cover - chat never sends binary
        return None


# ── Run-segment driver (reuses the WS driver through the shim) ────────────────


async def _run_segment(
    thread_id: str,
    project_id: str,
    user_id: str,
    billed_uid: str | None,
    reservation_id: str | None,
    stream_input,
    config: dict,
) -> None:
    """Drive ONE graph segment — an initial run or a resume — to its next stop
    (completion or an interrupt), publishing events to the broker. Mirrors the
    ws.py chat handler's drive→(suspend | finalize), but transport-decoupled and
    surviving a dropped client. Runs as its own task so its ContextVars (ws_ctx
    shim + usage attribution) are isolated to this segment."""
    shim = _PublisherWS(thread_id)
    ws_ctx.set(shim)
    usage_user_id_ctx.set(user_id)
    usage_project_id_ctx.set(project_id)
    usage_billed_user_id_ctx.set(billed_uid)
    graph = agent_module.agent_graph
    try:
        suspended, final_state = await _drive_run(shim, graph, stream_input, config, project_id)
        if suspended is not None:
            # Park awaiting Accept/Reject — surface the card and release the
            # concurrency reservation during the (possibly long) human review.
            # The resume is cheap and billed separately. Mirrors ws.py.
            await _send_edit_review(shim, suspended)
            if reservation_id:
                await void_reservation(reservation_id)
        else:
            await _finalize_unified(shim, graph, project_id, user_id, config, final_state)
            if reservation_id:
                await void_reservation(reservation_id)
    except Exception:
        traceback.print_exc()
        _publish(thread_id, {"type": "error", "message": "Something went wrong. Please try again later."})
        if reservation_id:
            await void_reservation(reservation_id)
    finally:
        _run_tasks.pop(thread_id, None)


# ── Request bodies ────────────────────────────────────────────────────────────


class ChatRunBody(BaseModel):
    content: str
    context: dict = {}
    model: str | None = None
    collection_refs: list[dict] | None = None
    chat_id: str | None = None


class ChatDecisionBody(BaseModel):
    edit_id: str
    decision: str = "reject"  # "accept" | "reject" | "accept_all"
    chat_id: str | None = None


def _thread_id(user_id: str, project_id: str, chat_id: str | None) -> str:
    """LangGraph checkpoint / SSE-channel key. Multi-chat namespaces the thread
    by chat so each conversation has an independent run + checkpoint. Omitting
    chat_id yields the legacy 2-part key (the single default chat / WS path)."""
    return f"{user_id}_{project_id}_{chat_id}" if chat_id else f"{user_id}_{project_id}"


async def _seed_history(chat_id: str, content: str) -> list | None:
    """For a fresh thread (forked/new chat with an empty checkpoint), rebuild the
    conversation from the chat's persisted messages so the agent has context.
    Returns the LangGraph `messages` list (prior turns + the current human turn),
    or None when there's nothing to seed."""
    try:
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(ChatMessage)
                    .where(ChatMessage.chat_id == chat_id)
                    .order_by(ChatMessage.created_at.asc())
                )
            ).scalars().all()
    except Exception:
        return None
    prior = list(rows)
    # The frontend persists the current user turn before calling /run, so the
    # last row is usually the message we're about to process — drop it to avoid
    # duplicating the current HumanMessage below.
    if prior and prior[-1].role == "user" and (prior[-1].content or "").strip() == (content or "").strip():
        prior = prior[:-1]
    if not prior:
        return None
    seeded = [
        HumanMessage(content=m.content) if m.role == "user" else AIMessage(content=m.content)
        for m in prior
    ]
    seeded.append(HumanMessage(content=content))
    return seeded


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post("/projects/{project_id}/chat/run")
async def chat_run(project_id: str, body: ChatRunBody, user: dict = Depends(get_current_user)):
    """Start (or restart) the writing-mode agent run for this thread. Validates
    role/quota/model exactly like the WS chat handler, then spawns the decoupled
    run-segment task. Returns {thread_id}; the client watches /chat/stream."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)

    user_id = str(user["id"])
    content = (body.content or "").strip()
    context = body.context or {}
    if not content and not context.get("attachments"):
        return JSONResponse({"type": "error", "message": "Empty message."}, status_code=400)

    # Resolve owner / mode / role / plan (single query block).
    async with AsyncSessionLocal() as db:
        proj = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
        if proj is None:
            return JSONResponse({"detail": "Project not found"}, status_code=404)
        owner_id = str(proj.user_id)
        project_mode = proj.source or "writing"
        role = await get_member_role(db, project_id, user_id) or "viewer"
        urow = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        user_name = (urow.name or urow.email or user_id) if urow else user_id
        caller_plan = urow.plan if urow else "free"

    # Role × mode gate (same matrix as the WS handler).
    caps = capabilities(role, project_mode)
    if not caps.can_use_ai:
        return JSONResponse(
            {"type": "error", "code": "role_blocked",
             "message": "Your role on this project doesn't include AI features."},
            status_code=403,
        )

    # @scholar shortcut — strip the token, force the scholar tool.
    tool_shortcut = None
    if "@scholar" in content or "@google_scholar" in content:
        tool_shortcut = "scholar"
        content = content.replace("@google_scholar", "").replace("@scholar", "").strip()

    model = entitlements.gate_model(caller_plan, body.model)

    # The chat may be permanently scoped to a paper collection (started via
    # "new chat with collection"); fall back to that when the turn didn't carry
    # explicit refs, so the whole conversation stays closed-corpus.
    raw_refs = body.collection_refs
    if not raw_refs and body.chat_id:
        async with AsyncSessionLocal() as cdb:
            chat_row = await cdb.get(Chat, body.chat_id)
            if chat_row is not None and chat_row.collection_refs:
                raw_refs = chat_row.collection_refs

    # Resolve /research/... mentions to a closed corpus (ownership-checked).
    collection_refs = None
    if raw_refs:
        async with AsyncSessionLocal() as ref_db:
            collection_refs, ref_err = await _resolve_collection_refs(raw_refs, user_id, ref_db)
        if ref_err:
            return JSONResponse({"type": "error", "message": ref_err}, status_code=400)

    # Quota — bills the project OWNER (editors spend the owner's credits).
    allowed, _remaining, reason, reservation_id, billed_uid = await check_quota(user_id, project_id=project_id)
    if not allowed:
        if reason == "owner_not_paid":
            code, msg = "owner_no_credits", (
                "Project owner is out of credits — they need to top up. AI is paused for everyone in this project."
            )
        elif reason == "no_coupon":
            code, msg = "out_of_credits", "You're out of credits. Redeem a coupon or pick a plan to keep using AI."
        else:
            code, msg = "out_of_credits", "You've used all your credits. Top up or enter a new coupon code to continue."
        return JSONResponse({"type": "error", "code": code, "reason": reason, "message": msg}, status_code=402)

    thread_id = _thread_id(user_id, project_id, body.chat_id)
    config = {"configurable": {"thread_id": thread_id}}

    # A new instruction abandons any pending proposal still parked in the
    # checkpoint (drain-reject, silent) so the run starts clean. Mirrors ws.py.
    _cancelled_proposals.discard(thread_id)
    graph = agent_module.agent_graph
    checkpoint_empty = True
    try:
        stale = await graph.aget_state(config) if graph is not None else None
        stale_interrupts = getattr(stale, "interrupts", None) if stale else None
        stale_msgs = (getattr(stale, "values", None) or {}).get("messages") if stale else None
        checkpoint_empty = not stale_msgs
        if stale_interrupts:
            drain_edit_id = (getattr(stale_interrupts[0], "value", None) or {}).get("edit_id")
            await _drain_reject(_MutedWS(), graph, config, drain_edit_id)
    except Exception:
        traceback.print_exc()

    latex_content, _ = await aread_document(owner_id, project_id)
    await broadcast_to_project(project_id, {"type": "ai_thinking", "user_id": user_id, "user_name": user_name})

    # Seed history on a fresh thread (e.g. a forked chat) so the agent remembers
    # the copied conversation; otherwise just send the current human turn and let
    # LangGraph hydrate prior turns from the checkpoint.
    seeded_messages = None
    if checkpoint_empty and body.chat_id:
        seeded_messages = await _seed_history(body.chat_id, content)

    # Same initial_state shape as the WS handler (ws.py). Persistent memory fields
    # are omitted so LangGraph hydrates them from the checkpoint via thread_id.
    initial_state: dict = {
        "messages": seeded_messages or [HumanMessage(content=content)],
        "latex_content": latex_content,
        "user_instruction": content,
        "selected_text": context.get("selected_text"),
        "selection_range": context.get("selection_range"),
        "selection_context": context.get("selection_context"),
        "comment_line": context.get("comment_line"),
        "comment_text": context.get("comment_text"),
        "user_id": owner_id,
        "project_id": project_id,
        "model": model,
        "attachments": context.get("attachments") or None,
        "tool_shortcut": tool_shortcut,
        "collection_refs": collection_refs,
        "classification": None,
        "skeleton": None,
        "ref_map_summary": None,
        "modified_latex": None,
        "raw_patches": None,
        "diff": None,
        "compilation_result": None,
        "response_message": None,
        "retry_count": 0,
        "active_file_path": context.get("active_file_path"),
        "pending_file_edits": None,
        "created_files": None,
    }

    # Cancel any previous in-flight segment for this thread before starting fresh.
    prev = _run_tasks.get(thread_id)
    if prev is not None and not prev.done():
        prev.cancel()

    task = asyncio.create_task(
        _run_segment(thread_id, project_id, user_id, billed_uid, reservation_id, initial_state, config)
    )
    _run_tasks[thread_id] = task
    return {"thread_id": thread_id}


@router.post("/projects/{project_id}/chat/decision")
async def chat_decision(project_id: str, body: ChatDecisionBody, user: dict = Depends(get_current_user)):
    """Accept / Reject a pending edit proposal — resumes the checkpointed run as a
    fresh segment. Idempotent-ish: if no interrupt is pending, returns no_pending."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)

    user_id = str(user["id"])
    thread_id = _thread_id(user_id, project_id, body.chat_id)
    config = {"configurable": {"thread_id": thread_id}}
    graph = agent_module.agent_graph
    if graph is None:
        return JSONResponse({"type": "error", "message": "Agent not ready."}, status_code=503)

    # Validate against the checkpoint — the interrupt is the source of truth, so a
    # decision works even if it lands on a different worker / after a reconnect.
    snap = await graph.aget_state(config)
    interrupts = getattr(snap, "interrupts", None) if snap else None
    cp_payload = (getattr(interrupts[0], "value", None) or {}) if interrupts else {}
    if not interrupts:
        return JSONResponse({"type": "error", "code": "no_pending_edit",
                             "message": "No edit is awaiting review."}, status_code=409)
    if cp_payload.get("edit_id") != body.edit_id:
        return JSONResponse({"type": "error", "code": "stale_edit",
                             "message": "That edit is no longer pending."}, status_code=409)

    decision = body.decision
    if decision == "accept_all":
        decision = "accept"  # auto-accept of subsequent edits is a frontend concern for SSE v1

    resume = Command(resume={"decision": decision, "edit_id": body.edit_id})
    # Resume billed separately; no new reservation for the (cheap) apply — mirrors ws.py.
    task = asyncio.create_task(
        _run_segment(thread_id, project_id, user_id, None, None, resume, config)
    )
    _run_tasks[thread_id] = task
    return {"ok": True, "decision": decision, "edit_id": body.edit_id}


@router.post("/projects/{project_id}/chat/stop")
async def chat_stop(project_id: str, chat_id: str | None = None, user: dict = Depends(get_current_user)):
    """Hard-cancel the current turn: cancel the running segment and roll the thread
    back to the last completed checkpoint (same discard logic as ws.py cancel_chat)."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)

    user_id = str(user["id"])
    thread_id = _thread_id(user_id, project_id, chat_id)
    config = {"configurable": {"thread_id": thread_id}}

    task = _run_tasks.pop(thread_id, None)
    if task is not None and not task.done():
        task.cancel()

    _cancelled_proposals.add(thread_id)
    graph = agent_module.agent_graph
    if graph is not None:
        try:
            target = None
            async for snap in graph.aget_state_history(config, limit=25):
                if not getattr(snap, "interrupts", None) and snap.next == ():
                    target = snap
                    break
            if target is not None:
                await graph.aupdate_state(target.config, {})
        except Exception:
            traceback.print_exc()
    _publish(thread_id, {"type": "chat_status", "in_progress": False})
    return {"ok": True}


@router.get("/projects/{project_id}/chat/stream")
async def chat_stream(
    project_id: str,
    request: Request,
    kind: str = "writing",
    chat_id: str | None = None,
    user: dict = Depends(get_current_user),
):
    """Long-lived SSE viewport onto a project's chat thread for one mode
    (`kind` = writing | research | review). On connect, replays current state
    (writing: a pending edit proposal from the checkpoint; research: whether a run
    is still in flight), then tails live events from the broker. Survives run
    segments and client reconnects — the run lives server-side."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)

    user_id = str(user["id"])
    thread_id = _thread_id(user_id, project_id, chat_id)
    channel = thread_id if kind == "writing" else f"{kind}:{thread_id}"
    config = {"configurable": {"thread_id": thread_id}}

    async def gen():
        q = _subscribe(channel)
        try:
            # Per-kind reconnect replay so a (re)connecting client recovers in-flight
            # state instead of a blank screen.
            if kind == "writing":
                graph = agent_module.agent_graph
                if graph is not None:
                    try:
                        snap = await graph.aget_state(config)
                        interrupts = getattr(snap, "interrupts", None) if snap else None
                        if interrupts and thread_id not in _cancelled_proposals:
                            payload = getattr(interrupts[0], "value", None) or {}
                            review = {"type": "edit_review"}
                            for k in _REVIEW_FIELDS:
                                review[k] = payload.get(k)
                            yield f"data: {json.dumps(review)}\n\n"
                    except Exception:
                        traceback.print_exc()
            elif kind == "research":
                # Re-surface a still-running research task (ghost-run recovery).
                task = _active_research_tasks.get(project_id)
                if task is not None and not task.done():
                    yield f"data: {json.dumps({'type': 'research_status', 'in_progress': True})}\n\n"

            # Tell the client the stream is live (lets it safely POST a run).
            yield f"data: {json.dumps({'type': 'stream_ready'})}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    # SSE comment heartbeat — keeps proxies from idle-closing the stream.
                    yield ": keepalive\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            _unsubscribe(channel, q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # disable nginx buffering so events flush immediately
        },
    )


# ── Research chat (kind="research") ───────────────────────────────────────────
# Reuses _handle_research_chat through the publisher shim. That handler already
# runs the agent in its own background task (and uses ws_ctx for tool steps), so
# the run is decoupled from the connection just like the WS path — we only swap
# the transport. Events fan out on channel `research:{thread_id}`.


class ResearchRunBody(BaseModel):
    content: str = ""
    model: str | None = None
    editor_content: str | None = None
    paper_id: str | None = None
    chat_history: str | None = None  # JSON string, matching the WS payload
    chat_id: str | None = None


@router.post("/projects/{project_id}/research/chat/run")
async def research_chat_run(project_id: str, body: ResearchRunBody, user: dict = Depends(get_current_user)):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    user_id = str(user["id"])
    async with AsyncSessionLocal() as db:
        urow = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    caller_plan = urow.plan if urow else "free"

    shim = _PublisherWS(f"research:{_thread_id(user_id, project_id, body.chat_id)}")
    data = {
        "content": body.content,
        "model": body.model,
        "editor_content": body.editor_content,
        "paper_id": body.paper_id,
        "chat_history": body.chat_history,
    }
    # _handle_research_chat spawns its own task and returns promptly; the shim
    # carries every event (agent_thinking, tool_status, research_chat_response,
    # research_stopped, error) to the research channel → SSE.
    await _handle_research_chat(shim, data, user_id, project_id, caller_plan)
    return {"ok": True}


@router.post("/projects/{project_id}/research/chat/stop")
async def research_chat_stop(project_id: str, user: dict = Depends(get_current_user)):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    from app.agent.nodes.research_agent import set_cancel_flag

    set_cancel_flag(project_id)  # cooperative — tools check this and stop themselves
    task = _active_research_tasks.get(project_id)
    if task is not None and not task.done():
        task.cancel()
    return {"ok": True}


@router.post("/projects/{project_id}/research/chat/answer_now")
async def research_chat_answer_now(project_id: str, user: dict = Depends(get_current_user)):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    from app.agent.nodes.research_agent import set_answer_now_flag

    set_answer_now_flag(project_id)
    return {"ok": True}


# ── Review chat (kind="review") ───────────────────────────────────────────────
# _handle_review_chat streams inline (no internal task), so we run it as a task
# here and let the shim fan its events out on channel `review:{thread_id}`.


class ReviewRunBody(BaseModel):
    review_id: str
    content: str
    session_id: str | None = None


@router.post("/projects/{project_id}/review/chat/run")
async def review_chat_run(project_id: str, body: ReviewRunBody, user: dict = Depends(get_current_user)):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    user_id = str(user["id"])
    channel = f"review:{_thread_id(user_id, project_id, body.session_id)}"
    shim = _PublisherWS(channel)
    data = {"review_id": body.review_id, "content": body.content, "session_id": body.session_id}

    async def _task():
        ws_ctx.set(shim)
        try:
            await _handle_review_chat(shim, data, user_id)
        except Exception:
            traceback.print_exc()
            _publish(channel, {"type": "error", "message": "Something went wrong."})

    asyncio.create_task(_task())
    return {"ok": True}
