"use client";

import { useEffect, useRef, useCallback } from "react";
import { Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useChat } from "@/hooks/useChat";
import { useEntitlements } from "@/hooks/useEntitlements";
import ChatMessage from "./ChatMessage";
import ChatInput from "./ChatInput";
import ToolTimeline, { ScholarStatus } from "./ToolTimeline";
import ChatSwitcherHeader from "./ChatSwitcherHeader";
import { MULTI_CHAT } from "@/lib/features";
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
  const { messages, isAgentProcessing, streamingContent, toolSteps, selectedModel, currentProjectId, messageServerIds, startReview } = useEditorStore();
  const { sendMessage, stopStream } = useChat();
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
      let currentContent: string | undefined;
      const provider = activeCollabProviders.latex;
      if (provider) {
        const filesMap = provider.doc.getMap<Y.Text>(DOC_FILES_KEY);
        const ytext = filesMap.get(useEditorStore.getState().activeFilePath);
        if (ytext) currentContent = ytext.toString();
      }
      startReview(snap.content, null, currentContent, true);
    } catch {
      console.error("Failed to load snapshot for message", serverId);
    }
  }, [currentProjectId, messageServerIds, startReview]);

  // Fork: branch a new chat from this message, copying the conversation up to it.
  // The forked chat's id (a DB UUID) is what the backend expects; history-loaded
  // messages already carry their server id, and the active chat's persisted
  // messages map 1:1, so we look up the server id when we have a client→server map.
  const handleFork = useCallback(async (clientMsgId: string) => {
    const pid = useEditorStore.getState().currentProjectId;
    const chatId = useEditorStore.getState().activeWritingChatId;
    if (!pid || !chatId) return;
    const serverId = useEditorStore.getState().messageServerIds[clientMsgId] ?? clientMsgId;
    try {
      const { forkWritingChat } = await import("@/lib/chatActions");
      await forkWritingChat(pid, chatId, serverId);
    } catch (e) {
      console.error("Failed to fork chat", e);
    }
  }, []);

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
  }, [messages, streamingContent, toolSteps]);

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
        {MULTI_CHAT && currentProjectId ? (
          <ChatSwitcherHeader projectId={currentProjectId} />
        ) : (
          <span>Latex AI Assistant</span>
        )}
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
            onFork={MULTI_CHAT && currentProjectId ? handleFork : undefined}
          />
        ))}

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
              <div style={{ padding: "10px 12px", borderRadius: 10, background: "var(--paper)", border: "1px solid var(--rule)" }}>
                <div style={{ fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginBottom: 6, display: "flex", alignItems: "center", gap: 5 }}>
                  🔍 <span>tool activity · {toolSteps.length} step{toolSteps.length !== 1 ? "s" : ""}</span>
                </div>
                <ToolTimeline entries={toolSteps} isRunning={isAgentProcessing && !streamingContent} />
              </div>
            </div>
          </div>
        )}

        {/* Streaming response — left-aligned, no bubble, matches the AI-message layout */}
        {isAgentProcessing && streamingContent && (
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
                {streamingContent}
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
        {isAgentProcessing && !streamingContent && toolSteps.length === 0 && (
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
