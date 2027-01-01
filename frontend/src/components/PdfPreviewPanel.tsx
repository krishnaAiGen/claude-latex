"use client";

import { useState, useRef, useCallback, useEffect, useLayoutEffect, useMemo } from "react";
import { ZoomIn, ZoomOut, FileCode, Copy, Check, Sparkles, Wand2, AlertTriangle, X } from "lucide-react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/AnnotationLayer.css";
import "react-pdf/dist/Page/TextLayer.css";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { getToken } from "@/lib/auth";
import { expandWithContext, expandWithOffsets } from "@/lib/selectionContext";
import { startParaphrase } from "@/lib/paraphrase";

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

/** Absolute character offset of a (1-based line, 1-based col) in `source` — matches
 *  CodeMirror's absolute document offsets, so a paraphrase can be spliced precisely. */
function lineColToOffset(source: string, line: number, col: number): number {
  const lines = source.split("\n");
  let off = 0;
  for (let i = 0; i < line - 1 && i < lines.length; i++) off += lines[i].length + 1; // +1 = \n
  return off + (col - 1);
}

/** Map a PDF selection to an EXACT replaceable source span `{from,to}` (absolute
 *  offsets) plus the matched source slice. Conservative on purpose: it only returns a
 *  range when the selected phrase is found verbatim on a single source line within the
 *  located region — so we never risk replacing the wrong text. Multi-line / fuzzy
 *  selections return null and the caller falls back to copy-only. */
function findSourceRange(
  selectedText: string,
  sentence: string,
  source: string,
): { from: number; to: number; text: string } | null {
  const span = findSourceSpan(selectedText, sentence, source);
  if (!span) return null;
  const lines = source.split("\n");
  const lo = Math.max(1, span.line - 1);
  const hi = Math.min(lines.length, span.line + 3);
  const phrase = selectedText.trim();
  const hit = locateInLines(lines, lo, hi, phrase);
  if (!hit) return null; // not verbatim on one line → copy-only fallback
  const from = lineColToOffset(source, hit.line, hit.col);
  return { from, to: from + hit.length, text: source.slice(from, from + hit.length) };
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
  const { pdfUrl, pdfTimestamp, compilationStatus, compilationErrors, myRole, setPdfUrl, paraphraserEnabled } = useEditorStore();
  const { canUseAI } = useEntitlements();
  // Dismissal is keyed on the error list's identity, not a boolean reset in an
  // effect: the store hands us a new array per compile, so the next failure
  // shows the banner again even if the user dismissed the previous one.
  const [dismissedFor, setDismissedFor] = useState<typeof compilationErrors | null>(null);
  const showCompileError =
    compilationStatus === "error" &&
    compilationErrors.length > 0 &&
    dismissedFor !== compilationErrors;
  const [numPages, setNumPages] = useState(0);
  const [zoom, setZoom] = useState(1.0);
  const [renderZoom, setRenderZoom] = useState(1.0);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pageSizes = useRef<Record<number, { width: number; height: number }>>({});
  const containerRef = useRef<HTMLDivElement>(null);

  // Transient PDF load failures (401 blip, aborted fetch mid-rerender, 404
  // racing the first compile) retry with backoff by bumping the cache-bust
  // timestamp. Only after the retries are exhausted do we clear pdfUrl —
  // clearing it on the FIRST error left the preview permanently blank until
  // the next successful compile, even when the PDF was perfectly fine.
  const loadRetriesRef = useRef(0);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const MAX_PDF_LOAD_RETRIES = 3;

  const handlePdfLoadError = useCallback(() => {
    if (loadRetriesRef.current < MAX_PDF_LOAD_RETRIES) {
      const attempt = loadRetriesRef.current++;
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
      retryTimerRef.current = setTimeout(() => {
        useEditorStore.getState().refreshPdf();
      }, 500 * 2 ** attempt);
    } else {
      // Genuinely unavailable (e.g. never compiled). Fall back to the empty
      // state; a later compile_status success restores pdfUrl.
      setPdfUrl(null);
      loadRetriesRef.current = 0;
    }
  }, [setPdfUrl]);

  useEffect(() => {
    return () => {
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
    };
  }, []);
  // Scroll-position preservation. `anchorRef` tracks the page currently at the
  // top of the viewport (updated on scroll); `pendingRestoreRef` is a one-shot
  // request to scroll back to that page after a reflow (zoom) or reload (compile).
  const anchorRef = useRef<{ page: number; frac: number } | null>(null);
  const pendingRestoreRef = useRef<{ page: number; frac: number } | null>(null);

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

  // Which page sits at the top of the viewport, plus how far into it (0..1).
  // Uses live rects so it's correct at any zoom.
  const captureAnchor = useCallback((): { page: number; frac: number } | null => {
    const container = containerRef.current;
    if (!container) return null;
    const cTop = container.getBoundingClientRect().top;
    const pages = container.querySelectorAll<HTMLElement>("[data-page]");
    for (const el of Array.from(pages)) {
      const r = el.getBoundingClientRect();
      if (r.bottom <= cTop) continue; // entirely above the viewport top
      const page = Number(el.dataset.page);
      const frac = r.height > 0 ? Math.min(Math.max((cTop - r.top) / r.height, 0), 1) : 0;
      return { page, frac };
    }
    return null;
  }, []);

  // Scroll the container so `a.page` sits at the top, offset by its fraction.
  const restoreAnchor = useCallback((a: { page: number; frac: number }) => {
    const container = containerRef.current;
    if (!container) return;
    const el = container.querySelector<HTMLElement>(`[data-page="${a.page}"]`);
    if (!el) return;
    const cTop = container.getBoundingClientRect().top;
    const r = el.getBoundingClientRect();
    container.scrollTop += (r.top - cTop) + a.frac * r.height;
  }, []);

  // Keep the anchor current as the user scrolls (rAF-throttled). While compiling
  // the Document is unmounted, so captureAnchor returns null and the last good
  // anchor is preserved for the post-compile restore.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    let raf = 0;
    const onScroll = () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        // Skip while a zoom gesture is in flight: the cssScale transform makes
        // rects unreliable and would corrupt the anchor with a wrong page.
        if (debounceRef.current != null) return;
        const a = captureAnchor();
        if (a) anchorRef.current = a;
      });
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      el.removeEventListener("scroll", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [captureAnchor]);

  // Compile (Bug 3): capture the pre-compile page the moment compiling starts,
  // before the Document unmounts. Restored once the new doc's pages load.
  useEffect(() => {
    if (compilationStatus === "compiling") pendingRestoreRef.current = anchorRef.current;
  }, [compilationStatus]);

  // A document swap (compile) reloads every page — drop stale sizes so the
  // post-compile restore waits for the NEW pages, not last build's measurements.
  useEffect(() => {
    pageSizes.current = {};
  }, [pdfFile]);

  // Zoom (Bug 2): pages reflow when renderZoom changes (Page width prop), which
  // would otherwise drop scroll position. Re-pin to the anchor AFTER the reflow
  // settles — not after a single frame. react-pdf re-renders each page's canvas
  // asynchronously, so the container's scrollHeight grows over several frames; a
  // one-rAF restore measured stale page positions (and, when zooming in, a not-
  // yet-grown scrollHeight that clamped the target scrollTop) — which is what
  // made it jump to page 1 / a different page. Poll until the height has changed
  // from its pre-reflow value and then held steady for a frame (safety cap at
  // ~30 frames), then re-pin. (Compile reflows via a document swap — renderZoom
  // is unchanged there — and restores via handlePageLoadSuccess instead.)
  useLayoutEffect(() => {
    const pending = pendingRestoreRef.current;
    if (!pending) return;
    const el = containerRef.current;
    if (!el) { pendingRestoreRef.current = null; return; }
    const startH = el.scrollHeight;
    let raf = 0, frames = 0, lastH = startH, steady = 0;
    const tick = () => {
      const h = el.scrollHeight;
      if (h !== lastH) { lastH = h; steady = 0; } else { steady++; }
      if ((h !== startH && steady >= 1) || frames++ > 30) {
        if (pendingRestoreRef.current === pending) {
          restoreAnchor(pending);
          pendingRestoreRef.current = null;
        }
        return;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [renderZoom, restoreAnchor]);

  const handleWheel = useCallback((e: WheelEvent) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      // Capture the anchor once, at the START of a pinch gesture, while the
      // layout is still untransformed (cssScale === 1 → accurate rects).
      // Mid-gesture events keep resetting the debounce but must NOT re-capture —
      // the transformed state would yield a wrong page.
      if (debounceRef.current == null) pendingRestoreRef.current = captureAnchor();
      setZoom((prev) => {
        const next = Math.min(3, Math.max(0.5, prev - e.deltaY * 0.005));
        if (debounceRef.current) clearTimeout(debounceRef.current);
        debounceRef.current = setTimeout(() => {
          debounceRef.current = null;
          setRenderZoom(next);
        }, 250);
        return next;
      });
    }
  }, [captureAnchor]);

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
    // Compile (Bug 3): restore once the target page and everything above it have
    // loaded, so the scroll math lands on the right page. Pages reload (and
    // re-fire onLoadSuccess) only on a document swap — zoom is handled separately.
    const pending = pendingRestoreRef.current;
    if (pending) {
      const ready = Array.from({ length: pending.page }, (_, i) => i + 1)
        .every((p) => pageSizes.current[p]);
      if (ready) {
        requestAnimationFrame(() => {
          if (pendingRestoreRef.current === pending) {
            restoreAnchor(pending);
            pendingRestoreRef.current = null;
          }
        });
      }
    }
  }, [restoreAnchor]);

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

  // "Paraphrase with AI" action — map the PDF selection back to the .tex source so
  // the SOURCE (with \cite{}/math) is paraphrased and can be applied in place. When
  // the mapping isn't confident we paraphrase the visible text copy-only (range=null).
  const paraphraseWithAI = useCallback(() => {
    if (!ctxMenu) return;
    const source = useEditorStore.getState().latexContent;
    const mapped = findSourceRange(ctxMenu.text, ctxMenu.sentence, source);
    startParaphrase({
      text: mapped ? mapped.text : ctxMenu.text,
      context: ctxMenu.context,
      range: mapped ? { from: mapped.from, to: mapped.to } : null,
    });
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
    pendingRestoreRef.current = captureAnchor();
    setZoom(next);
    if (debounceRef.current) {
      clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
    setRenderZoom(next);
  }, [zoom, captureAnchor]);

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

      {/* Compile-failure banner. Lives here, directly above the preview, because
          this is where the eye goes after hitting Compile — the status bar's
          12px "N errors" line at the very bottom of the window was missable,
          and latexmk -f often still emits a stale/partial PDF, so the preview
          alone looks like the build succeeded. */}
      {showCompileError && (
        <div
          className="animate-slideDown"
          style={{
            borderTop: "1px solid color-mix(in oklab, var(--err) 35%, var(--rule))",
            borderBottom: "2px solid var(--err)",
            background: "color-mix(in oklab, var(--err) 10%, var(--bg-2))",
            padding: "8px 12px",
            flexShrink: 0,
            maxHeight: 168,
            overflowY: "auto",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 7, marginBottom: 5 }}>
            <AlertTriangle size={14} style={{ color: "var(--err)", flexShrink: 0 }} />
            <span style={{ fontSize: 12.5, fontWeight: 700, color: "var(--err)" }}>
              Compilation failed — {compilationErrors.length} error
              {compilationErrors.length !== 1 ? "s" : ""}
            </span>
            <div style={{ flex: 1 }} />
            <button
              className="btn sm"
              disabled={!canUseAI}
              onClick={() => {
                const errorText = compilationErrors
                  .map((e) => `${e.line ? `Line ${e.line}: ` : ""}${e.message}`)
                  .join("\n");
                window.dispatchEvent(
                  new CustomEvent("fix-compilation-errors", {
                    detail: {
                      message: `Fix these LaTeX compilation errors in my document:\n\n${errorText}\n\nPlease identify the issues and provide the corrected LaTeX code.`,
                    },
                  }),
                );
              }}
              style={{ gap: 4, fontSize: 11, padding: "2px 8px" }}
            >
              <Sparkles size={11} /> Fix with AI
            </button>
            <button
              className="btn ghost icon sm"
              title="Dismiss until the next compile"
              onClick={() => setDismissedFor(compilationErrors)}
              style={{ color: "var(--ink-3)" }}
            >
              <X size={12} />
            </button>
          </div>
          {/* First few errors inline. The rest stay in the status-bar panel —
              LaTeX cascades, and the first error is nearly always the real one. */}
          {compilationErrors.slice(0, 4).map((err, i) => (
            <div
              key={i}
              style={{
                fontSize: 11.5,
                fontFamily: "var(--font-mono)",
                color: "var(--ink)",
                padding: "2px 0 2px 21px",
                overflowWrap: "anywhere",
              }}
            >
              {err.line && (
                <span style={{ color: "var(--err)", fontWeight: 600 }}>Line {err.line}: </span>
              )}
              {err.message}
            </div>
          ))}
          {compilationErrors.length > 4 && (
            <div style={{ fontSize: 11, color: "var(--ink-3)", padding: "3px 0 0 21px" }}>
              +{compilationErrors.length - 4} more — see the status bar below.
            </div>
          )}
        </div>
      )}

      {/* PDF Content */}
      <div
        ref={containerRef}
        data-testid="pdf-preview"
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
                : compilationStatus === "error"
                // Don't say "click Compile" when they just did and it failed.
                ? "No PDF produced — fix the errors above and compile again."
                : "Click “Compile” to generate PDF"}
            </p>
          </div>
        )}

        {pdfFile && compilationStatus !== "compiling" && (
          <Document
            file={pdfFile}
            onLoadSuccess={({ numPages: n }) => {
              loadRetriesRef.current = 0;
              setNumPages(n);
            }}
            onLoadError={handlePdfLoadError}
            // While a failed load is being retried this isn't a failure yet — and for a
            // project that has never been compiled it never was one.
            error={<p className="text-sm" style={{ color: "var(--ink-3)" }}>Loading PDF…</p>}
            className="flex flex-col items-center py-4 gap-4"
          >
            {Array.from({ length: numPages }, (_, i) => i + 1).map((pageNumber) => (
              <div
                key={pageNumber}
                data-page={pageNumber}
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
              borderRadius: 10,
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
                borderRadius: 8,
                cursor: "pointer",
                textAlign: "left",
              }}
              onMouseEnter={e => { e.currentTarget.style.background = "var(--bg-2)"; }}
              onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
            >
              <Sparkles size={14} style={{ color: "var(--accent)", flexShrink: 0 }} />
              Ask with AI
            </button>
            {paraphraserEnabled && (
              <button
                onClick={paraphraseWithAI}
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
                  borderRadius: 8,
                  cursor: "pointer",
                  textAlign: "left",
                }}
                onMouseEnter={e => { e.currentTarget.style.background = "var(--bg-2)"; }}
                onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
              >
                <Wand2 size={14} style={{ color: "var(--accent)", flexShrink: 0 }} />
                Paraphrase with AI
              </button>
            )}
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
                borderRadius: 8,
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
                borderRadius: 8,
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
