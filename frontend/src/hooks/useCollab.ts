"use client";

import { useEffect, useState } from "react";
import * as Y from "yjs";
import type { Map as YMap, Text as YText, XmlFragment as YXmlFragment } from "yjs";
import { CollabProvider, type CollabKind } from "@/lib/yjs-provider";

// Legacy shared key under which a single LaTeX Y.Text used to live. The
// backend now stores per-file Y.Texts in a Y.Map keyed by file path under
// DOC_FILES_KEY; this constant is kept for backwards compatibility with
// any external code that imports it, and the server migrates the legacy
// "source" entry into files["main.tex"] on first hydration.
export const DOC_ROOT_KEY = "source";

// Y.Map<string, Y.Text> under this key holds one Y.Text per file path in
// the project. Matches the backend `LATEX_FILES_KEY` in collab_session.py.
export const DOC_FILES_KEY = "files";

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
  /** Y.Map<string, Y.Text> keyed by file path. Each entry is the shared text
   *  for one file in the project. Callers should NOT mutate this map
   *  directly — use `getOrCreateFileText` so the lazy-seed logic stays
   *  consistent with the server-side migration. */
  filesMap: YMap<YText>;
  /** Lazily look up or create the Y.Text for a given file path. If the
   *  entry is missing and `initialContent` is provided, the new Y.Text is
   *  seeded with it inside a single Y.Doc transaction — this matches what
   *  the legacy server-side seed used to do for main.tex, but now happens
   *  per-file on the first client to open the file. */
  getOrCreateFileText: (filePath: string, initialContent?: string) => YText;
  provider: CollabProvider;
  /** True once the provider has received its first sync_step_2 from the
   *  server. Editor bindings MUST gate on this — calling
   *  getOrCreateFileText before initial sync creates an orphan Y.Text that
   *  loses conflict resolution against the server's existing entry, so all
   *  the user's edits end up in a detached shared type and never appear
   *  in materialize_file_text. */
  synced: boolean;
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
      // Y.Map<string, Y.Text> keyed by file path. Entries are created lazily
      // by getOrCreateFileText below as the user opens each file. The
      // server-side session may have pre-populated entries from a previous
      // snapshot (or from the legacy "source" migration) — both cases are
      // transparent to the caller.
      const filesMap = ydoc.getMap<YText>(DOC_FILES_KEY);

      const getOrCreateFileText = (filePath: string, initialContent?: string): YText => {
        // Fast path: entry already exists (either from a peer's session, a
        // hydrated snapshot, or a previous call in this session).
        const existing = filesMap.get(filePath);
        if (existing) return existing;
        // Race-tolerant create: wrap in a transact so the map mutation and
        // initial-text insert ship as one Yjs update. If two clients race
        // here Y.Map's last-writer-wins picks one Y.Text; both started from
        // the same S3 content so the visible result converges, and the
        // losing client rebinds via the editor-build effect on next render.
        let fresh!: YText;
        ydoc.transact(() => {
          // Re-check inside the transact — another local caller may have
          // beaten us between the get() above and here.
          const inner = filesMap.get(filePath);
          if (inner) {
            fresh = inner;
            return;
          }
          fresh = new Y.Text();
          filesMap.set(filePath, fresh);
          if (initialContent) fresh.insert(0, initialContent);
        });
        return fresh;
      };

      setResult({
        kind: "latex",
        ydoc,
        filesMap,
        getOrCreateFileText,
        provider,
        synced: provider.synced,
      });
    } else {
      const xmlFragment = ydoc.getXmlFragment(TIPTAP_FRAGMENT_KEY);
      setResult({ kind: "research", ydoc, xmlFragment, provider });
    }

    // Flip `synced` on the result when the first sync_step_2 arrives.
    // EditorPanel's editor-build effect uses this as a dep so the yCollab
    // binding only attaches AFTER the server's state is applied — without
    // this gate, the binding races with sync_step_2 and ends up attached
    // to an orphan Y.Text that the Y.Map conflict resolution leaves
    // unreferenced. Only meaningful for latex; research consumers don't
    // gate on it.
    const unsubSynced = provider.onSynced(() => {
      setResult((prev) => {
        // Stale-effect guard: if a re-mount has already replaced the
        // provider, don't clobber the new result with our old one.
        if (!prev || prev.provider !== provider) return prev;
        if (prev.kind === "latex") return { ...prev, synced: true };
        return prev;
      });
    });

    return () => {
      unsubSynced();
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
