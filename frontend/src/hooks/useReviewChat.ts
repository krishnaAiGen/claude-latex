"use client";

import { useCallback, useEffect, useRef } from "react";
import { useEditorStore } from "@/store/editorStore";
import { getToken } from "@/lib/auth";
import { CHAT_SSE, MULTI_CHAT } from "@/lib/features";
import { fetchReviewSessions } from "@/lib/api";
import { useReviewChatStream, sendReviewMessageSSE, flushReviewStream } from "@/hooks/useChatStream";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const WS_BASE = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000";

interface ReviewChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  created_at?: string;
}

/**
 * Hook for review-specific chat. Completely separate from editor chat.
 * Messages are keyed by reviewId, sent via review_chat_message WebSocket type.
 */
export function useReviewChat() {
  const {
    reviewId,
    reviewChatMessages,
    reviewChatStreaming,
    isReviewChatProcessing,
    addReviewChatMessage,
    setReviewChatMessages,
    setReviewChatProcessing,
    currentProjectId,
    activeReviewSessionId,
    setReviewChatSessions,
    setActiveReviewSessionId,
  } = useEditorStore();

  const wsRef = useRef<WebSocket | null>(null);
  const loadedRef = useRef<string | null>(null);
  const pendingRef = useRef<string | null>(null); // queued message while WS connects

  // When CHAT_SSE is on, review chat runs over HTTP+SSE: hold the kind=review
  // stream open and route sends to POST. The legacy per-hook WebSocket below is
  // skipped entirely in that mode.
  useReviewChatStream(CHAT_SSE);

  // Multi-chat: load this review's chat sessions and pick an active one (the
  // server returns a default "Main" session when none exists yet).
  useEffect(() => {
    if (!MULTI_CHAT || !reviewId || !currentProjectId) return;
    let cancelled = false;
    fetchReviewSessions(currentProjectId, reviewId)
      .then(({ sessions }) => {
        if (cancelled) return;
        setReviewChatSessions(sessions);
        const cur = useEditorStore.getState().activeReviewSessionId;
        if (sessions.length > 0 && !sessions.some((s) => s.id === cur)) {
          setActiveReviewSessionId(sessions[0].id);
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [reviewId, currentProjectId, setReviewChatSessions, setActiveReviewSessionId]);

  // Load chat history on reviewId / active-session change
  useEffect(() => {
    if (!reviewId || !currentProjectId) return;
    if (MULTI_CHAT && !activeReviewSessionId) return; // wait for a session
    const key = MULTI_CHAT ? `${reviewId}:${activeReviewSessionId}` : reviewId;
    if (loadedRef.current === key) return;
    loadedRef.current = key;

    const token = getToken();
    if (!token) return;

    const qs = MULTI_CHAT && activeReviewSessionId ? `?session_id=${encodeURIComponent(activeReviewSessionId)}` : "";
    fetch(`${API_BASE}/api/projects/${currentProjectId}/review/${reviewId}/chat${qs}`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(r => r.ok ? r.json() : [])
      .then((msgs: ReviewChatMessage[]) => {
        setReviewChatMessages(msgs.map(m => ({
          id: m.id,
          role: m.role,
          content: m.content,
          timestamp: new Date(m.created_at || Date.now()),
        })));
      })
      .catch(() => setReviewChatMessages([]));
  }, [reviewId, currentProjectId, activeReviewSessionId, setReviewChatMessages]);

  // Ensure WebSocket is connected (pre-connect on mount)
  const ensureWs = useCallback((): WebSocket | null => {
    if (!currentProjectId) return null;

    // Reuse existing open connection
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      return wsRef.current;
    }

    // Already connecting — don't create another
    if (wsRef.current && wsRef.current.readyState === WebSocket.CONNECTING) {
      return wsRef.current;
    }

    const token = getToken();
    if (!token) return null;

    // JWT auth moved off the URL (audit C4). See lib/ws.ts for the same pattern.
    const ws = new WebSocket(
      `${WS_BASE}/ws?project_id=${encodeURIComponent(currentProjectId)}`,
      ["scholarsk.jwt.v1", token],
    );

    ws.onopen = () => {
      // Send any queued message
      if (pendingRef.current) {
        ws.send(pendingRef.current);
        pendingRef.current = null;
      }
    };

    ws.onmessage = (evt) => {
      try {
        const data = JSON.parse(evt.data);
        const store = useEditorStore.getState();

        switch (data.type) {
          case "review_chat_thinking":
            store.setReviewChatProcessing(true);
            break;

          case "review_chat_delta":
            store.appendReviewChatStreaming(data.content || "");
            break;

          case "review_chat_response":
            store.setReviewChatProcessing(false);
            store.clearReviewChatStreaming();
            store.addReviewChatMessage({
              id: `ai-${Date.now()}`,
              role: "assistant",
              content: data.content || "",
              timestamp: new Date(),
            });
            break;

          case "error":
            store.setReviewChatProcessing(false);
            store.clearReviewChatStreaming();
            store.addReviewChatMessage({
              id: `err-${Date.now()}`,
              role: "assistant",
              content: "Something went wrong. Please try again later.",
              timestamp: new Date(),
            });
            break;
        }
      } catch {
        // ignore parse errors
      }
    };

    ws.onerror = () => {
      useEditorStore.getState().setReviewChatProcessing(false);
    };

    ws.onclose = () => {
      if (wsRef.current === ws) wsRef.current = null;
    };

    wsRef.current = ws;
    return ws;
  }, [currentProjectId]);

  // Pre-connect WebSocket on mount (legacy path only — SSE uses its own stream)
  useEffect(() => {
    if (!CHAT_SSE && currentProjectId) ensureWs();
  }, [currentProjectId, ensureWs]);

  const sendMessage = useCallback((content: string) => {
    if (!content.trim() || !reviewId) return;

    // Add user message to local state immediately
    addReviewChatMessage({
      id: `user-${Date.now()}`,
      role: "user",
      content,
      timestamp: new Date(),
    });
    setReviewChatProcessing(true);

    if (CHAT_SSE) {
      // Hybrid path: start the run over HTTP; the open kind=review SSE stream
      // delivers review_chat_thinking/delta/response.
      const pid = useEditorStore.getState().currentProjectId;
      if (pid) sendReviewMessageSSE(pid, reviewId, content);
      return;
    }

    const payload = JSON.stringify({
      type: "review_chat_message",
      review_id: reviewId,
      content,
      session_id: useEditorStore.getState().activeReviewSessionId,
    });

    const ws = ensureWs();
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(payload);
    } else {
      // Queue message — will be sent when WebSocket opens
      pendingRef.current = payload;
    }
  }, [reviewId, addReviewChatMessage, ensureWs, setReviewChatProcessing]);

  const stopStreaming = useCallback(() => {
    if (CHAT_SSE) {
      // No WS to close; save the partial and stop locally. The server task
      // finishes on its own (review chat is short and uninterruptible in v1).
      // Flush any rAF-buffered tokens first so the saved partial is complete.
      flushReviewStream();
      const store = useEditorStore.getState();
      if (store.reviewChatStreaming) {
        store.addReviewChatMessage({
          id: `ai-${Date.now()}`,
          role: "assistant",
          content: store.reviewChatStreaming + "\n\n*(stopped)*",
          timestamp: new Date(),
        });
      }
      store.setReviewChatProcessing(false);
      store.clearReviewChatStreaming();
      return;
    }
    // Close and reconnect to abort the current stream
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    const store = useEditorStore.getState();
    // Save whatever was streamed so far as the response
    if (store.reviewChatStreaming) {
      store.addReviewChatMessage({
        id: `ai-${Date.now()}`,
        role: "assistant",
        content: store.reviewChatStreaming + "\n\n*(stopped)*",
        timestamp: new Date(),
      });
    }
    store.setReviewChatProcessing(false);
    store.clearReviewChatStreaming();
    // Reconnect for future messages
    ensureWs();
  }, [ensureWs]);

  return {
    messages: reviewChatMessages,
    streamingContent: reviewChatStreaming,
    isProcessing: isReviewChatProcessing,
    sendMessage,
    stopStreaming,
  };
}
