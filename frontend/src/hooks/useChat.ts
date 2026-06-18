"use client";

import { useCallback, useEffect } from "react";
import { useEditorStore } from "@/store/editorStore";
import { useWebSocketContext } from "@/components/WebSocketProvider";
import { fetchChatMessages, saveChatMessage } from "@/lib/api";
import { CHAT_SSE } from "@/lib/features";
import { useChatStream, sendChatMessageSSE, stopChatSSE } from "@/hooks/useChatStream";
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

  const { sendMessage: wsSend, stopStream: wsStopStream } = useWebSocketContext();

  // Hold the writing-mode SSE chat stream open when the hybrid flag is on. When
  // CHAT_SSE is false this is a no-op and chat runs over the WebSocket instead.
  useChatStream(CHAT_SSE);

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

      // Persist the user turn to DB (both transports).
      const pid = useEditorStore.getState().currentProjectId;
      if (pid) saveChatMessage(pid, "user", content, context).catch(console.error);

      if (CHAT_SSE) {
        // Hybrid path: start the run over HTTP+SSE. The open stream (held by
        // useChatStream) delivers events; sendChatMessageSSE handles the
        // processing/streaming reset + rewind baseline.
        if (!pid) return;
        const { selectedModel, activeFilePath, paraphraserEnabled, paraphraserParams } = useEditorStore.getState();
        const refs = overrideContext?.collection_refs?.map(({ project_id, paper_id }) => ({
          project_id,
          ...(paper_id ? { paper_id } : {}),
        }));
        sendChatMessageSSE(
          pid,
          content,
          {
            selected_text: context?.selected_text || undefined,
            selection_range: context?.selection_range ?? undefined,
            selection_context: context?.selection_context ?? undefined,
            comment_line: overrideContext?.comment_line,
            comment_text: overrideContext?.comment_text,
            active_file_path: activeFilePath,
            attachments: overrideContext?.attachments,
            // Mode 2 — same flag as the WS path; omitted when off (zero-overhead bypass).
            ...(paraphraserEnabled
              ? {
                  paraphrase: {
                    enabled: true,
                    params: {
                      intensity: paraphraserParams.intensity,
                      register: paraphraserParams.register,
                      reading_level: paraphraserParams.readingLevel,
                      preserve_terms: paraphraserParams.preserveTerms,
                    },
                  },
                }
              : {}),
          },
          selectedModel,
          refs,
        );
        return;
      }

      // Legacy WebSocket path.
      setAgentProcessing(true);
      setPendingResponseStartedAt(Date.now());
      clearStreamingContent();
      clearToolSteps();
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

  const stopStream = useCallback(() => {
    if (CHAT_SSE) {
      const pid = useEditorStore.getState().currentProjectId;
      if (pid) stopChatSSE(pid);
      return;
    }
    wsStopStream();
  }, [wsStopStream]);

  return { sendMessage, stopStream };
}
