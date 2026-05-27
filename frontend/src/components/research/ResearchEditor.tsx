"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { createPortal } from "react-dom";
import { useEditor, EditorContent } from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { Highlight } from "@tiptap/extension-highlight";
// Underline is bundled into StarterKit as of @tiptap/starter-kit 3.22; the
// `toggleUnderline` command + `isActive("underline")` queries used by the
// toolbar still work via StarterKit's copy. Importing a second time
// produces a "Duplicate extension names" warning at runtime.
import { TextStyle } from "@tiptap/extension-text-style";
import { Color } from "@tiptap/extension-color";
import { Table } from "@tiptap/extension-table";
import { TableRow } from "@tiptap/extension-table-row";
import { TableCell } from "@tiptap/extension-table-cell";
import { TableHeader } from "@tiptap/extension-table-header";
import { Placeholder } from "@tiptap/extension-placeholder";
import { Collaboration } from "@tiptap/extension-collaboration";
import { CollaborationCaret } from "@tiptap/extension-collaboration-caret";
import { Mathematics } from "@tiptap/extension-mathematics";
import { Extension, InputRule, PasteRule } from "@tiptap/core";
import "katex/dist/katex.min.css";
import {
  Bold, Italic, Underline as UnderlineIcon, Highlighter, List,
  Heading1, Heading2, Quote, Code, Table as TableIcon, Undo, Redo,
  Copy, Download,
} from "lucide-react";
import TurndownService from "turndown";
import { gfm } from "turndown-plugin-gfm";
import { fetchResearchContent } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { useCollab, colorForUserId } from "@/hooks/useCollab";
import { activeWebSocket } from "@/hooks/useWebSocket";

// Shared HTML→Markdown converter. Configured once at module scope so the
// instance + rules aren't rebuilt on every render. GFM plugin gives us
// tables, strikethrough, and task lists; the custom rule maps Tiptap's
// `<mark>` to Pandoc/Obsidian `==highlight==` syntax (CommonMark has no
// native equivalent — keeping the raw HTML is the fallback for highlights
// with a custom color since `==` is monochrome).
function buildTurndown(): TurndownService {
  const td = new TurndownService({
    headingStyle: "atx",
    codeBlockStyle: "fenced",
    bulletListMarker: "-",
    emDelimiter: "_",
  });
  td.use(gfm);
  td.addRule("highlight", {
    filter: "mark",
    replacement: (content, node) => {
      const color = (node as HTMLElement).getAttribute("style") || "";
      // Default highlight (no explicit color) → ==text==
      // Custom color → keep inline HTML so the color survives the round-trip.
      if (!color || color.indexOf("background-color") === -1) return `==${content}==`;
      const el = node as HTMLElement;
      const bg = el.style.backgroundColor;
      return `<mark style="background-color:${bg}">${content}</mark>`;
    },
  });
  td.addRule("underline", {
    filter: ["u"],
    replacement: (content) => `<u>${content}</u>`,
  });
  // Math nodes round-trip via their `data-latex` attr. The KaTeX-rendered HTML
  // inside the wrapper would be unreadable as markdown, so we ignore `content`
  // and rebuild $..$ / $$..$$ from the source LaTeX. Filter on data-type so we
  // don't accidentally swallow other spans/divs that happen to carry a latex
  // attribute.
  td.addRule("inline-math", {
    filter: (node) =>
      node.nodeName === "SPAN" &&
      (node as HTMLElement).getAttribute("data-type") === "inline-math",
    replacement: (_content, node) => `$${(node as HTMLElement).getAttribute("data-latex") || ""}$`,
  });
  td.addRule("block-math", {
    filter: (node) =>
      node.nodeName === "DIV" &&
      (node as HTMLElement).getAttribute("data-type") === "block-math",
    replacement: (_content, node) => `\n\n$$${(node as HTMLElement).getAttribute("data-latex") || ""}$$\n\n`,
  });
  return td;
}
const turndown = buildTurndown();

// Standard LaTeX convention support for math. Upstream
// @tiptap/extension-mathematics fires on $$..$$ for inline and $$$..$$$ for
// block, which is non-standard — ResearchChat uses $..$ inline and $$..$$
// block (the conventional LaTeX delimiters). This companion extension adds:
//   - Input rules so typing $..$ / $$..$$ creates math nodes
//   - Paste rules so pasted text containing $..$ / $$..$$ auto-converts
// Lookarounds keep the inline rule from firing inside a $$..$$ block delimiter
// pair (where a `$` is immediately adjacent to another `$`).
const INLINE_MATH_RE = /(?<!\$)\$([^$\n]+?)\$(?!\$)/;
const BLOCK_MATH_RE = /\$\$([^$\n]+?)\$\$/;
const INLINE_MATH_PASTE_RE = /(?<!\$)\$([^$\n]+?)\$(?!\$)/g;
const BLOCK_MATH_PASTE_RE = /\$\$([^$\n]+?)\$\$/g;

const MathDelimitersRule = Extension.create({
  name: "mathDelimitersRule",
  addInputRules() {
    return [
      // Block math first — when the user types the second `$` of `$$..$$`,
      // we want the block rule to match before the inline rule tries to
      // interpret `$x$` (which wouldn't even match, since lookarounds bail).
      new InputRule({
        find: BLOCK_MATH_RE,
        handler: ({ state, range, match }) => {
          const latex = match[1]?.trim();
          const blockMath = state.schema.nodes.blockMath;
          if (!blockMath || !latex) return;
          state.tr.replaceWith(range.from, range.to, blockMath.create({ latex }));
        },
      }),
      new InputRule({
        find: INLINE_MATH_RE,
        handler: ({ state, range, match }) => {
          const latex = match[1]?.trim();
          const inlineMath = state.schema.nodes.inlineMath;
          if (!inlineMath || !latex) return;
          state.tr.replaceWith(range.from, range.to, inlineMath.create({ latex }));
        },
      }),
    ];
  },
  addPasteRules() {
    return [
      new PasteRule({
        find: BLOCK_MATH_PASTE_RE,
        handler: ({ state, range, match }) => {
          const latex = match[1]?.trim();
          const blockMath = state.schema.nodes.blockMath;
          if (!blockMath || !latex) return;
          state.tr.replaceWith(range.from, range.to, blockMath.create({ latex }));
        },
      }),
      new PasteRule({
        find: INLINE_MATH_PASTE_RE,
        handler: ({ state, range, match }) => {
          const latex = match[1]?.trim();
          const inlineMath = state.schema.nodes.inlineMath;
          if (!inlineMath || !latex) return;
          state.tr.replaceWith(range.from, range.to, inlineMath.create({ latex }));
        },
      }),
    ];
  },
});

// PDF / Word exports run inside a fresh document (iframe or Blob) that doesn't
// inherit the parent page's KaTeX stylesheet + fonts. Rather than ship katex.css
// + the font files into every export, swap the KaTeX-rendered math wrappers
// for their raw `data-latex` source wrapped in a styled span — readable as
// $..$ / $$..$$ in the printed page. Markdown export uses turndown rules
// instead (which produce clean $..$ syntax).
function stripMathToSource(html: string): string {
  const doc = new DOMParser().parseFromString(html, "text/html");
  doc.querySelectorAll('[data-type="inline-math"]').forEach((el) => {
    const latex = el.getAttribute("data-latex") || "";
    const span = doc.createElement("span");
    span.className = "math-source math-inline";
    span.textContent = `$${latex}$`;
    el.replaceWith(span);
  });
  doc.querySelectorAll('[data-type="block-math"]').forEach((el) => {
    const latex = el.getAttribute("data-latex") || "";
    const div = doc.createElement("div");
    div.className = "math-source math-block";
    div.textContent = `$$${latex}$$`;
    el.replaceWith(div);
  });
  return doc.body.innerHTML;
}

// Trigger a browser download for a Blob with the given filename. Cleans up
// the temporary <a> + object URL after the click is dispatched.
function downloadBlob(filename: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  // Revoke after a tick so the browser has handed the URL to the download.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const HL_COLORS = [
  { id: "yellow", color: "oklch(92% 0.16 95)", label: "Yellow" },
  { id: "pink", color: "oklch(89% 0.10 0)", label: "Pink" },
  { id: "blue", color: "oklch(90% 0.07 230)", label: "Blue" },
  { id: "green", color: "oklch(91% 0.10 145)", label: "Green" },
];

interface Props {
  projectId: string;
}

// Toolbar button. Lifted to module scope so the parent component doesn't
// recreate it every render (React 19 strict-components rule). canEditText
// and readOnlyTooltip are passed in explicitly rather than closed over —
// `disabled` and the disabled-state tooltip are uniform across every
// instance.
function ToolBtn({
  onClick, active, children, title, canEditText, readOnlyTooltip,
}: {
  onClick: () => void;
  active?: boolean;
  children: React.ReactNode;
  title: string;
  canEditText: boolean;
  readOnlyTooltip: string | undefined;
}) {
  return (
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
}

export default function ResearchEditor({ projectId }: Props) {
  const [fontSize, setFontSize] = useState(14);
  const [wordCount, setWordCount] = useState(0);
  const seededRef = useRef(false);
  const setResearchEditorInstance = useEditorStore((s) => s.setResearchEditorInstance);
  const user = useEditorStore((s) => s.user);
  // canEditText is false for viewers in any mode. We pass it straight to
  // TipTap's `editable` prop so the whole editor goes read-only without
  // having to disable each toolbar button individually.
  const { canEditText, aiTooltip, effectiveRole } = useEntitlements();
  const readOnlyTooltip = effectiveRole === "viewer"
    ? "Viewers can't edit research content. Ask the project owner for editor access."
    : aiTooltip;

  // Bind a per-project, kind='research' Y.Doc through the shared WebSocket.
  // This is the source of truth for the document — there's no more REST
  // debounce; the server snapshots the Y.Doc to Postgres on its own cadence.
  const getSocket = useCallback(() => activeWebSocket.current, []);
  const collab = useCollab(
    projectId,
    user ? { id: user.id, name: user.name || user.email } : null,
    getSocket,
    { kind: "research" },
  );
  const researchCollab = collab && collab.kind === "research" ? collab : null;

  const editor = useEditor({
    immediatelyRender: false,
    editable: canEditText,
    extensions: [
      // Yjs ships its own CRDT-aware undo/redo via Collaboration — disabling
      // StarterKit's history is required (the docs are explicit). In Tiptap
      // 3.x StarterKit, the history extension is exposed as `undoRedo`.
      StarterKit.configure({ undoRedo: false }),
      Highlight.configure({ multicolor: true }),
      TextStyle,
      Color,
      Table.configure({ resizable: true }),
      TableRow,
      TableCell,
      TableHeader,
      Placeholder.configure({ placeholder: "Start writing your research notes…" }),
      // KaTeX-rendered inline + block math. The companion MathDelimitersRule
      // below adds standard LaTeX delimiters ($..$ inline, $$..$$ block) for
      // typing AND pasting, so this editor renders the same math syntax that
      // ResearchChat parses.
      Mathematics.configure({
        katexOptions: { throwOnError: false, strict: "ignore" },
      }),
      MathDelimitersRule,
      // Real-time collab is only mounted once the Y.Doc is ready. The
      // editor rebuilds when `researchCollab` flips from null to non-null
      // (the dependency array below), so the extensions list reflects this
      // on the next render.
      ...(researchCollab
        ? [
            Collaboration.configure({ fragment: researchCollab.xmlFragment }),
            CollaborationCaret.configure({
              provider: researchCollab.provider,
              user: {
                name: user?.name || user?.email || "Anonymous",
                color: colorForUserId(user?.id || "anon"),
              },
            }),
          ]
        : []),
    ],
    editorProps: {
      attributes: { class: "ed-doc" },
    },
    onUpdate: ({ editor: ed }) => {
      // Persistence is handled by the Y.Doc snapshot writer on the server —
      // no more debounced REST PUT. Just keep the word count fresh.
      setWordCount(ed.getText().split(/\s+/).filter(Boolean).length);
    },
  }, [canEditText, researchCollab]);

  // Register editor instance in store so other components (e.g. ResearchChat) can insert content
  useEffect(() => {
    if (!editor) return;
    setResearchEditorInstance(editor);
    return () => setResearchEditorInstance(null);
  }, [editor, setResearchEditorInstance]);

  // One-shot seed from REST for projects whose research Y.Doc doesn't yet
  // exist on the server (no `collab_documents` row with kind='research').
  // We wait 600ms after the editor + collab become ready so the sync
  // handshake (sync_step_1 → sync_step_2) finishes first; if the doc is
  // still empty by then, it really is a fresh room. The `seeded` marker in
  // a Y.Map prevents a peer from re-seeding once the first client lands its
  // content. (Race window between two simultaneous first-ever connects is
  // accepted as a v1 limitation — rare in practice, and the Tiptap undo
  // history makes any duplication trivially recoverable.)
  useEffect(() => {
    if (!editor || !researchCollab || seededRef.current) return;
    seededRef.current = true;
    const ydoc = researchCollab.ydoc;
    const meta = ydoc.getMap("meta");
    const t = setTimeout(async () => {
      if (meta.get("seeded")) {
        // Sync brought down existing content or a peer seeded — set word count.
        setWordCount(editor.getText().split(/\s+/).filter(Boolean).length);
        return;
      }
      if (researchCollab.xmlFragment.length > 0) {
        // Already has content via some other path (rare); mark seeded so peers don't try.
        ydoc.transact(() => meta.set("seeded", true));
        setWordCount(editor.getText().split(/\s+/).filter(Boolean).length);
        return;
      }
      try {
        const r = await fetchResearchContent(projectId);
        if (meta.get("seeded")) return; // peer beat us during the await
        ydoc.transact(() => {
          if (meta.get("seeded")) return;
          if (r.content) {
            editor.commands.setContent(r.content as object);
          }
          meta.set("seeded", true);
        });
        setWordCount(editor.getText().split(/\s+/).filter(Boolean).length);
      } catch {
        /* fall through: seeded flag not set, next mount can retry */
      }
    }, 600);
    return () => clearTimeout(t);
  }, [editor, researchCollab, projectId]);

  // Shared print/export CSS. Kept identical between the PDF (printed via
  // iframe) and the Word document so the two outputs look the same. Note
  // that `<mark>` carries an inline `style="background-color:..."` from
  // Tiptap's Highlight extension, so the colored highlight survives the
  // round-trip in the HTML. The print-color-adjust rules below are what
  // actually let the browser KEEP that background when it generates the
  // PDF — without them, Chrome/Safari strip page backgrounds at print
  // time and the highlights come out colorless.
  const exportStyles = `
    body{font-family:Georgia,serif;font-size:12pt;line-height:1.65;margin:40px;color:#111;
         -webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact;}
    h1{font-size:22pt;margin:0 0 12px;}h2{font-size:17pt;margin:16px 0 8px;}h3{font-size:14pt;margin:14px 0 6px;}
    p{margin:0 0 10px;}ul,ol{margin:0 0 10px;padding-left:24px;}
    blockquote{border-left:3px solid #ccc;margin:0 0 10px;padding-left:12px;color:#555;}
    code{font-family:monospace;background:#f4f4f4;padding:1px 4px;border-radius:3px;
         -webkit-print-color-adjust:exact;print-color-adjust:exact;}
    table{border-collapse:collapse;width:100%;margin:0 0 10px;}
    td,th{border:1px solid #ccc;padding:6px 10px;}
    mark{padding:0 2px;border-radius:2px;
         -webkit-print-color-adjust:exact;print-color-adjust:exact;color-adjust:exact;}
    u{text-decoration:underline;}
    .math-source{font-family:"SF Mono",Menlo,Consolas,monospace;background:#f4f4f4;
                 padding:1px 4px;border-radius:3px;
                 -webkit-print-color-adjust:exact;print-color-adjust:exact;}
    .math-source.math-block{display:block;padding:8px 10px;margin:8px 0;text-align:center;}
    @media print{
      body{margin:0;}
      *{-webkit-print-color-adjust:exact !important;print-color-adjust:exact !important;}
    }
  `;

  const copyMarkdown = useCallback(() => {
    if (!editor) return;
    // Convert the editor's HTML to markdown via turndown so bold/italic/
    // links/lists/tables are preserved when pasted elsewhere — getText()
    // returned plain text which was confusingly labeled "markdown".
    const md = turndown.turndown(editor.getHTML());
    navigator.clipboard.writeText(md).catch(() => {});
  }, [editor]);

  const downloadPdf = useCallback(() => {
    if (!editor) return;
    const html = stripMathToSource(editor.getHTML());
    const iframe = document.createElement("iframe");
    iframe.style.display = "none";
    document.body.appendChild(iframe);
    const doc = iframe.contentDocument!;
    doc.open();
    doc.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><style>${exportStyles}</style></head><body>${html}</body></html>`);
    doc.close();
    iframe.onload = () => {
      iframe.contentWindow!.focus();
      iframe.contentWindow!.print();
      setTimeout(() => document.body.removeChild(iframe), 1000);
    };
  }, [editor, exportStyles]);

  // Word document export. Uses the well-known "Word opens HTML as a doc"
  // trick — wrap the editor HTML in the Microsoft Office XML namespace and
  // serve with the application/msword MIME so Word, LibreOffice and Pages
  // all open it as a document with formatting (bold, italic, highlight,
  // tables, headings, lists) preserved. The downloaded file is a .doc, not
  // a real .docx — that keeps us from pulling in a 100 KB+ HTML-to-OOXML
  // library, and Word/Pages/LibreOffice all open the result with identical
  // formatting fidelity.
  //
  // Two markers are load-bearing here, both learned the hard way:
  //   - <meta name="ProgId" content="Word.Document"> is what Word actually
  //     looks for when deciding to open an HTML payload as a document
  //     rather than a web page. Without it macOS Word silently refuses.
  //   - No leading BOM. We used to prepend ﻿ for charset hinting, but
  //     several Word builds (notably macOS Word 2021+) treat a BOM in an
  //     HTML payload as a parse error and won't open the file at all. The
  //     <meta charset> below covers UTF-8 detection without the BOM.
  const downloadDocx = useCallback(() => {
    if (!editor) return;
    const html = stripMathToSource(editor.getHTML());
    const wordHtml = `<!DOCTYPE html><html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40">
<head>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<meta charset="utf-8">
<meta name="ProgId" content="Word.Document">
<meta name="Generator" content="ScholarSky Research Editor">
<meta name="Originator" content="ScholarSky Research Editor">
<title>research-notes</title>
<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View><w:Zoom>100</w:Zoom><w:DoNotOptimizeForBrowser/></w:WordDocument></xml><![endif]-->
<style>${exportStyles}</style>
</head>
<body>${html}</body>
</html>`;
    const blob = new Blob([wordHtml], { type: "application/msword" });
    downloadBlob("research-notes.doc", blob);
  }, [editor, exportStyles]);

  // Plain Markdown export via turndown. GFM plugin handles tables and
  // task lists; the custom highlight rule maps `<mark>` → `==text==`
  // (or keeps inline <mark> when a custom color is set).
  const downloadMarkdown = useCallback(() => {
    if (!editor) return;
    const md = turndown.turndown(editor.getHTML());
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    downloadBlob("research-notes.md", blob);
  }, [editor]);

  // Download dropdown.
  //
  // The menu is rendered through a portal into <body> with position: fixed
  // because every ancestor of this editor — Panel from react-resizable-panels,
  // ResearchModeWrapper, and the outer wrapper below — uses overflow: hidden.
  // A normal absolutely-positioned popover gets clipped by those, which is
  // why the user had to drag the divider open before the menu was visible.
  // Portaling skips that whole clipping chain.
  const [downloadOpen, setDownloadOpen] = useState(false);
  const [downloadMenuPos, setDownloadMenuPos] = useState<{ top: number; right: number } | null>(null);
  const downloadAnchorRef = useRef<HTMLDivElement | null>(null);
  const downloadMenuRef = useRef<HTMLDivElement | null>(null);

  const computeMenuPos = useCallback(() => {
    const a = downloadAnchorRef.current;
    if (!a) return;
    const r = a.getBoundingClientRect();
    // Anchor the menu's top-right corner to the anchor's bottom-right,
    // offset by 4px. Using viewport-relative `right` (distance from the
    // right edge of the window) keeps right-alignment stable when the
    // window narrows.
    setDownloadMenuPos({ top: r.bottom + 4, right: window.innerWidth - r.right });
  }, []);

  useEffect(() => {
    if (!downloadOpen) return;
    computeMenuPos();
    const onClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (downloadAnchorRef.current?.contains(target)) return;
      if (downloadMenuRef.current?.contains(target)) return;
      setDownloadOpen(false);
    };
    const onResize = () => computeMenuPos();
    const onScroll = () => computeMenuPos();
    document.addEventListener("mousedown", onClick);
    window.addEventListener("resize", onResize);
    // Capture so scroll events inside nested containers (the document area,
    // the surrounding panel) all retrigger position recompute.
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onClick);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [downloadOpen, computeMenuPos]);

  if (!editor) return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", alignItems: "center", justifyContent: "center", gap: 8, color: "var(--ink-4)" }}>
      <div style={{ width: 20, height: 20, border: "2px solid var(--accent)", borderTopColor: "transparent", borderRadius: "50%", animation: "spin .8s linear infinite" }} />
      <span style={{ fontSize: 12, fontFamily: "var(--font-mono)" }}>Loading editor…</span>
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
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
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Heading 1" onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()} active={editor.isActive("heading", { level: 1 })}><Heading1 size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Heading 2" onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()} active={editor.isActive("heading", { level: 2 })}><Heading2 size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Quote" onClick={() => editor.chain().focus().toggleBlockquote().run()} active={editor.isActive("blockquote")}><Quote size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="List" onClick={() => editor.chain().focus().toggleBulletList().run()} active={editor.isActive("bulletList")}><List size={14} /></ToolBtn>

        <span style={{ width: 1, height: 20, background: "var(--rule)" }} />

        {/* Inline marks */}
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Bold (⌘B)" onClick={() => editor.chain().focus().toggleBold().run()} active={editor.isActive("bold")}><Bold size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Italic (⌘I)" onClick={() => editor.chain().focus().toggleItalic().run()} active={editor.isActive("italic")}><Italic size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Underline (⌘U)" onClick={() => editor.chain().focus().toggleUnderline().run()} active={editor.isActive("underline")}><UnderlineIcon size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Code" onClick={() => editor.chain().focus().toggleCode().run()} active={editor.isActive("code")}><Code size={14} /></ToolBtn>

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
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Insert table" onClick={() => editor.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}>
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

        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Undo" onClick={() => editor.chain().focus().undo().run()}><Undo size={14} /></ToolBtn>
        <ToolBtn canEditText={canEditText} readOnlyTooltip={readOnlyTooltip} title="Redo" onClick={() => editor.chain().focus().redo().run()}><Redo size={14} /></ToolBtn>

        <div style={{ flex: 1 }} />

        <button className="btn ghost sm" onClick={copyMarkdown}><Copy size={12} /> Copy markdown</button>
        <div ref={downloadAnchorRef} style={{ display: "inline-flex" }}>
          <button
            className="btn sm"
            onClick={() => setDownloadOpen((o) => !o)}
            aria-haspopup="menu"
            aria-expanded={downloadOpen}
            style={{ display: "inline-flex", alignItems: "center", gap: 4 }}
          >
            <Download size={12} /> Download
            <span style={{ fontSize: 9, marginLeft: 2, opacity: 0.7 }}>▾</span>
          </button>
        </div>
        {downloadOpen && downloadMenuPos && typeof document !== "undefined" && createPortal(
          <div
            ref={downloadMenuRef}
            role="menu"
            style={{
              position: "fixed",
              top: downloadMenuPos.top,
              right: downloadMenuPos.right,
              minWidth: 180,
              background: "var(--paper)",
              border: "1px solid var(--rule)",
              borderRadius: 8,
              boxShadow: "var(--shadow-1)",
              padding: 4,
              zIndex: 1000,
              display: "flex",
              flexDirection: "column",
            }}
          >
            {[
              { label: "PDF", hint: ".pdf", fn: downloadPdf },
              { label: "Word document", hint: ".doc", fn: downloadDocx },
              { label: "Markdown", hint: ".md", fn: downloadMarkdown },
            ].map((opt) => (
              <button
                key={opt.label}
                role="menuitem"
                onClick={() => { setDownloadOpen(false); opt.fn(); }}
                style={{
                  appearance: "none",
                  background: "transparent",
                  border: "none",
                  textAlign: "left",
                  padding: "6px 10px",
                  borderRadius: 6,
                  cursor: "pointer",
                  fontSize: 13,
                  color: "var(--ink-2)",
                  display: "flex",
                  alignItems: "baseline",
                  justifyContent: "space-between",
                  gap: 12,
                  fontFamily: "var(--font-ui)",
                }}
                onMouseEnter={(e) => { e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 6%, transparent)"; }}
                onMouseLeave={(e) => { e.currentTarget.style.background = "transparent"; }}
              >
                <span>{opt.label}</span>
                <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-4)" }}>{opt.hint}</span>
              </button>
            ))}
          </div>,
          document.body,
        )}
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

            /* Remote-collaborator caret. The extension injects:
                 <span class="collaboration-carets__caret" style="border-color: COLOR">
                   <div class="collaboration-carets__label" style="background-color: COLOR">USER</div>
                 </span>
               Without these rules the inner <div> falls back to block layout
               and spans the full line width (the wide blue bar bug), AND it
               sits in the text flow rather than floating above it — so as the
               remote user types, the bar repositions over the just-inserted
               characters every frame, producing the flicker. */
            .collaboration-carets__caret {
              position: relative;
              margin-left: -1px;
              margin-right: -1px;
              border-left: 1px solid currentColor;
              border-right: 1px solid currentColor;
              border-color: inherit;
              word-break: normal;
              pointer-events: none;
              display: inline;
            }
            .collaboration-carets__label {
              position: absolute;
              top: -1.4em;
              left: -1px;
              padding: 1px 6px;
              border-radius: 3px 3px 3px 0;
              font-family: var(--font-mono);
              font-size: 11px;
              font-weight: 600;
              line-height: normal;
              color: #fff;
              white-space: nowrap;
              user-select: none;
              pointer-events: none;
              z-index: 10;
              /* Override the global .ed-doc * { max-width: 100% } rule —
                 with this chip living inside a zero-width caret span, 100%
                 evaluates to ~0 and clips the username text. */
              max-width: none;
              width: max-content;
            }
            /* Remote-selection highlight, painted by @tiptap/y-tiptap when
               the peer has a non-empty selection. Default opacity (raw color
               + "70" alpha hex) is too strong against our paper background. */
            .ProseMirror-yjs-selection {
              background-color: color-mix(in oklab, var(--accent) 14%, transparent);
            }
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
          <span style={{ color: researchCollab ? "var(--ok)" : "var(--ink-4)" }}>
            ● {researchCollab ? "live" : "connecting…"}
          </span>
          <span>real-time collab</span>
        </div>
      </div>
    </div>
  );
}
