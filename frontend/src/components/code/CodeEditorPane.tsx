"use client";

/**
 * Editor pane: open-file tabs, breadcrumb, and a CodeMirror surface that can
 * render the working-tree diff inline.
 *
 * The diff is the real one from git, reconstructed via `originalFromPatch` so
 * showing it costs no extra round trip. When the patch cannot be trusted to
 * line up the file renders plainly rather than with a fabricated "before".
 */
import { useCallback, useLayoutEffect, useMemo, useRef } from "react";
import { ChevronRight, Code2, Download, FilePlus2, X } from "lucide-react";

import { Compartment, EditorState, type Extension } from "@codemirror/state";
import { EditorView, keymap, lineNumbers, highlightActiveLine } from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { searchKeymap } from "@codemirror/search";
import { bracketMatching, foldGutter, indentOnInput, syntaxHighlighting, HighlightStyle } from "@codemirror/language";
import { unifiedMergeView } from "@codemirror/merge";
import { tags as t } from "@lezer/highlight";

import type { VcsFileDiff } from "@/lib/codeApi";

import { originalFromPatch } from "./diffOriginal";
import FileIcon from "./FileIcon";
import { suggestions } from "./suggest";
import { type ViewProps, loadedView, viewOf } from "./views";

export interface OpenTab {
  path: string;
  content: string;
  /** What is on disk, as far as we know. */
  saved: string;
  dirty: boolean;
  /** A newer version on disk that clashes with unsaved edits here. */
  conflict?: string;
  /** Can be looked at, not edited: it isn't text, or there is too much of it. */
  viewOnly?: boolean;
  /** Its bytes, if it isn't text. */
  blob?: Blob;
  /** Show the text of a file that is normally shown as a page, table or picture. */
  asCode?: boolean;
  /** Which version of a `viewOnly` file this is. */
  stamp?: string;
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
  onNewFile: () => void;
  onAsCode: (path: string, asCode: boolean) => void;
  readRaw: ViewProps["readRaw"];
  onDownload: (path: string) => void;
  /** Asks for a suggestion while typing. Null when they are turned off. */
  suggest: ((path: string, before: string, after: string, signal: AbortSignal) => Promise<string>) | null;
  /** Rendered at the right of the tab strip. */
  actions?: React.ReactNode;
}

/** Language modes already loaded, by file extension. */
const languages = new Map<string, Extension>();
const extensionOf = (path: string) => path.split(".").pop()?.toLowerCase() ?? "";

/** Load a file's language before showing it, so it never appears uncoloured. */
export async function loadLanguage(path: string): Promise<Extension> {
  const ext = extensionOf(path);
  const known = languages.get(ext);
  if (known) return known;
  const loaded = (await languageFor(path)) ?? [];
  languages.set(ext, loaded);
  return loaded;
}

/** Each pack is its own chunk, fetched the first time it is needed. */
async function languageFor(path: string): Promise<Extension | null> {
  const ext = extensionOf(path);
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
  ".cm-content": { padding: "10px 0" },
  ".cm-gutters": {
    backgroundColor: "var(--c-bg)",
    color: "var(--c-faint)",
    border: "none",
    paddingRight: "8px",
  },
  ".cm-lineNumbers .cm-gutterElement": { padding: "0 6px 0 16px", minWidth: "44px" },
  ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--c-hover) 60%, transparent)" },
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
  ".cm-ghost": { color: "var(--c-faint)", opacity: "0.75", whiteSpace: "pre-wrap", pointerEvents: "none" },
  ".cm-ghost kbd": {
    marginLeft: "10px",
    padding: "1px 5px",
    borderRadius: "4px",
    background: "var(--c-elev-2)",
    color: "var(--c-dim)",
    fontFamily: "var(--c-sans)",
    fontSize: "10.5px",
    verticalAlign: "1px",
  },
  ".cm-merge-revert": { display: "none" },
});

export default function CodeEditorPane({
  tabs, activePath, diffs, showDiff, agentEditing,
  readOnly = false, onSelect, onClose, onChange, onToggleDiff, onCursor, onResolveConflict, onNewFile, onAsCode, readRaw, onDownload, suggest, actions,
}: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const tabRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    tabRef.current?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [activePath, tabs.length]);
  const viewRef = useRef<EditorView | null>(null);

  const active = tabs.find((tb) => tb.path === activePath) ?? null;
  const diff = activePath ? diffs.get(activePath) : undefined;
  // Freshly-clicked files load their content async, so the tab may not exist
  // yet when the path changes. The rebuild effect keys off this flip — without
  // it the view is never created once the content lands.
  const hasDoc = active !== null;
  const kind = active ? viewOf(active.path) : null;
  const preview = active !== null && (active.viewOnly || (kind !== null && !active.asCode));
  const View = preview && kind ? loadedView(kind) : undefined;

  const onDisk = active?.saved;
  const original = useMemo(() => {
    if (!showDiff || onDisk === undefined || !diff?.patch) return null;
    // From the saved text, which is what the patch describes. Using the live
    // text rebuilt the editor on each keystroke, losing the cursor.
    return originalFromPatch(onDisk, diff.patch);
  }, [showDiff, onDisk, diff]);

  // Notify the status bar without making the callback a rebuild dependency.
  const cursorRef = useRef(onCursor);
  cursorRef.current = onCursor;
  const changeRef = useRef(onChange);
  changeRef.current = onChange;
  const suggestRef = useRef(suggest);
  suggestRef.current = suggest;

  const pathRef = useRef(activePath);
  pathRef.current = activePath;

  // The view is rebuilt when the file or diff mode changes — extensions like
  // unifiedMergeView cannot be reconfigured in place. Before paint, so the swap
  // from one file to the next is never visible.
  useLayoutEffect(() => {
    if (!hostRef.current || !active || active.viewOnly) {
      viewRef.current?.destroy();
      viewRef.current = null;
      return;
    }

    const path = activePath ?? "";
    const language = new Compartment();
    const loaded = languages.get(extensionOf(path));
    const extensions: Extension[] = [
      language.of(loaded ?? []),
      suggestions(() => {
        const ask = suggestRef.current;
        return ask && ((before, after, signal) => ask(path, before, after, signal));
      }),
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
    // Usually loaded by now; a renamed file may bring a new one.
    if (!loaded) {
      void loadLanguage(path).then((ext) => {
        if (viewRef.current === view) view.dispatch({ effects: language.reconfigure(ext) });
      });
    }
    return () => { view.destroy(); viewRef.current = null; };
    // `active.content` is intentionally excluded: it changes on every keystroke
    // and rebuilding the view would destroy the cursor. External content
    // changes are pushed in by the effect below. `hasDoc` is what fires the
    // build once a freshly-opened file's content arrives.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activePath, original, hasDoc, readOnly, active?.viewOnly]);

  // Push external content changes (agent edits, a reload) into a live view.
  useLayoutEffect(() => {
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
    <section className="flex min-h-0 min-w-0 flex-1 flex-col">
      {tabs.length > 0 && (
      <div
        className="flex h-11 flex-none items-center gap-2 px-2"
      >
        <div className="c-noscroll flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
          {tabs.map((tab) => {
            const isActive = tab.path === activePath;
            const tabDiff = diffs.get(tab.path);
            return (
              <div
                key={tab.path}
                ref={isActive ? tabRef : undefined}
                onClick={() => onSelect(tab.path)}
                data-on={isActive}
                className="c-tab group flex h-8 max-w-[240px] flex-none cursor-pointer items-center gap-2 pl-3 pr-1.5"
              >
                <FileIcon path={tab.path} />
                {(tab.dirty || tabDiff) && (
                  <span
                    className="h-1.5 w-1.5 flex-none rounded-full"
                    title={tab.dirty ? "Not saved" : "Changed"}
                    style={{ background: tab.dirty ? "var(--c-amber)" : "var(--c-acc)" }}
                  />
                )}
                <span
                  className="truncate text-[13px]"
                >
                  {tab.path.split("/").pop()}
                </span>
                <button
                  onClick={(e) => closeTab(e, tab.path)}
                  className={`c-hover flex-none rounded-md p-1 group-hover:opacity-100 ${isActive ? "opacity-70" : "opacity-0"}`}
                  aria-label={`Close ${tab.path}`}
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            );
          })}
        </div>

        <div className="flex flex-none items-center gap-1">
          {active && kind && !active.viewOnly && (
            <div role="group" aria-label="Show as" className="mr-1 flex rounded-lg p-0.5" style={{ background: "var(--c-hover)" }}>
              {[{ label: "Preview", code: false }, { label: "Code", code: true }].map((o) => (
                <button
                  key={o.label}
                  onClick={() => onAsCode(active.path, o.code)}
                  aria-pressed={preview !== o.code}
                  className="rounded-md px-2.5 py-1 text-[12.5px]"
                  style={preview !== o.code ? { background: "var(--c-elev-2)", color: "var(--c-ink)" } : { color: "var(--c-dim)" }}
                >
                  {o.label}
                </button>
              ))}
            </div>
          )}
          <button
            onClick={() => {
              if (preview && active) { onAsCode(active.path, true); if (showDiff) return; }
              onToggleDiff();
            }}
            disabled={!hasDiff || active?.viewOnly}
            className="c-hover rounded-lg px-2.5 py-1.5 text-[12.5px] disabled:opacity-40"
            style={{
              color: showDiff && hasDiff && !preview ? "var(--c-acc)" : "var(--c-dim)",
              background: showDiff && hasDiff && !preview ? "var(--c-acc-dim)" : undefined,
            }}
            title={hasDiff ? "Highlight what changed in this file" : "This file has no changes"}
            aria-pressed={showDiff && hasDiff && !preview}
          >
            Changes
          </button>
          {actions}
        </div>
      </div>
      )}

      {/* Where the file is: only worth a line when the tab doesn't say it all. */}
      {(crumbs.length > 1 || (agentEditing && active)) && (
      <div className="flex h-6 flex-none items-center gap-1 px-5 text-[12px]">
        {crumbs.map((crumb, i) => (
          <span key={i} className="flex items-center gap-1">
            {i > 0 && <ChevronRight className="h-3 w-3" style={{ color: "var(--c-faint)" }} />}
            <span
              style={{ color: i === crumbs.length - 1 ? "var(--c-dim)" : "var(--c-faint)" }}
            >
              {crumb}
            </span>
          </span>
        ))}
        {agentEditing && (
          <span className="ml-auto flex items-center gap-1.5">
            <span className="c-pulse h-1.5 w-1.5 rounded-full" style={{ background: "var(--c-acc)" }} />
            <span style={{ color: "var(--c-acc)" }}>Agent working</span>
          </span>
        )}
      </div>
      )}

      {active?.conflict !== undefined && (
        <div
          role="alert"
          className="mx-2 mb-1 flex flex-none flex-wrap items-center gap-2 rounded-lg px-3 py-2 text-[12.5px]"
          style={{ background: "var(--c-del)" }}
        >
          <span className="mr-auto">This file changed on disk while you had unsaved edits.</span>
          {[{ label: "Load new version", mine: false }, { label: "Keep mine", mine: true }].map((o) => (
            <button
              key={o.label}
              onClick={() => onResolveConflict(active.path, o.mine)}
              className="c-btn"
            >
              {o.label}
            </button>
          ))}
        </div>
      )}

      {/* surface */}
      <div className="min-h-0 flex-1 overflow-hidden">
        {active ? (
          <>
            {View && <View path={active.path} content={active.content} blob={active.blob} readRaw={readRaw} />}
            {preview && !View && (
              <div className="flex h-full flex-col items-center justify-center gap-4 p-6 text-center">
                <FileIcon path={active.path} className="!h-10 !w-10" />
                <p className="max-w-[300px] text-[13.5px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
                  {`${active.path.split("/").pop()} can't be shown here.`}
                </p>
                <button onClick={() => onDownload(active.path)} className="c-btn">
                  <Download className="h-3.5 w-3.5" /> Download
                </button>
              </div>
            )}
            {/* Hidden under a preview rather than removed, to keep its undo history. */}
            <div ref={hostRef} className={preview ? "hidden" : "h-full"} />
          </>
        ) : (
          <div className="c-fade flex h-full flex-col items-center justify-center gap-4 p-6 text-center">
            <Code2 aria-hidden className="h-9 w-9" strokeWidth={1.25} style={{ color: "var(--c-faint)" }} />
            <p className="max-w-[300px] text-[13.5px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
              Open a file to read or edit it, or ask the agent to write one.
            </p>
            {!readOnly && (
              <button onClick={onNewFile} className="c-btn">
                <FilePlus2 className="h-3.5 w-3.5" /> New file
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
