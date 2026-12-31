"use client";

import { useEffect, useRef, useCallback } from "react";
import { createWebSocket } from "@/lib/ws";
import { messageExtras } from "@/lib/messageExtras";
import { reviewFromEvent, rewindEffect, textBefore } from "@/lib/editReview";
import { useEditorStore } from "@/store/editorStore";
import { saveChatMessage, getPdfUrl, saveSnapshot, API_BASE } from "@/lib/api";
import { activeCollabProviders, DOC_FILES_KEY } from "@/hooks/useCollab";
import { kindForTag, type CollabKind } from "@/lib/yjs-provider";
import { CHAT_SSE } from "@/lib/features";
import type { WSMessage, ChatAttachment, ChatMessageData } from "@/lib/types";
import * as Y from "yjs";

// Module-level handle to the live WebSocket. The collab provider reads it on
// every outbound message so it picks up the new socket after reconnects.
// Single-writer (useWebSocket); multiple readers (CollabProvider via useCollab).
export const activeWebSocket: { current: WebSocket | null } = { current: null };

// edit_ids we've already sent a decision for. Module-level (survives the review
// banner unmounting/remounting on reconnect), so a double-click, a re-render, or
// a reconnect's get_chat_status re-surfacing the same card can't fire a second
// decision for the same edit — the root cause of the "Something went wrong" flood.
const _decidedEdits = new Set<string>();

// A decision the user made while the socket was NOT open (reconnect gap / offline),
// so the frame couldn't be sent. We stash the LATEST one here and flush it from the
// onopen handler after reconnect, so a click that lands in a reconnect window isn't
// silently lost (the bug this fixes). Idempotency on resend is the _decidedEdits guard.
let _pendingDecision:
  | { editId: string; decision: "accept" | "reject" | "accept_all"; feedback: string }
  | null = null;

export type EditDecisionResult = "sent" | "duplicate" | "not_sent";

/**
 * Send an Accept/Reject decision for the pending unified-agent edit, resuming the
 * suspended run server-side. Idempotent per edit_id. Returns:
 *   "sent"      — frame written to an OPEN socket.
 *   "duplicate" — already decided this edit; nothing to send (caller may clear UI).
 *   "not_sent"  — socket wasn't OPEN / send threw; the decision is QUEUED for flush on
 *                 the next reconnect. The caller MUST keep the review card so the user
 *                 isn't left staring at a hung spinner.
 */
export function sendEditDecision(
  editId: string,
  decision: "accept" | "reject" | "accept_all",
  feedback = "",
): EditDecisionResult {
  if (_decidedEdits.has(editId)) return "duplicate";  // already decided — safe to clear UI
  const ws = activeWebSocket.current;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    _pendingDecision = { editId, decision, feedback };  // queue → flushed in onopen after reconnect
    return "not_sent";
  }
  try {
    ws.send(JSON.stringify({ type: "edit_decision", edit_id: editId, decision, feedback }));
    _decidedEdits.add(editId);
    if (_decidedEdits.size > 100) _decidedEdits.clear();  // bound memory
    if (_pendingDecision?.editId === editId) _pendingDecision = null;  // sent → drop queue
    return "sent";
  } catch {
    _pendingDecision = { editId, decision, feedback };  // not sent → flush on reconnect
    return "not_sent";
  }
}

export function useWebSocket() {
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimeout = useRef<NodeJS.Timeout>(undefined);
  const reconnectDelay = useRef(1000);
  // Set by stopStream so the next reconnect drains any pending edit (cancel_chat)
  // instead of re-surfacing it (get_chat_status). Network-drop reconnects leave
  // this false, so they still re-surface a legitimately-pending card.
  const pendingStopRef = useRef(false);
  // Whether the current agent turn applied at least one edit — gates the rewind
  // snapshot saved on agent_response, so pure Q&A turns get no Rewind button.
  const editAppliedThisTurnRef = useRef(false);
  // The document state BEFORE this turn's edits, captured at turn start and
  // refined to the first edited file's pre-edit `original`. Saved as the rewind
  // snapshot so Rewind restores the doc to before the turn (undo), not after.
  // `locked` marks that the first edit's original has been captured.
  const editTurnBaselineRef = useRef<{ content: string; filePath: string; locked: boolean } | null>(null);
  // Pre-edit content of EVERY file this turn touched, {path: content}, first
  // write wins per path. The single baseline above is the active file and drives
  // the rewind diff; this is what makes a two-file turn undoable as a unit —
  // the citation flow edits the .tex and the .bib together, and autonomous mode
  // applies both with no review step.
  const editTurnFilesRef = useRef<Record<string, string>>({});
  // The last card shown: `edit_applied` names the edit, not the tool behind it.
  const lastCardRef = useRef<{ editId: string; tool: string } | null>(null);
  // The project this socket is bound to. Subscribed (not getState) so the
  // connect effect re-fires when the id becomes available / changes. The hook is
  // owned by a stable provider mounted just above the editor tree; gating connect
  // on this id keeps mount order safe and reconnects cleanly on project switch.
  const currentProjectId = useEditorStore((s) => s.currentProjectId);

  // Use getState() inside handlers to avoid stale closures and dependency churn.
  // This keeps `connect` stable (no deps) so the useEffect doesn't re-run.

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return;
    const projectId = useEditorStore.getState().currentProjectId;
    if (!projectId) return;

    const ws = createWebSocket(projectId);
    wsRef.current = ws;
    activeWebSocket.current = ws;
    // Yjs sync uses binary frames; ArrayBuffer is fastest to slice.
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      const activeKinds = (Object.keys(activeCollabProviders) as CollabKind[])
        .filter((k) => activeCollabProviders[k] !== null);
      console.log("[ws] onopen — active collab providers:", activeKinds);
      useEditorStore.getState().setWsConnected(true);
      reconnectDelay.current = 1000;
      // Kick off the Yjs sync handshake on every (re)connect for each active
      // provider. The provider sends its state_vector; the server replies with
      // whatever diff we're missing. This is what makes mid-flight network
      // drops invisible.
      //
      // For non-default kinds (currently just 'research') we also need to
      // resubscribe — the server registry is per-connection, so a reconnect
      // means the new socket starts out subscribed to latex only.
      for (const kind of activeKinds) {
        if (kind !== "latex") {
          try {
            ws.send(JSON.stringify({ type: "subscribe_collab", kind }));
          } catch {
            /* socket may have closed between filter and send */
          }
        }
        activeCollabProviders[kind]?.requestSync();
      }
      // Unified agent: after a reconnect, reconcile any suspended mutating-tool
      // proposal for this thread. If the user pressed Stop, drain it (cancel_chat)
      // so the dropped card stays dropped; otherwise (network drop) re-surface it
      // (get_chat_status).
      //
      // Skipped entirely under CHAT_SSE: chat (and its reconnect/replay) lives on
      // the SSE stream then, so the WS must NOT also probe/deliver chat state —
      // doing so would double-surface the edit card. The WS is collab-only here.
      try {
        if (CHAT_SSE) {
          // collab-only socket — nothing chat-related to reconcile.
        } else if (pendingStopRef.current) {
          pendingStopRef.current = false;
          _pendingDecision = null;  // user abandoned via Stop — drop any queued decision
          ws.send(JSON.stringify({ type: "cancel_chat" }));
        } else {
          ws.send(JSON.stringify({ type: "get_chat_status" }));
          // Flush a decision the user made during the reconnect gap (the frame was
          // dropped because the socket wasn't OPEN). get_chat_status above rebuilds
          // the server-side pending_run; this resend then resumes it — so the user
          // doesn't have to click Accept again. Ordered after get_chat_status (the
          // socket preserves order and the server reads frames sequentially).
          if (_pendingDecision && !_decidedEdits.has(_pendingDecision.editId)) {
            ws.send(JSON.stringify({
              type: "edit_decision",
              edit_id: _pendingDecision.editId,
              decision: _pendingDecision.decision,
              feedback: _pendingDecision.feedback,
            }));
            _decidedEdits.add(_pendingDecision.editId);
          }
          _pendingDecision = null;
        }
      } catch {
        /* socket may have closed; a queued decision stays for the next onopen */
      }
    };

    ws.onclose = (event) => {
      useEditorStore.getState().setWsConnected(false);
      // Auth-fail signals from the backend:
      //   4001 / 4002 — application close codes our /ws endpoint sends after
      //                 accept() when the JWT is missing/expired or the
      //                 project_id is absent (see backend/app/routers/ws.py).
      //   1008        — RFC 6455 "policy violation". Belt-and-braces in case
      //                 we ever revert to closing pre-accept; without this the
      //                 FE would treat policy rejections as network blips and
      //                 hot-loop reconnects with a bad token.
      // Any of these → log the user out and redirect; do NOT reconnect.
      if (event.code === 4001 || event.code === 4002 || event.code === 1008) {
        console.warn("WebSocket auth failed (code %d) — redirecting to login", event.code);
        useEditorStore.getState().logout();
        window.location.href = "/login";
        return;
      }
      // Only the CURRENT socket may schedule a reconnect. On intentional
      // teardown (effect cleanup nulls wsRef) or replacement (StrictMode's
      // double-invoke / project switch points wsRef at a new socket), a late
      // onclose from the old socket sees wsRef pointing elsewhere and bails —
      // so we never spawn a zombie/duplicate connection. This is what stops the
      // connect→"closed before established"→reconnect churn.
      if (wsRef.current !== ws) return;
      // Clear any prior pending reconnect so rapid close events don't compound
      // into multiple overlapping reconnect timers (each of which re-probes the
      // suspended run via get_chat_status).
      clearTimeout(reconnectTimeout.current);
      reconnectTimeout.current = setTimeout(() => {
        reconnectDelay.current = Math.min(reconnectDelay.current * 2, 30000);
        connect();
      }, reconnectDelay.current);
    };

    ws.onerror = () => {
      ws.close();
    };

    // Route a binary frame to the right provider by inspecting its 1-byte
    // tag. Frames with unknown tags are dropped silently — matches the
    // server-side behaviour and means a future kind can roll out without
    // breaking older clients.
    const dispatchBinaryFrame = (buffer: ArrayBuffer) => {
      if (buffer.byteLength < 1) return;
      const tag = new Uint8Array(buffer, 0, 1)[0];
      const kind = kindForTag(tag);
      if (kind === null) return;
      activeCollabProviders[kind]?.handleBinaryMessage(buffer);
    };

    ws.onmessage = (event) => {
      // Diagnostic: what does each frame look like as it arrives?
      const dataKind = event.data instanceof ArrayBuffer
        ? "arraybuffer"
        : (typeof Blob !== "undefined" && event.data instanceof Blob)
          ? "blob"
          : typeof event.data;
      const dataSize = event.data?.byteLength ?? event.data?.size ?? (typeof event.data === "string" ? event.data.length : "?");
      console.log("[ws] onmessage kind=" + dataKind + " size=" + dataSize + " binaryType=" + ws.binaryType);

      // ── Binary frames carry Yjs sync updates. The first byte (tag) is
      //     per-kind so we route to the right provider (latex vs research).
      if (event.data instanceof ArrayBuffer) {
        dispatchBinaryFrame(event.data);
        return;
      }
      // Defensive fallback: if the browser delivered a Blob (binaryType wasn't
      // applied in time, e.g. across an HMR reload), convert to ArrayBuffer
      // and feed the provider rather than letting JSON.parse blow up below.
      if (typeof Blob !== "undefined" && event.data instanceof Blob) {
        event.data.arrayBuffer().then(dispatchBinaryFrame);
        return;
      }

      const store = useEditorStore.getState();
      const data: WSMessage = JSON.parse(event.data);

      // ── Awareness (cursors) flows in JSON for easy debugging.
      if (data.type === "awareness_update" || data.type === "awareness_leave") {
        const awarenessData = data as {
          type: string;
          kind?: CollabKind;
          user_id: string;
          state?: unknown;
        };
        // `kind` defaults to latex for messages from older server builds
        // that didn't stamp it.
        const targetKind: CollabKind = awarenessData.kind ?? "latex";
        activeCollabProviders[targetKind]?.handleAwarenessMessage(awarenessData);
        return;
      }

      // Research events carry the chat they belong to. The socket is per PROJECT, so
      // a background chat's events arrive here too — drop them unless they're for the
      // chat on screen. `research_conversation_titled` (a label) and `research_status`
      // (describes all chats) are handled in their own cases and must always apply.
      {
        const eventConv = (data as Record<string, unknown>).conversation_id as string | undefined;
        const activeConv = store.activeResearchConversationId || "";
        const alwaysApply =
          data.type === "research_conversation_titled" || data.type === "research_status";
        if (!alwaysApply && eventConv && activeConv && eventConv !== activeConv) return;
      }

      switch (data.type) {
        case "agent_thinking":
          if (store.appMode === "research") {
            store.setResearchProcessing(true);
            store.clearResearchToolSteps();
          } else {
            store.setAgentProcessing(true);
            store.clearToolSteps();
            // Per-turn agent state: the todo list and any steering messages
            // belong to the turn that just ended, not this one.
            store.setAgentTodos([]);
            store.clearQueuedSteering();
            // New editor turn — reset the per-turn edit flag that gates the
            // rewind snapshot saved when this turn finishes.
            editAppliedThisTurnRef.current = false;
            // Seed the rewind baseline with the active file's pre-edit content
            // (fallback for edits that apply without a review card, e.g. Auto).
            // The first edit_review refines this to the exact edited file below.
            editTurnBaselineRef.current = null;
            editTurnFilesRef.current = {};
            {
              const provider = activeCollabProviders.latex;
              if (provider) {
                const ap = store.activeFilePath;
                const yt = provider.doc.getMap<Y.Text>(DOC_FILES_KEY).get(ap);
                if (yt) {
                  editTurnBaselineRef.current = { content: yt.toString(), filePath: ap, locked: false };
                  // Autonomous turns emit no edit_review, so this turn-start
                  // capture is the only baseline they get for the active file.
                  editTurnFilesRef.current[ap] = yt.toString();
                }
              }
            }
          }
          break;

        case "agent_message_delta":
          if (store.appMode === "research") {
            // Drop late deltas that arrive after the user has stopped the research.
            // Without this guard, queued chunks from the backend keep filling the
            // streaming buffer even after the user pressed Stop.
            if (!store.isResearchProcessing) break;
            store.appendResearchStreaming(data.content);
          } else {
            store.appendStreamingContent(data.content);
          }
          break;

        case "agent_reasoning_delta":
          store.appendStreamingReasoning(data.content);
          break;

        case "agent_working":
          store.foldStreamingContent();
          break;

        // ── AI Paraphraser, Mode 1 (on-demand). Guard on request_id so a stale
        //    reply can't clobber a newer paraphrase. ──
        case "paraphrase_delta": {
          const p = store.paraphrase;
          if (p && p.requestId === data.request_id && p.status === "streaming") {
            store.appendParaphraseResult(data.content);
          }
          break;
        }
        case "paraphrase_done": {
          const p = store.paraphrase;
          if (p && p.requestId === data.request_id) {
            // The server sends the final, precision-guarded result — trust it over
            // the streamed accumulation (which may include a stripped sentinel line).
            store.setParaphrase({ ...p, status: "done", result: data.result ?? p.result });
          }
          break;
        }
        case "paraphrase_error": {
          const p = store.paraphrase;
          if (p && p.requestId === data.request_id) {
            store.setParaphrase({ ...p, status: "error", error: data.message });
          }
          break;
        }

        case "agent_response": {
          store.clearStreamingContent();
          store.clearToolSteps();
          store.setUnifiedReview(null);  // unified run finished — drop any stale card
          const startedAt = store.pendingResponseStartedAt;
          store.setPendingResponseStartedAt(null);
          const assistantMsg: ChatMessageData = {
            id: crypto.randomUUID(),
            role: "assistant",
            content: data.message,
            ...messageExtras(data),
            timestamp: new Date(),
            durationMs: startedAt ? Date.now() - startedAt : undefined,
          };
          store.addMessage(assistantMsg);

          const pid = store.currentProjectId;
          if (pid) {
            // Capture whether this turn edited the doc and its pre-edit baseline
            // BEFORE the async resolves — a new turn could flip the refs by the
            // time saveChatMessage returns.
            const didEdit = editAppliedThisTurnRef.current;
            const baseline = editTurnBaselineRef.current;
            const touched = { ...editTurnFilesRef.current };
            editAppliedThisTurnRef.current = false;
            saveChatMessage(pid, "assistant", data.message, messageExtras(data))
              .then(({ id: serverMsgId }) => {
                store.setMessageServerId(assistantMsg.id, serverMsgId);
                // Rewind point: snapshot the PRE-edit baseline (captured at turn
                // start / first edit) against this turn's final message, so Rewind
                // restores the doc to before the turn's edits (undo) — not after.
                // Only when the turn actually applied an edit (pure Q&A → no button).
                if (didEdit && baseline) {
                  saveSnapshot(pid, serverMsgId, baseline.content, baseline.filePath, touched)
                    .then(() => store.markMessageHasSnapshot(assistantMsg.id))
                    .catch(console.error);
                }
              })
              .catch(console.error);
          }

          if (data.latex_content) {
            const currentLatex = store.latexContent;
            if (data.latex_content !== currentLatex) {
              const fullPdfUrl = data.pdf_url && pid ? getPdfUrl(pid) : null;
              store.startReview(data.latex_content, fullPdfUrl);
            }
            store.setAgentProcessing(false);
          } else if (!data.file_edits_diff?.length) {
            // No LaTeX change and no file edits — clear any pending review from
            // a previous response so the diff banner doesn't linger.
            store.rejectReview();
          }

          if (data.file_edits_diff?.length) {
            store.startFileReview(data.file_edits_diff);
          }
          break;
        }

        case "compile_status": {
          // Two flavors arrive on this channel:
          //   1. AI-agent compile node progress: status is a node name like
          //      "compile_pdf" — same as before.
          //   2. Collaborative compile broadcasts from run_collab_compile:
          //      status is "running" | "success" | "error" | "superseded".
          const status = (data as { status: string }).status;
          const triggeredBy = (data as { triggered_by?: string }).triggered_by;
          const errors = (data as { errors?: { line: number | null; message: string; file: string | null }[] }).errors;

          if (status === "running") {
            const me = store.user?.id;
            const triggeredByName = (data as { triggered_by_name?: string }).triggered_by_name || "Someone";
            if (triggeredBy && triggeredBy !== me) {
              // A peer is compiling. DON'T flip our local status to "compiling"
              // — that would gray out our PDF preview while we're trying to
              // read it. Just show the "Alice is compiling…" badge.
              store.setRemoteCompilerName(triggeredByName);
            } else {
              // I'm the one compiling. Flip status so the local PDF spinner shows.
              store.setCompilationStatus("compiling");
              store.setCompilationErrors([]);
            }
          } else if (status === "success") {
            const me = store.user?.id;
            const auto = (data as { auto?: boolean }).auto === true;
            store.setRemoteCompilerName(null);
            // `auto` marks the compile the agent runs itself at the end of an
            // autonomous turn. Treat it as mine regardless of whose id triggered
            // it: the agent just changed this document for everyone looking at
            // it, so leaving a reader on the pre-edit PDF is the stale view the
            // peer rule exists to avoid, not the one it protects.
            if (triggeredBy === me || auto) {
              // I triggered this compile — refresh my PDF preview. Prefer the
              // broadcast's pdf_url: the backend built it from the target it
              // ACTUALLY compiled. Reading store.activeFilePath here (at
              // broadcast time, not compile time) pointed the preview at the
              // wrong PDF whenever the user switched files mid-compile.
              store.setCompilationStatus("success");
              const pid = store.currentProjectId;
              const broadcastPdfUrl = (data as { pdf_url?: string | null }).pdf_url;
              if (pid) {
                store.setPdfUrl(
                  broadcastPdfUrl ? `${API_BASE}${broadcastPdfUrl}` : getPdfUrl(pid, store.activeFilePath)
                );
                store.refreshPdf();
              }
              // Any prior peer-compile hint is stale now that I've compiled.
              store.setPeerCompileHint(null);
            } else {
              // A peer compiled. Don't touch their reading view — instead
              // surface a small chip near the PDF panel they can click to
              // fetch the fresh PDF on demand (no new compile, just a refetch).
              const triggeredByName = (data as { triggered_by_name?: string }).triggered_by_name || "Someone";
              store.setPeerCompileHint({ name: triggeredByName, at: Date.now() });
            }
          } else if (status === "error") {
            const me = store.user?.id;
            store.setRemoteCompilerName(null);
            // Only show the error in the triggerer's UI — peers shouldn't see
            // someone else's compile error as their own.
            if (triggeredBy === me) {
              store.setCompilationStatus("error");
              if (errors) store.setCompilationErrors(errors);
            }
          } else if (status === "superseded") {
            // Silently drop — a newer compile is already in flight and
            // somebody else's UI will show the result for everyone.
          } else {
            // Legacy AI-agent compile node names ("compile_pdf", "modify_latex", etc.)
            store.setCompilationStatus(status === "compile_pdf" ? "compiling" : "idle");
          }
          break;
        }

        case "tool_status":
          if (store.appMode === "research") {
            // Same guard as agent_message_delta — ignore late tool_status events after stop.
            if (!store.isResearchProcessing) break;
            store.addResearchToolStep({
              label: data.step || "Tool",
              message: data.message,
              color: data.color || "var(--accent-2)",
              isSubItem: data.is_sub_item || false,
            });
          } else {
            store.addToolStep({
              label: data.step || "Tool",
              message: data.message,
              color: data.color || "var(--accent-2)",
              isSubItem: data.is_sub_item || false,
            });
          }
          break;

        case "error": {
          // Benign unified-agent races — a reconnect re-probe or a click on an
          // already-resolved review card. These are EXPECTED and must NOT surface
          // as an error (the generic branch below would otherwise show a scary
          // "Something went wrong" bubble for each, which is the flood).
          if (data.code === "stale_edit" || data.code === "no_pending_edit") {
            store.setAgentProcessing(false);
            break;
          }
          // Credit exhaustion → hard redirect to /billing. The caller can fix
          // it (themselves or via coupon). window.location.replace forces a
          // fresh page load which also re-fetches /auth/me so the new balance
          // (if any) is reflected immediately. We use replace (not assign) so
          // this page isn't left in history — otherwise "back" returns here and
          // the next spend re-fires out_of_credits, looping the user to /billing.
          // replace makes "back" land on the dashboard instead.
          if (data.code === "out_of_credits") {
            store.setAgentProcessing(false);
            store.setResearchProcessing(false);
            if (typeof window !== "undefined") window.location.replace("/billing");
            break;
          }
          // owner_no_credits → collaborator can't fix it. Surface the
          // backend message so they know to ask the owner to top up. No
          // redirect — billing isn't actionable for them.
          if (data.code === "owner_no_credits") {
            const msg = data.message || "Project owner is out of credits.";
            if (store.appMode === "research") {
              store.clearResearchStreaming();
              store.addResearchChatMessage({
                id: crypto.randomUUID(),
                role: "assistant",
                content: msg,
                timestamp: new Date(),
              });
              store.setResearchProcessing(false);
            } else {
              store.clearStreamingContent();
              store.clearToolSteps();
              store.addMessage({
                id: crypto.randomUUID(),
                role: "assistant",
                content: msg,
                timestamp: new Date(),
              });
              store.setAgentProcessing(false);
            }
            break;
          }
          // research_in_progress is a rejection, not a failure. The previous
          // run is still streaming (typically a ghost from before a page
          // reload); surface the backend's actionable message and keep the
          // Stop button visible so the user can cancel it.
          if (data.code === "research_in_progress" && store.appMode === "research") {
            store.addResearchChatMessage({
              id: crypto.randomUUID(),
              role: "assistant",
              content: data.message,
              timestamp: new Date(),
            });
            store.setResearchProcessing(true);
            break;
          }
          const startedAt = store.pendingResponseStartedAt;
          store.setPendingResponseStartedAt(null);
          const durationMs = startedAt ? Date.now() - startedAt : undefined;
          if (store.appMode === "research") {
            store.clearResearchStreaming();
            store.addResearchChatMessage({
              id: crypto.randomUUID(),
              role: "assistant",
              content: "Something went wrong. Please try again later.",
              timestamp: new Date(),
              durationMs,
            });
            store.setResearchProcessing(false);
          } else {
            store.clearStreamingContent();
            store.clearToolSteps();
            const errText = "Something went wrong. Please try again later.";
            // Dedupe: a reconnect/retry storm can emit the same error repeatedly.
            // Collapse consecutive identical errors into a single bubble instead
            // of flooding the chat.
            const msgs = store.messages;
            const last = msgs[msgs.length - 1];
            const isDup = last && last.role === "assistant" && last.content === errText;
            if (!isDup) {
              store.addMessage({
                id: crypto.randomUUID(),
                role: "assistant",
                content: errText,
                timestamp: new Date(),
                durationMs,
              });
            }
            store.setAgentProcessing(false);
          }
          break;
        }

        case "main_updated":
          // Pull removed — owner pushes directly, no pull needed
          break;

        case "presence_join":
          store.addPresenceUser({
            userId: data.user_id,
            name: data.name,
            role: data.role,
            activity: "idle",
          });
          break;

        case "presence_leave":
          store.removePresenceUser(data.user_id);
          break;

        case "ai_thinking": {
          const currentUserId = store.user?.id;
          if (data.user_id !== currentUserId) {
            store.updatePresenceActivity(data.user_id, "ai_thinking");
          }
          break;
        }

        case "ai_done": {
          const currentUserId2 = store.user?.id;
          if (data.user_id !== currentUserId2) {
            store.updatePresenceActivity(data.user_id, "idle");
          }
          break;
        }

        case "file_created":
          // Trigger file tree refresh so newly created files appear in the sidebar.
          window.dispatchEvent(new CustomEvent("project-files-changed", {
            detail: { path: data.path },
          }));
          break;

        case "file_renamed": {
          // A collaborator renamed a file or folder. If our open file IS it or lives
          // inside a renamed folder, follow it to the new path (prefix swap) so the
          // editor rebinds (seeds from S3); then refresh the tree.
          const activePath = store.activeFilePath;
          if (activePath === data.old_path || activePath.startsWith(data.old_path + "/")) {
            store.setActiveFile(data.new_path + activePath.slice(data.old_path.length));
          }
          window.dispatchEvent(new CustomEvent("project-files-changed", {
            detail: { path: data.new_path },
          }));
          break;
        }

        case "file_deleted": {
          // A collaborator (or our own delete request, echoed back) removed a
          // file/folder. Retarget if our open file was inside it — the backend
          // includes the surviving primary .tex so we don't have to guess —
          // then refresh the tree. The Y.Doc entry itself is removed by the
          // CRDT update the server broadcast alongside this event.
          const deletedPath = (data as { path: string }).path;
          const primaryTex = (data as { primary_tex?: string | null }).primary_tex ?? null;
          store.retargetAfterDelete(deletedPath, primaryTex);
          // `deleted: true` tells the sidebar to reload the tree WITHOUT the
          // ghost "creating…" row it shows for newly created files.
          window.dispatchEvent(new CustomEvent("project-files-changed", {
            detail: { path: deletedPath, deleted: true },
          }));
          break;
        }

        // ── Unified editor agent (Claude-Code-style interleaved approval) ──
        case "edit_review": {
          // A mutating tool paused for review. Show the diff inline; the user
          // accepts/rejects via edit_decision. The agent spinner stops — the
          // ball is in the user's court — but the run is still alive server-side.
          //
          // First persist any narration the agent streamed before this edit
          // ("I'll update the \author field…") as a real chat message, so the
          // flow reads naturally: explanation → edit card → (accept) → next.
          // Without this the narration is wiped and only the final summary shows,
          // which feels like "edit first, response after". Anything longer than a
          // line or two stays in the thinking box, which keeps growing all turn.
          const narration = store.takeNarration();
          if (narration) {
            store.addMessage({
              id: crypto.randomUUID(),
              role: "assistant",
              content: narration,
              timestamp: new Date(),
            });
          }
          // Lock the rewind baseline to the first edited file's PRE-edit content,
          // once per turn — this is the true "before the turn" state we restore to.
          const review = reviewFromEvent(data);
          lastCardRef.current = { editId: review.editId, tool: review.tool };
          for (const [path, content] of Object.entries(textBefore(review))) {
            if (!editTurnBaselineRef.current?.locked) {
              editTurnBaselineRef.current = { content, filePath: path, locked: true };
            }
            // First-write-wins per path, so the recorded state is genuinely
            // "before the turn" even when a file is edited more than once.
            if (!(path in editTurnFilesRef.current)) editTurnFilesRef.current[path] = content;
          }
          store.setUnifiedReview(review);
          store.setAgentProcessing(false);
          break;
        }

        case "edit_applied":
        case "edit_rejected":
          // The backend already converged the live Y.Doc (on accept) via its own
          // broadcast — we only clear the card. The agent may immediately stream
          // the next proposal, which arrives as a fresh edit_review.
          store.setUnifiedReview(null);
          if (data.type === "edit_applied") {
            // Mark the turn as having applied an edit so agent_response saves a
            // rewind snapshot against the final assistant message.
            const tool = data.tool
              ?? (lastCardRef.current?.editId === data.edit_id ? lastCardRef.current?.tool : undefined);
            const effect = rewindEffect(tool);
            if (effect === "text") {
              editAppliedThisTurnRef.current = true;
            } else if (effect === "reset") {
              editAppliedThisTurnRef.current = false;
              editTurnBaselineRef.current = null;
              editTurnFilesRef.current = {};
            }
            // AUTO-APPLIED edits have no Accept card, so without this the change
            // lands silently — the user never clicked anything and sees nothing.
            // Autonomous is the default mode, so "silent" would be the common
            // case. Manual accepts already showed the card, so only announce the
            // automatic ones.
            if (data.auto) {
              store.addToolStep({
                label: "Applied",
                message: `${data.file_path} — no review (Auto mode)`,
                color: "var(--ok, var(--accent-3))",
              });
            }
            // Not after a rename or a delete: that path is gone.
            if (tool !== "rename_file" && tool !== "delete_file"
                && data.file_path?.toLowerCase().endsWith(".tex")) {
              store.setActiveFile(data.file_path);
            }
          }
          break;

        case "todo_update":
          // The agent's plan for this turn, ticking over as work lands. Makes a
          // long multi-step turn legible instead of a spinner.
          store.setAgentTodos(Array.isArray(data.todos) ? data.todos : []);
          break;

        case "steering_queued":
          // The user typed while the agent was working. The server QUEUED it
          // (rather than the old agent_busy rejection) and will deliver it at the
          // agent's next tool boundary — show that it was received.
          if (typeof data.message === "string") store.addQueuedSteering(data.message);
          break;

        case "chat_status":
          // Reconnect probe answer when nothing is pending. A pending proposal
          // is re-surfaced by the server as a fresh edit_review, handled above.
          break;

        case "comment_added":
          store.addComment(data.comment);
          break;

        case "comment_resolved":
          store.updateCommentResolved(data.comment_id, data.resolved);
          break;

        case "comment_updated":
          store.updateCommentContent(data.comment_id, data.content, data.updated_at);
          break;

        // ── Research mode messages ──────────────────────────────────
        case "research_chat_response": {
          store.clearResearchToolSteps();
          store.clearResearchStreaming();
          const startedAt = store.pendingResponseStartedAt;
          store.setPendingResponseStartedAt(null);
          store.addResearchChatMessage({
            id: crypto.randomUUID(),
            role: "assistant",
            content: data.message,
            timestamp: new Date(),
            // number→paperId map so inline [n] citations resolve to the exact paper.
            citations: Array.isArray(data.citations) ? data.citations : undefined,
            // Paper-scoped answers ship [Sn] passage anchors so the markers become
            // jump-to-page-and-highlight links in the reader.
            sources: Array.isArray(data.sources) ? data.sources : undefined,
            sourcePaperId: data.source_paper_id || undefined,
            // Illustrations drawn this run; `content` references them as figure:<path>.
            images: Array.isArray(data.images) ? data.images : undefined,
            durationMs: startedAt ? Date.now() - startedAt : undefined,
          });
          store.setResearchProcessing(false);
          break;
        }

        case "research_stopped": {
          // Backend confirms the agent task has been cancelled. The stop button click
          // already finalized the partial response locally (see ResearchChat.tsx),
          // but we may arrive here without that path on edge cases — ensure clean state.
          store.clearResearchToolSteps();
          store.clearResearchStreaming();
          store.setResearchProcessing(false);
          break;
        }

        case "research_paused": {
          // GraphRecursionError fallback: backend sends a rich summary with A/B choice.
          store.clearResearchToolSteps();
          store.clearResearchStreaming();
          const startedAt = store.pendingResponseStartedAt;
          store.setPendingResponseStartedAt(null);
          store.addResearchChatMessage({
            id: crypto.randomUUID(),
            role: "assistant",
            content: data.message,
            timestamp: new Date(),
            durationMs: startedAt ? Date.now() - startedAt : undefined,
            pauseCard: true,   // render real A)/B) buttons, not just the markdown
          });
          store.setResearchProcessing(false);
          break;
        }

        case "research_conversation_titled": {
          // A label — apply regardless of which chat is on screen.
          store.renameResearchConversation(
            data.conversation_id as string,
            data.title as string,
          );
          break;
        }

        case "research_status": {
          // Fired on ResearchChat mount so a ghost run (left over from a
          // previous page load) re-surfaces the Stop button. We can't replay
          // the deltas the old socket missed — surfacing the in-flight state
          // is enough to unblock the user.
          const running = (data.running_conversation_ids as string[]) || [];
          store.setRunningResearchConversationIds(running);
          const activeConv = store.activeResearchConversationId || "";
          // Only lock THIS chat's composer — a sibling chat running must not make
          // this one look busy.
          const mineIsRunning = running.length === 0 || running.includes(activeConv);
          if (data.in_progress && mineIsRunning && store.appMode === "research") {
            store.setResearchProcessing(true);
          }
          break;
        }

        case "research_papers_updated": {
          // Collection changed server-side (e.g. post-answer prune). Trigger a
          // Library refetch — covers the race where the prune finishes after the
          // isResearchProcessing true→false refetch window.
          store.bumpResearchPapersVersion();
          break;
        }
      }
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const sendMessage = useCallback(
    (
      content: string,
      context?: {
        selected_text?: string;
        selection_range?: { start_line: number; end_line: number };
        selection_context?: string;
        comment_line?: number;
        comment_text?: string;
        attachments?: ChatAttachment[];
        // /research/... mentions: separated from the per-turn `context` because the backend
        // resolves them against the DB at the top level of the chat_message payload.
        collection_refs?: { token: string; project_id: string; paper_id?: string }[];
      }
    ) => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) return;

      const { selectedModel, activeFilePath, paraphraserEnabled, paraphraserParams } = useEditorStore.getState();
      const { collection_refs, ...ctx } = context || {};
      // Include active file path so the backend routes non-main edits to file_editor_agent.
      (ctx as Record<string, unknown>).active_file_path = activeFilePath;
      // AI Paraphraser Mode 2 — single chokepoint: every chat send (chat input,
      // comment "Fix with AI", compile-error fix) rides through here, so attaching
      // the flag once arms auto-paraphrase everywhere. OFF → omitted entirely
      // (backend treats a missing field as disabled → zero-overhead bypass).
      if (paraphraserEnabled) {
        (ctx as Record<string, unknown>).paraphrase = {
          enabled: true,
          params: {
            intensity: paraphraserParams.intensity,
            register: paraphraserParams.register,
            reading_level: paraphraserParams.readingLevel,
            preserve_terms: paraphraserParams.preserveTerms,
          },
        };
      }
      const payload: Record<string, unknown> = {
        type: "chat_message",
        content,
        context: ctx,
        model: selectedModel,
        reasoning: useEditorStore.getState().reasoningMode,
        edit_mode: useEditorStore.getState().editMode,
        // Plan mode: the server binds no edit tool, so the agent investigates
        // and proposes instead of changing anything.
        plan_mode: useEditorStore.getState().planMode,
        // Reading depth: "medium" (abstracts) | "max" (deep_read bound).
        effort: useEditorStore.getState().writingEffort,
      };
      if (collection_refs && collection_refs.length > 0) {
        // Server only needs {project_id, paper_id?}; token is for client display.
        payload.collection_refs = collection_refs.map(({ project_id, paper_id }) => ({
          project_id,
          ...(paper_id ? { paper_id } : {}),
        }));
      }
      wsRef.current.send(JSON.stringify(payload));
    },
    []
  );

  const stopStream = useCallback(() => {
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    const store = useEditorStore.getState();

    const partial = store.streamingContent;
    const reasoning = store.streamingReasoning.trim();
    const startedAt = store.pendingResponseStartedAt;
    store.setPendingResponseStartedAt(null);
    if (partial || reasoning) {
      const msg = `${partial}\n\n*(stopped by user)*`.trim();
      const extras = messageExtras({ reasoning });
      store.addMessage({
        id: crypto.randomUUID(),
        role: "assistant",
        content: msg,
        ...extras,
        timestamp: new Date(),
        durationMs: startedAt ? Date.now() - startedAt : undefined,
      });
      const pid = store.currentProjectId;
      if (pid) saveChatMessage(pid, "assistant", msg, extras).catch(console.error);
    }

    store.setAgentProcessing(false);
    store.clearStreamingContent();
    store.clearToolSteps();
    store.setCompilationStatus("idle");
    // Drop any edit-review card already on screen, and tell the upcoming
    // reconnect to drain (not re-surface) a pending proposal the agent may have
    // suspended on server-side before we closed the socket.
    store.setUnifiedReview(null);
    pendingStopRef.current = true;
    setTimeout(() => connect(), 300);
  }, [connect]);

  useEffect(() => {
    // Wait for the project id before connecting — connect() reads it to build
    // the socket URL and bails without it. Re-running when it appears (or
    // changes) keeps mount order safe and reconnects on project switch.
    if (!currentProjectId) return;
    connect();
    return () => {
      // Intentional teardown: cancel any pending reconnect and drop the handle.
      // Nulling wsRef makes the closing socket's onclose a no-op (the
      // wsRef.current === ws guard), so cleanup can't trigger a reconnect.
      clearTimeout(reconnectTimeout.current);
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, [connect, currentProjectId]);

  const sendResearchMessage = useCallback(
    (content: string, model?: string, editorContent?: string, paperIds?: string[], conversationId?: string | null, attachments?: ChatAttachment[]) => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) return;
      const payload: Record<string, unknown> = {
        type: "research_chat_message",
        content,
        model: model || useEditorStore.getState().selectedModel,
        data_source: useEditorStore.getState().researchDataSource,
        // "min" (pure chat) | "medium" | "max" — "max" force-binds deep_read.
        effort: useEditorStore.getState().researchEffort,
      };
      if (editorContent) payload.editor_content = editorContent;
      // Per-message file uploads — full objects, same shape writing chat sends.
      if (attachments?.length) payload.attachments = attachments;
      // /papers/ selection: scopes the run to these papers and seeds their passages
      // into the agent's first message.
      if (paperIds?.length) payload.paper_ids = paperIds;
      // Which chat this turn belongs to. Omitted → the backend uses the project's
      // default chat, so an older client still works.
      if (conversationId) payload.conversation_id = conversationId;
      // Send last 6 messages (3 turns) so the agent knows what was previously discussed
      const history = useEditorStore.getState().researchChatMessages
        .slice(-6)
        .map((m) => ({ role: m.role, content: m.content.slice(0, 500) }));
      if (history.length > 0) payload.chat_history = JSON.stringify(history);
      wsRef.current.send(JSON.stringify(payload));
    },
    []
  );

  const sendStopResearch = useCallback((conversationId?: string | null) => {
    if (wsRef.current?.readyState !== WebSocket.OPEN) return;
    // Per chat: stopping this chat must not kill a sibling chat's run.
    wsRef.current.send(JSON.stringify({ type: "stop_research", conversation_id: conversationId ?? null }));
  }, []);

  const sendAnswerNow = useCallback((conversationId?: string | null) => {
    if (wsRef.current?.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({ type: "answer_now", conversation_id: conversationId ?? null }));
  }, []);

  // Pause-card "A) Write the analysis": route to the tool-less synthesis path
  // (no search tools bound) instead of a fresh, search-capable ReAct loop.
  const sendAnswerFromCollection = useCallback((model?: string, conversationId?: string | null) => {
    if (wsRef.current?.readyState !== WebSocket.OPEN) return;
    const payload: Record<string, string> = {
      type: "answer_from_collection",
      model: model || useEditorStore.getState().selectedModel,
    };
    if (conversationId) payload.conversation_id = conversationId;
    const history = useEditorStore.getState().researchChatMessages
      .slice(-6)
      .map((m) => ({ role: m.role, content: m.content.slice(0, 500) }));
    if (history.length > 0) payload.chat_history = JSON.stringify(history);
    wsRef.current.send(JSON.stringify(payload));
  }, []);

  const sendGetResearchStatus = useCallback((conversationId?: string | null) => {
    if (wsRef.current?.readyState !== WebSocket.OPEN) return;
    wsRef.current.send(JSON.stringify({ type: "get_research_status", conversation_id: conversationId ?? null }));
  }, []);

  return { sendMessage, sendResearchMessage, sendStopResearch, sendAnswerNow, sendAnswerFromCollection, sendGetResearchStatus, stopStream };
}
