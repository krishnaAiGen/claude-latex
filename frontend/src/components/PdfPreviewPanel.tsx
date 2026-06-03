"use client";

import { useState, useRef, useCallback, useEffect, useMemo } from "react";
import { ZoomIn, ZoomOut, FileCode, Copy, Check, Sparkles } from "lucide-react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { useEditorStore } from "@/store/editorStore";
import { getToken } from "@/lib/auth";
import { expandWithContext } from "@/lib/selectionContext";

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
    .replace(/\u2013/g, "-").replace(/\u2014/g, "--")    // en/em dash
    .replace(/~|\u00A0/g, " ")                           // non-breaking space
    .replace(/\[[\d,\s\u2013-]+\]/g, "")                 // citation markers [1], [2,3], [1-3]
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

/** Find the best matching source line using sentence context */
function findSourceLine(selectedText: string, sentence: string, source: string): number | null {
  const lines = source.split("\n");
  const strippedLines = lines.map((l) => normalize(stripLatex(l)));

  // Build a full stripped source for cross-line matching
  // Track character offset → line number mapping
  const offsets: number[] = []; // offsets[i] = start char offset of strippedLines[i] in fullText
  let fullText = "";
  for (let i = 0; i < strippedLines.length; i++) {
    offsets.push(fullText.length);
    fullText += strippedLines[i] + " ";
  }

  // Helper: find which line a character offset falls in
  const offsetToLine = (offset: number): number => {
    for (let i = offsets.length - 1; i >= 0; i--) {
      if (offset >= offsets[i]) return i + 1;
    }
    return 1;
  };

  // Strategy 1: Search the full sentence (most unique, best match)
  const normSentence = normalize(sentence);
  if (normSentence.length >= 10) {
    const idx = fullText.indexOf(normSentence);
    if (idx >= 0) return offsetToLine(idx);
  }

  // Strategy 2: Progressively shorten the sentence (remove words from edges)
  const sentenceWords = normSentence.split(" ");
  for (let drop = 1; drop < Math.min(5, sentenceWords.length - 3); drop++) {
    const shorter = sentenceWords.slice(drop, sentenceWords.length - drop).join(" ");
    if (shorter.length < 8) break;
    const idx = fullText.indexOf(shorter);
    if (idx >= 0) return offsetToLine(idx);
  }

  // Strategy 3: Search just the selected text (fallback)
  const normSelected = normalize(selectedText);
  if (normSelected.length >= 3) {
    const idx = fullText.indexOf(normSelected);
    if (idx >= 0) return offsetToLine(idx);
  }

  // Strategy 4: Try individual long words from selection
  const words = normSelected.split(" ").filter((w) => w.length > 5);
  for (const word of words) {
    const idx = fullText.indexOf(word);
    if (idx >= 0) return offsetToLine(idx);
  }

  return null;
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
    const selection = window.getSelection();
    const text = selection?.toString().trim();
    if (!text || text.length < 2) return;

    e.preventDefault();

    // Grab surrounding page text for context
    const anchorNode = selection?.anchorNode;
    const textLayerDiv = anchorNode instanceof HTMLElement
      ? anchorNode.closest(".react-pdf__Page__textContent")
      : anchorNode?.parentElement?.closest(".react-pdf__Page__textContent");
    const pageText = textLayerDiv?.textContent ?? "";
    const sentence = expandWithContext(text, pageText, 5);
    // Wider window (±50 words) sent to the AI as surrounding context.
    const context = expandWithContext(text, pageText, 50);

    setCtxMenu({ x: e.clientX, y: e.clientY, text, sentence, context });
  }, []);

  // "Go to source" action
  const goToSource = useCallback(() => {
    if (!ctxMenu) return;
    const source = useEditorStore.getState().latexContent;
    const line = findSourceLine(ctxMenu.text, ctxMenu.sentence, source);
    if (line) {
      window.dispatchEvent(new CustomEvent("reveal-comment-line", {
        detail: { line, word: ctxMenu.text.split(" ")[0] },
      }));
    }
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
