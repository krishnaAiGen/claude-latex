"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { createPortal } from "react-dom";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut, Download, Loader2, StickyNote, Sparkles } from "lucide-react";

pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

export interface HighlightTarget { quote: string; page: number; }

interface Props {
  url: string;
  token: string;
  title?: string;
  highlightTarget?: HighlightTarget | null;
  onTextSelect?: (quote: string, page: number) => void;
  onAskWithAI?: (quote: string, page: number) => void;
}

export default function PaperPdfViewer({ url, token, title, highlightTarget, onTextSelect, onAskWithAI }: Props) {
  const [numPages, setNumPages] = useState(0);
  const [page, setPage] = useState(1);
  const [scale, setScale] = useState(1.0);
  const [pageWidth, setPageWidth] = useState(640);
  const [pdfBlob, setPdfBlob] = useState<Blob | null>(null);
  const [selectionPopup, setSelectionPopup] = useState<{ x: number; y: number; text: string } | null>(null);
  const [highlightPending, setHighlightPending] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const pageRef = useRef(page);
  const lastSelectionRef = useRef<{ text: string } | null>(null);
  pageRef.current = page;

  // Fetch PDF blob with auth header
  useEffect(() => {
    setPdfBlob(null);
    setPage(1);
    setNumPages(0);
    fetch(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
      .then((r) => { if (!r.ok) throw new Error("fetch failed"); return r.blob(); })
      .then(setPdfBlob)
      .catch(() => {});
  }, [url, token]);

  // Measure container width
  useEffect(() => {
    const measure = () => {
      if (containerRef.current) setPageWidth(containerRef.current.clientWidth - 2);
    };
    measure();
    const ro = new ResizeObserver(measure);
    if (containerRef.current) ro.observe(containerRef.current);
    return () => ro.disconnect();
  }, []);

  // Navigate to page + queue highlight when highlightTarget changes
  useEffect(() => {
    if (!highlightTarget) return;
    setHighlightPending(highlightTarget.quote);
    if (page !== highlightTarget.page) setPage(highlightTarget.page);
    // If already on the right page, trigger highlight after short delay for render
    else setTimeout(() => doHighlight(highlightTarget.quote), 80);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightTarget]);

  // Dismiss selection popup on outside click
  useEffect(() => {
    const handler = () => setSelectionPopup(null);
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const doHighlight = useCallback((quote: string) => {
    const textLayer = containerRef.current?.querySelector(".react-pdf__Page__textContent");
    if (!textLayer || !quote) return;

    const walker = document.createTreeWalker(textLayer, NodeFilter.SHOW_TEXT);
    const nodes: Text[] = [];
    let n: Node | null;
    while ((n = walker.nextNode())) nodes.push(n as Text);

    const full = nodes.map((nd) => nd.textContent ?? "").join("");
    const idx = full.indexOf(quote);
    if (idx === -1) return;

    let charCount = 0;
    let startNode: Text | null = null, endNode: Text | null = null;
    let startOffset = 0, endOffset = 0;

    for (const nd of nodes) {
      const len = nd.textContent?.length ?? 0;
      if (!startNode && charCount + len > idx) {
        startNode = nd; startOffset = idx - charCount;
      }
      if (startNode && charCount + len >= idx + quote.length) {
        endNode = nd; endOffset = idx + quote.length - charCount;
        break;
      }
      charCount += len;
    }

    if (startNode && endNode) {
      const range = document.createRange();
      range.setStart(startNode, startOffset);
      range.setEnd(endNode, endOffset);
      window.getSelection()?.removeAllRanges();
      window.getSelection()?.addRange(range);

      // Scroll selection into view
      const rect = range.getBoundingClientRect();
      const scrollable = containerRef.current?.closest("[style*='overflow: auto']") ??
                         containerRef.current?.parentElement?.parentElement;
      if (scrollable) {
        const parentRect = scrollable.getBoundingClientRect();
        scrollable.scrollBy({ top: rect.top - parentRect.top - 120, behavior: "smooth" });
      }
    }
  }, []);

  const handleRenderSuccess = useCallback(() => {
    if (highlightPending) {
      setTimeout(() => {
        doHighlight(highlightPending);
        setHighlightPending(null);
      }, 50);
    }
  }, [highlightPending, doHighlight]);

  // Capture selection on mouseup (before Chrome can clear it on right-click)
  const handleMouseUp = useCallback(() => {
    const sel = window.getSelection();
    const text = sel?.toString().trim() ?? "";
    lastSelectionRef.current = text.length >= 4 ? { text } : null;
  }, []);

  const handleContextMenu = useCallback((e: React.MouseEvent) => {
    const saved = lastSelectionRef.current;
    if (!saved) return; // nothing selected — show browser default menu
    e.preventDefault();
    setSelectionPopup({ x: e.clientX, y: e.clientY, text: saved.text });
  }, []);

  const handleMakeNote = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    if (!selectionPopup || !onTextSelect) return;
    onTextSelect(selectionPopup.text, pageRef.current);
    setSelectionPopup(null);
    window.getSelection()?.removeAllRanges();
  }, [selectionPopup, onTextSelect]);

  const handleAskWithAI = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    if (!selectionPopup || !onAskWithAI) return;
    onAskWithAI(selectionPopup.text, pageRef.current);
    setSelectionPopup(null);
    window.getSelection()?.removeAllRanges();
  }, [selectionPopup, onAskWithAI]);

  const scaledWidth = Math.floor(pageWidth * scale);

  return (
    <div style={{ marginTop: 20 }}>
      {/* Selection popup — portalled to body to escape overflow:hidden ancestors */}
      {selectionPopup && typeof document !== "undefined" && createPortal(
        <div
          onMouseDown={(e) => e.stopPropagation()}
          style={{
            position: "fixed",
            left: selectionPopup.x,
            top: selectionPopup.y - 48,
            zIndex: 99999,
            background: "var(--ink)",
            borderRadius: 8,
            display: "flex",
            alignItems: "stretch",
            boxShadow: "var(--shadow-2)",
            overflow: "hidden",
            pointerEvents: "all",
          }}
        >
          <button
            onClick={handleMakeNote}
            style={{
              appearance: "none", border: "none", background: "transparent",
              color: "var(--bg)", padding: "6px 11px", fontSize: 11.5,
              fontFamily: "var(--font-ui)", fontWeight: 600, cursor: "pointer",
              display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap",
            }}
          >
            <StickyNote size={12} />
            Make note
          </button>
          {onAskWithAI && (
            <>
              <span style={{ width: 1, background: "color-mix(in oklab, var(--bg) 20%, transparent)", flexShrink: 0 }} />
              <button
                onClick={handleAskWithAI}
                style={{
                  appearance: "none", border: "none", background: "transparent",
                  color: "oklch(80% 0.15 280)", padding: "6px 11px", fontSize: 11.5,
                  fontFamily: "var(--font-ui)", fontWeight: 600, cursor: "pointer",
                  display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap",
                }}
              >
                <Sparkles size={12} />
                Ask with AI
              </button>
            </>
          )}
        </div>,
        document.body
      )}

      {/* Navigation bar */}
      <div style={{
        position: "sticky", top: 0, zIndex: 4, marginBottom: 14,
        background: "var(--paper)", border: "1px solid var(--rule)",
        borderRadius: 9, padding: "7px 12px",
        display: "flex", alignItems: "center", gap: 6,
        boxShadow: "var(--shadow-1)",
      }}>
        <button onClick={() => setPage((p) => Math.max(1, p - 1))} disabled={page <= 1} className="btn ghost sm icon" title="Previous page">
          <ChevronLeft size={13} />
        </button>
        <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)", minWidth: 76, textAlign: "center" }}>
          {numPages ? `${page} / ${numPages}` : "loading…"}
        </span>
        <button onClick={() => setPage((p) => Math.min(numPages, p + 1))} disabled={page >= numPages} className="btn ghost sm icon" title="Next page">
          <ChevronRight size={13} />
        </button>
        <span style={{ flex: 1 }} />
        <button onClick={() => setScale((s) => Math.max(0.5, +(s - 0.25).toFixed(2)))} className="btn ghost sm icon" title="Zoom out" disabled={scale <= 0.5}>
          <ZoomOut size={13} />
        </button>
        <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)", minWidth: 38, textAlign: "center" }}>
          {Math.round(scale * 100)}%
        </span>
        <button onClick={() => setScale((s) => Math.min(2.5, +(s + 0.25).toFixed(2)))} className="btn ghost sm icon" title="Zoom in" disabled={scale >= 2.5}>
          <ZoomIn size={13} />
        </button>
        <span style={{ width: 1, height: 16, background: "var(--rule)", margin: "0 2px" }} />
        <a href={url} download={title ? `${title}.pdf` : "paper.pdf"} className="btn ghost sm icon" title="Download PDF">
          <Download size={13} />
        </a>
      </div>

      {/* PDF page — mouseup captures selection, right-click shows popup */}
      <div
        ref={containerRef}
        onMouseUp={handleMouseUp}
        onContextMenu={handleContextMenu}
        style={{
          background: "var(--paper)",
          border: "1px solid var(--rule)",
          borderRadius: 10,
          boxShadow: "var(--shadow-1)",
          overflow: "hidden",
          display: "flex",
          justifyContent: "center",
          minHeight: 200,
          userSelect: "text",
        }}
      >
        {!pdfBlob ? <PageSkeleton /> : (
          <Document
            file={pdfBlob}
            onLoadSuccess={({ numPages: n }) => { setNumPages(n); }}
            loading={<PageSkeleton />}
            error={<ErrorState />}
          >
            <Page
              pageNumber={page}
              width={scaledWidth}
              renderTextLayer
              renderAnnotationLayer
              loading={<PageSkeleton />}
              onRenderSuccess={handleRenderSuccess}
            />
          </Document>
        )}
      </div>

      {numPages > 0 && (
        <div style={{ marginTop: 8, textAlign: "center", fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          Select text · right-click to make a note or ask AI · {numPages} pages
        </div>
      )}
    </div>
  );
}

function PageSkeleton() {
  return (
    <div style={{ padding: "60px 0", display: "flex", flexDirection: "column", alignItems: "center", gap: 10, color: "var(--ink-4)" }}>
      <Loader2 size={20} style={{ animation: "spin .8s linear infinite" }} />
      <span style={{ fontSize: 12, fontFamily: "var(--font-mono)" }}>Loading page…</span>
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}

function ErrorState() {
  return (
    <div style={{ padding: "40px 20px", textAlign: "center", color: "var(--err)", fontSize: 13 }}>
      Failed to load PDF. The link may have expired — try refreshing the page.
    </div>
  );
}
