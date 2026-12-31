"use client";

import { useEffect } from "react";
import * as Y from "yjs";
import { messageExtras } from "@/lib/messageExtras";
import { reviewFromEvent, rewindEffect, textBefore } from "@/lib/editReview";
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
  fetchChatMessages,
  saveSnapshot,
  type ChatRunContext,
} from "@/lib/api";
import type { ChatAttachment, ChatMessageData } from "@/lib/types";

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
// {path: text before this turn} for every file a card has shown.
let _turnFiles: Record<string, string> = {};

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
    discard() {
      backlog = "";
    },
    push(s: string) {
      if (!s) return;
      backlog += s;
      const hidden = typeof document !== "undefined" && document.hidden;
      if (raf && !hidden) return;
      if (hidden || typeof requestAnimationFrame === "undefined") {
        // No frames run in a hidden tab, so the text would stand still until the user
        // came back. Nobody is watching the typewriter there: apply it right away.
        const chunk = backlog;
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
  };
}

/** Map the persisted transcript into store messages. */
export function toChatMessages(data: {
  messages: { id: string; role: "user" | "assistant"; content: string; created_at: string; context?: object; has_snapshot?: boolean }[];
}): ChatMessageData[] {
  return data.messages.map((m) => ({
    id: m.id,
    role: m.role,
    content: m.content,
    timestamp: new Date(m.created_at),
    context: m.role === "user" ? (m.context as ChatMessageData["context"]) || undefined : undefined,
    ...(m.role === "assistant" ? messageExtras(m.context) : undefined),
    hasSnapshot: m.has_snapshot ?? false,
  }));
}

// ── Reconnect reconciliation ─────────────────────────────────────────────────
// The stream is a live tail: anything published while it was down is gone. If the
// run FINISHED in that window, the terminal event that clears the spinner never
// arrives and the chat says "AI is processing" forever. So the server opens every
// stream with `run_status` (is a run live? what has it produced so far?) and the
// client trusts that over its own flag.
//
// The one time the client knows better is while its own POST is in flight: the run
// isn't registered server-side yet, so "nothing running" is not news.
let _writingPosts = 0;
let _researchPosts = 0;

const RUN_LOST_MSG =
  "That request didn't finish, so there is no answer to show. Any edits you already accepted are in your document. Please send it again.";

const RELOAD_FAILED_MSG =
  "That request has ended, but I couldn't load the result. Refresh the page to see it.";

const RESEARCH_LOST_MSG =
  "That request didn't finish, so there is no answer to show. Any papers it found are in your collection. Please send it again.";

type RunStep = { step?: string; message?: string; color?: string; is_sub_item?: boolean };
const toStoreStep = (s: RunStep) => ({
  label: s.step || "Tool",
  message: s.message || "",
  color: s.color || "var(--accent-2)",
  isSubItem: s.is_sub_item || false,
});

/** The run we were waiting on is over and we missed how it ended — reload the
 *  transcript (the server persists every answer) and release the composer. */
async function settleWritingRun(): Promise<void> {
  const pid = useEditorStore.getState().currentProjectId;
  if (!pid) return;
  let msgs: ChatMessageData[] | null = null;
  try {
    msgs = toChatMessages(await fetchChatMessages(pid));
  } catch {
    /* still offline-ish: release the UI anyway, a refresh will show the answer */
  }
  const store = useEditorStore.getState();
  // The user switched project, or something newer started, while we were fetching.
  if (store.currentProjectId !== pid || _writingPosts > 0) return;
  store.clearStreamingContent();
  store.clearToolSteps();
  store.setPendingResponseStartedAt(null);
  store.setAgentProcessing(false);
  if (msgs?.length) store.setMessages(msgs);
  const last = useEditorStore.getState().messages.at(-1);
  if (last?.role === "user") {
    store.addMessage({ id: crypto.randomUUID(), role: "assistant", content: msgs ? RUN_LOST_MSG : RELOAD_FAILED_MSG, timestamp: new Date() });
  }
}

const writingBatcher = makeDeltaBatcher((c) => useEditorStore.getState().appendStreamingContent(c));
const reasoningBatcher = makeDeltaBatcher((c) => useEditorStore.getState().appendStreamingReasoning(c));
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
  if (type !== "agent_message_delta" && type !== "agent_reasoning_delta") {
    writingBatcher.flush();
    reasoningBatcher.flush();
  }
  const store = useEditorStore.getState();

  switch (type) {
    case "stream_ready":
      // Stream is live; the run may be POSTed. (The stream opens on chat-panel
      // mount, well before the user sends, so no explicit gating is needed.)
      break;

    case "run_status": {
      if (data.in_progress) {
        // Mid-run (re)connect: pick up where the run is instead of a blank panel.
        store.clearStreamingContent();
        store.clearToolSteps();
        for (const s of (data.steps as RunStep[]) || []) store.addToolStep(toStoreStep(s));
        if (data.worked) store.foldStreamingContent();
        if (data.partial) store.appendStreamingContent(data.partial as string);
        if (data.thinking) store.appendStreamingReasoning(data.thinking as string);
        if (!store.pendingResponseStartedAt) store.setPendingResponseStartedAt(Date.now());
        store.setAgentProcessing(true);
      } else if (!data.awaiting_review && store.isAgentProcessing && _writingPosts === 0) {
        void settleWritingRun();
      }
      break;
    }

    case "edit_decided":
      // Decided in another tab: this one still shows the card. (The tab that decided
      // has already cleared its own, so this does nothing there.)
      if (store.unifiedReview?.editId === data.edit_id) {
        store.setUnifiedReview(null);
        store.setAgentProcessing(true);
      }
      break;

    case "agent_message_delta":
      writingBatcher.push((data.content as string) || "");
      break;

    case "agent_reasoning_delta":
      reasoningBatcher.push((data.content as string) || "");
      break;

    case "agent_working":
      store.foldStreamingContent();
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
      const narration = store.takeNarration();
      if (narration) {
        store.addMessage({
          id: crypto.randomUUID(),
          role: "assistant",
          content: narration,
          timestamp: new Date(),
        });
      }
      // Lock the rewind baseline to the first edited file's pre-edit content.
      const review = reviewFromEvent(data);
      for (const [path, content] of Object.entries(textBefore(review))) {
        if (!_turnBaseline?.locked) _turnBaseline = { content, filePath: path, locked: true };
        if (!(path in _turnFiles)) _turnFiles[path] = content;
      }
      store.setUnifiedReview(review);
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
      // The server persists the answer and tells us its id. Reusing that id makes
      // delivery idempotent: a history load that already has it isn't duplicated.
      const savedId = (data.message_id as string) || "";
      if (savedId && store.messages.some((m) => m.id === savedId)) {
        store.setAgentProcessing(false);
        break;
      }
      const assistantMsg: ChatMessageData = {
        id: savedId || crypto.randomUUID(),
        role: "assistant",
        content: message,
        ...messageExtras(data),
        timestamp: new Date(),
        durationMs: startedAt ? Date.now() - startedAt : undefined,
      };
      store.addMessage(assistantMsg);

      const pid = store.currentProjectId;
      if (pid) {
        const didEdit = _editAppliedThisTurn;
        const baseline = _turnBaseline;
        const touched = _turnFiles;
        _editAppliedThisTurn = false;
        (savedId ? Promise.resolve({ id: savedId }) : saveChatMessage(pid, "assistant", message, messageExtras(data)))
          .then(({ id: serverMsgId }) => {
            store.setMessageServerId(assistantMsg.id, serverMsgId);
            if (didEdit && baseline) {
              saveSnapshot(pid, serverMsgId, baseline.content, baseline.filePath, touched)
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
          : code === "run_stalled" && data.message
          ? (data.message as string)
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
  _turnFiles = {};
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
  _writingPosts++;
  try {
    // planMode is sent per-turn; autoAcceptEdits deliberately is NOT. That toggle
    // lives on the review card and says "the rest of this run", so it takes
    // effect through accept_all on the decision that follows it — sending it here
    // would silently promote it to "never ask me", which is not what it offers.
    await postChatRun(
      projectId, content, context, model, collectionRefs,
      store.reasoningMode, store.editMode, store.writingEffort, store.planMode,
    );
  } catch (e) {
    // 402 redirects inside postChatRun; other failures surface as an error bubble.
    store.setAgentProcessing(false);
    // fetch() rejects with a bare "Failed to fetch" when offline — say what to do.
    const text = e instanceof TypeError
      ? "Couldn't reach the server, so your message wasn't sent. Check your connection and try again."
      : e instanceof Error ? e.message : "Failed to start chat";
    store.addMessage({ id: crypto.randomUUID(), role: "assistant", content: text, timestamp: new Date() });
  } finally {
    _writingPosts--;
  }
}

/** Accept / Reject a pending edit proposal over HTTP. Optimistically clears the
 *  card and resumes the run; the next edit_review or agent_response confirms. */
export async function decideChatSSE(
  projectId: string,
  editId: string,
  decision: "accept" | "reject" | "accept_all",
  feedback = "",
): Promise<void> {
  const store = useEditorStore.getState();
  const card = store.unifiedReview;
  if (decision !== "reject") {
    const effect = rewindEffect(card?.tool);
    if (effect === "text") _editAppliedThisTurn = true;
    else if (effect === "reset") {
      _editAppliedThisTurn = false;
      _turnBaseline = null;
      _turnFiles = {};
    }
  }
  store.setUnifiedReview(null);
  store.setAgentProcessing(true);
  _writingPosts++;
  let outcome: "ok" | "stale" | "resumed" | "failed" = "ok";
  try {
    // Forward accept_all VERBATIM. Collapsing it to "accept" here threw away the
    // only signal that tells the server to stop suspending for the rest of the
    // turn, so the user kept being asked after asking not to be.
    outcome = await postChatDecision(projectId, editId, decision, feedback);
  } catch {
    outcome = "failed";
  } finally {
    _writingPosts--;
  }
  if (outcome === "ok" || outcome === "resumed") return;
  if (outcome === "stale") {
    // Already decided (double click, second tab). Nothing was resumed by THIS call,
    // so no event is coming for it — resync instead of spinning.
    void settleWritingRun();
    return;
  }
  // The decision never reached the server: the edit is still pending there, so put
  // the card back rather than leaving a spinner over a proposal nobody can answer.
  store.setAgentProcessing(false);
  if (card && card.editId === editId) store.setUnifiedReview(card);
  store.addMessage({
    id: crypto.randomUUID(),
    role: "assistant",
    content: "Couldn't send your decision, so the edit is still waiting for you. Check your connection and try again.",
    timestamp: new Date(),
  });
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

/** Wait before reconnecting, but not past the moment the user comes back or the
 *  network does — that is exactly when they are looking at a stalled answer. */
function reconnectDelay(ms: number): Promise<void> {
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      window.removeEventListener("online", done);
      document.removeEventListener("visibilitychange", onVisible);
      resolve();
    };
    const onVisible = () => { if (!document.hidden) done(); };
    const timer = setTimeout(done, ms);
    window.addEventListener("online", done);
    document.addEventListener("visibilitychange", onVisible);
  });
}

/** Hold one mode's SSE stream open, reconnecting with backoff. Returns the closer. */
function holdStream(
  projectId: string,
  kind: "writing" | "research" | "review",
  dispatch: (data: Record<string, unknown>) => void,
): () => void {
  let stopped = false;
  const ac = new AbortController();
  (async function loop() {
    let delay = 1000;
    while (!stopped) {
      try {
        for await (const ev of openChatStream(projectId, kind, ac.signal)) {
          delay = 1000; // connected — the next drop starts the backoff over
          dispatch(ev);
        }
      } catch {
        /* stream dropped — reconnect below */
      }
      if (stopped) break;
      await reconnectDelay(delay);
      delay = Math.min(delay * 2, 8000);
    }
  })();
  return () => {
    stopped = true;
    ac.abort();
  };
}

/**
 * Holds the long-lived SSE stream open for the writing-mode chat thread and
 * dispatches events. Reconnects with backoff; the run lives server-side, and on
 * every (re)connect the server replays the pending proposal or a `run_status`
 * that lets us recover whatever we missed.
 */
export function useChatStream(enabled: boolean): void {
  const currentProjectId = useEditorStore((s) => s.currentProjectId);
  useEffect(() => {
    if (!enabled || !currentProjectId) return;
    return holdStream(currentProjectId, "writing", dispatchChatSSE);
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
  const alwaysApply = type === "research_conversation_titled" || type === "research_status" || type === "run_status";
  if (!alwaysApply && eventConv && activeConv && eventConv !== activeConv) return;

  if (type !== "agent_message_delta") researchBatcher.flush();
  const store = useEditorStore.getState();
  switch (type) {
    case "research_conversation_titled":
      store.renameResearchConversation(data.conversation_id as string, data.title as string);
      break;
    case "stream_ready":
      break;
    case "run_status": {
      const runs = (data.runs as Record<string, { partial?: string; steps?: RunStep[] }>) || {};
      store.setRunningResearchConversationIds(Object.keys(runs));
      const mine = runs[activeConv];
      if (mine) {
        store.clearResearchStreaming();
        store.clearResearchToolSteps();
        for (const s of mine.steps || []) store.addResearchToolStep(toStoreStep(s));
        if (mine.partial) store.appendResearchStreaming(mine.partial);
        if (!store.pendingResponseStartedAt) store.setPendingResponseStartedAt(Date.now());
        store.setResearchProcessing(true);
      } else if (store.isResearchProcessing && _researchPosts === 0) {
        // Ended while we were disconnected. An answer is in the saved transcript;
        // anything else (failure, server restart) has nothing to load, so say so.
        const ended = ((data.ended as Record<string, string>) || {})[activeConv];
        store.clearResearchToolSteps();
        store.clearResearchStreaming();
        store.setPendingResponseStartedAt(null);
        store.setResearchProcessing(false);
        if (ended === "answered") {
          store.bumpResearchHistoryVersion();
        } else if (ended !== "stopped") {
          store.addResearchChatMessage({
            id: crypto.randomUUID(), role: "assistant", content: RESEARCH_LOST_MSG, timestamp: new Date(),
          });
        }
      }
      break;
    }
    case "agent_thinking":
      store.setResearchProcessing(true);
      store.clearResearchToolSteps();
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
      const mid = (data.message_id as string) || undefined;
      if (mid && store.researchChatMessages.some((m) => m.mid === mid)) {
        store.setResearchProcessing(false);
        break;
      }
      store.addResearchChatMessage({
        id: crypto.randomUUID(),
        mid,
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
        // Only THIS chat's own run will ever send this chat an ending. When the slot
        // is held by a sibling chat, locking the composer here locks it for good.
        const busy = data.busy_conversation_id as string | undefined;
        store.setResearchProcessing(!busy || busy === activeConv);
        break;
      }
      const msg =
        code === "owner_no_credits"
          ? (data.message as string) || "Project owner is out of credits."
          : code === "run_stalled" && data.message
          ? (data.message as string)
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
  scope?: string | null,
): void {
  const currentProjectId = useEditorStore((s) => s.currentProjectId);
  useEffect(() => {
    if (!enabled || !currentProjectId) return;
    return holdStream(currentProjectId, kind, dispatch);
  }, [enabled, currentProjectId, kind, dispatch, scope]);
}

export function useResearchChatStream(enabled: boolean): void {
  // Reconnect when the open chat changes: the server's snapshot only means something
  // once we know which chat is showing. On page load it otherwise arrives first, and a
  // run that was in progress before the refresh looked idle.
  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  useEffect(() => {
    // Text still buffered belongs to the previous chat, as does any frame of it that
    // was painted between the switch and this effect.
    researchBatcher.discard();
    useEditorStore.getState().clearResearchStreaming();
  }, [activeConversationId]);
  useModeSSEStream("research", enabled, dispatchResearchSSE, activeConversationId);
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
  attachments?: ChatAttachment[],
): Promise<void> {
  const store = useEditorStore.getState();
  const history = store.researchChatMessages
    .slice(-6)
    .map((m) => ({ role: m.role, content: m.content.slice(0, 500) }));
  _researchPosts++;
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
      attachments: attachments?.length ? attachments : undefined,
    });
  } catch {
    // This used to just drop the spinner: the question sat there unanswered with no
    // sign that it had never been sent.
    store.setResearchProcessing(false);
    store.setPendingResponseStartedAt(null);
    store.addResearchChatMessage({
      id: crypto.randomUUID(),
      role: "assistant",
      content: "Couldn't start the research run. Check your connection and try again.",
      timestamp: new Date(),
    });
  } finally {
    _researchPosts--;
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
export async function sendReviewMessageSSE(projectId: string, reviewId: string, content: string, attachments?: ChatAttachment[]): Promise<void> {
  try {
    await postReviewRun(projectId, reviewId, content, attachments?.length ? attachments : undefined);
  } catch {
    const store = useEditorStore.getState();
    store.setReviewChatProcessing(false);
  }
}
