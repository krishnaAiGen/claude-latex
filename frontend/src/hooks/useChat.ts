"use client";

import { useCallback, useEffect } from "react";
import { useEditorStore } from "@/store/editorStore";
import { useWebSocket } from "./useWebSocket";
import { fetchChatMessages, saveChatMessage } from "@/lib/api";
import type { ChatMessageData } from "@/lib/types";

export function useChat() {
  const {
    selectedText,
    selectionRange,
    selectionContext,
    addMessage,
    setMessages,
    setAgentProcessing,
    setPendingResponseStartedAt,
    clearStreamingContent,
    clearToolSteps,
    token,
    currentProjectId,
  } = useEditorStore();

  const { sendMessage: wsSend, stopStream } = useWebSocket();

  // Load persisted chat history on mount
  useEffect(() => {
    if (!token || !currentProjectId) return;

    fetchChatMessages(currentProjectId)
      .then((data) => {
        const msgs: ChatMessageData[] = data.messages.map((m: { id: string; role: "user" | "assistant"; content: string; created_at: string; context?: object; has_snapshot?: boolean }) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          timestamp: new Date(m.created_at),
          context: m.context || undefined,
          hasSnapshot: m.has_snapshot ?? false,
        }));
        setMessages(msgs);
      })
      .catch(console.error);
  }, [token, currentProjectId, setMessages]);

  const sendMessage = useCallback(
    (
      content: string,
      overrideContext?: {
        selected_text?: string;
        selection_range?: { start_line: number; end_line: number };
        selection_context?: string;
        comment_line?: number;
        comment_text?: string;
        attachments?: { attachment_id: string; filename: string; file_type: string; content: string }[];
        collection_refs?: { token: string; project_id: string; paper_id?: string }[];
      },
    ) => {
      const resolvedSelectedText = overrideContext?.selected_text ?? selectedText ?? null;
      const resolvedRange = overrideContext?.selection_range
        ?? (selectionRange ? { start_line: selectionRange.startLine, end_line: selectionRange.endLine } : null);
      const resolvedSelectionContext = overrideContext?.selection_context ?? selectionContext ?? undefined;

      const context = resolvedSelectedText
        ? {
            selected_text: resolvedSelectedText,
            selection_range: resolvedRange ?? { start_line: 0, end_line: 0 },
            ...(resolvedSelectionContext ? { selection_context: resolvedSelectionContext } : {}),
          }
        : undefined;

      // Add user message to store
      const userMsg: ChatMessageData = {
        id: crypto.randomUUID(),
        role: "user",
        content,
        timestamp: new Date(),
        context,
      };

      addMessage(userMsg);
      setAgentProcessing(true);
      setPendingResponseStartedAt(Date.now());
      clearStreamingContent();
      clearToolSteps();

      // Persist to DB
      const pid = useEditorStore.getState().currentProjectId;
      if (pid) saveChatMessage(pid, "user", content, context).catch(console.error);

      // Send via WebSocket
      wsSend(content, {
        selected_text: context?.selected_text || undefined,
        selection_range: context?.selection_range ?? undefined,
        selection_context: context?.selection_context ?? undefined,
        comment_line: overrideContext?.comment_line,
        comment_text: overrideContext?.comment_text,
        attachments: overrideContext?.attachments,
        collection_refs: overrideContext?.collection_refs,
      });
    },
    [
      selectedText,
      selectionRange,
      selectionContext,
      addMessage,
      setAgentProcessing,
      setPendingResponseStartedAt,
      clearStreamingContent,
      clearToolSteps,
      wsSend,
    ]
  );

  return { sendMessage, stopStream };
}
