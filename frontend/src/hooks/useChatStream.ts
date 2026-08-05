"use client";

import { useEffect, useRef } from "react";
import * as Y from "yjs";
import { useEditorStore } from "@/store/editorStore";
import { activeCollabProviders, DOC_FILES_KEY } from "@/hooks/useCollab";
import {
  openChatStream,
  postChatRun,
  postChatDecision,
  postChatStop,
  postResearchRun,
  postResearchStop,
  postResearchAnswerNow,
  postResearchAnswerFromCollection,
  postReviewRun,
  saveChatMessage,
  saveSnapshot,
  type ChatRunContext,
} from "@/lib/api";
import type { ChatMessageData } from "@/lib/types";

/**
 * Writing-mode AI chat over HTTP+SSE (hybrid Phase 2; gated by CHAT_SSE).
 *
 * The agent run lives server-side (POST /chat/run, keyed by thread_id); this hook
 * holds a long-lived SSE viewport (GET /chat/stream) and dispatches each event to
 * the SAME editor-store actions the WebSocket path uses, so the chat UI behaves
 * identically. Accept/Reject/Stop are POSTs. The dispatch here is an ISOLATED
 * re-implementation of the writing-mode cases from useWebSocket.onmessage — the WS
 * path is deliberately left untouched so it remains the rollback until Phase 3.
 *
 * Module-level turn state (mirrors the refs the WS hook keeps): survives the
 * review-banner remounting and lets the Accept action and the stream dispatch
 * coordinate the rewind snapshot.
 */
let _editAppliedThisTurn = false;
let _turnBaseline: { content: string; filePath: string; locked: boolean } | null = null;

// ── rAF-batched streaming deltas ─────────────────────────────────────────────
// Typewriter pacer for streamed tokens.
//
// SSE drains over fetch+reader synchronously: when a network chunk carries several
// events (or a proxy/VPN coalesces the stream) all those tokens arrive in one
// microtask. Writing them to the store per token re-renders the chat tree per
// token in a single frame → the tab freezes (DevTools: a 9.7s frame). But simply
// flushing the *whole* backlog once per frame makes a burst appear as one snapshot
// ("multiple lines at once"), because the upstream LLM provider streams in bursts
// with 2–3s gaps (a WebSocket masked this by rendering each frame as fast
// typewriter). So we hold a backlog and release a steady SLICE per frame: bursts
// drip out smoothly and the gaps get filled by the draining backlog, while
// per-frame work stays one bounded render (freeze fix preserved).
//
// Non-delta events (finalize / stop / error) call flush() to dump the remainder
// immediately, so there is no trailing-text latency and the terminal action sees
// the full streamed text before it reads or clears it.
function makeDeltaBatcher(apply: (chunk: string) => void) {
  let backlog = "";
  let raf = 0;
  const tick = () => {
    if (!backlog) {
      raf = 0;
      return;
    }
    // Release ~1/8 of the backlog per frame (min 2 chars): large bursts drain fast
    // but smoothly; latency stays bounded; small backlogs still finish promptly.
    const n = Math.max(2, Math.ceil(backlog.length / 8));
    apply(backlog.slice(0, n));
    backlog = backlog.slice(n);
    raf = backlog && typeof requestAnimationFrame !== "undefined"
      ? requestAnimationFrame(tick)
      : 0;
  };
  return {
    push(s: string) {
      if (!s) return;
      backlog += s;
      if (raf) return;
      if (typeof requestAnimationFrame === "undefined") {
        const chunk = backlog; // SSR / no rAF: apply immediately
        backlog = "";
        apply(chunk);
      } else {
        raf = requestAnimationFrame(tick);
      }
    },
    flush() {
      if (raf) {
        cancelAnimationFrame(raf);
        raf = 0;
      }
      if (backlog) {
        const chunk = backlog;
        backlog = "";
        apply(chunk);
      }
    },
    // DISCARD the backlog instead of applying it. Used when a new model call starts
    // and the previous one's tokens are no longer part of the answer — flushing them
    // first would paint text we are about to clear.
    reset() {
      if (raf) {
        cancelAnimationFrame(raf);
        raf = 0;
      }
      backlog = "";
    },
  };
}

const writingBatcher = makeDeltaBatcher((c) => useEditorStore.getState().appendStreamingContent(c));
const researchBatcher = makeDeltaBatcher((c) => useEditorStore.getState().appendResearchStreaming(c));
const reviewBatcher = makeDeltaBatcher((c) => useEditorStore.getState().appendReviewChatStreaming(c));

/** Flush any buffered review-stream tokens to the store immediately. Called by
 *  the review Stop path, which reads the streaming buffer synchronously to save
 *  the partial answer (it doesn't wait for a terminal SSE event). */
export function flushReviewStream(): void {
  reviewBatcher.flush();
}

function dispatchChatSSE(data: Record<string, unknown>): void {
  const type = data.type as string;
  // Land buffered streaming text before any non-delta event so finalize /
  // edit_review (reads streamingContent as narration) / error see it.
  if (type !== "agent_message_delta" && type !== "agent_reasoning_delta") writingBatcher.flush();
  const store = useEditorStore.getState();

  switch (type) {
    case "stream_ready":
      // Stream is live; the run may be POSTed. (The stream opens on chat-panel
      // mount, well before the user sends, so no explicit gating is needed.)
      break;

    case "agent_message_delta":
    case "agent_reasoning_delta":
      writingBatcher.push((data.content as string) || "");
      break;

    case "tool_status":
      store.addToolStep({
        label: (data.step as string) || "Tool",
        message: data.message as string,
        color: (data.color as string) || "var(--accent-2)",
        isSubItem: (data.is_sub_item as boolean) || false,
      });
      break;

    case "compile_status": {
      // SSE only carries AI-node progress (status is a node name); the
      // collaborative-compile flavors still arrive over the WebSocket.
      const status = data.status as string;
      store.setCompilationStatus(status === "compile_pdf" ? "compiling" : "idle");
      break;
    }

    case "edit_review": {
      // Persist any narration streamed before the edit so the flow reads
      // explanation → card → (accept) → next (mirrors the WS handler).
      const narration = store.streamingContent?.trim();
      if (narration) {
        store.addMessage({
          id: crypto.randomUUID(),
          role: "assistant",
          content: narration,
          timestamp: new Date(),
        });
      }
      store.clearStreamingContent();
      // Lock the rewind baseline to the first edited file's pre-edit content.
      if (!_turnBaseline?.locked) {
        _turnBaseline = {
          content: (data.original as string) || "",
          filePath: data.file_path as string,
          locked: true,
        };
      }
      store.setUnifiedReview({
        editId: data.edit_id as string,
        tool: data.tool as string,
        filePath: data.file_path as string,
        diff: (data.diff as never) || [],
        original: (data.original as string) || "",
        proposed: (data.proposed as string) || "",
        isNew: !!data.is_new,
        failedHunks: (data.failed_hunks as number) ?? null,
        previewImage: (data.preview_image as string) ?? null,
        caption: (data.caption as string) ?? null,
      });
      store.setAgentProcessing(false);
      break;
    }

    case "agent_response": {
      store.clearStreamingContent();
      store.clearToolSteps();
      store.setUnifiedReview(null);
      const startedAt = store.pendingResponseStartedAt;
      store.setPendingResponseStartedAt(null);
      const message = (data.message as string) || "";
      const assistantMsg: ChatMessageData = {
        id: crypto.randomUUID(),
        role: "assistant",
        content: message,
        timestamp: new Date(),
        durationMs: startedAt ? Date.now() - startedAt : undefined,
      };
      store.addMessage(assistantMsg);

      const pid = store.currentProjectId;
      if (pid) {
        const didEdit = _editAppliedThisTurn;
        const baseline = _turnBaseline;
        _editAppliedThisTurn = false;
        saveChatMessage(pid, "assistant", message)
          .then(({ id: serverMsgId }) => {
            store.setMessageServerId(assistantMsg.id, serverMsgId);
            if (didEdit && baseline) {
              saveSnapshot(pid, serverMsgId, baseline.content, baseline.filePath)
                .then(() => store.markMessageHasSnapshot(assistantMsg.id))
                .catch(console.error);
            }
          })
          .catch(console.error);
      }
      store.setAgentProcessing(false);
      break;
    }

    case "error": {
      const code = data.code as string | undefined;
      if (code === "stale_edit" || code === "no_pending_edit") {
        store.setAgentProcessing(false);
        break;
      }
      if (code === "out_of_credits") {
        store.setAgentProcessing(false);
        // replace (not assign) so this page — where the spend was rejected —
        // doesn't linger in history. Otherwise "back" returns here and the next
        // action re-fires out_of_credits, bouncing the user to /billing again.
        // With replace, back goes to the dashboard cleanly.
        if (typeof window !== "undefined") window.location.replace("/billing");
        break;
      }
      const msg =
        code === "owner_no_credits"
          ? (data.message as string) || "Project owner is out of credits."
          : "Something went wrong. Please try again later.";
      store.clearStreamingContent();
      store.clearToolSteps();
      const msgs = store.messages;
      const last = msgs[msgs.length - 1];
      if (!(last && last.role === "assistant" && last.content === msg)) {
        store.addMessage({ id: crypto.randomUUID(), role: "assistant", content: msg, timestamp: new Date() });
      }
      store.setAgentProcessing(false);
      break;
    }

    // ai_done / presence still arrive on the collaboration WebSocket — ignored here.
    default:
      break;
  }
}

/** Capture the active file's pre-edit content as the rewind baseline (the
 *  agent_thinking-equivalent the WS handler runs at turn start). */
function seedTurnBaseline(): void {
  _editAppliedThisTurn = false;
  _turnBaseline = null;
  const provider = activeCollabProviders.latex;
  if (!provider) return;
  const ap = useEditorStore.getState().activeFilePath;
  const yt = provider.doc.getMap<Y.Text>(DOC_FILES_KEY).get(ap);
  if (yt) _turnBaseline = { content: yt.toString(), filePath: ap, locked: false };
}

/** Send a writing-mode chat message over HTTP+SSE. The open stream delivers the run. */
export async function sendChatMessageSSE(
  projectId: string,
  content: string,
  context: ChatRunContext,
  model?: string | null,
  collectionRefs?: { project_id: string; paper_id?: string }[],
): Promise<void> {
  const store = useEditorStore.getState();
  store.setAgentProcessing(true);
  store.clearToolSteps();
  store.setPendingResponseStartedAt(Date.now());
  store.clearStreamingContent();
  seedTurnBaseline();
  try {
    await postChatRun(projectId, content, context, model, collectionRefs, store.reasoningMode, store.editMode, store.writingEffort);
  } catch (e) {
    // 402 redirects inside postChatRun; other failures surface as an error bubble.
    store.setAgentProcessing(false);
    const text = e instanceof Error ? e.message : "Failed to start chat";
    store.addMessage({ id: crypto.randomUUID(), role: "assistant", content: text, timestamp: new Date() });
  }
}

/** Accept / Reject a pending edit proposal over HTTP. Optimistically clears the
 *  card and resumes the run; the next edit_review or agent_response confirms. */
export async function decideChatSSE(
  projectId: string,
  editId: string,
  decision: "accept" | "reject" | "accept_all",
): Promise<void> {
  const store = useEditorStore.getState();
  if (decision !== "reject") _editAppliedThisTurn = true;
  store.setUnifiedReview(null);
  store.setAgentProcessing(true);
  try {
    await postChatDecision(projectId, editId, decision === "accept_all" ? "accept" : decision);
  } catch {
    /* benign — the run may have already moved on; stream events reconcile */
  }
}

/** Stop the current turn over HTTP. */
export async function stopChatSSE(projectId: string): Promise<void> {
  const store = useEditorStore.getState();
  try {
    await postChatStop(projectId);
  } finally {
    store.setAgentProcessing(false);
    store.clearStreamingContent();
    store.clearToolSteps();
  }
}

/**
 * Holds the long-lived SSE stream open for the writing-mode chat thread and
 * dispatches events. Reconnects with backoff; the run lives server-side so a drop
 * loses nothing (the server replays the pending proposal on reconnect).
 */
export function useChatStream(enabled: boolean): void {
  const currentProjectId = useEditorStore((s) => s.currentProjectId);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!enabled || !currentProjectId) return;
    let stopped = false;
    const ac = new AbortController();
    abortRef.current = ac;

    (async function loop() {
      let delay = 1000;
      while (!stopped) {
        try {
          for await (const ev of openChatStream(currentProjectId, "writing", ac.signal)) {
            dispatchChatSSE(ev);
          }
        } catch {
          /* stream dropped — reconnect below */
        }
        if (stopped) break;
        await new Promise((r) => setTimeout(r, delay));
        delay = Math.min(delay * 2, 15000);
      }
    })();

    return () => {
      stopped = true;
      ac.abort();
      abortRef.current = null;
    };
  }, [enabled, currentProjectId]);
}

// ── Research chat over SSE (kind="research") ─────────────────────────────────
// Mirrors the research-mode cases of useWebSocket.onmessage, dispatching to the
// research-* store actions so ResearchChat behaves identically.

function dispatchResearchSSE(data: Record<string, unknown>): void {
  const type = data.type as string;
  const store0 = useEditorStore.getState();

  // The SSE channel is per PROJECT (one stream, kept open across tab switches), so a
  // background chat's events arrive here too. Drop anything belonging to a chat the
  // user isn't looking at — otherwise its tokens would stream into the visible chat.
  // Two exceptions: a title is just a label, and the running-ids list describes all
  // chats by definition.
  const eventConv = (data.conversation_id as string) || "";
  const activeConv = store0.activeResearchConversationId || "";
  const alwaysApply = type === "research_conversation_titled" || type === "research_status";
  if (!alwaysApply && eventConv && activeConv && eventConv !== activeConv) return;

  // agent_message_reset is excluded too: flushing would paint the previous call's
  // tokens one frame before the reset wipes them — a visible flicker.
  if (type !== "agent_message_delta" && type !== "agent_message_reset") researchBatcher.flush();
  const store = useEditorStore.getState();
  switch (type) {
    case "research_conversation_titled":
      store.renameResearchConversation(data.conversation_id as string, data.title as string);
      break;
    case "stream_ready":
      break;
    case "agent_thinking":
      store.setResearchProcessing(true);
      store.clearResearchToolSteps();
      break;
    case "agent_message_reset":
      // See the WS handler. Drop the batcher's pending chunks too, or they would
      // land after the clear and resurrect the previous call's narration.
      if (store.isResearchProcessing) {
        researchBatcher.reset();
        store.clearResearchStreaming();
      }
      break;
    case "agent_message_delta":
      if (store.isResearchProcessing) researchBatcher.push((data.content as string) || "");
      break;
    case "tool_status":
      if (store.isResearchProcessing) {
        store.addResearchToolStep({
          label: (data.step as string) || "Tool",
          message: data.message as string,
          color: (data.color as string) || "var(--accent-2)",
          isSubItem: (data.is_sub_item as boolean) || false,
        });
      }
      break;
    case "research_chat_response": {
      store.clearResearchToolSteps();
      store.clearResearchStreaming();
      const startedAt = store.pendingResponseStartedAt;
      store.setPendingResponseStartedAt(null);
      store.addResearchChatMessage({
        id: crypto.randomUUID(),
        role: "assistant",
        content: (data.message as string) || "",
        timestamp: new Date(),
        citations: Array.isArray(data.citations) ? (data.citations as never) : undefined,
        // Paper-scoped answers ship [Sn] passage anchors so the markers become
        // jump-to-page-and-highlight links in the reader.
        sources: Array.isArray(data.sources) ? (data.sources as never) : undefined,
        sourcePaperId: (data.source_paper_id as string) || undefined,
        // Illustrations drawn this run; `content` references them as figure:<path>.
        images: Array.isArray(data.images) ? (data.images as never) : undefined,
        durationMs: startedAt ? Date.now() - startedAt : undefined,
      });
      store.setResearchProcessing(false);
      break;
    }
    case "research_stopped":
      store.clearResearchToolSteps();
      store.clearResearchStreaming();
      store.setResearchProcessing(false);
      break;
    case "research_paused": {
      store.clearResearchToolSteps();
      store.clearResearchStreaming();
      const startedAt = store.pendingResponseStartedAt;
      store.setPendingResponseStartedAt(null);
      store.addResearchChatMessage({
        id: crypto.randomUUID(),
        role: "assistant",
        content: (data.message as string) || "",
        timestamp: new Date(),
        durationMs: startedAt ? Date.now() - startedAt : undefined,
        pauseCard: true,   // render real A)/B) buttons, not just the markdown
      });
      store.setResearchProcessing(false);
      break;
    }
    case "research_status": {
      const ids = (data.running_conversation_ids as string[]) || [];
      store.setRunningResearchConversationIds(ids);
      // Only lock THIS chat's composer if THIS chat is the one running.
      if (data.in_progress && (ids.length === 0 || ids.includes(activeConv))) {
        store.setResearchProcessing(true);
      }
      break;
    }
    case "research_papers_updated":
      // Collection changed server-side (post-answer prune) — refetch the Library.
      store.bumpResearchPapersVersion();
      break;
    case "error": {
      const code = data.code as string | undefined;
      if (code === "out_of_credits") {
        store.setResearchProcessing(false);
        // replace (not assign) — see the writing-mode branch above: assign would
        // leave this page in history and "back" would re-trigger the redirect loop.
        if (typeof window !== "undefined") window.location.replace("/billing");
        break;
      }
      if (code === "research_in_progress") {
        store.addResearchChatMessage({
          id: crypto.randomUUID(), role: "assistant", content: (data.message as string) || "",
          timestamp: new Date(),
        });
        store.setResearchProcessing(true);
        break;
      }
      const msg =
        code === "owner_no_credits"
          ? (data.message as string) || "Project owner is out of credits."
          : "Something went wrong. Please try again later.";
      store.clearResearchStreaming();
      store.addResearchChatMessage({ id: crypto.randomUUID(), role: "assistant", content: msg, timestamp: new Date() });
      store.setResearchProcessing(false);
      break;
    }
    default:
      break;
  }
}

// ── Review chat over SSE (kind="review") ─────────────────────────────────────

function dispatchReviewSSE(data: Record<string, unknown>): void {
  const type = data.type as string;
  if (type !== "review_chat_delta") reviewBatcher.flush();
  const store = useEditorStore.getState();
  switch (type) {
    case "stream_ready":
      break;
    case "review_chat_thinking":
      store.setReviewChatProcessing(true);
      break;
    case "review_chat_delta":
      reviewBatcher.push((data.content as string) || "");
      break;
    case "review_chat_response":
      store.setReviewChatProcessing(false);
      store.clearReviewChatStreaming();
      store.addReviewChatMessage({
        id: `ai-${crypto.randomUUID()}`,
        role: "assistant",
        content: (data.content as string) || "",
        timestamp: new Date(),
      });
      break;
    case "error":
      store.setReviewChatProcessing(false);
      store.clearReviewChatStreaming();
      store.addReviewChatMessage({
        id: `err-${crypto.randomUUID()}`,
        role: "assistant",
        content: "Something went wrong. Please try again later.",
        timestamp: new Date(),
      });
      break;
    default:
      break;
  }
}

/** Generic SSE stream lifecycle for a given mode (research | review). Holds the
 *  stream open and reconnects with backoff, dispatching via `dispatch`. */
function useModeSSEStream(
  kind: "research" | "review",
  enabled: boolean,
  dispatch: (data: Record<string, unknown>) => void,
): void {
  const currentProjectId = useEditorStore((s) => s.currentProjectId);
  useEffect(() => {
    if (!enabled || !currentProjectId) return;
    let stopped = false;
    const ac = new AbortController();
    (async function loop() {
      let delay = 1000;
      while (!stopped) {
        try {
          for await (const ev of openChatStream(currentProjectId, kind, ac.signal)) {
            dispatch(ev);
          }
        } catch {
          /* dropped — reconnect */
        }
        if (stopped) break;
        await new Promise((r) => setTimeout(r, delay));
        delay = Math.min(delay * 2, 15000);
      }
    })();
    return () => {
      stopped = true;
      ac.abort();
    };
  }, [enabled, currentProjectId, kind, dispatch]);
}

export function useResearchChatStream(enabled: boolean): void {
  useModeSSEStream("research", enabled, dispatchResearchSSE);
}

export function useReviewChatStream(enabled: boolean): void {
  useModeSSEStream("review", enabled, dispatchReviewSSE);
}

/** Send a research-chat message over HTTP+SSE. Builds model + chat history from
 *  the store exactly like the WS sendResearchMessage did, so the call site is
 *  just (projectId, content, paperId). */
export async function sendResearchMessageSSE(
  projectId: string,
  content: string,
  paperIds?: string[] | null,
  conversationId?: string | null,
): Promise<void> {
  const store = useEditorStore.getState();
  const history = store.researchChatMessages
    .slice(-6)
    .map((m) => ({ role: m.role, content: m.content.slice(0, 500) }));
  try {
    await postResearchRun(projectId, {
      content,
      model: store.selectedModel,
      paper_ids: paperIds?.length ? paperIds : undefined,
      data_source: store.researchDataSource,
      // The WS path has always sent this; SSE didn't, so every SSE research turn
      // silently ran at the default tier regardless of the selector.
      effort: store.researchEffort,
      chat_history: history.length > 0 ? JSON.stringify(history) : undefined,
      conversation_id: conversationId ?? null,
    });
  } catch {
    store.setResearchProcessing(false);
  }
}

export const stopResearchSSE = (projectId: string, conversationId?: string | null) =>
  postResearchStop(projectId, conversationId).catch(() => {});
export const answerNowResearchSSE = (projectId: string, conversationId?: string | null) =>
  postResearchAnswerNow(projectId, conversationId).catch(() => {});

/** Pause-card "A": tool-less synthesis from the existing collection over SSE. */
export const answerFromCollectionSSE = (projectId: string, model?: string, conversationId?: string | null) => {
  const store = useEditorStore.getState();
  const history = store.researchChatMessages
    .slice(-6)
    .map((m) => ({ role: m.role, content: m.content.slice(0, 500) }));
  store.setResearchProcessing(true);
  return postResearchAnswerFromCollection(projectId, {
    model: model || store.selectedModel,
    chat_history: history.length > 0 ? JSON.stringify(history) : undefined,
    conversation_id: conversationId ?? null,
  }).catch(() => store.setResearchProcessing(false));
};

/** Send a review-chat message over HTTP+SSE. */
export async function sendReviewMessageSSE(projectId: string, reviewId: string, content: string): Promise<void> {
  try {
    await postReviewRun(projectId, reviewId, content);
  } catch {
    const store = useEditorStore.getState();
    store.setReviewChatProcessing(false);
  }
}
