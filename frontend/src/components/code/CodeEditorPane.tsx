"use client";

/**
 * Editor pane: open-file tabs, breadcrumb, and a CodeMirror surface that can
 * render the working-tree diff inline.
 *
 * The diff is the real one from git, reconstructed via `originalFromPatch` so
 * showing it costs no extra round trip. When the patch cannot be trusted to
 * line up the file renders plainly rather than with a fabricated "before".
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, FileCode, X } from "lucide-react";

import { EditorState, type Extension } from "@codemirror/state";
import { EditorView, keymap, lineNumbers, highlightActiveLine } from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { searchKeymap } from "@codemirror/search";
import { bracketMatching, foldGutter, indentOnInput, syntaxHighlighting, HighlightStyle } from "@codemirror/language";
import { unifiedMergeView } from "@codemirror/merge";
import { tags as t } from "@lezer/highlight";

import type { VcsFileDiff } from "@/lib/codeApi";

import { originalFromPatch } from "./diffOriginal";

export interface OpenTab {
  path: string;
  content: string;
  /** What is on disk, as far as we know. */
  saved: string;
  dirty: boolean;
  /** A newer version on disk that clashes with unsaved edits here. */
  conflict?: string;
}

interface Props {
  tabs: OpenTab[];
  activePath: string | null;
  diffs: Map<string, VcsFileDiff>;
  showDiff: boolean;
  agentEditing: boolean;
  onSelect: (path: string) => void;
  onClose: (path: string) => void;
  onChange: (path: string, content: string) => void;
  onToggleDiff: () => void;
  onCursor: (pos: { line: number; col: number } | null) => void;
  /** Files can be looked at but not changed (their computer is off). */
  readOnly?: boolean;
  /** Settle a clash between unsaved edits and a newer file on disk. */
  onResolveConflict: (path: string, keepMine: boolean) => void;
  /** Rendered at the right of the tab strip, as in the mockup's single row. */
  actions?: React.ReactNode;
}

/** Language mode by extension. Loaded lazily — each pack is its own chunk. */
async function languageFor(path: string): Promise<Extension | null> {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  try {
    if (["ts", "tsx", "js", "jsx", "mjs", "cjs"].includes(ext)) {
      const { javascript } = await import("@codemirror/lang-javascript");
      return javascript({ typescript: ext.startsWith("ts"), jsx: ext.endsWith("x") });
    }
    if (ext === "py") return (await import("@codemirror/lang-python")).python();
    if (ext === "json") return (await import("@codemirror/lang-json")).json();
    if (ext === "html") return (await import("@codemirror/lang-html")).html();
    if (ext === "css") return (await import("@codemirror/lang-css")).css();
    if (["md", "markdown"].includes(ext)) return (await import("@codemirror/lang-markdown")).markdown();
    if (ext === "rs") return (await import("@codemirror/lang-rust")).rust();
    if (ext === "go") return (await import("@codemirror/lang-go")).go();
  } catch {
    /* a missing language pack must not stop the file from opening */
  }
  return null;
}

export function languageLabel(path: string | null): string | null {
  if (!path) return null;
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, string> = {
    ts: "TypeScript", tsx: "TypeScript JSX", js: "JavaScript", jsx: "JavaScript JSX",
    py: "Python", json: "JSON", html: "HTML", css: "CSS", md: "Markdown",
    rs: "Rust", go: "Go", sh: "Shell", txt: "Plain Text", tex: "LaTeX", yml: "YAML", yaml: "YAML",
  };
  return map[ext] ?? (ext ? ext.toUpperCase() : null);
}

/* Colours come from the scoped palette so the editor tracks the theme toggle
   without a second source of truth. */
const highlight = HighlightStyle.define([
  { tag: [t.keyword, t.moduleKeyword, t.controlKeyword], color: "var(--c-violet)" },
  { tag: [t.string, t.special(t.string)], color: "var(--c-orange)" },
  { tag: [t.comment, t.lineComment, t.blockComment], color: "var(--c-green)", fontStyle: "italic" },
  { tag: [t.number, t.bool, t.null], color: "var(--c-amber)" },
  { tag: [t.function(t.variableName), t.function(t.propertyName)], color: "var(--c-amber)" },
  { tag: [t.variableName, t.propertyName], color: "var(--c-blue)" },
  { tag: [t.typeName, t.className, t.namespace], color: "var(--c-acc)" },
  { tag: [t.operator, t.punctuation, t.separator, t.bracket], color: "var(--c-dim)" },
  { tag: [t.definition(t.variableName)], color: "var(--c-blue)" },
  { tag: t.invalid, color: "var(--c-red)" },
]);

const theme = EditorView.theme({
  "&": { height: "100%", backgroundColor: "var(--c-bg)", color: "var(--c-ink)" },
  ".cm-scroller": {
    fontFamily: "var(--c-mono)",
    fontSize: "13px",
    lineHeight: "1.7",
    WebkitFontSmoothing: "antialiased",
  },
  ".cm-content": { padding: "8px 0" },
  ".cm-gutters": {
    backgroundColor: "var(--c-bg)",
    color: "var(--c-faint)",
    border: "none",
    paddingRight: "8px",
  },
  ".cm-lineNumbers .cm-gutterElement": { padding: "0 6px 0 16px", minWidth: "44px" },
  ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--c-elev) 55%, transparent)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--c-dim)" },
  "&.cm-focused": { outline: "none" },
  ".cm-selectionBackground, ::selection": { backgroundColor: "var(--c-acc-dim) !important" },
  ".cm-cursor": { borderLeftColor: "var(--c-ink)" },
  // Merge-view surfaces, keyed to the same palette as the rest of the shell.
  ".cm-changedLine": { backgroundColor: "var(--c-add)" },
  ".cm-deletedChunk": { backgroundColor: "var(--c-del)", color: "var(--c-ink)" },
  ".cm-changedText": { background: "none" },
  ".cm-insertedLine .cm-changedText, .cm-changedLine .cm-changedText": {
    backgroundColor: "color-mix(in srgb, var(--c-add-ink) 22%, transparent)",
  },
  ".cm-deletedChunk .cm-changedText": {
    backgroundColor: "color-mix(in srgb, var(--c-del-ink) 22%, transparent)",
  },
  ".cm-merge-revert": { display: "none" },
});

export default function CodeEditorPane({
  tabs, activePath, diffs, showDiff, agentEditing,
  readOnly = false, onSelect, onClose, onChange, onToggleDiff, onCursor, onResolveConflict, actions,
}: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const [langExt, setLangExt] = useState<Extension | null>(null);

  const active = tabs.find((tb) => tb.path === activePath) ?? null;
  const diff = activePath ? diffs.get(activePath) : undefined;
  // Freshly-clicked files load their content async, so the tab may not exist
  // yet when the path changes. The rebuild effect keys off this flip — without
  // it the view is never created once the content lands.
  const hasDoc = active !== null;

  const onDisk = active?.saved;
  const original = useMemo(() => {
    if (!showDiff || onDisk === undefined || !diff?.patch) return null;
    // From the saved text, which is what the patch describes. Using the live
    // text rebuilt the editor on each keystroke, losing the cursor.
    return originalFromPatch(onDisk, diff.patch);
  }, [showDiff, onDisk, diff]);

  useEffect(() => {
    let cancelled = false;
    if (!activePath) { setLangExt(null); return; }
    void languageFor(activePath).then((ext) => { if (!cancelled) setLangExt(ext); });
    return () => { cancelled = true; };
  }, [activePath]);

  // Notify the status bar without making the callback a rebuild dependency.
  const cursorRef = useRef(onCursor);
  cursorRef.current = onCursor;
  const changeRef = useRef(onChange);
  changeRef.current = onChange;

  const pathRef = useRef(activePath);
  pathRef.current = activePath;

  // The view is rebuilt when the file, language, or diff mode changes —
  // extensions like unifiedMergeView cannot be reconfigured in place.
  useEffect(() => {
    if (!hostRef.current || !active) {
      viewRef.current?.destroy();
      viewRef.current = null;
      return;
    }

    const extensions: Extension[] = [
      lineNumbers(),
      foldGutter(),
      history(),
      indentOnInput(),
      bracketMatching(),
      highlightActiveLine(),
      syntaxHighlighting(highlight),
      keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap, indentWithTab]),
      theme,
      EditorView.lineWrapping,
      EditorView.updateListener.of((update) => {
        if (update.docChanged && pathRef.current) {
          changeRef.current(pathRef.current, update.state.doc.toString());
        }
        if (update.selectionSet || update.docChanged) {
          const head = update.state.selection.main.head;
          const line = update.state.doc.lineAt(head);
          cursorRef.current({ line: line.number, col: head - line.from + 1 });
        }
      }),
    ];
    if (langExt) extensions.push(langExt);
    if (readOnly) extensions.push(EditorState.readOnly.of(true));
    if (original != null) {
      extensions.push(
        unifiedMergeView({
          original,
          gutter: true,
          mergeControls: false,
          highlightChanges: true,
          syntaxHighlightDeletions: true,
        }),
      );
    }

    const view = new EditorView({
      state: EditorState.create({ doc: active.content, extensions }),
      parent: hostRef.current,
    });
    viewRef.current = view;
    return () => { view.destroy(); viewRef.current = null; };
    // `active.content` is intentionally excluded: it changes on every keystroke
    // and rebuilding the view would destroy the cursor. External content
    // changes are pushed in by the effect below. `hasDoc` is what fires the
    // build once a freshly-opened file's content arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activePath, langExt, original, hasDoc, readOnly]);

  // Push external content changes (agent edits, a reload) into a live view.
  useEffect(() => {
    const view = viewRef.current;
    if (!view || !active) return;
    const current = view.state.doc.toString();
    if (current !== active.content) {
      view.dispatch({
        changes: { from: 0, to: current.length, insert: active.content },
      });
    }
  }, [active?.content, active]);

  const crumbs = activePath ? activePath.split("/") : [];
  const hasDiff = Boolean(diff?.patch);

  const closeTab = useCallback(
    (e: React.MouseEvent, path: string) => { e.stopPropagation(); onClose(path); },
    [onClose],
  );

  return (
    <section className="flex min-h-0 min-w-0 flex-1 flex-col" style={{ background: "var(--c-bg)" }}>
      {/* tabs */}
      <div
        className="flex h-[38px] flex-none items-stretch border-b"
        style={{ borderColor: "var(--c-line)", background: "var(--c-panel)" }}
      >
        <div className="flex min-w-0 flex-1 items-stretch overflow-x-auto">
          {tabs.map((tab) => {
            const isActive = tab.path === activePath;
            const tabDiff = diffs.get(tab.path);
            return (
              <div
                key={tab.path}
                onClick={() => onSelect(tab.path)}
                className="group flex max-w-[240px] min-w-0 cursor-pointer items-center gap-2 border-r px-3"
                style={{
                  borderColor: "var(--c-line)",
                  background: isActive ? "var(--c-bg)" : "transparent",
                }}
              >
                <span
                  className="h-1.5 w-1.5 flex-none rounded-full"
                  style={{
                    background: tab.dirty
                      ? "var(--c-amber)"
                      : tabDiff ? "var(--c-acc)" : "var(--c-faint)",
                  }}
                />
                <span
                  className="truncate text-[13px]"
                  style={{ color: isActive ? "var(--c-ink)" : "var(--c-dim)" }}
                >
                  {tab.path.split("/").pop()}
                </span>
                {isActive && hasDiff && showDiff && (
                  <span
                    className="c-mono flex-none rounded px-1 py-[1px] text-[10.5px]"
                    style={{ background: "var(--c-acc-dim)", color: "var(--c-acc)" }}
                  >
                    diff
                  </span>
                )}
                <button
                  onClick={(e) => closeTab(e, tab.path)}
                  className={`c-hover flex-none rounded p-0.5 transition-opacity group-hover:opacity-100 ${isActive ? "" : "opacity-0"}`}
                  style={{ color: "var(--c-faint)" }}
                  aria-label={`Close ${tab.path}`}
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            );
          })}
        </div>

        <div className="flex flex-none items-center gap-1.5 px-3">
          <button
            onClick={onToggleDiff}
            disabled={!hasDiff}
            className="c-hover rounded-md border px-2 py-1 text-[12.5px] disabled:opacity-40"
            style={{
              borderColor: "var(--c-line-2)",
              color: showDiff && hasDiff ? "var(--c-acc)" : "var(--c-dim)",
              background: "var(--c-bg)",
            }}
            title={hasDiff ? "Highlight what changed in this file" : "This file has no changes"}
            aria-pressed={showDiff && hasDiff}
          >
            Changes
          </button>
          {actions}
        </div>
      </div>

      {/* breadcrumb */}
      <div
        className="flex h-[30px] flex-none items-center gap-1 border-b px-4"
        style={{ borderColor: "var(--c-line)" }}
      >
        {crumbs.length === 0 ? (
          <span className="c-mono text-[12px]" style={{ color: "var(--c-faint)" }}>
            No file open
          </span>
        ) : crumbs.map((crumb, i) => (
          <span key={i} className="flex items-center gap-1">
            {i > 0 && <ChevronRight className="h-3 w-3" style={{ color: "var(--c-faint)" }} />}
            {i === crumbs.length - 1 && (
              <FileCode className="h-3 w-3" style={{ color: "var(--c-acc)" }} />
            )}
            <span
              className="c-mono text-[12px]"
              style={{ color: i === crumbs.length - 1 ? "var(--c-dim)" : "var(--c-faint)" }}
            >
              {crumb}
            </span>
          </span>
        ))}
        {agentEditing && (
          <span className="ml-auto flex items-center gap-1.5">
            <span className="c-mono text-[11.5px]" style={{ color: "var(--c-acc)" }}>
              Agent working
            </span>
            <span className="c-pulse h-1.5 w-1.5 rounded-full" style={{ background: "var(--c-acc)" }} />
          </span>
        )}
      </div>

      {active?.conflict !== undefined && (
        <div
          role="alert"
          className="flex flex-none flex-wrap items-center gap-2 px-4 py-2 text-[12.5px]"
          style={{ background: "var(--c-del)" }}
        >
          <span className="mr-auto">This file changed on disk while you had unsaved edits.</span>
          {[{ label: "Load new version", mine: false }, { label: "Keep mine", mine: true }].map((o) => (
            <button
              key={o.label}
              onClick={() => onResolveConflict(active.path, o.mine)}
              className="c-hover rounded-md border px-2 py-1"
              style={{ borderColor: "var(--c-line-2)" }}
            >
              {o.label}
            </button>
          ))}
        </div>
      )}

      {/* surface */}
      <div className="min-h-0 flex-1 overflow-hidden">
        {active ? (
          <div ref={hostRef} className="h-full" />
        ) : (
          <div className="flex h-full items-center justify-center">
            <p className="text-[13px]" style={{ color: "var(--c-faint)" }}>
              Pick a file from the list to start editing.
            </p>
          </div>
        )}
      </div>
    </section>
  );
}
