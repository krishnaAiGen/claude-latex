"use client";

import { useEffect, useRef, useCallback } from "react";
import { readFile, writeFile, getDraft, getPdfUrl } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { getToken } from "@/lib/auth";
import type { EditorView } from "@codemirror/view";

// Module-level ref to the CodeMirror EditorView.
// EditorPanel sets this; auto-save and compile read content from it on-demand.
// This avoids calling doc.toString() on every keystroke.
export const editorViewRef: { current: EditorView | null } = { current: null };

// Which file path the mounted EditorView is currently bound to. EditorPanel
// keeps this in lockstep with the view. Compile uses it to guarantee the
// {content, file_path} pair in a compile_request comes from ONE snapshot:
// when this differs from store.activeFilePath (e.g. setActiveFile + compile
// in the same tick, before the editor rebuild effect ran), the view's text
// belongs to a DIFFERENT file and must not be sent under the new path.
export const editorBoundPathRef: { current: string | null } = { current: null };

// Module-level save timer so flushEditorSave can cancel it from outside the hook.
const saveTimer: { current: ReturnType<typeof setTimeout> | undefined } = { current: undefined };

/**
 * Immediately save any unsaved editor content to the current file and cancel
 * the pending debounce timer. Call this before switching files so no edits
 * are lost and the timer can never fire against the wrong activeFilePath.
 */
export function flushEditorSave(): void {
  clearTimeout(saveTimer.current);
  const { activeFilePath, currentProjectId, savedContent } = useEditorStore.getState();
  // Empty activeFilePath = no file open (e.g. the last .tex was deleted).
  if (!currentProjectId || !activeFilePath) return;
  const content = editorViewRef.current?.state.doc.toString() ?? "";
  if (!content || content === savedContent) return;
  const flushedPath = activeFilePath;
  writeFile(currentProjectId, flushedPath, content)
    .then(() => {
      // Only update savedContent if the user is still on the same file;
      // otherwise a slow network response would corrupt savedContent for the new file.
      if (useEditorStore.getState().activeFilePath === flushedPath) {
        useEditorStore.getState().setSavedContent(content);
      }
    })
    .catch(console.error);
}

export function useDocument() {
  const { setLatexContent, setSavedContent, activeFilePath, currentProjectId } = useEditorStore();

  const cancelPendingSave = useCallback(() => {
    clearTimeout(saveTimer.current);
  }, []);

  // Load active file on mount and on file switch
  useEffect(() => {
    let ignore = false;
    const token = getToken();
    // Empty activeFilePath = no file open (post-delete). Don't fetch — the
    // default "main.tex" fallback here was one of the resurrection paths.
    if (!token || !currentProjectId || !activeFilePath) return;

    readFile(currentProjectId, activeFilePath)
      .then((content) => {
        if (ignore) return;
        setLatexContent(content);
        setSavedContent(content);
      })
      .catch(() => {
        if (ignore) return;
        setLatexContent("");
        setSavedContent("");
      });

    getDraft(currentProjectId)
      .then((draft) => {
        if (ignore) return;
        const store = useEditorStore.getState();
        store.setMainContent(draft.main_content);
        store.setDraftInfo(draft.forked_from_version, draft.main_version, draft.main_ahead);
      })
      .catch(() => {});

    return () => { ignore = true; };
  }, [setLatexContent, setSavedContent, activeFilePath, currentProjectId]);

  // Set pdfUrl on project open so all users (incl. commenters) see the last compiled PDF.
  // PdfPreviewPanel's onLoadError clears it back to null if no PDF exists yet.
  useEffect(() => {
    if (!currentProjectId) return;
    useEditorStore.getState().setPdfUrl(getPdfUrl(currentProjectId));
  }, [currentProjectId]);

  // Debounced auto-save — captures the file path at keystroke time so a file
  // switch before the timer fires can never redirect the save to the wrong file.
  const debouncedSave = useCallback(
    () => {
      clearTimeout(saveTimer.current);
      // Capture which file the user is editing RIGHT NOW (not when the timer fires).
      const { activeFilePath: pathAtKeystroke, currentProjectId: projectAtKeystroke } = useEditorStore.getState();
      saveTimer.current = setTimeout(() => {
        if (!projectAtKeystroke || !pathAtKeystroke) return;
        const { activeFilePath, savedContent } = useEditorStore.getState();
        // If the user switched files before the timer fired, bail out — the
        // editor content no longer belongs to pathAtKeystroke. flushEditorSave()
        // is called on every file switch, so no edits are actually lost here.
        if (activeFilePath !== pathAtKeystroke) return;
        const content = editorViewRef.current?.state.doc.toString() ?? "";
        if (!content || content === savedContent) return;
        writeFile(projectAtKeystroke, pathAtKeystroke, content)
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
