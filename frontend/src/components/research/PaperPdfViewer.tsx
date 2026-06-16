"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { createPortal } from "react-dom";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { ChevronLeft, ChevronRight, ChevronDown, ZoomIn, ZoomOut, Download, Loader2, StickyNote, Sparkles, Highlighter } from "lucide-react";

pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

export interface HighlightTarget { quote: string; page: number; }
export interface PdfHighlight { id: string; quote: string; page: number; color: string; }

const MIN_SCALE = 0.5;
const MAX_SCALE = 4;

interface Props {
  url: string;
  token: string;
  title?: string;
  highlightTarget?: HighlightTarget | null;
  highlights?: PdfHighlight[];
  colors?: { id: string; color: string; label: string }[];
  canHighlight?: boolean;
  hasHighlights?: boolean;
  onTextSelect?: (quote: string, page: number) => void;
  onAskWithAI?: (quote: string, page: number, anchor?: { x: number; y: number }) => void;
  onHighlight?: (quote: string, page: number, colorId: string) => void;
  onRemoveHighlight?: (id: string) => void;
  onDownloadHighlighted?: () => Promise<void>;
}

type Rect = { page: number; left: number; top: number; width: number; height: number };
type OverlayRect = Rect & { color: string; id: string };

const dlMenuItemStyle: React.CSSProperties = {
  appearance: "none", border: "none", background: "transparent", width: "100%",
  padding: "8px 12px", fontSize: 12, fontFamily: "var(--font-ui)", fontWeight: 600,
  color: "var(--ink)", cursor: "pointer", display: "flex", alignItems: "center", gap: 7,
  whiteSpace: "nowrap", textAlign: "left",
};

// Save a Blob to disk via a temporary object-URL anchor.
function triggerBlobDownload(blob: Blob, filename: string) {
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
}

// Locate a quote within a rendered react-pdf text layer and return a DOM Range
// spanning it (or null). The text layer joins many <span>s with NO separator
// while a selection/quote carries the whitespace at word/line boundaries, so we
// match on the whitespace-STRIPPED text of both sides and map the hit back to
// original character offsets via `map` (normalized index → original index).
function buildTextNodeRange(textLayer: Element, quote: string): Range | null {
  const walker = document.createTreeWalker(textLayer, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  let n: Node | null;
  while ((n = walker.nextNode())) nodes.push(n as Text);

  const full = nodes.map((nd) => nd.textContent ?? "").join("");

  let norm = "";
  const map: number[] = [];
  for (let i = 0; i < full.length; i++) {
    if (!/\s/.test(full[i])) { norm += full[i]; map.push(i); }
  }
  const normQuote = quote.replace(/\s+/g, "");
  if (!normQuote) return null;

  let nIdx = norm.indexOf(normQuote);
  if (nIdx === -1) nIdx = norm.toLowerCase().indexOf(normQuote.toLowerCase());
  if (nIdx === -1) return null;

  const idx = map[nIdx];
  const endIdx = map[nIdx + normQuote.length - 1] + 1; // exclusive original end

  let charCount = 0;
  let startNode: Text | null = null, endNode: Text | null = null;
  let startOffset = 0, endOffset = 0;
  for (const nd of nodes) {
    const len = nd.textContent?.length ?? 0;
    if (!startNode && charCount + len > idx) { startNode = nd; startOffset = idx - charCount; }
    if (startNode && charCount + len >= endIdx) { endNode = nd; endOffset = endIdx - charCount; break; }
    charCount += len;
  }
  if (!startNode || !endNode) return null;
  const range = document.createRange();
  range.setStart(startNode, startOffset);
  range.setEnd(endNode, endOffset);
  return range;
}

export default function PaperPdfViewer({ url, token, title, highlightTarget, highlights = [], colors = [], canHighlight = false, hasHighlights = false, onTextSelect, onAskWithAI, onHighlight, onRemoveHighlight, onDownloadHighlighted }: Props) {
  const [numPages, setNumPages] = useState(0);
  const [page, setPage] = useState(1); // current page in view (driven by scroll)
  const [scale, setScale] = useState(1.0);
  const [pageWidth, setPageWidth] = useState(640);
  const [pdfBlob, setPdfBlob] = useState<Blob | null>(null);
  const [selectionPopup, setSelectionPopup] = useState<{ x: number; y: number; text: string } | null>(null);
  const [removePopup, setRemovePopup] = useState<{ x: number; y: number; id: string } | null>(null);
  const [downloadMenuOpen, setDownloadMenuOpen] = useState(false);
  const [downloadingHl, setDownloadingHl] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [overlayRects, setOverlayRects] = useState<OverlayRect[]>([]);
  // Transient highlight painted when jumping to a note's source text.
  const [flashRects, setFlashRects] = useState<Rect[]>([]);
  const containerRef = useRef<HTMLDivElement>(null);
  const downloadWrapRef = useRef<HTMLDivElement>(null);
  const pageEls = useRef<Map<number, HTMLDivElement>>(new Map());
  const scaleRef = useRef(scale);
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const overlayTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSelectionRef = useRef<{ text: string } | null>(null);
  const selectionPageRef = useRef(1); // page the current selection lives on
  scaleRef.current = scale;

  // Fetch PDF blob with auth header
  useEffect(() => {
    setPdfBlob(null);
    setPage(1);
    setNumPages(0);
    pageEls.current.clear();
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

  const scaledWidth = Math.floor(pageWidth * scale);

  const goToPage = useCallback((p: number) => {
    const el = pageEls.current.get(p);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  // Paint persistent highlight overlays. Each highlight's quote is located in its
  // page's text layer and its client rects (one per visual line) are stored
  // relative to that page wrapper, so they scroll naturally with the page.
  const computeOverlays = useCallback(() => {
    const rects: OverlayRect[] = [];
    for (const hl of highlights) {
      const wrap = pageEls.current.get(hl.page);
      const textLayer = wrap?.querySelector(".react-pdf__Page__textContent");
      if (!wrap || !textLayer) continue;
      const range = buildTextNodeRange(textLayer, hl.quote);
      if (!range) continue;
      const base = wrap.getBoundingClientRect();
      for (const r of Array.from(range.getClientRects())) {
        rects.push({ page: hl.page, left: r.left - base.left, top: r.top - base.top, width: r.width, height: r.height, color: hl.color, id: hl.id });
      }
    }
    setOverlayRects(rects);
  }, [highlights]);

  const doHighlight = useCallback((quote: string, targetPage: number): boolean => {
    const wrap = pageEls.current.get(targetPage);
    const textLayer = wrap?.querySelector(".react-pdf__Page__textContent");
    if (!wrap || !textLayer || !quote) return false;
    const range = buildTextNodeRange(textLayer, quote);
    if (!range) return false;

    window.getSelection()?.removeAllRanges();
    window.getSelection()?.addRange(range);

    const base = wrap.getBoundingClientRect();
    setFlashRects(
      Array.from(range.getClientRects()).map((r) => ({
        page: targetPage, left: r.left - base.left, top: r.top - base.top, width: r.width, height: r.height,
      })),
    );
    if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    flashTimerRef.current = setTimeout(() => setFlashRects([]), 2600);

    (range.startContainer.parentElement as HTMLElement | null)?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    return true;
  }, []);

  // Jump to a note's source: scroll its page into view, then highlight (retrying
  // until that page's text layer has rendered).
  useEffect(() => {
    if (!highlightTarget) return;
    const { quote, page: tp } = highlightTarget;
    goToPage(tp);
    let tries = 0;
    const attempt = () => {
      if (doHighlight(quote, tp)) return;
      if (tries++ < 12) setTimeout(attempt, 200);
    };
    setTimeout(attempt, 160);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightTarget]);

  // Track the page currently in view (for the page indicator) via intersection.
  useEffect(() => {
    if (!numPages) return;
    const ratios = new Map<number, number>();
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) {
        const p = Number((e.target as HTMLElement).getAttribute("data-pagewrap"));
        if (p) ratios.set(p, e.intersectionRatio);
      }
      let bestP = page, best = -1;
      ratios.forEach((r, p) => { if (r > best) { best = r; bestP = p; } });
      if (bestP) setPage(bestP);
    }, { threshold: [0, 0.25, 0.5, 0.75, 1] });
    pageEls.current.forEach((el) => io.observe(el));
    return () => io.disconnect();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [numPages, pdfBlob]);

  // Re-paint overlays when the highlight set changes (without a page re-render).
  useEffect(() => { computeOverlays(); }, [highlights, computeOverlays]);

  // Dismiss popups on outside click. The download menu only closes on a genuine
  // outside click (ref contains-check) so its items can fire first.
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      setSelectionPopup(null);
      setRemovePopup(null);
      if (downloadWrapRef.current && !downloadWrapRef.current.contains(e.target as Node)) {
        setDownloadMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  // Pinch-to-zoom: trackpad pinch fires `wheel` with ctrlKey (Chrome/Firefox) and
  // `gesture*` on Safari. Native non-passive listeners so preventDefault works.
  // Throttled because each scale change re-renders every page canvas.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const clamp = (v: number) => Math.min(MAX_SCALE, Math.max(MIN_SCALE, +v.toFixed(2)));
    let acc = 0, last = 0;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return; // normal scroll — let it pan
      e.preventDefault();
      acc += e.deltaY;
      const now = e.timeStamp;
      if (now - last < 80) return;
      last = now;
      const d = acc; acc = 0;
      setScale((s) => clamp(s - d * 0.01));
    };
    let gestureStart = 1;
    const onGestureStart = (e: Event) => { e.preventDefault(); gestureStart = scaleRef.current; };
    const onGestureChange = (e: Event) => {
      e.preventDefault();
      setScale(clamp(gestureStart * (e as unknown as { scale: number }).scale));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    el.addEventListener("gesturestart", onGestureStart as EventListener);
    el.addEventListener("gesturechange", onGestureChange as EventListener);
    return () => {
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("gesturestart", onGestureStart as EventListener);
      el.removeEventListener("gesturechange", onGestureChange as EventListener);
    };
  }, []);

  // Click (not a text selection) on an existing highlight → offer to remove it.
  const handleContainerClick = useCallback((e: React.MouseEvent) => {
    if (!canHighlight || !onRemoveHighlight) return;
    if ((window.getSelection()?.toString().trim().length ?? 0) > 0) return;
    const wrapEl = (e.target as HTMLElement).closest("[data-pagewrap]") as HTMLElement | null;
    if (!wrapEl) return;
    const p = Number(wrapEl.getAttribute("data-pagewrap"));
    const base = wrapEl.getBoundingClientRect();
    const x = e.clientX - base.left, y = e.clientY - base.top;
    const hit = overlayRects.find((r) => r.page === p && x >= r.left && x <= r.left + r.width && y >= r.top && y <= r.top + r.height);
    if (hit) { e.stopPropagation(); setRemovePopup({ x: e.clientX, y: e.clientY, id: hit.id }); }
  }, [canHighlight, onRemoveHighlight, overlayRects]);

  const handlePageRender = useCallback(() => {
    if (overlayTimerRef.current) clearTimeout(overlayTimerRef.current);
    overlayTimerRef.current = setTimeout(computeOverlays, 60);
  }, [computeOverlays]);

  // Capture selection on mouseup (before Chrome clears it on right-click), plus
  // which page it lives on (continuous scroll → any page can hold the selection).
  const handleMouseUp = useCallback(() => {
    const sel = window.getSelection();
    const text = sel?.toString().trim() ?? "";
    lastSelectionRef.current = text.length >= 4 ? { text } : null;
    let node: Node | null = sel?.focusNode ?? null;
    while (node && node !== containerRef.current) {
      if (node instanceof HTMLElement && node.hasAttribute("data-pagewrap")) {
        selectionPageRef.current = Number(node.getAttribute("data-pagewrap")) || selectionPageRef.current;
        break;
      }
      node = node.parentNode;
    }
  }, []);

  const handleContextMenu = useCallback((e: React.MouseEvent) => {
    const saved = lastSelectionRef.current;
    if (!saved) return;
    e.preventDefault();
    setSelectionPopup({ x: e.clientX, y: e.clientY, text: saved.text });
  }, []);

  const handleMakeNote = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    if (!selectionPopup || !onTextSelect) return;
    onTextSelect(selectionPopup.text, selectionPageRef.current);
    setSelectionPopup(null);
    window.getSelection()?.removeAllRanges();
  }, [selectionPopup, onTextSelect]);

  const handleAskWithAI = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    if (!selectionPopup || !onAskWithAI) return;
    onAskWithAI(selectionPopup.text, selectionPageRef.current, { x: selectionPopup.x, y: selectionPopup.y });
    setSelectionPopup(null);
    window.getSelection()?.removeAllRanges();
  }, [selectionPopup, onAskWithAI]);

  const handleHighlight = useCallback((colorId: string) => {
    if (!selectionPopup || !onHighlight) return;
    onHighlight(selectionPopup.text, selectionPageRef.current, colorId);
    setSelectionPopup(null);
    window.getSelection()?.removeAllRanges();
  }, [selectionPopup, onHighlight]);

  const handleDownloadOriginal = useCallback(() => {
    setDownloadMenuOpen(false);
    if (pdfBlob) triggerBlobDownload(pdfBlob, title ? `${title}.pdf` : "paper.pdf");
  }, [pdfBlob, title]);

  const handleDownloadHighlighted = useCallback(async () => {
    setDownloadMenuOpen(false);
    if (!onDownloadHighlighted) return;
    setDownloadingHl(true);
    setDownloadError(null);
    try {
      await onDownloadHighlighted();
    } catch (err) {
      setDownloadError(err instanceof Error ? err.message : "Couldn't generate the highlighted PDF.");
    } finally {
      setDownloadingHl(false);
    }
  }, [onDownloadHighlighted]);

  return (
    <div style={{ marginTop: 20 }}>
      {/* Selection popup — portalled to body to escape overflow:hidden ancestors */}
      {selectionPopup && typeof document !== "undefined" && createPortal(
        <div
          onMouseDown={(e) => e.stopPropagation()}
          style={{
            position: "fixed", left: selectionPopup.x, top: selectionPopup.y - 48, zIndex: 99999,
            background: "var(--ink)", borderRadius: 8, display: "flex", alignItems: "stretch",
            boxShadow: "var(--shadow-2)", overflow: "hidden", pointerEvents: "all",
          }}
        >
          <button
            onClick={handleMakeNote}
            style={{
              appearance: "none", border: "none", background: "transparent", color: "var(--bg)",
              padding: "6px 11px", fontSize: 11.5, fontFamily: "var(--font-ui)", fontWeight: 600,
              cursor: "pointer", display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap",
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
                  appearance: "none", border: "none", background: "transparent", color: "oklch(80% 0.15 280)",
                  padding: "6px 11px", fontSize: 11.5, fontFamily: "var(--font-ui)", fontWeight: 600,
                  cursor: "pointer", display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap",
                }}
              >
                <Sparkles size={12} />
                Ask with AI
              </button>
            </>
          )}
          {canHighlight && onHighlight && colors.length > 0 && (
            <>
              <span style={{ width: 1, background: "color-mix(in oklab, var(--bg) 20%, transparent)", flexShrink: 0 }} />
              <div style={{ display: "flex", alignItems: "center", gap: 5, padding: "6px 11px" }}>
                <Highlighter size={12} style={{ color: "var(--bg)" }} />
                {colors.map((c) => (
                  <button
                    key={c.id}
                    onClick={() => handleHighlight(c.id)}
                    title={`Highlight — ${c.label}`}
                    style={{
                      appearance: "none", border: "1px solid color-mix(in oklab, var(--bg) 30%, transparent)",
                      width: 14, height: 14, borderRadius: 4, padding: 0, background: c.color, cursor: "pointer",
                    }}
                  />
                ))}
              </div>
            </>
          )}
        </div>,
        document.body
      )}

      {/* Remove-highlight popup */}
      {removePopup && onRemoveHighlight && typeof document !== "undefined" && createPortal(
        <button
          onMouseDown={(e) => e.stopPropagation()}
          onClick={(e) => { e.stopPropagation(); onRemoveHighlight(removePopup.id); setRemovePopup(null); }}
          style={{
            position: "fixed", left: removePopup.x, top: removePopup.y - 42, zIndex: 99999,
            appearance: "none", border: "none", background: "var(--ink)", color: "var(--bg)",
            borderRadius: 8, padding: "6px 11px", fontSize: 11.5, fontFamily: "var(--font-ui)",
            fontWeight: 600, cursor: "pointer", display: "flex", alignItems: "center", gap: 5,
            whiteSpace: "nowrap", boxShadow: "var(--shadow-2)", pointerEvents: "all",
          }}
        >
          <Highlighter size={12} /> Remove highlight
        </button>,
        document.body
      )}

      {/* Navigation bar */}
      <div style={{
        position: "sticky", top: 0, zIndex: 4, marginBottom: 14,
        background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 9, padding: "7px 12px",
        display: "flex", alignItems: "center", gap: 6, boxShadow: "var(--shadow-1)",
      }}>
        <button onClick={() => goToPage(Math.max(1, page - 1))} disabled={page <= 1} className="btn ghost sm icon" title="Previous page">
          <ChevronLeft size={13} />
        </button>
        <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)", minWidth: 76, textAlign: "center" }}>
          {numPages ? `${page} / ${numPages}` : "loading…"}
        </span>
        <button onClick={() => goToPage(Math.min(numPages, page + 1))} disabled={page >= numPages} className="btn ghost sm icon" title="Next page">
          <ChevronRight size={13} />
        </button>
        <span style={{ flex: 1 }} />
        <button onClick={() => setScale((s) => Math.max(MIN_SCALE, +(s - 0.25).toFixed(2)))} className="btn ghost sm icon" title="Zoom out" disabled={scale <= MIN_SCALE}>
          <ZoomOut size={13} />
        </button>
        <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)", minWidth: 38, textAlign: "center" }} title="Pinch on a trackpad or ⌘/Ctrl-scroll to zoom">
          {Math.round(scale * 100)}%
        </span>
        <button onClick={() => setScale((s) => Math.min(MAX_SCALE, +(s + 0.25).toFixed(2)))} className="btn ghost sm icon" title="Zoom in" disabled={scale >= MAX_SCALE}>
          <ZoomIn size={13} />
        </button>
        <span style={{ width: 1, height: 16, background: "var(--rule)", margin: "0 2px" }} />
        <div style={{ position: "relative" }} ref={downloadWrapRef}>
          <button
            className="btn ghost sm icon"
            title="Download PDF"
            disabled={!pdfBlob || downloadingHl}
            onClick={() => setDownloadMenuOpen((o) => !o)}
            style={{ display: "flex", alignItems: "center", gap: 2 }}
          >
            {downloadingHl ? <Loader2 size={13} style={{ animation: "spin .8s linear infinite" }} /> : <Download size={13} />}
            <ChevronDown size={10} />
          </button>
          {downloadMenuOpen && (
            <div style={{
              position: "absolute", top: "calc(100% + 4px)", right: 0, zIndex: 6,
              background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 8,
              boxShadow: "var(--shadow-2)", overflow: "hidden", minWidth: 168,
            }}>
              <button onClick={handleDownloadOriginal} style={dlMenuItemStyle}>
                <Download size={12} /> Original PDF
              </button>
              {onDownloadHighlighted && (
                <button
                  onClick={handleDownloadHighlighted}
                  disabled={!hasHighlights}
                  title={hasHighlights ? undefined : "No highlights on this PDF yet"}
                  style={{ ...dlMenuItemStyle, opacity: hasHighlights ? 1 : 0.45, cursor: hasHighlights ? "pointer" : "not-allowed" }}
                >
                  <Highlighter size={12} /> With highlights
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {downloadError && (
        <div style={{ marginBottom: 10, padding: "6px 10px", borderRadius: 7, background: "color-mix(in oklab, var(--err) 10%, transparent)", border: "1px solid color-mix(in oklab, var(--err) 30%, transparent)", color: "var(--err)", fontSize: 11.5, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
          <span>{downloadError}</span>
          <button onClick={() => setDownloadError(null)} style={{ appearance: "none", border: "none", background: "transparent", color: "var(--err)", cursor: "pointer", fontSize: 15, lineHeight: 1, padding: 0 }}>×</button>
        </div>
      )}

      {/* Continuous page stack — all pages scroll vertically; mouseup captures
          selection, right-click shows the popup. overflow:auto allows panning a
          zoomed (wider-than-column) page horizontally. */}
      <div
        ref={containerRef}
        onMouseUp={handleMouseUp}
        onContextMenu={handleContextMenu}
        onClick={handleContainerClick}
        style={{
          position: "relative",
          background: "var(--paper)",
          border: "1px solid var(--rule)",
          borderRadius: 10,
          boxShadow: "var(--shadow-1)",
          overflowX: "auto",
          padding: "10px 0",
          minHeight: 200,
          userSelect: "text",
        }}
      >
        {!pdfBlob ? <PageSkeleton /> : (
          <Document
            file={pdfBlob}
            onLoadSuccess={({ numPages: n }) => setNumPages(n)}
            loading={<PageSkeleton />}
            error={<ErrorState />}
          >
            {Array.from({ length: numPages }, (_, i) => {
              const p = i + 1;
              return (
                <div
                  key={p}
                  data-pagewrap={p}
                  ref={(el) => { if (el) pageEls.current.set(p, el); else pageEls.current.delete(p); }}
                  style={{ position: "relative", width: scaledWidth, margin: "0 auto 14px" }}
                >
                  <Page
                    pageNumber={p}
                    width={scaledWidth}
                    renderTextLayer
                    renderAnnotationLayer
                    loading={<PageSkeleton />}
                    onRenderSuccess={handlePageRender}
                  />
                  {/* Per-page highlight + flash overlays (scroll with the page) */}
                  <div style={{ position: "absolute", inset: 0, pointerEvents: "none", zIndex: 1 }}>
                    {overlayRects.filter((r) => r.page === p).map((r, idx) => (
                      <div key={idx} style={{
                        position: "absolute", left: r.left, top: r.top, width: r.width, height: r.height,
                        background: r.color, opacity: 0.45, mixBlendMode: "multiply", borderRadius: 2,
                      }} />
                    ))}
                    {flashRects.filter((r) => r.page === p).map((r, idx) => (
                      <div key={`flash-${idx}`} style={{
                        position: "absolute", left: r.left - 2, top: r.top - 1, width: r.width + 4, height: r.height + 2,
                        background: "color-mix(in oklab, var(--accent) 35%, transparent)",
                        border: "1px solid var(--accent)", borderRadius: 3,
                        animation: "pdf-flash 2.6s ease-out forwards",
                      }} />
                    ))}
                  </div>
                </div>
              );
            })}
          </Document>
        )}
        <style>{`@keyframes pdf-flash { 0%,55% { opacity: 1; } 100% { opacity: 0; } }`}</style>
      </div>

      {numPages > 0 && (
        <div style={{ marginTop: 8, textAlign: "center", fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          Scroll to read · select text + right-click to {canHighlight ? "highlight, " : ""}make a note or ask AI · {numPages} pages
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
