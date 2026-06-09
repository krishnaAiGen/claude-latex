"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";
import { useWebSocket } from "@/hooks/useWebSocket";

type WebSocketContextValue = ReturnType<typeof useWebSocket>;

const WebSocketContext = createContext<WebSocketContextValue | null>(null);

/**
 * Owns the single editor WebSocket for the whole project session.
 *
 * Mounted ONCE in the editor route layout (above the appMode branch in
 * editor/[projectId]/page.tsx), so switching writing / research / review — or
 * any chat-panel re-render — no longer unmounts the socket and forces a
 * reconnect + full Yjs re-sync. Chat and collab consumers read the shared
 * instance via `useWebSocketContext()` instead of each calling `useWebSocket()`
 * (which would open its own competing socket).
 *
 * The socket itself is still reached by the Yjs collab providers through the
 * module-level `activeWebSocket` singleton (see useCollab/EditorPanel), so that
 * path is unaffected by where this provider sits in the tree.
 */
export function WebSocketProvider({ children }: { children: ReactNode }) {
  const ws = useWebSocket();
  // `useWebSocket` returns a new object literal each render, but every function
  // on it is a stable useCallback. Memoize on those identities so context
  // consumers don't re-render when an unrelated parent state change re-renders
  // the provider.
  const value = useMemo(
    () => ({ ...ws }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      ws.sendMessage,
      ws.sendResearchMessage,
      ws.sendStopResearch,
      ws.sendAnswerNow,
      ws.sendGetResearchStatus,
      ws.stopStream,
    ],
  );
  return <WebSocketContext.Provider value={value}>{children}</WebSocketContext.Provider>;
}

/**
 * Consume the shared editor WebSocket. Throws if used outside the provider so a
 * mis-mounted consumer fails loudly instead of silently opening nothing.
 */
export function useWebSocketContext(): WebSocketContextValue {
  const ctx = useContext(WebSocketContext);
  if (ctx === null) {
    throw new Error("useWebSocketContext must be used within <WebSocketProvider>");
  }
  return ctx;
}
