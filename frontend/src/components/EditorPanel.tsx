"use client";

import { useCallback, useRef, useEffect } from "react";
import { useEditorStore } from "@/store/editorStore";
import { useDocument, editorViewRef } from "@/hooks/useDocument";
import { useCollab } from "@/hooks/useCollab";
import { activeWebSocket } from "@/hooks/useWebSocket";
import { readFile } from "@/lib/api";
import { expandWithOffsets } from "@/lib/selectionContext";
import ReviewBanner from "./ReviewBanner";
import FileEditReviewBanner from "./FileEditReviewBanner";
import UnifiedReviewBanner from "./UnifiedReviewBanner";
import SelectionToolbar from "./SelectionToolbar";
import MediaViewer from "./MediaViewer";
import { isOpenableTextFile, isPreviewableMedia } from "./FileTreeItem";

import { EditorView, lineNumbers, keymap, highlightActiveLineGutter, highlightActiveLine, scrollPastEnd } from "@codemirror/view";
import { EditorState, Compartment, StateField, StateEffect } from "@codemirror/state";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { searchKeymap, highlightSelectionMatches } from "@codemirror/search";
import { bracketMatching, indentOnInput, foldGutter, foldKeymap, defaultHighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { autocompletion, completionKeymap } from "@codemirror/autocomplete";
import { oneDark } from "@codemirror/theme-one-dark";
import { latex } from "codemirror-lang-latex";
import { Decoration, type DecorationSet } from "@codemirror/view";
import { MergeView, goToNextChunk } from "@codemirror/merge";
import { yCollab, yUndoManagerKeymap } from "y-codemirror.next";
import * as Y from "yjs";

// ── Compartments for dynamic reconfiguration ────────────────────────────────
const themeCompartment = new Compartment();
const readOnlyCompartment = new Compartment();

// ── Diff highlighting theme for MergeView (uses CodeMirror's theme scoping) ──
const diffThemeAdded = EditorView.theme({
  ".cm-changedLine": {
    borderLeft: "3px solid #22c55e",
    backgroundColor: "rgba(34, 197, 94, 0.08)",
  },
  ".cm-changedLineGutter": {
    backgroundColor: "#22c55e !important",
    color: "white !important",
  },
  ".cm-changedText": {
    backgroundColor: "rgba(34, 197, 94, 0.22)",
  },
});
const diffThemeDeleted = EditorView.theme({
  ".cm-changedLine": {
    borderLeft: "3px solid #ef4444",
    backgroundColor: "rgba(239, 68, 68, 0.08)",
  },
  ".cm-changedLineGutter": {
    backgroundColor: "#ef4444 !important",
    color: "white !important",
  },
  ".cm-changedText": {
    backgroundColor: "rgba(239, 68, 68, 0.18)",
    textDecoration: "line-through",
  },
  ".cm-deletedChunk": {
    borderLeft: "3px solid #ef4444",
    backgroundColor: "rgba(239, 68, 68, 0.1)",
  },
});

// ── Comment highlight decorations ───────────────────────────────────────────
const setCommentLines = StateEffect.define<number[]>();
const flashLine = StateEffect.define<number>();

const commentDecoField = StateField.define<DecorationSet>({
  create() { return Decoration.none; },
  update(decos, tr) {
    for (const e of tr.effects) {
      if (e.is(setCommentLines)) {
        const doc = tr.state.doc;
        const builder: { from: number; to: number; value: Decoration }[] = [];
        for (const ln of e.value) {
          if (ln >= 1 && ln <= doc.lines) {
            const line = doc.line(ln);
            builder.push({ from: line.from, to: line.from, value: Decoration.line({ class: "comment-highlight" }) });
          }
        }
        return Decoration.set(builder.sort((a, b) => a.from - b.from));
      }
    }
    return decos.map(tr.changes);
  },
  provide: (f) => EditorView.decorations.from(f),
});

const flashDecoField = StateField.define<DecorationSet>({
  create() { return Decoration.none; },
  update(decos, tr) {
    for (const e of tr.effects) {
      if (e.is(flashLine)) {
        const doc = tr.state.doc;
        if (e.value >= 1 && e.value <= doc.lines) {
          const line = doc.line(e.value);
          return Decoration.set([{ from: line.from, to: line.from, value: Decoration.line({ class: "comment-highlight-active" }) }]);
        }
        return Decoration.none;
      }
    }
    return decos.map(tr.changes);
  },
  provide: (f) => EditorView.decorations.from(f),
});

// ── Light theme (minimal, uses CSS variables) ───────────────────────────────
const lightTheme = EditorView.theme({}, { dark: false });

export default function EditorPanel() {
  const {
    latexContent,
    editorReadOnly,
    isAgentProcessing,
    theme,
    activeFilePath,
    currentProjectId,
    reviewMode,
    originalLatex,
    pendingLatex,
    comments,
    user,
  } = useEditorStore();
  const { handleContentChange } = useDocument();
  // Ref wrapper so CodeMirror's closure always uses the latest handleContentChange
  const handleContentChangeRef = useRef(handleContentChange);
  handleContentChangeRef.current = handleContentChange;

  const containerRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const mergeRef = useRef<MergeView | null>(null);
  const prevFileRef = useRef(activeFilePath);
  const selectionDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const suppressNextUpdate = useRef(false);

  // Provision the shared Y.Doc + provider for this project. The provider
  // talks over the existing WebSocket via activeWebSocket; we don't open a
  // second socket. The result is null until both projectId and user resolve.
  //
  // `getSocket` is wrapped in useCallback with empty deps so the reference
  // is stable. Without this, useCollab's "sync when ready" useEffect would
  // re-fire on every parent render and spam sync_step_1 to the server.
  const getSocket = useCallback(() => activeWebSocket.current, []);
  const collab = useCollab(
    currentProjectId,
    user ? { id: user.id, name: user.name || user.email } : null,
    getSocket,
  );
  // The Y.Doc binding is only safe to attach AFTER the provider's first
  // sync_step_2 is applied — otherwise getOrCreateFileText fires against
  // an empty local Map and creates an orphan Y.Text that the inbound
  // server state then displaces, leaving yCollab bound to a detached
  // shared type (user's edits go nowhere visible). All other places in
  // this component that used to gate on raw `collab` must use this
  // derived value instead.
  const latexCollab =
    collab && collab.kind === "latex" && collab.synced ? collab : null;

  // ── Load file content when active file changes ────────────────────────────
  // Updates the zustand store (for non-editor consumers like DraftStatusChip
  // and the outline panel) AND, when collab is active, lazily seeds the
  // per-file Y.Text from S3 the first time this file is opened in the
  // session. yCollab mirrors the insert into CodeMirror immediately, so the
  // user sees their content appear without an extra editor rebuild.
  useEffect(() => {
    if (!currentProjectId) return;
    // Media files (images, PDFs) are handled by MediaViewer below — don't
    // hit the text-file endpoint (it would 500 on binary content) and don't
    // create a phantom Y.Text for the binary path in the collab Y.Map.
    if (!isOpenableTextFile(activeFilePath)) {
      prevFileRef.current = activeFilePath;
      return;
    }
    // Re-run on file switch OR when collab transitions from null → ready
    // (the seed-into-Y.Text branch needs collab to exist). We track
    // last-seen file via prevFileRef to dedupe under React strict-mode
    // double-invokes.
    const fileChanged = activeFilePath !== prevFileRef.current;
    prevFileRef.current = activeFilePath;
    let ignore = false;
    readFile(currentProjectId, activeFilePath)
      .then((content) => {
        if (ignore) return;
        if (fileChanged) {
          useEditorStore.getState().setLatexContent(content);
          useEditorStore.getState().setSavedContent(content);
        }
        // Seed the per-file Y.Text if (a) the provider has synced (so
        // getOrCreateFileText can safely look up the server's existing
        // entry instead of creating an orphan that loses conflict
        // resolution) and (b) the CRDT entry for this file is empty.
        // Existing entries are the source of truth and must NOT be
        // overwritten — peers may have unsaved edits that haven't reached
        // S3 yet.
        const syncedLatex =
          collab && collab.kind === "latex" && collab.synced ? collab : null;
        if (syncedLatex && content) {
          const ytext = syncedLatex.getOrCreateFileText(activeFilePath);
          if (ytext.length === 0) {
            ytext.insert(0, content);
          }
        }
      })
      .catch(console.error);
    return () => { ignore = true; };
  }, [activeFilePath, currentProjectId, collab]);

  // ── Create / destroy the main CodeMirror editor ───────────────────────────
  // Recreate when reviewMode toggles OR when the Y.Doc binding becomes ready —
  // CodeMirror can't swap doc/extensions cheaply, so a clean rebuild on the
  // collab handshake is the safe path.
  useEffect(() => {
    if (reviewMode || !containerRef.current) return;

    // Destroy merge view if exists
    if (mergeRef.current) {
      mergeRef.current.destroy();
      mergeRef.current = null;
    }

    // `latexCollab` is hoisted at the top of this component — null until
    // the provider has received its first sync_step_2. Before that, we
    // render a plain (non-collab) editor seeded from `latexContent`
    // (file-load effect populates it from S3); once sync flips,
    // `latexCollab` becomes non-null and this effect re-runs (collab is
    // in its dep array), rebuilding the editor bound to the correct
    // shared Y.Text.
    const fileYText = latexCollab ? latexCollab.getOrCreateFileText(activeFilePath) : null;
    // UndoManager must be created before yCollab so it's wired in from the
    // first keystroke. Without it, yCollab has no undo history and Ctrl+Z
    // silently no-ops (the standalone `history()` extension is intentionally
    // excluded in collab mode to avoid double-tracking).
    const undoManager = fileYText ? new Y.UndoManager(fileYText) : null;
    const collabExtensions = latexCollab && fileYText
      ? [yCollab(fileYText, latexCollab.provider.awareness, { undoManager: undoManager ?? false })]
      : [];
    const initialDoc = fileYText ? fileYText.toString() : latexContent;

    const startState = EditorState.create({
      doc: initialDoc,
      extensions: [
        lineNumbers(),
        highlightActiveLineGutter(),
        highlightActiveLine(),
        // History is provided by yCollab when latexCollab is bound (CRDT-aware
        // undo that doesn't undo other people's edits). Only register the
        // standalone history when we're NOT yet bound (i.e. pre-sync or
        // non-collab mode); the effect re-runs after sync_step_2 lands and
        // rebuilds without this standalone history.
        ...(latexCollab ? [] : [history()]),
        foldGutter(),
        indentOnInput(),
        bracketMatching(),
        highlightSelectionMatches(),
        syntaxHighlighting(defaultHighlightStyle, { fallback: true }),
        autocompletion(),
        EditorView.lineWrapping,
        EditorState.tabSize.of(2),
        keymap.of([
          ...defaultKeymap,
          // yUndoManagerKeymap maps Ctrl-z/Ctrl-y to the Y.UndoManager.
          // In standalone mode fall back to the standard historyKeymap.
          ...(undoManager ? yUndoManagerKeymap : historyKeymap),
          ...searchKeymap,
          ...foldKeymap,
          ...completionKeymap,
          indentWithTab,
        ]),
        latex({
          autoCloseTags: true,
          enableLinting: false,
          enableTooltips: true,
          enableAutocomplete: true,
          autoCloseBrackets: true,
        }),
        themeCompartment.of((theme === "obsidian" || theme === "dusk") ? oneDark : lightTheme),
        readOnlyCompartment.of(EditorView.editable.of(!editorReadOnly)),
        commentDecoField,
        flashDecoField,
        ...collabExtensions,
        // Selection tracking is the only thing the update listener still
        // does. The REST autosave trigger is gone — yCollab is the writer.
        EditorView.updateListener.of((update) => {
          // Suppress flag still relevant for store-driven content syncs in
          // non-collab mode (the file-switch effect below). Cleared each tick.
          // Use `latexCollab` (post-sync) instead of raw `collab` so the
          // autosave path still fires during the brief pre-sync window when
          // the editor is running in store-driven mode.
          if (update.docChanged && !latexCollab && !suppressNextUpdate.current) {
            handleContentChangeRef.current();
          }
          suppressNextUpdate.current = false;

          // Selection tracking (debounced, only for non-empty selections)
          if (update.selectionSet) {
            const sel = update.state.selection.main;
            if (sel.empty) {
              // Only update store if not already null (avoids redundant re-renders)
              if (useEditorStore.getState().selectedText !== null) {
                useEditorStore.getState().setSelectedText(null, null);
              }
              if (selectionDebounceRef.current) {
                clearTimeout(selectionDebounceRef.current);
                selectionDebounceRef.current = null;
              }
              return;
            }
            if (selectionDebounceRef.current) clearTimeout(selectionDebounceRef.current);
            selectionDebounceRef.current = setTimeout(() => {
              const text = update.state.sliceDoc(sel.from, sel.to);
              const startLine = update.state.doc.lineAt(sel.from).number;
              const endLine = update.state.doc.lineAt(sel.to).number;
              const context = expandWithOffsets(update.state.doc.toString(), sel.from, sel.to, 50);
              useEditorStore.getState().setSelectedText(text, { startLine, endLine }, context);
            }, 120);
          }
        }),
        // Right-click context menu for "Ask AI"
        EditorView.domEventHandlers({
          contextmenu(event, view) {
            const sel = view.state.selection.main;
            if (sel.empty) return false;
            // We don't block the default menu, but we add a keyboard shortcut instead
            return false;
          },
        }),
        // Ctrl+Shift+A → Ask AI about selection
        keymap.of([{
          key: "Ctrl-Shift-a",
          mac: "Cmd-Shift-a",
          run(view) {
            const sel = view.state.selection.main;
            if (sel.empty) return false;
            const text = view.state.sliceDoc(sel.from, sel.to);
            const startLine = view.state.doc.lineAt(sel.from).number;
            const endLine = view.state.doc.lineAt(sel.to).number;
            const context = expandWithOffsets(view.state.doc.toString(), sel.from, sel.to, 50);
            useEditorStore.getState().setSelectedText(text, { startLine, endLine }, context);
            window.dispatchEvent(new CustomEvent("focus-chat", { detail: { text } }));
            return true;
          },
        }]),
      ],
    });

    const view = new EditorView({
      state: startState,
      parent: containerRef.current,
    });
    viewRef.current = view;
    editorViewRef.current = view;

    return () => {
      view.destroy();
      undoManager?.destroy();
      viewRef.current = null;
      editorViewRef.current = null;
    };
    // Recreate when reviewMode changes, when the collab binding flips on,
    // OR when the active file changes — each file binds to its own Y.Text
    // under the latex Y.Map and CodeMirror can't swap docs cheaply.
    // (We don't include `theme`/`editorReadOnly` — those are handled by
    // dedicated Compartment reconfigures below.)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviewMode, collab, activeFilePath]);

  // ── Sync external content changes (file switch, AI edit) into editor ──────
  // Skipped once yCollab is bound — Y.Doc is the source of truth there, and
  // dispatching `latexContent` over it would clobber concurrent peers' edits.
  // Gating on `latexCollab` (not raw `collab`) keeps this path active during
  // the pre-sync window so the editor still reflects file-load updates while
  // we're waiting for sync_step_2.
  useEffect(() => {
    const view = viewRef.current;
    if (!view || reviewMode || latexCollab) return;
    const currentDoc = view.state.doc.toString();
    if (currentDoc !== latexContent) {
      suppressNextUpdate.current = true;
      view.dispatch({
        changes: { from: 0, to: currentDoc.length, insert: latexContent },
      });
    }
  }, [latexContent, reviewMode, latexCollab]);

  // ── Toggle theme ──────────────────────────────────────────────────────────
  useEffect(() => {
    viewRef.current?.dispatch({
      effects: themeCompartment.reconfigure((theme === "obsidian" || theme === "dusk") ? oneDark : lightTheme),
    });
  }, [theme]);

  // ── Toggle read-only ──────────────────────────────────────────────────────
  useEffect(() => {
    viewRef.current?.dispatch({
      effects: readOnlyCompartment.reconfigure(EditorView.editable.of(!editorReadOnly)),
    });
  }, [editorReadOnly]);

  // ── Comment decorations ───────────────────────────────────────────────────
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const lines = comments
      .filter((c) => !c.resolved && c.lineNumber != null)
      .map((c) => c.lineNumber!);
    view.dispatch({ effects: setCommentLines.of(lines) });
  }, [comments]);

  // ── Scroll + flash on "reveal-comment-line" event ─────────────────────────
  useEffect(() => {
    const handler = (e: Event) => {
      const { line, column, word } = (e as CustomEvent).detail as {
        line: number; column?: number | null; word?: string | null;
      };
      const view = viewRef.current;
      if (!view) return;
      const doc = view.state.doc;
      if (line < 1 || line > doc.lines) return;

      const lineObj = doc.line(line);
      let pos = lineObj.from;
      // Resolve column
      let col: number | null = column != null && column > 0 ? column : null;
      if (col == null && word) {
        const idx = lineObj.text.indexOf(word);
        if (idx !== -1) col = idx + 1;
      }
      if (col != null) pos = lineObj.from + col - 1;

      view.dispatch({
        selection: { anchor: pos },
        effects: [
          EditorView.scrollIntoView(pos, { y: "center" }),
          flashLine.of(line),
        ],
      });

      // Clear flash after 1.2s
      setTimeout(() => {
        view.dispatch({ effects: flashLine.of(-1) });
      }, 1200);
    };
    window.addEventListener("reveal-comment-line", handler);
    return () => window.removeEventListener("reveal-comment-line", handler);
  }, []);

  // ── Insert code from chat ─────────────────────────────────────────────────
  useEffect(() => {
    const handler = (e: Event) => {
      const { code } = (e as CustomEvent).detail as { code: string };
      const view = viewRef.current;
      if (!view || !code) return;
      const pos = view.state.selection.main.head;
      view.dispatch({
        changes: { from: pos, insert: "\n" + code + "\n" },
      });
      view.focus();
    };
    window.addEventListener("insert-latex-from-chat", handler);
    return () => window.removeEventListener("insert-latex-from-chat", handler);
  }, []);

  // ── Create / destroy MergeView for review mode ────────────────────────────
  useEffect(() => {
    if (!reviewMode || !containerRef.current || originalLatex == null || pendingLatex == null) return;

    // Destroy main editor if exists
    if (viewRef.current) {
      viewRef.current.destroy();
      viewRef.current = null;
    }

    const mergeView = new MergeView({
      a: {
        doc: originalLatex,
        extensions: [
          latex(),
          EditorView.editable.of(false),
          themeCompartment.of((theme === "obsidian" || theme === "dusk") ? oneDark : lightTheme),
          EditorView.lineWrapping,
          lineNumbers(),
          diffThemeDeleted,
        ],
      },
      b: {
        doc: pendingLatex,
        extensions: [
          latex(),
          themeCompartment.of((theme === "obsidian" || theme === "dusk") ? oneDark : lightTheme),
          EditorView.lineWrapping,
          lineNumbers(),
          diffThemeAdded,
          EditorView.updateListener.of((update) => {
            if (update.docChanged) {
              useEditorStore.setState({ pendingLatex: update.state.doc.toString() });
            }
          }),
        ],
      },
      parent: containerRef.current,
      gutter: true,
      highlightChanges: true,
      collapseUnchanged: { margin: 3, minSize: 4 },
    });
    mergeRef.current = mergeView;

    // Scroll to the first changed chunk
    setTimeout(() => {
      goToNextChunk(mergeView.b);
    }, 100);

    return () => {
      mergeView.destroy();
      mergeRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviewMode, originalLatex !== null]);

  return (
    <div className="h-full flex flex-col">
      <div
        className="flex items-center justify-between px-3 py-1 text-xs border-b"
        style={{
          backgroundColor: "var(--bg-3)",
          borderColor: "var(--rule)",
          color: "var(--ink-3)",
        }}
      >
        <span>{activeFilePath}</span>
        {isAgentProcessing && (
          <span className="animate-pulse-subtle" style={{ color: "var(--warn)" }}>
            AI editing...
          </span>
        )}
        {reviewMode && (
          <span style={{ color: "var(--accent)", fontWeight: 600 }}>
            Review Mode
          </span>
        )}
      </div>

      <ReviewBanner />
      <FileEditReviewBanner />
      <UnifiedReviewBanner />

      {!reviewMode && currentProjectId && isPreviewableMedia(activeFilePath) ? (
        // Read-only preview for images / PDFs. We still render this inside
        // EditorPanel so the surrounding chrome (header bar, ReviewBanner)
        // stays consistent, and so useCollab / Y.Doc lifecycle is unchanged
        // — peers on the .tex side keep editing while one user looks at a
        // figure.
        <div style={{ flex: 1, minHeight: 0, position: "relative" }}>
          <MediaViewer projectId={currentProjectId} filePath={activeFilePath} />
        </div>
      ) : (
        <div ref={containerRef} className="cm-container" style={{ flex: 1, minHeight: 0, position: "relative" }} />
      )}

      {!reviewMode && !isPreviewableMedia(activeFilePath) && <SelectionToolbar />}
    </div>
  );
}
