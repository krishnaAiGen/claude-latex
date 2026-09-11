"use client";

import { useCallback, useRef, useEffect } from "react";
import { useEditorStore } from "@/store/editorStore";
import { useDocument, editorViewRef, editorBoundPathRef } from "@/hooks/useDocument";
import { useCollab } from "@/hooks/useCollab";
import { activeWebSocket } from "@/hooks/useWebSocket";
import { readFile } from "@/lib/api";
import { expandWithOffsets } from "@/lib/selectionContext";
import ReviewBanner from "./ReviewBanner";
import FileEditReviewBanner from "./FileEditReviewBanner";
import UnifiedReviewBanner from "./UnifiedReviewBanner";
import ParaphraseReviewBanner from "./ParaphraseReviewBanner";
import SelectionToolbar from "./SelectionToolbar";
import MediaViewer from "./MediaViewer";
import { isOpenableTextFile, isPreviewableMedia } from "./FileTreeItem";

import { EditorView, lineNumbers, keymap, highlightActiveLineGutter, highlightActiveLine, scrollPastEnd } from "@codemirror/view";
import { EditorState, Compartment, StateField, StateEffect } from "@codemirror/state";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { search, searchKeymap, highlightSelectionMatches } from "@codemirror/search";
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
// Flash just a character range (the clicked word from "go to source"), instead of
// the whole line — so word-level navigation highlights the WORD, not the paragraph.
const flashRange = StateEffect.define<{ from: number; to: number } | null>();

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
      if (e.is(flashRange)) {
        if (e.value && e.value.to > e.value.from) {
          // Mark decoration over the word's char range — highlights only the word.
          return Decoration.set([{ from: e.value.from, to: e.value.to, value: Decoration.mark({ class: "comment-highlight-active" }) }]);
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

// ── Find & replace panel — themed via EditorView.theme so it overrides
//    CodeMirror's runtime-injected base theme (external CSS gets out-ranked).
//    Colors are app CSS variables, so it tracks light/dark/sepia automatically.
const searchTheme = EditorView.theme({
  ".cm-panels": { backgroundColor: "var(--bg-3)", color: "var(--ink)" },
  ".cm-panels.cm-panels-top": { borderBottom: "1px solid var(--rule)" },
  ".cm-panels.cm-panels-bottom": { borderTop: "1px solid var(--rule)" },

  ".cm-panel.cm-search": {
    position: "relative",
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: "6px",
    padding: "8px 38px 8px 10px",
    backgroundColor: "var(--bg-3)",
    fontSize: "12px",
  },
  // The default panel separates the two rows with a <br>; turn it into a flex break.
  ".cm-panel.cm-search br": { flexBasis: "100%", height: "0", margin: "0" },

  ".cm-panel.cm-search .cm-textfield": {
    backgroundColor: "var(--paper)",
    color: "var(--ink)",
    border: "1px solid var(--rule)",
    borderRadius: "6px",
    padding: "5px 9px",
    fontSize: "12px",
    minWidth: "200px",
    outline: "none",
  },
  ".cm-panel.cm-search .cm-textfield:focus": {
    borderColor: "var(--accent)",
    boxShadow: "0 0 0 2px color-mix(in oklab, var(--accent) 22%, transparent)",
  },

  ".cm-panel.cm-search .cm-button": {
    backgroundColor: "var(--bg-2)",
    backgroundImage: "none",
    color: "var(--ink-2)",
    border: "1px solid var(--rule)",
    borderRadius: "6px",
    padding: "5px 10px",
    fontSize: "12px",
    fontWeight: "500",
    cursor: "pointer",
    textTransform: "none",
  },
  ".cm-panel.cm-search .cm-button:hover": {
    backgroundColor: "var(--bg)",
    borderColor: "var(--ink-4)",
    color: "var(--ink)",
  },
  ".cm-panel.cm-search .cm-button[name=next], .cm-panel.cm-search .cm-button[name=replace]": {
    backgroundColor: "var(--accent)",
    color: "#fff",
    borderColor: "transparent",
  },

  ".cm-panel.cm-search label": {
    display: "inline-flex",
    alignItems: "center",
    gap: "4px",
    color: "var(--ink-3)",
    fontSize: "11px",
    userSelect: "none",
    whiteSpace: "nowrap",
  },
  ".cm-panel.cm-search label input[type=checkbox]": {
    accentColor: "var(--accent)",
    width: "13px",
    height: "13px",
    margin: "0",
  },

  ".cm-panel.cm-search button[name=close]": {
    position: "absolute",
    top: "6px",
    right: "8px",
    width: "22px",
    height: "22px",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    background: "transparent",
    border: "none",
    color: "var(--ink-3)",
    fontSize: "18px",
    lineHeight: "1",
    cursor: "pointer",
    borderRadius: "5px",
    padding: "0",
  },
  ".cm-panel.cm-search button[name=close]:hover": {
    backgroundColor: "var(--bg-2)",
    color: "var(--ink)",
  },

  ".cm-searchMatch": {
    backgroundColor: "color-mix(in oklab, var(--accent-3) 40%, transparent)",
    borderRadius: "2px",
  },
  ".cm-searchMatch-selected": {
    backgroundColor: "color-mix(in oklab, var(--accent) 45%, transparent)",
    outline: "1px solid color-mix(in oklab, var(--accent) 70%, transparent)",
  },
});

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
  // Doc text captured by the outgoing editor's cleanup right before a
  // rebuild — consumed by the next build to preserve pre-sync keystrokes
  // when the rebuild is the plain→collab handshake swap for the same file.
  const preRebuildDocRef = useRef<{ path: string; doc: string } | null>(null);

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
    // Empty activeFilePath = no file open (the project's last .tex was
    // deleted). Don't fetch anything — falling back to main.tex here was
    // one of the delete-resurrection paths.
    if (!currentProjectId || !activeFilePath) return;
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
    if (reviewMode || !containerRef.current || !activeFilePath) return;

    // Destroy merge view if exists
    if (mergeRef.current) {
      mergeRef.current.destroy();
      mergeRef.current = null;
    }

    // Un-flushed text captured by the PREVIOUS editor instance's cleanup
    // (see the return callback below). Only meaningful when this rebuild is
    // for the SAME file — i.e. the collab handshake completed and we're
    // swapping the plain editor for the Y.Doc-bound one. Keystrokes typed
    // in the pre-sync window that missed the 1s autosave debounce live only
    // in that captured doc; without this they were silently discarded.
    const stash = preRebuildDocRef.current;
    preRebuildDocRef.current = null;

    // `latexCollab` is hoisted at the top of this component — null until
    // the provider has received its first sync_step_2. Before that, we
    // render a plain (non-collab) editor seeded from `latexContent`
    // (file-load effect populates it from S3); once sync flips,
    // `latexCollab` becomes non-null and this effect re-runs (collab is
    // in its dep array), rebuilding the editor bound to the correct
    // shared Y.Text.
    const fileYText = latexCollab ? latexCollab.getOrCreateFileText(activeFilePath) : null;

    // Preserve pre-sync keystrokes across the plain→collab rebuild. Rules
    // (documented, deliberately simple):
    //   1. Y.Text empty → seed it with the captured doc (covers "typed
    //      before anyone seeded the file this session").
    //   2. Y.Text exactly matches the S3 seed (`latexContent`) and the
    //      captured doc doesn't → no remote divergence, the only writer was
    //      this user's pre-sync typing, so their text wins.
    //   3. Anything else → remote edits exist; the Y.Text wins (CRDT is the
    //      source of truth) and the captured doc is dropped.
    if (
      fileYText &&
      stash &&
      stash.path === activeFilePath &&
      stash.doc !== null
    ) {
      if (fileYText.length === 0) {
        if (stash.doc.length > 0) fileYText.insert(0, stash.doc);
      } else {
        const current = fileYText.toString();
        if (current === latexContent && stash.doc !== latexContent) {
          fileYText.delete(0, fileYText.length);
          fileYText.insert(0, stash.doc);
        }
      }
    }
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
        // Find & replace panel docked at the TOP (like VS Code), themed below.
        search({ top: true }),
        searchTheme,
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
              const startLineObj = update.state.doc.lineAt(sel.from);
              const endLineObj = update.state.doc.lineAt(sel.to);
              // 1-indexed columns within their lines — anchors a comment to the exact span.
              const range = {
                startLine: startLineObj.number,
                endLine: endLineObj.number,
                startCol: sel.from - startLineObj.from + 1,
                endCol: sel.to - endLineObj.from + 1,
              };
              const context = expandWithOffsets(update.state.doc.toString(), sel.from, sel.to, 50);
              useEditorStore.getState().setSelectedText(text, range, context);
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
            const startLineObj = view.state.doc.lineAt(sel.from);
            const endLineObj = view.state.doc.lineAt(sel.to);
            const range = {
              startLine: startLineObj.number,
              endLine: endLineObj.number,
              startCol: sel.from - startLineObj.from + 1,
              endCol: sel.to - endLineObj.from + 1,
            };
            const context = expandWithOffsets(view.state.doc.toString(), sel.from, sel.to, 50);
            useEditorStore.getState().setSelectedText(text, range, context);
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
    // Record which file this view's text belongs to — compile reads it to
    // keep {content, file_path} coherent (see editorBoundPathRef docs).
    editorBoundPathRef.current = activeFilePath;
    const boundPathAtBuild = activeFilePath;
    const wasCollabBound = latexCollab !== null;

    return () => {
      // Capture the outgoing doc BEFORE destroying, so a same-file rebuild
      // (the collab handshake) can preserve keystrokes that haven't hit the
      // debounced save. Only from the plain (pre-collab) editor: a collab-
      // bound view's text already lives in the Y.Doc.
      preRebuildDocRef.current = wasCollabBound
        ? null
        : { path: boundPathAtBuild, doc: view.state.doc.toString() };
      view.destroy();
      undoManager?.destroy();
      viewRef.current = null;
      editorViewRef.current = null;
      editorBoundPathRef.current = null;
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
      const { line, col, column, length, word, endLine, endCol } = (e as CustomEvent).detail as {
        line: number;
        col?: number | null;
        column?: number | null;  // legacy alias
        length?: number | null;
        word?: string | null;
        endLine?: number | null;  // multi-line selection end (1-indexed line)
        endCol?: number | null;   // 1-indexed column within endLine (exclusive end)
      };
      const view = viewRef.current;
      if (!view) return;
      const doc = view.state.doc;
      if (line < 1 || line > doc.lines) return;

      const lineObj = doc.line(line);
      let from = lineObj.from;
      let to: number | null = null;

      // Prefer the precise column range so we SELECT the exact span (a comment or
      // "go to source" target). A selection may span multiple lines (endLine/endCol);
      // otherwise use length within the start line. Fall back to locating `word` in the
      // LIVE doc line (drift-safe) so a stale column can't select the wrong span. With
      // none of these, it's a line-level reveal (e.g. an unanchored/legacy comment).
      const c = col ?? column ?? null;
      if (c != null && c > 0 && c - 1 <= lineObj.length) {
        from = lineObj.from + (c - 1);
        if (endLine != null && endCol != null && endLine >= 1 && endLine <= doc.lines) {
          const endObj = doc.line(endLine);
          to = Math.min(endObj.from + (endCol - 1), endObj.to);
        } else if (length && length > 0) {
          to = Math.min(from + length, lineObj.to);
        }
      } else if (word) {
        const idx = lineObj.text.indexOf(word);
        if (idx !== -1) {
          from = lineObj.from + idx;
          to = from + word.length;
        }
      }
      // Drift guard: if the computed end fell at/before the start, treat as line-level.
      if (to != null && to <= from) to = null;

      // Word-level reveal → flash just the WORD range; line-level → flash the line.
      const wordLevel = to != null;
      view.dispatch({
        selection: wordLevel ? { anchor: from, head: to! } : { anchor: from },
        effects: [
          EditorView.scrollIntoView(from, { y: "center" }),
          wordLevel ? flashRange.of({ from, to: to! }) : flashLine.of(line),
        ],
      });

      // Clear flash after 1.2s
      setTimeout(() => {
        view.dispatch({ effects: wordLevel ? flashRange.of(null) : flashLine.of(-1) });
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
    <div className="h-full flex flex-col" data-testid="editor-panel">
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
      <ParaphraseReviewBanner />

      {!activeFilePath ? (
        // No file open (e.g. the project's last .tex was deleted). Explicit
        // empty state instead of a silently dead editor bound to "".
        <div
          data-testid="editor-empty-state"
          className="flex flex-1 items-center justify-center text-sm"
          style={{ color: "var(--ink-3)" }}
        >
          No file open — create or select a file in the sidebar.
        </div>
      ) : !reviewMode && currentProjectId && isPreviewableMedia(activeFilePath) ? (
        // Read-only preview for images / PDFs. We still render this inside
        // EditorPanel so the surrounding chrome (header bar, ReviewBanner)
        // stays consistent, and so useCollab / Y.Doc lifecycle is unchanged
        // — peers on the .tex side keep editing while one user looks at a
        // figure.
        <div style={{ flex: 1, minHeight: 0, position: "relative" }}>
          <MediaViewer projectId={currentProjectId} filePath={activeFilePath} />
        </div>
      ) : (
        <div ref={containerRef} data-testid="editor-content" className="cm-container" style={{ flex: 1, minHeight: 0, position: "relative" }} />
      )}

      {!reviewMode && !isPreviewableMedia(activeFilePath) && <SelectionToolbar />}
    </div>
  );
}
