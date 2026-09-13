"use client";

import { useCallback } from "react";
import { useEditorStore } from "@/store/editorStore";
import { editorViewRef, editorBoundPathRef } from "./useDocument";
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
   *
   * `clean` is the hard compile: the server discards the whole build cache and
   * redownloads every file before compiling. It's the answer to the class of
   * problem where recompiling changes nothing — an edit that never shows up, a
   * bibliography that won't update, a file reported missing that plainly exists.
   */
  const compile = useCallback((opts?: { clean?: boolean }) => {
    const pid = useEditorStore.getState().currentProjectId;
    if (!pid) return;

    // Read {file_path, content} as ONE coherent snapshot. The buffer in
    // editorViewRef belongs to whichever file the editor is BOUND to
    // (editorBoundPathRef) — which can lag activeFilePath by a render (e.g.
    // setActiveFile + compile in the same tick from FileEditReviewBanner).
    // Sending file A's text under file B's path compiled the wrong content
    // AND made the post-compile S3 writeback corrupt file B.
    const filePath = useEditorStore.getState().activeFilePath;

    if (!filePath) {
      // No file open (the project's last .tex was deleted).
      setCompilationStatus("error");
      setCompilationErrors([
        { line: null, message: "No .tex file to compile — create one first.", file: null },
      ]);
      return;
    }

    const isTexTarget = filePath.toLowerCase().endsWith(".tex");
    const editorMatchesTarget =
      editorBoundPathRef.current === filePath && editorViewRef.current !== null;
    // Attach the live buffer ONLY when the mounted editor is showing the
    // file we're about to compile. Otherwise let the server materialize the
    // Y.Doc / S3 copy — that's always the right text for the target path.
    const content =
      isTexTarget && editorMatchesTarget
        ? editorViewRef.current!.state.doc.toString()
        : null;

    // Sync editor → store for non-collab consumers (DraftStatusChip,
    // OutlinePanel, SourceControlPanel). In collab mode this content is
    // already mirrored by Y.Doc; the call is harmless either way.
    if (content !== null) {
      useEditorStore.getState().setLatexContent(content);
    }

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
    // A media file (image/PDF) open in the viewer isn't a compile target —
    // omit file_path so the backend resolves the project's primary .tex.
    ws.send(JSON.stringify({
      type: "compile_request",
      file_path: isTexTarget ? filePath : null,
      content,
      clean: opts?.clean === true,
    }));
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
