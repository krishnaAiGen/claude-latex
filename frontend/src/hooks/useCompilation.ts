"use client";

import { useCallback, useRef } from "react";
import { compileDocument, getPdfUrl } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";

export function useCompilation() {
  const {
    latexContent,
    currentProjectId,
    setCompilationStatus,
    setCompilationErrors,
    setPdfUrl,
    refreshPdf,
  } = useEditorStore();

  const abortRef = useRef<AbortController | null>(null);

  const compile = useCallback(async () => {
    // Read fresh from store to avoid stale closure content
    const { currentProjectId: pid, latexContent: content } = useEditorStore.getState();
    if (!pid) return;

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
