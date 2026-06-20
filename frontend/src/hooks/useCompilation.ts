"use client";

import { useCallback } from "react";
import { useEditorStore } from "@/store/editorStore";
import { editorViewRef } from "./useDocument";
import { activeWebSocket } from "./useWebSocket";

export function useCompilation() {
  const {
    setCompilationStatus,
    setCompilationErrors,
  } = useEditorStore();

  /**
   * Send a compile request over the project's WebSocket. The backend
   * (run_collab_compile) materializes the current Y.Doc state, runs
   * pdflatex, and broadcasts the result to every collaborator — so we
   * don't await a response here. The PDF URL and any errors arrive
   * later via `compile_status` messages handled in useWebSocket.ts.
   */
  const compile = useCallback(() => {
    const pid = useEditorStore.getState().currentProjectId;
    if (!pid) return;

    // Sync editor → store for non-collab consumers (DraftStatusChip,
    // OutlinePanel, SourceControlPanel). In collab mode this content is
    // already mirrored by Y.Doc; the call is harmless either way.
    const content = editorViewRef.current?.state.doc.toString() ?? "";
    useEditorStore.getState().setLatexContent(content);

    setCompilationStatus("compiling");
    setCompilationErrors([]);
    // The user just chose to compile — any pending peer-compile hint is now
    // moot. Clear it so the chip doesn't sit there during/after our own run.
    useEditorStore.getState().setPeerCompileHint(null);

    const ws = activeWebSocket.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      // WS not ready — surface as a transient error rather than silently
      // dropping. The next reconnect will resync state.
      setCompilationStatus("error");
      setCompilationErrors([
        { line: null, message: "Not connected — try again in a moment.", file: null },
      ]);
      return;
    }
    // Include the active file path so the backend compiles the file the
    // user is actually editing (not always main.tex). Falls back to
    // main.tex on the backend when omitted, for legacy compatibility.
    const filePath = useEditorStore.getState().activeFilePath;
    // Send the live editor buffer alongside the request. The backend treats it
    // as the authoritative compile source — it's the only copy guaranteed to
    // match what the user sees, even when the Yjs sync hasn't completed (so the
    // server Y.Doc is stale). `content` is read straight from CodeMirror above.
    ws.send(JSON.stringify({ type: "compile_request", file_path: filePath, content }));
  }, [setCompilationStatus, setCompilationErrors]);

  const stopCompile = useCallback(() => {
    // Compiles serialize on the backend lock now — there's nothing meaningful
    // a client-side abort can do mid-pdflatex. We just clear the local
    // "compiling" indicator; the actual run finishes server-side and
    // everyone (including this client) gets the final `compile_status`.
    setCompilationStatus("idle");
  }, [setCompilationStatus]);

  return { compile, stopCompile };
}
