"use client";

import { useEffect, useState } from "react";
import * as Y from "yjs";
import type { Text as YText } from "yjs";
import { CollabProvider } from "@/lib/yjs-provider";

// Shared key under which the LaTeX source lives in the Y.Doc. The backend
// (`collab_session.py`) uses the same key, so server-side text materialization
// for compile finds the right shared type.
export const DOC_ROOT_KEY = "source";

// Deterministic per-user color. Same input → same hue across reloads, so a
// collaborator's cursor doesn't change color every session. We use HSL with a
// fixed saturation/lightness so all colors are equally legible on both light
// and dark themes.
export function colorForUserId(userId: string): string {
  let h = 0;
  for (let i = 0; i < userId.length; i++) {
    h = (h * 31 + userId.charCodeAt(i)) | 0;
  }
  const hue = Math.abs(h) % 360;
  return `hsl(${hue}, 70%, 50%)`;
}

// Module-level handle to the current provider. useWebSocket reads this to
// forward incoming binary / awareness frames into Yjs. Lifetime mirrors the
// editor's project: replaced when the user opens a different paper.
export const activeCollabProvider: { current: CollabProvider | null } = { current: null };

interface UseCollabResult {
  ydoc: Y.Doc;
  ytext: YText;
  provider: CollabProvider;
}

interface LocalUser {
  id: string;
  name: string;
}

/**
 * Owns the lifecycle of a Y.Doc + CollabProvider scoped to one project.
 *
 * Implementation note — React 18 strict mode safety: every side effect lives
 * in `useEffect`, never in render/useMemo. Strict mode double-invokes effects
 * and tears down their resources between invocations. If we created the
 * provider in `useMemo` and destroyed it in `useEffect` cleanup, strict mode
 * would destroy the first provider then NOT re-run useMemo (cached value),
 * leaving `activeCollabProvider.current = null` permanently. This pattern
 * pairs create+destroy inside the same `useEffect`, so each strict-mode
 * remount produces a fresh, alive provider.
 *
 * The provider doesn't open its own WebSocket — it routes through the one
 * `useWebSocket` already owns via `getSocket`. Reconnection, JWT auth, and
 * presence stay in one place.
 */
export function useCollab(
  projectId: string | null,
  localUser: LocalUser | null,
  getSocket: () => WebSocket | null,
): UseCollabResult | null {
  const [result, setResult] = useState<UseCollabResult | null>(null);
  const localId = localUser?.id ?? null;
  const localName = localUser?.name ?? null;

  // Create / destroy the Y.Doc + provider for this (project, user) pair.
  // Re-runs whenever any identifying input changes. Strict mode's double-
  // invoke tears down and rebuilds the resource cleanly.
  useEffect(() => {
    if (!projectId || !localId) {
      setResult(null);
      return;
    }
    const ydoc = new Y.Doc();
    const ytext = ydoc.getText(DOC_ROOT_KEY);
    const provider = new CollabProvider(ydoc, {
      getSocket,
      localUser: {
        id: localId,
        name: localName || "Anonymous",
        color: colorForUserId(localId),
      },
    });
    activeCollabProvider.current = provider;
    setResult({ ydoc, ytext, provider });

    return () => {
      provider.destroy();
      ydoc.destroy();
      if (activeCollabProvider.current === provider) {
        activeCollabProvider.current = null;
      }
      // Don't setResult(null) here — the next mount's effect will replace
      // it via setResult(newResult), and calling setState during unmount
      // can warn under strict mode.
    };
  }, [projectId, localId, localName, getSocket]);

  // Kick off the Yjs sync handshake as soon as the provider exists AND the
  // WS is already open. The other path — provider exists before WS opens —
  // is covered by useWebSocket calling `requestSync()` from `ws.onopen`.
  useEffect(() => {
    if (!result) return;
    const ws = getSocket();
    if (ws && ws.readyState === WebSocket.OPEN) {
      result.provider.requestSync();
    }
  }, [result, getSocket]);

  return result;
}
