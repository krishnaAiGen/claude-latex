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

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy import select

import app.agent.graph as agent_module
from app.config import settings
from app.db import AsyncSessionLocal
from app.middleware.auth import get_current_user
from app.models.user import ChatMessage, Project, User
from app.routers.ws import (
    _REVIEW_FIELDS,
    _active_research_tasks,
    research_run_status,
    _cancelled_proposals,
    _drive_run,
    _finalize_unified,
    _handle_answer_from_collection,
    _handle_research_chat,
    _handle_review_chat,
    _refs_from_text,
    _resolve_collection_refs,
    _send_edit_review,
    broadcast_to_project,
    ws_ctx,
)
from app.agent.attachments import prepare_attachments
from app.services import entitlements
from app.services.deep_read import reset_turn_budget
from app.services.collaboration import get_member_role
from app.services.document_store import aread_primary_document
from app.services.entitlements import capabilities
from app.services.llm_errors import error_text
from app.services.run_state import LiveRun, RunStalled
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
# What the current segment has emitted, for clients that connect mid-run.
_live_runs: dict[str, LiveRun] = {}


def _is_running(thread_id: str) -> bool:
    """A segment is live AND hasn't delivered its ending yet. The task outlives its
    terminal event by a few awaits; a client connecting in that gap missed the ending
    and must be told the run is over, not to keep waiting for it."""
    task = _run_tasks.get(thread_id)
    live = _live_runs.get(thread_id)
    return bool(task and not task.done() and (live is None or live.ended is None))


async def _cancel_segment(thread_id: str) -> None:
    """Cancel the thread's segment and wait for it to let go. Without the wait the old
    segment is still writing checkpoints while the next one (or a rollback) starts on
    the same thread."""
    task = _run_tasks.get(thread_id)
    if task is None or task.done():
        return
    task.cancel()
    await asyncio.wait({task}, timeout=10)


def _start_segment(thread_id: str, coro) -> None:
    _live_runs[thread_id] = LiveRun()
    _run_tasks[thread_id] = asyncio.create_task(coro)


async def _ai_access_error(project_id: str, user_id: str) -> JSONResponse | None:
    """The response to send if this user may not use AI on this project, else None.
    Checked on every call: a role can be removed while a run or an edit card is open."""
    async with AsyncSessionLocal() as db:
        proj = (await db.execute(select(Project).where(Project.id == project_id))).scalar_one_or_none()
        if proj is None:
            return JSONResponse({"detail": "Project not found"}, status_code=404)
        role = await get_member_role(db, project_id, user_id) or "viewer"
    if capabilities(role, proj.source or "writing").can_use_ai:
        return None
    return JSONResponse(
        {"type": "error", "code": "role_blocked",
         "message": "Your role on this project doesn't include AI features."},
        status_code=403,
    )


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
        live = _live_runs.get(self.thread_id)
        if live is not None:
            live.record(event)
        _publish(self.thread_id, event)

    async def send_bytes(self, _data: bytes) -> None:  # pragma: no cover - chat never sends binary
        return None


async def _save_answer(
    user_id: str, project_id: str, content: str, reasoning: str | None = None,
    previews: list[str] | None = None,
) -> str | None:
    """Persist the assistant's message server-side; returns its id.

    The browser used to do this on receiving `agent_response`, so closing the tab or
    losing the connection mid-run threw away an answer the user had paid for. None on
    failure: the client then saves it itself, exactly as before.
    """
    if not content:
        return None
    extras = {k: v for k, v in (("reasoning", reasoning), ("previews", previews)) if v}
    try:
        async with AsyncSessionLocal() as db:
            msg = ChatMessage(user_id=user_id, project_id=project_id, role="assistant", content=content,
                              context=extras or None)
            db.add(msg)
            await db.commit()
            return str(msg.id)
    except Exception:
        traceback.print_exc()
        return None


async def _abandon_proposal(graph, config: dict, project_id: str, payload: dict) -> None:
    """Close a turn whose edit card the user walked away from.

    This used to resume the graph with a reject and let the MODEL wind the turn down —
    up to four full LLM passes, inside the POST, before the new message even started.
    Writing the outcome in as the editor node's own output ends the turn just as
    cleanly, keeps it in the conversation, and costs one checkpoint write.
    """
    from app.agent.tools import approval

    path = payload.get("file_path") or "the document"
    note = (
        f"(The proposed edit to {path} was not applied — the user moved on without "
        "accepting it.)"
    )
    await graph.aupdate_state(
        config, {"messages": [AIMessage(content=note)], "response_message": note}, as_node="editor_agent",
    )
    approval.clear_resolved(project_id)


# ── Run-segment driver (reuses the WS driver through the shim) ────────────────


async def _run_segment(
    thread_id: str,
    project_id: str,
    user_id: str,
    billed_uid: str | None,
    reservation_id: str | None,
    stream_input,
    config: dict,
    auto_accept: bool = False,
) -> None:
    """Drive ONE graph segment — an initial run or a resume — to its next stop
    (completion or an interrupt), publishing events to the broker. Mirrors the
    ws.py chat handler's drive→(suspend | finalize), but transport-decoupled and
    surviving a dropped client. Runs as its own task so its ContextVars (ws_ctx
    shim + usage attribution) are isolated to this segment.

    `auto_accept` MUST be threaded through from the caller. It is the entire
    mechanism behind "no human in the loop": the mutating tools always
    `interrupt()`, and it is the driver — not the tool — that decides whether a
    human is asked. Dropping it here does not disable autonomous mode, it makes
    autonomous mode ASK, which is the one thing it exists not to do."""
    shim = _PublisherWS(thread_id)
    ws_ctx.set(shim)
    usage_user_id_ctx.set(user_id)
    usage_project_id_ctx.set(project_id)
    usage_billed_user_id_ctx.set(billed_uid)
    graph = agent_module.agent_graph
    try:
        suspended, final_state = await _drive_run(
            shim, graph, stream_input, config, project_id, auto_accept=auto_accept
        )
        if suspended is not None:
            # Park awaiting Accept/Reject — surface the card and release the
            # concurrency reservation during the (possibly long) human review.
            # The resume is cheap and billed separately. Mirrors ws.py.
            await _send_edit_review(shim, suspended)
        else:
            message_id = await _save_answer(
                user_id, project_id, (final_state or {}).get("response_message") or "",
                (final_state or {}).get("response_reasoning"),
                (final_state or {}).get("response_previews"),
            )
            await _finalize_unified(
                shim, graph, project_id, user_id, config, final_state, message_id=message_id
            )
    except RunStalled as e:
        print(f"[RUN] stalled project={project_id}: {e}")
        await shim.send_text(json.dumps({
            "type": "error", "code": "run_stalled",
            "message": "The AI stopped responding, so I ended this request. Any edits already "
                       "applied are in your document. Please try again.",
        }))
    except Exception as e:
        traceback.print_exc()
        await shim.send_text(json.dumps(
            {"type": "error", "message": error_text(e)}
        ))
    finally:
        # Only drop OUR registration. A segment cancelled by a newer message finishes
        # after the newer one registered; popping blindly left that run un-stoppable.
        if _run_tasks.get(thread_id) is asyncio.current_task():
            _run_tasks.pop(thread_id, None)
            _live_runs.pop(thread_id, None)
        # In `finally`, not per-branch: cancellation (Stop, or a newer message) is a
        # BaseException, so it skipped every void and the sweeper then turned the
        # hold into a real 50-credit charge for a run the user had stopped.
        await void_reservation(reservation_id)


# ── Request bodies ────────────────────────────────────────────────────────────


class ChatRunBody(BaseModel):
    content: str
    context: dict = {}
    model: str | None = None
    collection_refs: list[dict] | None = None
    edit_mode: str | None = None   # "manual" | "autonomous"
    plan_mode: bool | None = None  # investigate-and-propose; binds no edit tools
    # Explicit "apply without asking" for a MANUAL-mode caller (the auto-accept
    # toggle). Autonomous implies it on its own — see `_auto_apply` in chat_run.
    auto_accept: bool | None = None
    reasoning: str | None = None   # "on" | "off" | "hybrid"
    effort: str | None = None      # "min" (pure chat, no tools) | "medium" (abstracts) | "max" (deep_read bound)


class ChatDecisionBody(BaseModel):
    edit_id: str
    decision: str = "reject"  # "accept" | "reject" | "accept_all"
    # Why it was rejected, or the answer to an ask_user card.
    feedback: str = Field(default="", max_length=4000)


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

    # `/skills <name>` — sticky skill switch. Persist the selection, strip the
    # command line, and short-circuit if the message was only the command.
    from app.services.skills_catalog import parse_skill_command, apply_skill_command
    _is_cmd, _arg, _rest = parse_skill_command(content)
    if _is_cmd:
        async with AsyncSessionLocal() as sdb:
            skill_result = await apply_skill_command(sdb, user_id, _arg)
        content = _rest
        if not content and not context.get("attachments"):
            return JSONResponse({"skill_command": skill_result}, status_code=200)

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

    # Resolve /research/... mentions to a closed corpus (ownership-checked).
    collection_refs = None
    raw_collection_refs = body.collection_refs
    if not raw_collection_refs and "/research/" in content:
        # Typed / pasted / half-finished mention — recover it from the text.
        async with AsyncSessionLocal() as ref_db:
            raw_collection_refs = await _refs_from_text(content, user_id, ref_db)
    if raw_collection_refs:
        async with AsyncSessionLocal() as ref_db:
            collection_refs, ref_err = await _resolve_collection_refs(raw_collection_refs, user_id, ref_db)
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

    try:
        return await _launch_run(
            project_id, body, user_id, user_name, owner_id, caller_plan, content, context,
            model, collection_refs, tool_shortcut, reservation_id, billed_uid,
        )
    except BaseException:
        # Nothing took ownership of the hold, so nothing else would ever release it.
        await void_reservation(reservation_id)
        raise


async def _launch_run(
    project_id: str, body: ChatRunBody, user_id: str, user_name: str, owner_id: str,
    caller_plan: str, content: str, context: dict, model: str, collection_refs,
    tool_shortcut: str | None, reservation_id: str | None, billed_uid: str,
) -> dict:
    """Everything between "the credits are held" and "the segment owns them"."""
    thread_id = f"{user_id}_{project_id}"
    config = {"configurable": {"thread_id": thread_id}}

    # Stop any in-flight segment BEFORE touching the thread's checkpoint.
    await _cancel_segment(thread_id)

    # A new instruction abandons any pending proposal still parked in the
    # checkpoint so the run starts clean.
    _cancelled_proposals.discard(thread_id)
    graph = agent_module.agent_graph
    try:
        stale = await graph.aget_state(config) if graph is not None else None
        stale_interrupts = getattr(stale, "interrupts", None) if stale else None
        if stale_interrupts:
            await _abandon_proposal(
                graph, config, project_id, getattr(stale_interrupts[0], "value", None) or {}
            )
    except Exception:
        traceback.print_exc()

    # Read the project's PRIMARY .tex — prefer the caller's open/active file so a
    # renamed entrypoint (e.g. resume.tex) works instead of hardcoding main.tex.
    latex_content, _, primary_path = await aread_primary_document(
        owner_id, project_id, context.get("active_file_path")
    )
    await broadcast_to_project(project_id, {"type": "ai_thinking", "user_id": user_id, "user_name": user_name})

    # Resolve the CALLER's active writing-mode skill (account-wide) into an
    # injectable, precedence-wrapped prompt. None → no skill (zero-overhead default).
    from app.services.skills_catalog import resolve_active_skill_prompt
    async with AsyncSessionLocal() as skill_db:
        active_skill_prompt = await resolve_active_skill_prompt(skill_db, user_id)

    # Same initial_state shape as the WS handler (ws.py). Persistent memory fields
    # are omitted so LangGraph hydrates them from the checkpoint via thread_id.
    # Turn start — the one boundary every turn crosses, whatever it routes to.
    # See ws.py for why clear_resolved() alone isn't sufficient.
    reset_turn_budget(project_id)

    # One retrieval per turn inside any ingested PDF attachment, against the user's
    # actual request — see ws.py for the reasoning; both transports must do this
    # identically or the SSE path silently falls back to raw text.
    prepared_attachments = await prepare_attachments(
        context.get("attachments"), content, budget_key=project_id,
    )

    initial_state: dict = {
        "messages": [HumanMessage(content=content)],
        "latex_content": latex_content,
        "user_instruction": content,
        "selected_text": context.get("selected_text"),
        "selection_range": context.get("selection_range"),
        "selection_context": context.get("selection_context"),
        "comment_line": context.get("comment_line"),
        "comment_text": context.get("comment_text"),
        "paraphrase": context.get("paraphrase"),
        "active_skill_prompt": active_skill_prompt,
        "user_id": owner_id,
        "project_id": project_id,
        "model": model,
        "edit_mode": body.edit_mode or "manual",
        "plan_mode": bool(body.plan_mode),
        "effort": body.effort or "medium",
        "reasoning": body.reasoning or "hybrid",
        "attachments": prepared_attachments,
        # Plan gate for generate_figure, resolved here (the node has no DB).
        "can_generate_images": entitlements.has_feature(caller_plan, "image_generation"),
        "tool_shortcut": tool_shortcut,
        "collection_refs": collection_refs,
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
        "active_file_path": context.get("active_file_path") or primary_path,
        "pending_file_edits": None,
        "created_files": None,
    }

    # Autonomous mode is no-human-in-the-loop: it IMPLIES auto-apply. Computed
    # identically to ws.py — the two transports must agree on this or the same
    # toggle means different things depending on a flag the user cannot see.
    # Plan mode can never auto-apply: it binds no mutating tool at all.
    _auto_apply = (
        bool(body.auto_accept) or (body.edit_mode or "manual") == "autonomous"
    ) and not bool(body.plan_mode)

    # A second send may have started while we were awaiting the document above.
    await _cancel_segment(thread_id)
    _start_segment(
        thread_id,
        _run_segment(
            thread_id, project_id, user_id, billed_uid, reservation_id,
            initial_state, config, auto_accept=_auto_apply,
        ),
    )
    return {"thread_id": thread_id}


@router.post("/projects/{project_id}/chat/decision")
async def chat_decision(project_id: str, body: ChatDecisionBody, user: dict = Depends(get_current_user)):
    """Accept / Reject a pending edit proposal — resumes the checkpointed run as a
    fresh segment. Idempotent-ish: if no interrupt is pending, returns no_pending."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)

    user_id = str(user["id"])
    if denied := await _ai_access_error(project_id, user_id):
        return denied
    thread_id = f"{user_id}_{project_id}"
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
                             "in_progress": _is_running(thread_id),
                             "message": "No edit is awaiting review."}, status_code=409)
    if cp_payload.get("edit_id") != body.edit_id:
        return JSONResponse({"type": "error", "code": "stale_edit",
                             "in_progress": _is_running(thread_id),
                             "message": "That edit is no longer pending."}, status_code=409)

    # "Accept all" accepts THIS edit and every later one in the same turn — the
    # rest of the turn runs with no human in the loop. It used to be downgraded
    # to a plain accept here ("a frontend concern"), but no frontend can
    # implement it: the decision that matters is whether the driver re-suspends,
    # and that happens server-side. The client was left re-answering a card per
    # edit after asking not to be asked.
    decision = body.decision
    auto_accept = decision == "accept_all"
    if auto_accept:
        decision = "accept"

    # The turn's usage is billed when it completes, which after an Accept is THIS
    # segment — so it needs the same payer as the first one (the project owner).
    async with AsyncSessionLocal() as db:
        owner_id = await db.scalar(select(Project.user_id).where(Project.id == project_id))
    billed_uid = str(owner_id) if owner_id else None

    # No await between this check and the start: a double click (or a second tab)
    # otherwise resumes the same interrupt twice and applies the edit twice.
    if _is_running(thread_id):
        return JSONResponse({"type": "error", "code": "no_pending_edit",
                             "in_progress": True,
                             "message": "That edit was already decided."}, status_code=409)

    resume = Command(resume={
        "decision": decision, "edit_id": body.edit_id, "feedback": body.feedback,
    })
    # Resume billed separately; no new reservation for the (cheap) apply — mirrors ws.py.
    _start_segment(
        thread_id,
        _run_segment(
            thread_id, project_id, user_id, billed_uid, None, resume, config,
            auto_accept=auto_accept,
        ),
    )
    # The same user's other tabs still show this card.
    _publish(thread_id, {"type": "edit_decided", "edit_id": body.edit_id})
    return {"ok": True, "decision": decision, "edit_id": body.edit_id}


@router.post("/projects/{project_id}/chat/stop")
async def chat_stop(project_id: str, user: dict = Depends(get_current_user)):
    """Hard-cancel the current turn: cancel the running segment and roll the thread
    back to the last completed checkpoint (same discard logic as ws.py cancel_chat)."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)

    user_id = str(user["id"])
    thread_id = f"{user_id}_{project_id}"
    config = {"configurable": {"thread_id": thread_id}}

    await _cancel_segment(thread_id)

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
    thread_id = f"{user_id}_{project_id}"
    channel = thread_id if kind == "writing" else f"{kind}:{thread_id}"
    config = {"configurable": {"thread_id": thread_id}}

    # Research chats are visible to owner + editors only, and this replays their text.
    may_see_runs = kind == "research" and await _ai_access_error(project_id, user_id) is None

    async def gen():
        q = _subscribe(channel)
        # Snapshot in the same tick as the subscribe: nothing can be published in
        # between, so partial + queue is exactly the run, with no gap and no repeat.
        running = kind == "writing" and _is_running(thread_id)
        partial = _live_runs[thread_id].snapshot() if running and thread_id in _live_runs else {}
        research_status = (
            research_run_status(project_id, user_id) if may_see_runs else {"runs": {}, "ended": {}}
        )
        try:
            # Per-kind reconnect replay so a (re)connecting client recovers in-flight
            # state instead of a blank screen.
            if kind == "writing":
                awaiting_review = False
                graph = agent_module.agent_graph
                # Mid-resume the checkpoint still shows the interrupt being resumed;
                # replaying it then would re-ask about an edit already accepted.
                if graph is not None and not running:
                    try:
                        snap = await graph.aget_state(config)
                        interrupts = getattr(snap, "interrupts", None) if snap else None
                        if interrupts and thread_id not in _cancelled_proposals:
                            payload = getattr(interrupts[0], "value", None) or {}
                            review = {"type": "edit_review"}
                            for k in _REVIEW_FIELDS:
                                review[k] = payload.get(k)
                            awaiting_review = True
                            yield f"data: {json.dumps(review)}\n\n"
                    except Exception:
                        traceback.print_exc()
                # A run that started during that await has its events in `q` already.
                status = {
                    "type": "run_status",
                    "in_progress": running or _is_running(thread_id),
                    "awaiting_review": awaiting_review,
                    **partial,
                }
                yield f"data: {json.dumps(status)}\n\n"
            elif kind == "research":
                # Re-surface still-running research tasks (ghost-run recovery). Keyed
                # per chat now, so report the ids — the client badges those tabs and
                # leaves the others' composers usable.
                running_ids = list(research_status["runs"])
                if running_ids:
                    yield f"data: {json.dumps({'type': 'research_status', 'in_progress': True, 'running_conversation_ids': running_ids})}\n\n"
                yield f"data: {json.dumps({'type': 'run_status', **research_status})}\n\n"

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
    paper_id: str | None = None            # legacy single-paper form
    paper_ids: list[str] | None = None     # /papers/ selection — scopes the run
    chat_history: str | None = None  # JSON string, matching the WS payload
    data_source: str | None = None   # "papers" (default) or "patent" (Google Patents)
    # Effort tier ("min" | "medium" | "max"). The WS path has always sent this; SSE did not,
    # so every SSE research turn silently ran at the default tier.
    effort: str | None = None
    # Which chat in the project this turn belongs to. Omitted → the project's default
    # conversation, so a pre-conversations client keeps working.
    conversation_id: str | None = None
    # Per-message file attachments (same wire shape as writing chat — the full
    # objects returned by POST .../chat/attachment). Prepared in _handle_research_chat.
    attachments: list[dict] | None = None


@router.post("/projects/{project_id}/research/chat/run")
async def research_chat_run(project_id: str, body: ResearchRunBody, user: dict = Depends(get_current_user)):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    user_id = str(user["id"])
    if denied := await _ai_access_error(project_id, user_id):
        return denied
    async with AsyncSessionLocal() as db:
        urow = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    caller_plan = urow.plan if urow else "free"

    shim = _PublisherWS(f"research:{user_id}_{project_id}")
    data = {
        "content": body.content,
        "model": body.model,
        "editor_content": body.editor_content,
        "paper_id": body.paper_id,
        "paper_ids": body.paper_ids or [],
        "chat_history": body.chat_history,
        "data_source": body.data_source,
        "effort": body.effort,
        "conversation_id": body.conversation_id,
        "attachments": body.attachments,
    }
    # _handle_research_chat spawns its own task and returns promptly; the shim
    # carries every event (agent_thinking, tool_status, research_chat_response,
    # research_stopped, error) to the research channel → SSE.
    await _handle_research_chat(shim, data, user_id, project_id, caller_plan)
    return {"ok": True}


@router.post("/projects/{project_id}/research/chat/stop")
async def research_chat_stop(
    project_id: str,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    if denied := await _ai_access_error(project_id, str(user["id"])):
        return denied
    from app.agent.nodes.research_agent import set_cancel_flag, run_key

    # Per-chat: stopping one chat must leave a sibling chat's run alone.
    key = run_key(project_id, conversation_id or "")
    set_cancel_flag(key)  # cooperative — tools check this and stop themselves
    task = _active_research_tasks.get(key)
    if task is not None and not task.done():
        task.cancel()
    return {"ok": True}


@router.post("/projects/{project_id}/research/chat/answer_now")
async def research_chat_answer_now(
    project_id: str,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    if denied := await _ai_access_error(project_id, str(user["id"])):
        return denied
    from app.agent.nodes.research_agent import set_answer_now_flag, run_key

    set_answer_now_flag(run_key(project_id, conversation_id or ""))
    return {"ok": True}


@router.post("/projects/{project_id}/research/chat/answer_from_collection")
async def research_chat_answer_from_collection(project_id: str, body: ResearchRunBody, user: dict = Depends(get_current_user)):
    """SSE counterpart of the WS `answer_from_collection` event — the pause-card
    "A) Write the analysis" button. Routes to the tool-less synthesis path,
    which cannot search (no tools bound)."""
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    user_id = str(user["id"])
    if denied := await _ai_access_error(project_id, user_id):
        return denied
    async with AsyncSessionLocal() as db:
        urow = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    caller_plan = urow.plan if urow else "free"

    shim = _PublisherWS(f"research:{user_id}_{project_id}")
    data = {
        "content": body.content,
        "model": body.model,
        "chat_history": body.chat_history,
        "conversation_id": body.conversation_id,
    }
    await _handle_answer_from_collection(shim, data, user_id, project_id, caller_plan)
    return {"ok": True}


# ── Review chat (kind="review") ───────────────────────────────────────────────
# _handle_review_chat streams inline (no internal task), so we run it as a task
# here and let the shim fan its events out on channel `review:{thread_id}`.


class ReviewRunBody(BaseModel):
    review_id: str
    content: str
    # Per-message file attachments (same wire shape as writing chat).
    attachments: list[dict] | None = None


@router.post("/projects/{project_id}/review/chat/run")
async def review_chat_run(project_id: str, body: ReviewRunBody, user: dict = Depends(get_current_user)):
    if not settings.chat_sse:
        return JSONResponse({"detail": "SSE chat disabled"}, status_code=404)
    user_id = str(user["id"])
    if denied := await _ai_access_error(project_id, user_id):
        return denied
    shim = _PublisherWS(f"review:{user_id}_{project_id}")
    data = {"review_id": body.review_id, "content": body.content, "attachments": body.attachments}

    async def _task():
        ws_ctx.set(shim)
        try:
            await _handle_review_chat(shim, data, user_id)
        except Exception:
            traceback.print_exc()
            _publish(f"review:{user_id}_{project_id}", {"type": "error", "message": "Something went wrong."})

    asyncio.create_task(_task())
    return {"ok": True}
