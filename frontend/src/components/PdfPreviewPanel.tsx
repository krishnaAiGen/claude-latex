"use client";

import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import { ZoomIn, ZoomOut, FileCode, Copy, Check, Sparkles } from "lucide-react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { useEditorStore } from "@/store/editorStore";
import { getToken } from "@/lib/auth";
import { expandWithContext, expandWithOffsets } from "@/lib/selectionContext";

pdfjs.GlobalWorkerOptions.workerSrc = `https://unpkg.com/pdfjs-dist@${pdfjs.version}/build/pdf.worker.min.mjs`;

const BASE_WIDTH =
  typeof window !== "undefined" ? Math.min(800, window.innerWidth - 60) : 800;

// ── Text normalization & matching utilities ─────────────────────────────────

/** Normalize text for comparison: ligatures, smart quotes, dashes, whitespace */
function normalize(s: string): string {
  return s
    .replace(/ﬁ/g, "fi").replace(/ﬂ/g, "fl").replace(/ﬀ/g, "ff").replace(/ﬃ/g, "ffi").replace(/ﬄ/g, "ffl")
    .replace(/\u00AD/g, "")                              // soft hyphen
    .replace(/[\u2018\u2019\u0060\u00B4]/g, "'")         // smart single quotes
    .replace(/[\u201C\u201D]/g, '"')                     // smart double quotes
    .replace(/\u2013/g, "-").replace(/\u2014/g, "--")    // en/em dash \u2192 hyphens
    .replace(/~|\u00A0/g, " ")                           // non-breaking space
    .replace(/\[[\d,\s\u2013-]+\]/g, "")                 // citation markers [1], [2,3], [1-3]
    .replace(/-{2,}/g, "-")                              // unify dash widths: LaTeX `--`/`---` vs PDF \u2013/\u2014 all \u2192 `-`
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

/** Strip LaTeX commands to get plain text */
function stripLatex(s: string): string {
  return s
    // Unwrap formatting commands: \textbf{content} → content
    .replace(/\\(?:textbf|textit|emph|underline|texttt|textrm|textsf|textsc|mbox|hbox|caption|title)\{([^}]*)\}/g, "$1")
    // Unwrap section commands: \section{title} → title (keep the text)
    .replace(/\\(?:section|subsection|subsubsection|paragraph|subparagraph|chapter|part)\*?\{([^}]*)\}/g, "$1")
    // Remove \cite{...}, \ref{...}, \label{...}
    .replace(/\\(?:cite|ref|eqref|label|pageref|autoref|cref)\{[^}]*\}/g, "")
    // Remove remaining commands but keep their argument text
    .replace(/\\[a-zA-Z]+\{([^}]*)\}/g, "$1")
    // Remove standalone commands
    .replace(/\\[a-zA-Z]+/g, " ")
    // Remove braces, dollar signs, backslashes, tildes
    .replace(/[{}~$\\]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** A located source span: the line, and (when pinned to a word) the 1-based column
 *  and length so the editor can SELECT the exact word(s), not just the line. */
interface SourceSpan {
  line: number;
  col: number | null;   // 1-based column of the word start (null = line-level only)
  length: number;       // length of the matched word/phrase in chars (0 = line-level)
  word: string;         // first/longest matched word — drift-safe fallback for the editor
}

/** Case-insensitively find `needle` in the ORIGINAL source lines [lo..hi] (1-based).
 *  Returns the first hit's line + 1-based column + length. Searching the original
 *  (not stripped) line keeps the offset exact, and still works for command-wrapped
 *  words because the content text lives inside the braces (\textbf{word} contains
 *  "word"). */
function locateInLines(
  lines: string[], lo: number, hi: number, needle: string,
): { line: number; col: number; length: number } | null {
  const n = needle.toLowerCase();
  if (!n) return null;
  for (let i = lo; i <= hi; i++) {
    const idx = lines[i - 1]?.toLowerCase().indexOf(n) ?? -1;
    if (idx >= 0) return { line: i, col: idx + 1, length: needle.length };
  }
  return null;
}

/**
 * Two-phase "go to source": find the REGION via the ±5-word sentence context, then
 * pinpoint the clicked WORD(s) inside that region for a precise selection.
 *
 * Phase A reuses the tolerant sentence cascade (most-unique → least) to land on the
 * right paragraph even when the clicked word repeats elsewhere. Phase B then locates
 * the actual word within a few lines of that region in the ORIGINAL source.
 */
function findSourceSpan(selectedText: string, sentence: string, source: string): SourceSpan | null {
  const lines = source.split("\n");
  const strippedLines = lines.map((l) => normalize(stripLatex(l)));

  // Build a full stripped source for cross-line matching + offset → line map.
  const offsets: number[] = [];
  let fullText = "";
  for (let i = 0; i < strippedLines.length; i++) {
    offsets.push(fullText.length);
    fullText += strippedLines[i] + " ";
  }
  const offsetToLine = (offset: number): number => {
    for (let i = offsets.length - 1; i >= 0; i--) {
      if (offset >= offsets[i]) return i + 1;
    }
    return 1;
  };

  // ── Phase A: find the region line ──────────────────────────────────────────
  let regionLine: number | null = null;
  const normSentence = normalize(sentence);
  if (normSentence.length >= 10) {
    const idx = fullText.indexOf(normSentence);
    if (idx >= 0) regionLine = offsetToLine(idx);
  }
  if (regionLine == null) {
    const sentenceWords = normSentence.split(" ");
    for (let drop = 1; drop < Math.min(5, sentenceWords.length - 3); drop++) {
      const shorter = sentenceWords.slice(drop, sentenceWords.length - drop).join(" ");
      if (shorter.length < 8) break;
      const idx = fullText.indexOf(shorter);
      if (idx >= 0) { regionLine = offsetToLine(idx); break; }
    }
  }
  const normSelected = normalize(selectedText);
  if (regionLine == null && normSelected.length >= 3) {
    const idx = fullText.indexOf(normSelected);
    if (idx >= 0) regionLine = offsetToLine(idx);
  }
  if (regionLine == null) {
    for (const word of normSelected.split(" ").filter((w) => w.length > 5)) {
      const idx = fullText.indexOf(word);
      if (idx >= 0) { regionLine = offsetToLine(idx); break; }
    }
  }
  if (regionLine == null) return null;

  // ── Phase B: pinpoint the clicked word(s) inside the region ─────────────────
  const phrase = selectedText.trim();
  const firstWord = phrase.split(/\s+/)[0] || phrase;
  const lo = Math.max(1, regionLine - 1);
  const hi = Math.min(lines.length, regionLine + 3);  // sentence can span lines

  // B1: the exact clicked phrase.
  const exact = locateInLines(lines, lo, hi, phrase);
  if (exact) return { ...exact, word: firstWord };

  // B2: the longest word of the phrase (handles a \cmd{} between words, punctuation,
  // or whitespace that differs between the PDF text layer and the source).
  const longWord = phrase
    .split(/\s+/)
    .map((w) => w.replace(/^[^\w\\]+|[^\w]+$/g, ""))  // strip surrounding punctuation
    .filter((w) => w.length > 3)
    .sort((a, b) => b.length - a.length)[0];
  if (longWord) {
    const wordSpan = locateInLines(lines, lo, hi, longWord);
    if (wordSpan) return { ...wordSpan, word: longWord };
  }

  // B3: fall back to line-level (today's behavior).
  return { line: regionLine, col: null, length: 0, word: firstWord };
}

/** Flat character offset of (node, offset) within `root`'s concatenated text — the
 *  same indexing as `root.textContent` — by walking text nodes in document order.
 *  Lets us anchor context to the ACTUAL clicked occurrence rather than the first
 *  substring match (critical when the clicked word repeats on the page). */
function flatOffset(root: Node, node: Node, offset: number): number {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let acc = 0;
  let n: Node | null;
  while ((n = walker.nextNode())) {
    if (n === node) return acc + offset;
    acc += (n.nodeValue ?? "").length;
  }
  return -1;
}

/** Read the clicked word + its ±5-word sentence context (and a wider ±50-word
 *  window for AI) from the current PDF text-layer selection. Returns null when
 *  there's no usable selection (e.g. a click on whitespace). */
function captureSelectionContext(): { text: string; sentence: string; context: string } | null {
  const selection = window.getSelection();
  const text = selection?.toString().trim();
  if (!text || text.length < 2 || !selection || selection.rangeCount === 0) return null;

  const range = selection.getRangeAt(0);
  const sc: Node = range.startContainer;
  const textLayerDiv = (sc instanceof HTMLElement
    ? sc.closest(".react-pdf__Page__textContent")
    : sc.parentElement?.closest(".react-pdf__Page__textContent")) ?? null;
  if (!textLayerDiv) return null;
  const pageText = textLayerDiv.textContent ?? "";

  // Anchor the context window to the EXACT clicked occurrence (offset-based), not
  // the first substring match — otherwise clicking the 2nd/3rd "attention" builds
  // context around the 1st and the lookup degrades to Ctrl+F.
  const from = flatOffset(textLayerDiv, range.startContainer, range.startOffset);
  const to = flatOffset(textLayerDiv, range.endContainer, range.endOffset);
  if (from >= 0 && to > from) {
    return {
      text,
      sentence: expandWithOffsets(pageText, from, to, 5),
      context: expandWithOffsets(pageText, from, to, 50),
    };
  }

  // Fallback (offset couldn't be resolved): first-match expansion.
  return {
    text,
    sentence: expandWithContext(text, pageText, 5),
    context: expandWithContext(text, pageText, 50),
  };
}

/** Locate `text` (using its ±5-word `sentence` context) in the active LaTeX source
 *  and tell the editor to reveal + select the exact word(s). */
function revealSourceFromSelection(text: string, sentence: string): void {
  const source = useEditorStore.getState().latexContent;
  const span = findSourceSpan(text, sentence, source);
  if (!span) return;
  window.dispatchEvent(new CustomEvent("reveal-comment-line", {
    // col/length present → editor selects the exact word(s); absent → line-level.
    detail: { line: span.line, col: span.col, length: span.length, word: span.word },
  }));
}

export default function PdfPreviewPanel() {
  const { pdfUrl, pdfTimestamp, compilationStatus, myRole, setPdfUrl } = useEditorStore();
  const [numPages, setNumPages] = useState(0);
  const [zoom, setZoom] = useState(1.0);
  const [renderZoom, setRenderZoom] = useState(1.0);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pageSizes = useRef<Record<number, { width: number; height: number }>>({});
  const containerRef = useRef<HTMLDivElement>(null);

  // Context menu state
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number; text: string; sentence: string; context: string } | null>(null);
  const [copied, setCopied] = useState(false);

  // Build the file descriptor react-pdf consumes. Audit C4: the JWT used to
  // live in the URL query string (?token=…); it now travels in the request
  // header so it can't leak via browser history, Referer, or proxy access logs.
  // react-pdf re-fetches whenever this object identity changes — useMemo keeps
  // it stable across renders as long as pdfUrl / pdfTimestamp don't move.
  const pdfFile = useMemo(() => {
    if (!pdfUrl) return null;
    const token = getToken();
    // Cache-bust with `t=<ts>`. The backend's pdf_url may already carry a
    // query string (e.g. `?file_path=chapters/intro.tex` for non-main
    // targets), so pick `&` vs `?` based on what's already there —
    // otherwise we ship `?file_path=…?t=…` and the server parses
    // file_path as the whole literal "…?t=…", failing the `.endswith(".tex")`
    // check and silently falling back to main.pdf.
    const sep = pdfUrl.includes("?") ? "&" : "?";
    return {
      url: `${pdfUrl}${sep}t=${pdfTimestamp}`,
      httpHeaders: token ? { Authorization: `Bearer ${token}` } : {},
    };
  }, [pdfUrl, pdfTimestamp]);

  const handleWheel = useCallback((e: WheelEvent) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      setZoom((prev) => {
        const next = Math.min(3, Math.max(0.5, prev - e.deltaY * 0.005));
        if (debounceRef.current) clearTimeout(debounceRef.current);
        debounceRef.current = setTimeout(() => setRenderZoom(next), 250);
        return next;
      });
    }
  }, []);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    el.addEventListener("wheel", handleWheel, { passive: false });
    return () => el.removeEventListener("wheel", handleWheel);
  }, [handleWheel]);

  // Close context menu on click anywhere
  useEffect(() => {
    if (!ctxMenu) return;
    const close = () => setCtxMenu(null);
    window.addEventListener("click", close);
    window.addEventListener("scroll", close, true);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("scroll", close, true);
    };
  }, [ctxMenu]);

  const handlePageLoadSuccess = useCallback((page: { pageNumber: number; getViewport: (opts: { scale: number }) => { width: number; height: number } }) => {
    const vp = page.getViewport({ scale: 1 });
    pageSizes.current[page.pageNumber] = { width: vp.width, height: vp.height };
  }, []);

  // Right-click handler: show context menu if text is selected
  const handleContextMenu = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const cap = captureSelectionContext();
    if (!cap) return;
    e.preventDefault();
    setCtxMenu({ x: e.clientX, y: e.clientY, ...cap });
  }, []);

  // Overleaf-style: double-click a word in the PDF to jump straight to it in the
  // source. The browser selects the word on double-click, so we read it (with its
  // ±5-word context for disambiguation) and reveal it — no menu needed.
  const handleDoubleClick = useCallback(() => {
    const cap = captureSelectionContext();
    if (cap) revealSourceFromSelection(cap.text, cap.sentence);
  }, []);

  // "Go to source" action (context-menu fallback)
  const goToSource = useCallback(() => {
    if (!ctxMenu) return;
    revealSourceFromSelection(ctxMenu.text, ctxMenu.sentence);
    setCtxMenu(null);
  }, [ctxMenu]);

  // "Ask with AI" action — mirrors the .tex editor's Ask AI (SelectionToolbar):
  // stash the selection in the store and focus the chat input. The PDF has no
  // source line range, so pass null — useChat falls back to {0,0}.
  const askWithAI = useCallback(() => {
    if (!ctxMenu) return;
    useEditorStore.getState().setSelectedText(ctxMenu.text, null, ctxMenu.context);
    window.dispatchEvent(new CustomEvent("focus-chat", { detail: { text: ctxMenu.text } }));
    setCtxMenu(null);
  }, [ctxMenu]);

  // "Copy text" action
  const copyText = useCallback(() => {
    if (!ctxMenu) return;
    navigator.clipboard.writeText(ctxMenu.text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
    setCtxMenu(null);
  }, [ctxMenu]);

  const zoomBy = useCallback((delta: number) => {
    const next = +(Math.min(3, Math.max(0.5, zoom + delta)).toFixed(2));
    setZoom(next);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    setRenderZoom(next);
  }, [zoom]);

  const cssScale = zoom / renderZoom;

  return (
    <div className="h-full flex flex-col">
      {/* Header */}
      <div
        className="flex items-center justify-between px-3 py-1 text-xs border-b"
        style={{
          backgroundColor: "var(--bg-3)",
          borderColor: "var(--rule)",
          color: "var(--ink-3)",
        }}
      >
        <span>PDF Preview</span>
        <div className="flex items-center gap-2">
          {numPages > 0 && (
            <span style={{ color: "var(--ink-4)" }}>
              {numPages} page{numPages !== 1 ? "s" : ""}
            </span>
          )}
          <div className="flex items-center gap-1">
            <button
              className="btn icon ghost sm"
              onClick={() => zoomBy(-0.25)}
              title="Zoom out"
              style={{ color: "var(--ink-3)" }}
            >
              <ZoomOut size={13} />
            </button>
            <span style={{ color: "var(--ink-3)", minWidth: 36, textAlign: "center" }}>
              {Math.round(zoom * 100)}%
            </span>
            <button
              className="btn icon ghost sm"
              onClick={() => zoomBy(0.25)}
              title="Zoom in"
              style={{ color: "var(--ink-3)" }}
            >
              <ZoomIn size={13} />
            </button>
          </div>
        </div>
      </div>

      {/* PDF Content */}
      <div
        ref={containerRef}
        className="flex-1 overflow-auto"
        style={{ backgroundColor: "#525659", position: "relative" }}
        onContextMenu={handleContextMenu}
        onDoubleClick={handleDoubleClick}
      >
        {compilationStatus === "compiling" && (
          <div className="flex items-center justify-center h-full">
            <div className="text-center">
              <div
                className="animate-spin w-8 h-8 border-2 rounded-full mx-auto mb-2"
                style={{
                  borderColor: "var(--rule)",
                  borderTopColor: "var(--accent)",
                }}
              />
              <p className="text-sm" style={{ color: "var(--ink-3)" }}>
                Compiling...
              </p>
            </div>
          </div>
        )}

        {!pdfFile && compilationStatus !== "compiling" && (
          <div className="flex items-center justify-center h-full">
            <p className="text-sm text-center" style={{ color: "var(--ink-3)" }}>
              {myRole === "commenter" || myRole === "viewer"
                ? "No compiled PDF yet — waiting for the owner to compile."
                : "Click “Compile” to generate PDF"}
            </p>
          </div>
        )}

        {pdfFile && compilationStatus !== "compiling" && (
          <Document
            file={pdfFile}
            onLoadSuccess={({ numPages: n }) => setNumPages(n)}
            onLoadError={() => setPdfUrl(null)}
            className="flex flex-col items-center py-4 gap-4"
          >
            {Array.from({ length: numPages }, (_, i) => i + 1).map((pageNumber) => (
              <div
                key={pageNumber}
                style={{
                  cursor: "text",
                  lineHeight: 0,
                  transform: cssScale !== 1 ? `scale(${cssScale})` : undefined,
                  transformOrigin: "top center",
                }}
              >
                <Page
                  pageNumber={pageNumber}
                  onLoadSuccess={handlePageLoadSuccess}
                  width={BASE_WIDTH * renderZoom}
                  renderTextLayer
                  renderAnnotationLayer
                />
              </div>
            ))}
          </Document>
        )}

        {/* Custom context menu */}
        {ctxMenu && (
          <div
            style={{
              position: "fixed",
              left: ctxMenu.x,
              top: ctxMenu.y,
              zIndex: 1000,
              background: "var(--bg)",
              border: "1px solid var(--rule)",
              borderRadius: 8,
              boxShadow: "0 4px 16px rgba(0,0,0,.18)",
              padding: 4,
              minWidth: 160,
            }}
          >
            <button
              onClick={askWithAI}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                width: "100%",
                padding: "7px 12px",
                fontSize: 13,
                color: "var(--ink)",
                background: "transparent",
                border: "none",
                borderRadius: 6,
                cursor: "pointer",
                textAlign: "left",
              }}
              onMouseEnter={e => { e.currentTarget.style.background = "var(--bg-2)"; }}
              onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
            >
              <Sparkles size={14} style={{ color: "var(--accent)", flexShrink: 0 }} />
              Ask with AI
            </button>
            <button
              onClick={goToSource}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                width: "100%",
                padding: "7px 12px",
                fontSize: 13,
                color: "var(--ink)",
                background: "transparent",
                border: "none",
                borderRadius: 6,
                cursor: "pointer",
                textAlign: "left",
              }}
              onMouseEnter={e => { e.currentTarget.style.background = "var(--bg-2)"; }}
              onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
            >
              <FileCode size={14} style={{ color: "var(--accent)", flexShrink: 0 }} />
              Go to source
            </button>
            <button
              onClick={copyText}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                width: "100%",
                padding: "7px 12px",
                fontSize: 13,
                color: "var(--ink)",
                background: "transparent",
                border: "none",
                borderRadius: 6,
                cursor: "pointer",
                textAlign: "left",
              }}
              onMouseEnter={e => { e.currentTarget.style.background = "var(--bg-2)"; }}
              onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
            >
              {copied ? <Check size={14} style={{ color: "var(--ok)", flexShrink: 0 }} /> : <Copy size={14} style={{ color: "var(--ink-3)", flexShrink: 0 }} />}
              {copied ? "Copied!" : "Copy text"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
