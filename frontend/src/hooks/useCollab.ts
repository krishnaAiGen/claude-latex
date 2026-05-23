"use client";

import { useEffect, useState } from "react";
import * as Y from "yjs";
import type { Text as YText, XmlFragment as YXmlFragment } from "yjs";
import { CollabProvider, type CollabKind } from "@/lib/yjs-provider";

// Shared key under which the LaTeX source lives in the Y.Doc. The backend
// (`collab_session.py`) uses the same key, so server-side text materialization
// for compile finds the right shared type.
export const DOC_ROOT_KEY = "source";

// Tiptap's Collaboration extension default field name. The Y.XmlFragment
// is created lazily by the Collaboration extension on first edit.
export const TIPTAP_FRAGMENT_KEY = "default";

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

// Module-level registry of live providers, keyed by collab kind. useWebSocket
// reads this to forward incoming binary frames / awareness JSON into the
// correct Y.Doc. A given browser tab has at most one provider per kind: the
// latex one mounts when the LaTeX editor renders; the research one mounts
// when the research-notes tab renders.
export const activeCollabProviders: Record<CollabKind, CollabProvider | null> = {
  latex: null,
  research: null,
};

interface UseCollabLatexResult {
  kind: "latex";
  ydoc: Y.Doc;
  ytext: YText;
  provider: CollabProvider;
}

interface UseCollabResearchResult {
  kind: "research";
  ydoc: Y.Doc;
  xmlFragment: YXmlFragment;
  provider: CollabProvider;
}

export type UseCollabResult = UseCollabLatexResult | UseCollabResearchResult;

interface LocalUser {
  id: string;
  name: string;
}

interface UseCollabOpts {
  kind?: CollabKind;
}

/**
 * Owns the lifecycle of a Y.Doc + CollabProvider scoped to one project + kind.
 *
 * Implementation note — React 18 strict mode safety: every side effect lives
 * in `useEffect`, never in render/useMemo. Strict mode double-invokes effects
 * and tears down their resources between invocations. If we created the
 * provider in `useMemo` and destroyed it in `useEffect` cleanup, strict mode
 * would destroy the first provider then NOT re-run useMemo (cached value),
 * leaving the active-provider slot null permanently. This pattern pairs
 * create+destroy inside the same `useEffect`, so each strict-mode remount
 * produces a fresh, alive provider.
 *
 * The provider doesn't open its own WebSocket — it routes through the one
 * `useWebSocket` already owns via `getSocket`. Reconnection, JWT auth, and
 * presence stay in one place. The WS dispatches binary frames to the right
 * provider by tag range (latex=0x01-0x03, research=0x11-0x13).
 */
export function useCollab(
  projectId: string | null,
  localUser: LocalUser | null,
  getSocket: () => WebSocket | null,
  opts: UseCollabOpts = {},
): UseCollabResult | null {
  const kind: CollabKind = opts.kind ?? "latex";
  const [result, setResult] = useState<UseCollabResult | null>(null);
  const localId = localUser?.id ?? null;
  const localName = localUser?.name ?? null;

  // Create / destroy the Y.Doc + provider for this (project, user, kind) triple.
  // Re-runs whenever any identifying input changes. Strict mode's double-
  // invoke tears down and rebuilds the resource cleanly.
  useEffect(() => {
    if (!projectId || !localId) {
      setResult(null);
      return;
    }
    const ydoc = new Y.Doc();
    const provider = new CollabProvider(ydoc, {
      kind,
      getSocket,
      localUser: {
        id: localId,
        name: localName || "Anonymous",
        color: colorForUserId(localId),
      },
    });
    activeCollabProviders[kind] = provider;

    // Tell the server we want this kind. Latex is always active; research is
    // opt-in. Idempotent on the server, safe to send unconditionally.
    if (kind === "research") {
      const ws = getSocket();
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: "subscribe_collab", kind: "research" }));
      }
    }

    if (kind === "latex") {
      const ytext = ydoc.getText(DOC_ROOT_KEY);
      setResult({ kind: "latex", ydoc, ytext, provider });
    } else {
      const xmlFragment = ydoc.getXmlFragment(TIPTAP_FRAGMENT_KEY);
      setResult({ kind: "research", ydoc, xmlFragment, provider });
    }

    return () => {
      provider.destroy();
      ydoc.destroy();
      if (activeCollabProviders[kind] === provider) {
        activeCollabProviders[kind] = null;
      }
      // Don't setResult(null) here — the next mount's effect will replace
      // it via setResult(newResult), and calling setState during unmount
      // can warn under strict mode.
    };
  }, [projectId, localId, localName, getSocket, kind]);

  // Kick off the Yjs sync handshake as soon as the provider exists AND the
  // WS is already open. The other path — provider exists before WS opens —
  // is covered by useWebSocket calling `requestSync()` from `ws.onopen`.
  useEffect(() => {
    if (!result) return;
    const ws = getSocket();
    if (ws && ws.readyState === WebSocket.OPEN) {
      // Research provider also needs the server to know about it before
      // syncing — re-send subscribe in case the open happened mid-mount.
      if (result.kind === "research") {
        ws.send(JSON.stringify({ type: "subscribe_collab", kind: "research" }));
      }
      result.provider.requestSync();
    }
  }, [result, getSocket]);

  return result;
}
