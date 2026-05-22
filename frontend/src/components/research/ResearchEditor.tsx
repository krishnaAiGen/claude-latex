"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { useEditor, EditorContent } from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { Highlight } from "@tiptap/extension-highlight";
import { Underline } from "@tiptap/extension-underline";
import { TextStyle } from "@tiptap/extension-text-style";
import { Color } from "@tiptap/extension-color";
import { Table } from "@tiptap/extension-table";
import { TableRow } from "@tiptap/extension-table-row";
import { TableCell } from "@tiptap/extension-table-cell";
import { TableHeader } from "@tiptap/extension-table-header";
import { Placeholder } from "@tiptap/extension-placeholder";
import {
  Bold, Italic, Underline as UnderlineIcon, Highlighter, List,
  Heading1, Heading2, Quote, Code, Table as TableIcon, Undo, Redo,
  Copy, Download,
} from "lucide-react";
import { saveResearchContent, fetchResearchContent } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";

const HL_COLORS = [
  { id: "yellow", color: "oklch(92% 0.16 95)", label: "Yellow" },
  { id: "pink", color: "oklch(89% 0.10 0)", label: "Pink" },
  { id: "blue", color: "oklch(90% 0.07 230)", label: "Blue" },
  { id: "green", color: "oklch(91% 0.10 145)", label: "Green" },
];

interface Props {
  projectId: string;
}

export default function ResearchEditor({ projectId }: Props) {
  const saveTimerRef = useRef<NodeJS.Timeout>(undefined);
  const [fontSize, setFontSize] = useState(14);
  const [wordCount, setWordCount] = useState(0);
  const [saved, setSaved] = useState(true);
  const [contentLoading, setContentLoading] = useState(true);
  const loadedRef = useRef(false);
  const isLoadingContentRef = useRef(false);
  const { setResearchEditorInstance } = useEditorStore();
  // canEditText is false for viewers in any mode. We pass it straight to
  // TipTap's `editable` prop so the whole editor goes read-only without
  // having to disable each toolbar button individually. Auto-save also
  // shorts out below — the backend would reject with 403, but skipping
  // the request keeps the network tab clean.
  const { canEditText, aiTooltip, effectiveRole } = useEntitlements();
  const readOnlyTooltip = effectiveRole === "viewer"
    ? "Viewers can't edit research content. Ask the project owner for editor access."
    : aiTooltip;

  const editor = useEditor({
    immediatelyRender: false,
    editable: canEditText,
    extensions: [
      StarterKit,
      Highlight.configure({ multicolor: true }),
      Underline,
      TextStyle,
      Color,
      Table.configure({ resizable: true }),
      TableRow,
      TableCell,
      TableHeader,
      Placeholder.configure({ placeholder: "Start writing your research notes…" }),
    ],
    editorProps: {
      attributes: {
        class: "ed-doc",
      },
    },
    onUpdate: ({ editor: ed }) => {
      // Skip saves triggered by the initial content load
      if (isLoadingContentRef.current) return;
      // Belt-and-suspenders: if the user is a viewer, TipTap shouldn't be
      // firing updates anyway (editable=false blocks input). Still, gate
      // the save so a programmatic mutation (extension, hot-reload, etc.)
      // doesn't trigger a doomed PUT.
      if (!canEditText) return;
      setSaved(false);
      setWordCount(ed.getText().split(/\s+/).filter(Boolean).length);
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      saveTimerRef.current = setTimeout(() => {
        saveResearchContent(projectId, ed.getJSON()).then(() => setSaved(true)).catch(() => {});
      }, 2000);
    },
  }, [canEditText]);

  // Register editor instance in store so other components (e.g. ResearchChat) can insert content
  useEffect(() => {
    if (!editor) return;
    setResearchEditorInstance(editor);
    return () => setResearchEditorInstance(null);
  }, [editor, setResearchEditorInstance]);

  useEffect(() => {
    // Guard: only load once per component lifetime
    if (!editor || loadedRef.current) return;
    loadedRef.current = true;
    isLoadingContentRef.current = true;
    setContentLoading(true);
    fetchResearchContent(projectId).then((r) => {
      if (r.content) {
        editor.commands.setContent(r.content); // onUpdate suppressed via isLoadingContentRef
        setWordCount(editor.getText().split(/\s+/).filter(Boolean).length);
      }
    }).catch(() => {}).finally(() => {
      isLoadingContentRef.current = false;
      setContentLoading(false);
    });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editor]);

  const copyMarkdown = useCallback(() => {
    if (!editor) return;
    navigator.clipboard.writeText(editor.getText()).catch(() => {});
  }, [editor]);

  const downloadPdf = useCallback(() => {
    if (!editor) return;
    const html = editor.getHTML();
    const iframe = document.createElement("iframe");
    iframe.style.display = "none";
    document.body.appendChild(iframe);
    const doc = iframe.contentDocument!;
    doc.open();
    doc.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><style>
      body{font-family:Georgia,serif;font-size:12pt;line-height:1.65;margin:40px;color:#111;}
      h1{font-size:22pt;margin:0 0 12px;}h2{font-size:17pt;margin:16px 0 8px;}h3{font-size:14pt;margin:14px 0 6px;}
      p{margin:0 0 10px;}ul,ol{margin:0 0 10px;padding-left:24px;}
      blockquote{border-left:3px solid #ccc;margin:0 0 10px;padding-left:12px;color:#555;}
      code{font-family:monospace;background:#f4f4f4;padding:1px 4px;border-radius:3px;}
      table{border-collapse:collapse;width:100%;margin:0 0 10px;}
      td,th{border:1px solid #ccc;padding:6px 10px;}
      @media print{body{margin:0;}}
    </style></head><body>${html}</body></html>`);
    doc.close();
    iframe.onload = () => {
      iframe.contentWindow!.focus();
      iframe.contentWindow!.print();
      setTimeout(() => document.body.removeChild(iframe), 1000);
    };
  }, [editor]);

  if (!editor || contentLoading) return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", alignItems: "center", justifyContent: "center", gap: 8, color: "var(--ink-4)" }}>
      <div style={{ width: 20, height: 20, border: "2px solid var(--accent)", borderTopColor: "transparent", borderRadius: "50%", animation: "spin .8s linear infinite" }} />
      <span style={{ fontSize: 12, fontFamily: "var(--font-mono)" }}>{!editor ? "Loading editor…" : "Loading notes…"}</span>
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );

  // Toolbar button. Inherits canEditText from the enclosing component so
  // viewers see all the formatting controls greyed out with an "Ask the
  // owner for editor access" tooltip instead of needing each call site
  // to plumb the disabled state separately.
  const ToolBtn = ({ onClick, active, children, title }: { onClick: () => void; active?: boolean; children: React.ReactNode; title: string }) => (
    <button
      onClick={onClick}
      disabled={!canEditText}
      title={!canEditText ? readOnlyTooltip : title}
      style={{
        appearance: "none", cursor: canEditText ? "pointer" : "not-allowed", width: 28, height: 28, borderRadius: 6,
        display: "grid", placeItems: "center", border: "none",
        background: active ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
        color: active ? "var(--accent)" : "var(--ink-3)",
        opacity: canEditText ? 1 : 0.4,
        transition: "all .12s",
      }}
      onMouseEnter={(e) => { if (!active && canEditText) e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 6%, transparent)"; }}
      onMouseLeave={(e) => { if (!active) e.currentTarget.style.background = active ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent"; }}
    >
      {children}
    </button>
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden", background: "var(--bg)" }}>
      {/* Doc toolbar */}
      <div style={{ padding: "8px 14px", borderBottom: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <div style={{ fontFamily: "var(--font-serif)", fontSize: 14, color: "var(--ink-3)", marginRight: 6 }}>
          research-notes.md
        </div>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        {/* Heading toggles */}
        <ToolBtn title="Heading 1" onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()} active={editor.isActive("heading", { level: 1 })}><Heading1 size={14} /></ToolBtn>
        <ToolBtn title="Heading 2" onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()} active={editor.isActive("heading", { level: 2 })}><Heading2 size={14} /></ToolBtn>
        <ToolBtn title="Quote" onClick={() => editor.chain().focus().toggleBlockquote().run()} active={editor.isActive("blockquote")}><Quote size={14} /></ToolBtn>
        <ToolBtn title="List" onClick={() => editor.chain().focus().toggleBulletList().run()} active={editor.isActive("bulletList")}><List size={14} /></ToolBtn>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        {/* Inline marks */}
        <ToolBtn title="Bold (⌘B)" onClick={() => editor.chain().focus().toggleBold().run()} active={editor.isActive("bold")}><Bold size={14} /></ToolBtn>
        <ToolBtn title="Italic (⌘I)" onClick={() => editor.chain().focus().toggleItalic().run()} active={editor.isActive("italic")}><Italic size={14} /></ToolBtn>
        <ToolBtn title="Underline (⌘U)" onClick={() => editor.chain().focus().toggleUnderline().run()} active={editor.isActive("underline")}><UnderlineIcon size={14} /></ToolBtn>
        <ToolBtn title="Code" onClick={() => editor.chain().focus().toggleCode().run()} active={editor.isActive("code")}><Code size={14} /></ToolBtn>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        {/* Highlight color picker */}
        <div style={{ display: "flex", alignItems: "center", gap: 3, padding: "2px 4px", border: "1px solid var(--rule)", borderRadius: 7, background: "var(--paper)" }}>
          <Highlighter size={13} style={{ color: "var(--ink-3)", marginRight: 2 }} />
          {HL_COLORS.map((c) => {
            const isOn = editor.isActive("highlight", { color: c.color });
            return (
              <button
                key={c.id}
                onClick={() => editor.chain().focus().toggleHighlight({ color: c.color }).run()}
                disabled={!canEditText}
                title={!canEditText ? readOnlyTooltip : c.label}
                style={{
                  appearance: "none", border: `1.5px solid ${isOn ? "var(--ink)" : "transparent"}`,
                  width: 18, height: 18, borderRadius: 5, padding: 0,
                  background: c.color, cursor: canEditText ? "pointer" : "not-allowed",
                  opacity: canEditText ? 1 : 0.4,
                }}
              />
            );
          })}
        </div>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        {/* Table */}
        <ToolBtn title="Insert table" onClick={() => editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}>
          <TableIcon size={14} />
        </ToolBtn>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        {/* Font size */}
        <div style={{ display: "flex", alignItems: "center", gap: 3 }}>
          <button className="btn icon ghost sm" onClick={() => setFontSize((s) => Math.max(11, s - 1))} title="Decrease font" style={{ fontSize: 11, padding: "2px 4px" }}>A−</button>
          <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)", minWidth: 22, textAlign: "center" }}>{fontSize}</span>
          <button className="btn icon ghost sm" onClick={() => setFontSize((s) => Math.min(22, s + 1))} title="Increase font" style={{ fontSize: 11, padding: "2px 4px" }}>A+</button>
        </div>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        <ToolBtn title="Undo" onClick={() => editor.chain().focus().undo().run()}><Undo size={14} /></ToolBtn>
        <ToolBtn title="Redo" onClick={() => editor.chain().focus().redo().run()}><Redo size={14} /></ToolBtn>

        <div style={{ flex: 1 }} />

        <button className="btn ghost sm" onClick={copyMarkdown}><Copy size={12} /> Copy markdown</button>
        <button className="btn sm" onClick={downloadPdf}><Download size={12} /> Download PDF</button>
      </div>

      {/* Document area — paper-like surface */}
      <div style={{ flex: 1, overflow: "auto", padding: "30px 20px 60px", display: "flex", justifyContent: "center", alignItems: "flex-start", background: "var(--bg)" }}>
        <div style={{
          width: "min(100%, 760px)",
          background: "var(--paper)",
          border: "1px solid var(--rule)",
          borderRadius: 12,
          boxShadow: "var(--shadow-1)",
          padding: "54px 64px",
          minWidth: 0,
          boxSizing: "border-box",
        }}>
          <style>{`
            .ed-doc { outline: none; min-height: 400px; font-size: ${fontSize}px; line-height: 1.65; color: var(--ink-2); font-family: var(--font-ui); caret-color: var(--accent); }
            .ed-doc, .ed-doc * { overflow-wrap: break-word; word-break: break-word; max-width: 100%; }
            .ed-doc:focus { outline: none; }
            .ed-doc h1, .ed-doc h2, .ed-doc h3 { font-family: var(--font-serif); letter-spacing: -0.01em; line-height: 1.1; color: var(--ink); }
            .ed-doc h1 { font-size: 1.9em; margin: 0 0 6px; font-weight: 600; }
            .ed-doc h2 { font-size: 1.35em; margin: 24px 0 8px; font-weight: 600; }
            .ed-doc p { margin: 0 0 12px; }
            .ed-doc ul, .ed-doc ol { margin: 0 0 12px; padding-left: 22px; }
            .ed-doc li { margin: 0 0 6px; }
            .ed-doc blockquote { border-left: 3px solid var(--accent); margin: 0 0 12px; padding: 8px 16px; color: var(--ink-3); background: color-mix(in oklab, var(--accent) 5%, transparent); border-radius: 0 8px 8px 0; }
            .ed-doc code { font-family: var(--font-mono); font-size: .9em; background: color-mix(in oklab, var(--ink) 6%, transparent); padding: 1px 4px; border-radius: 3px; }
            .ed-doc .tableWrapper { overflow-x: auto; overflow-y: visible; margin: 12px 0; max-width: 100%; -webkit-overflow-scrolling: touch; position: relative; }
            .ed-doc table { border-collapse: collapse; width: 100%; table-layout: fixed; margin: 0; }
            .ed-doc th, .ed-doc td { border: 1px solid var(--rule); padding: 6px 10px; font-size: 13px; text-align: left; word-break: break-word; overflow-wrap: break-word; vertical-align: top; }
            .ed-doc th { background: var(--bg-2); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--ink-3); white-space: nowrap; }
            .ed-doc .column-resize-handle { position: absolute; right: -2px; top: 0; bottom: 0; width: 4px; background: var(--accent); opacity: 0; pointer-events: none; transition: opacity .15s; z-index: 2; }
            .ed-doc .tableWrapper:hover .column-resize-handle { opacity: 0.5; }
            .ed-doc .resize-cursor { cursor: col-resize; }
            .ed-doc td.selectedCell, .ed-doc th.selectedCell { background: color-mix(in oklab, var(--accent) 10%, transparent); outline: 2px solid var(--accent); outline-offset: -1px; }
            .ed-doc mark { padding: 0 1px; border-radius: 2px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }
            .ed-doc .is-empty::before { content: attr(data-placeholder); color: var(--ink-4); pointer-events: none; float: left; height: 0; }
          `}</style>
          <EditorContent editor={editor} />
        </div>
      </div>

      {/* Status bar */}
      <div style={{ padding: "7px 14px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
        <div style={{ display: "flex", gap: 14 }}>
          <span>{wordCount.toLocaleString()} words</span>
        </div>
        <div style={{ display: "flex", gap: 14 }}>
          <span style={{ color: saved ? "var(--ok)" : "var(--warn)" }}>● {saved ? "saved" : "saving…"}</span>
          <span>autosave on</span>
        </div>
      </div>
    </div>
  );
}
