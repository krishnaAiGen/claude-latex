"use client";

import { useEffect, useRef, useCallback } from "react";
import { Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useChat } from "@/hooks/useChat";
import { useEntitlements } from "@/hooks/useEntitlements";
import ChatMessage from "./ChatMessage";
import ThinkingBlock from "./ThinkingBlock";
import { joinThoughts, splitLive } from "@/lib/liveThinking";
import ChatInput from "./ChatInput";
import ToolTimeline, { ScholarStatus } from "./ToolTimeline";
import AgentTodoList from "./AgentTodoList";
import { getSnapshot } from "@/lib/api";
import * as Y from "yjs";
import { activeCollabProviders, DOC_FILES_KEY } from "@/hooks/useCollab";

const SUGGESTIONS = [
  "Write introduction section on federated learning with citations @scholar",
  "Write mathematical derivation of federated inference",
  "Change author name to David and affiliation to Stanford University",
  "Change the paper to IEEE format",
];

export default function ChatPanel() {
  const { messages, isAgentProcessing, streamingContent, streamingReasoning, stepNarration, unifiedReview, toolSteps, selectedModel, currentProjectId, messageServerIds, startReview, agentTodos, queuedSteering } = useEditorStore();
  const { sendMessage, stopStream } = useChat();
  const live = splitLive(streamingContent, stepNarration !== null);
  const thinking = joinThoughts(streamingReasoning, live.thinking);
  // canUseAI = role allows AI AND owner pays (paid plan). aiTooltip is the
  // user-facing reason — populated only when canUseAI is false, so we wire
  // both as the ChatInput disabled gate. See [useEntitlements.ts] for the
  // exact role × plan × ownerPlan resolution.
  const { canUseAI, aiTooltip, hasFeature } = useEntitlements();
  // Rewind (undo agent edits) is a Plus+ feature (draft_system). Below it the
  // button is hidden entirely; the backend also guards the snapshot/rewind path.
  const canRewind = hasFeature("draft_system");
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const userScrolledUp = useRef(false);

  const handleRewind = useCallback(async (clientMsgId: string) => {
    if (!currentProjectId) return;
    // For history-loaded messages, id IS the DB UUID. For session messages, look up the mapping.
    const serverId = messageServerIds[clientMsgId] ?? clientMsgId;
    try {
      const snap = await getSnapshot(currentProjectId, serverId);
      const active = useEditorStore.getState().activeFilePath;
      let currentContent: string | undefined;
      const provider = activeCollabProviders.latex;
      if (provider) {
        const filesMap = provider.doc.getMap<Y.Text>(DOC_FILES_KEY);
        const ytext = filesMap.get(active);
        if (ytext) currentContent = ytext.toString();
      }

      // A turn can touch several files (the .tex gets the \cite, the .bib gets
      // the entry), and autonomous mode applies them with no review step. The
      // review banner is single-file, so restore the ACTIVE file through it —
      // the user sees that diff — and name the others explicitly rather than
      // half-undoing in silence, which would leave the document in a state the
      // user never saw. Restoring them needs the banner to go multi-file.
      const others = Object.keys(snap.files ?? {}).filter((f) => f !== active);
      // Prefer the snapshot's own copy of the active file when it has one.
      const activeBaseline = snap.files?.[active] ?? snap.content;
      startReview(activeBaseline, null, currentContent, true);
      if (others.length) {
        // Surfaced in the chat rather than a toast: there is no shared toast
        // store, and this belongs next to the turn it describes anyway.
        useEditorStore.getState().addMessage({
          id: crypto.randomUUID(),
          role: "assistant",
          content:
            `Rewind restored **${active}**. This turn also edited ` +
            `${others.map((f) => `\`${f}\``).join(", ")} — those are unchanged. ` +
            `Open each one and rewind from there if you want the whole turn undone.`,
          timestamp: new Date(),
        });
      }
    } catch {
      console.error("Failed to load snapshot for message", serverId);
    }
  }, [currentProjectId, messageServerIds, startReview]);

  // Track if user scrolled up (to prevent forced auto-scroll)
  const handleScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    userScrolledUp.current = distFromBottom > 100;
  }, []);

  // Auto-scroll to bottom — only if user is near the bottom
  useEffect(() => {
    if (!userScrolledUp.current) {
      messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages, streamingContent, streamingReasoning, toolSteps]);

  // Reset scroll lock when agent finishes
  useEffect(() => {
    if (!isAgentProcessing) {
      userScrolledUp.current = false;
    }
  }, [isAgentProcessing]);

  // Handle AI actions dispatched from comment cards
  useEffect(() => {
    const handler = (e: Event) => {
      const { message, commentLine, commentText } = (e as CustomEvent).detail as {
        message: string;
        commentLine?: number;
        commentText?: string;
      };
      const overrideContext = commentLine != null
        ? { comment_line: commentLine, comment_text: commentText }
        : undefined;
      sendMessage(message, overrideContext);
    };
    window.addEventListener("comment-ai-action", handler);
    return () => window.removeEventListener("comment-ai-action", handler);
  }, [sendMessage]);

  // Handle "Fix with AI" from compilation error panel
  useEffect(() => {
    const handler = (e: Event) => {
      const { message } = (e as CustomEvent).detail as { message: string };
      sendMessage(message);
    };
    window.addEventListener("fix-compilation-errors", handler);
    return () => window.removeEventListener("fix-compilation-errors", handler);
  }, [sendMessage]);

  return (
    <div className="h-full flex flex-col">
      {/* Header */}
      <div
        className="flex items-center gap-2 px-3 py-1 text-xs border-b"
        style={{
          backgroundColor: "var(--bg-3)",
          borderColor: "var(--rule)",
          color: "var(--ink-3)",
        }}
      >
        <Sparkles size={14} style={{ color: "var(--ok)" }} />
        <span>Latex AI Assistant</span>
      </div>

      {/* Messages */}
      <div
        ref={scrollContainerRef}
        className="flex-1 overflow-y-auto"
        onScroll={handleScroll}
      >
        {messages.length === 0 && !isAgentProcessing && (
          <div className="flex items-center justify-center h-full p-6">
            <div className="text-center max-w-xs">
              <Sparkles
                size={40}
                className="mx-auto mb-3"
                style={{ color: "var(--ink-3)" }}
              />
              <p
                className="text-sm mb-2"
                style={{ color: "var(--ink)" }}
              >
                Academic OS Assistant
              </p>
              <p
                className="text-xs leading-relaxed"
                style={{ color: "var(--ink-3)" }}
              >
                Type instructions like &quot;add a table of contents&quot; or
                select code in the editor and ask to modify it.
              </p>
            </div>
          </div>
        )}

        {messages.map((msg, i) => (
          <ChatMessage
            key={msg.id}
            message={msg}
            priorMessages={messages.slice(0, i)}
            model={selectedModel}
            projectId={currentProjectId}
            onRewind={canRewind ? handleRewind : undefined}
          />
        ))}

        {/* The agent's plan for this turn, above the tool chatter — it answers
            "is this on track?", which the tool list does not. */}
        {isAgentProcessing && agentTodos.length > 0 && (
          <div className="px-4 pt-3 animate-fadeIn" style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
            <div className="w-6 h-6 flex-shrink-0" />
            <div style={{ flex: 1, minWidth: 0, maxWidth: "calc(100% - 36px)" }}>
              <AgentTodoList todos={agentTodos} />
            </div>
          </div>
        )}

        {/* Mid-run steering: the server queued what the user typed and will hand
            it to the agent at its next tool boundary. Shown so a queued message
            does not look dropped. */}
        {queuedSteering.length > 0 && (
          <div className="px-4 pt-2 animate-fadeIn" style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
            <div className="w-6 h-6 flex-shrink-0" />
            <div style={{ flex: 1, minWidth: 0, maxWidth: "calc(100% - 36px)" }}>
              <div style={{ padding: "7px 10px", borderRadius: 10, background: "color-mix(in oklab, var(--accent) 8%, var(--paper))", border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--rule))", fontSize: 11.5, color: "var(--ink-2)", lineHeight: 1.45 }}>
                <div style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-3)", marginBottom: 3 }}>
                  queued · delivered at the agent&apos;s next step
                </div>
                {queuedSteering.map((m, i) => (
                  <div key={i}>{m}</div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* Tool progress timeline — left-aligned card, sits inside the assistant column */}
        {isAgentProcessing && toolSteps.length > 0 && (
          <div className="px-4 py-3 animate-fadeIn" style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
            <div
              className="w-6 h-6 rounded flex items-center justify-center flex-shrink-0 mt-0.5"
              style={{ background: "conic-gradient(from 210deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))" }}
            >
              <Sparkles size={14} color="white" />
            </div>
            <div style={{ flex: 1, minWidth: 0, maxWidth: "calc(100% - 36px)" }}>
              <div style={{ padding: "10px 12px", borderRadius: 12, background: "var(--paper)", border: "1px solid var(--rule)" }}>
                <div style={{ fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginBottom: 6, display: "flex", alignItems: "center", gap: 5 }}>
                  🔍 <span>tool activity · {toolSteps.length} step{toolSteps.length !== 1 ? "s" : ""}</span>
                </div>
                <ToolTimeline entries={toolSteps} isRunning={isAgentProcessing && !live.answer} />
              </div>
            </div>
          </div>
        )}

        {/* One box for the whole turn. It stays while an edit waits for an answer. */}
        {(isAgentProcessing || unifiedReview) && thinking && (
          <div className="px-4 pt-3" style={{ paddingLeft: 50 }}>
            <ThinkingBlock text={thinking} live={isAgentProcessing && !live.answer} />
          </div>
        )}

        {/* Streaming response — left-aligned, no bubble, matches the AI-message layout */}
        {isAgentProcessing && live.answer && (
          <div className="px-4 py-3 animate-fadeIn" style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
            <div
              className="w-6 h-6 rounded flex items-center justify-center flex-shrink-0 mt-0.5"
              style={{ background: "conic-gradient(from 210deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))" }}
            >
              <Sparkles size={14} color="white" />
            </div>
            <div style={{ flex: 1, minWidth: 0, maxWidth: "calc(100% - 36px)" }}>
              <p
                className="text-sm whitespace-pre-wrap"
                style={{ color: "var(--ink)", lineHeight: 1.5, margin: 0 }}
              >
                {live.answer}
              </p>
              {/* Keep the stream feeling alive during token gaps — the breathing
                  "Scholaring…" indicator sits just below the streamed text. */}
              <div style={{ marginTop: 6 }}>
                <ScholarStatus inline />
              </div>
            </div>
          </div>
        )}

        {/* Processing indicator with animated dots (only when no tools and no streaming) */}
        {isAgentProcessing && !live.answer && !thinking && toolSteps.length === 0 && (
          <div
            className="px-4 py-3 flex items-center gap-3 animate-fadeIn"
            style={{ color: "var(--ink-3)" }}
          >
            <div className="flex items-center gap-1.5">
              <span className="thinking-dot" />
              <span className="thinking-dot" />
              <span className="thinking-dot" />
            </div>
            <span className="text-xs">AI is thinking</span>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Starter prompt chips — only when chat is empty */}
      {messages.length === 0 && !isAgentProcessing && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 5, padding: "0 10px 8px" }}>
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              className="btn ghost sm"
              style={{ border: "1px solid var(--rule)", fontSize: 11, padding: "4px 9px" }}
              disabled={!canUseAI}
              title={!canUseAI ? aiTooltip : undefined}
              onClick={() => window.dispatchEvent(new CustomEvent("chat-prefill", { detail: { text: s } }))}
            >
              <Sparkles size={10} style={{ color: "var(--accent)" }} /> {s}
            </button>
          ))}
        </div>
      )}

      {/* Input with stop button. `disabled` is the role/plan gate — when set,
          ChatInput swaps the placeholder/tooltip to `disabledReason` and
          disables the textarea, send, and attach buttons. Server still
          enforces the same gate via the `role_blocked` WS error, so this
          is purely UX. */}
      <ChatInput
        onSend={(content, attachments, mentions) => {
          const ctx = (attachments || mentions)
            ? { attachments, collection_refs: mentions }
            : undefined;
          sendMessage(content, ctx);
        }}
        onStop={stopStream}
        disabled={!canUseAI}
        disabledReason={aiTooltip}
      />
    </div>
  );
}
