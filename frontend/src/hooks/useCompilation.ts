"use client";

import { useCallback, useRef } from "react";
import { compileDocument, getPdfUrl } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { editorViewRef } from "./useDocument";

export function useCompilation() {
  const {
    setCompilationStatus,
    setCompilationErrors,
    setPdfUrl,
    refreshPdf,
  } = useEditorStore();

  const abortRef = useRef<AbortController | null>(null);

  const compile = useCallback(async () => {
    const pid = useEditorStore.getState().currentProjectId;
    if (!pid) return;

    // Read content from CodeMirror view and sync to store.
    // This is when DraftStatusChip, OutlinePanel, SourceControlPanel update.
    const content = editorViewRef.current?.state.doc.toString() ?? "";
    useEditorStore.getState().setLatexContent(content);

    abortRef.current?.abort();
    abortRef.current = new AbortController();

    setCompilationStatus("compiling");
    setCompilationErrors([]);

    try {
      const result = await compileDocument(pid, content);

      if (abortRef.current?.signal.aborted) return;

      if (result.success) {
        setCompilationStatus("success");
        setPdfUrl(getPdfUrl(pid));
        refreshPdf();
      } else {
        setCompilationStatus("error");
        setCompilationErrors(result.errors || []);
      }
    } catch {
      if (abortRef.current?.signal.aborted) return;
      setCompilationStatus("error");
      setCompilationErrors([
        { line: null, message: "Failed to connect to server", file: null },
      ]);
    }
  }, [setCompilationStatus, setCompilationErrors, setPdfUrl, refreshPdf]);

  const stopCompile = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setCompilationStatus("idle");
  }, [setCompilationStatus]);

  return { compile, stopCompile };
}
