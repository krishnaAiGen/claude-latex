"use client";

import { useEffect, useRef, useCallback } from "react";
import { readFile, writeFile, getDraft } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { getToken } from "@/lib/auth";
import type { EditorView } from "@codemirror/view";

// Module-level ref to the CodeMirror EditorView.
// EditorPanel sets this; auto-save and compile read content from it on-demand.
// This avoids calling doc.toString() on every keystroke.
export const editorViewRef: { current: EditorView | null } = { current: null };

export function useDocument() {
  const saveTimeout = useRef<NodeJS.Timeout>(undefined);
  const { setLatexContent, setSavedContent, activeFilePath, currentProjectId } = useEditorStore();

  const cancelPendingSave = useCallback(() => {
    clearTimeout(saveTimeout.current);
  }, []);

  // Load active file on mount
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

    getDraft(currentProjectId)
      .then((draft) => {
        const store = useEditorStore.getState();
        store.setMainContent(draft.main_content);
        store.setDraftInfo(draft.forked_from_version, draft.main_version, draft.main_ahead);
      })
      .catch(() => {});
  }, [setLatexContent, setSavedContent, activeFilePath, currentProjectId]);

  // Debounced auto-save — reads content from the CodeMirror view when timer fires
  const debouncedSave = useCallback(
    () => {
      clearTimeout(saveTimeout.current);
      saveTimeout.current = setTimeout(() => {
        const { activeFilePath, currentProjectId, savedContent } = useEditorStore.getState();
        if (!currentProjectId) return;
        const content = editorViewRef.current?.state.doc.toString() ?? "";
        if (!content || content === savedContent) return;
        writeFile(currentProjectId, activeFilePath, content)
          .then(() => useEditorStore.getState().setSavedContent(content))
          .catch(console.error);
      }, 1000);
    },
    []
  );

  // Called on every keystroke — just triggers the save timer.
  // NO doc.toString(), NO store update, NO re-renders.
  const handleContentChange = useCallback(
    () => {
      debouncedSave();
    },
    [debouncedSave]
  );

  return { handleContentChange, cancelPendingSave };
}
