"use client";

import { useEffect, useRef, useCallback } from "react";
import { readFile, writeFile } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { getToken } from "@/lib/auth";

export function useDocument() {
  const saveTimeout = useRef<NodeJS.Timeout>(undefined);
  const { setLatexContent, setSavedContent, activeFilePath, currentProjectId } = useEditorStore();

  // Cancel any pending auto-save (call before loading new content externally)
  const cancelPendingSave = useCallback(() => {
    clearTimeout(saveTimeout.current);
  }, []);

  // Load active file on mount — only when authenticated and project selected
  useEffect(() => {
    const token = getToken();
    if (!token || !currentProjectId) return;

    readFile(currentProjectId, activeFilePath)
      .then((content) => {
        setLatexContent(content);
        setSavedContent(content);
      })
      .catch(() => {
        setLatexContent("");
        setSavedContent("");
      });
  }, [setLatexContent, setSavedContent, activeFilePath, currentProjectId]);

  // Debounced auto-save to the active file
  // Reads CURRENT content from store at save time (not stale closure) to prevent
  // overwriting newly uploaded files with old editor content.
  const debouncedSave = useCallback(
    () => {
      clearTimeout(saveTimeout.current);
      saveTimeout.current = setTimeout(() => {
        const { activeFilePath, currentProjectId, latexContent, savedContent } = useEditorStore.getState();
        if (!currentProjectId) return;
        // Only save if content actually changed (prevents overwriting uploads)
        if (latexContent === savedContent) return;
        writeFile(currentProjectId, activeFilePath, latexContent)
          .then(() => useEditorStore.getState().setSavedContent(latexContent))
          .catch(console.error);
      }, 1000);
    },
    []
  );

  const handleContentChange = useCallback(
    (content: string) => {
      setLatexContent(content);
      debouncedSave();
    },
    [setLatexContent, debouncedSave]
  );

  return { handleContentChange, cancelPendingSave };
}
