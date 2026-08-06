"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import { Panel, Group, Separator } from "react-resizable-panels";
import { ArrowLeft, Highlighter, ExternalLink, Upload, AlertTriangle, Download, Filter, Search, Star, FileText, BookOpen, SlidersHorizontal, ChevronDown, StickyNote, Sparkles, MessageSquare, Trash2, X } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { fetchAllResearchPapers, fetchResearchNotes, saveResearchNotes, uploadPaperPdf, getPaperStreamUrl, downloadHighlightedPdf, fetchPaperFullText } from "@/lib/api";
import type { ResearchHighlight } from "@/lib/api";
import ResearchChat from "./ResearchChat";
import PaperPdfViewer from "./PaperPdfViewer";
import AskWithAIPanel from "./AskWithAIPanel";
import type { ResearchPaperData } from "@/lib/types";

const HL_COLORS = [
  { id: "hl-y", color: "oklch(92% 0.16 95)", label: "Yellow" },
  { id: "hl-p", color: "oklch(89% 0.10 0)", label: "Pink" },
  { id: "hl-b", color: "oklch(90% 0.07 230)", label: "Blue" },
  { id: "hl-g", color: "oklch(91% 0.10 145)", label: "Green" },
];
const HL_COLOR_MAP: Record<string, string> = Object.fromEntries(HL_COLORS.map((c) => [c.id, c.color]));

// Stored full_text arrives as headed sections ("## Abstract", "## Claims") of
// plain prose, each paragraph optionally prefixed with its patent paragraph
// number ("[0038] An error function…") — see services/firecrawl.py::_clean.
// Split it back into sections → paragraphs, lifting the number out so the reader
// can set it in the margin rather than inline with the sentence.
type TextParagraph = { num: string | null; text: string; isTable: boolean };

function splitTextSections(text: string): { name: string; paragraphs: TextParagraph[] }[] {
  const out: { name: string; paragraphs: TextParagraph[] }[] = [];
  let name = "";
  let buf: string[] = [];
  const flush = () => {
    const body = buf.join("\n").trim();
    if (body) {
      const paragraphs = body
        .split(/\n{2,}/)
        .map((p) => p.trim())
        .filter(Boolean)
        .map((p): TextParagraph => {
          const m = /^\[(\d{3,5})\]\s+([\s\S]+)$/.exec(p);
          const text = m ? m[2] : p;
          // Patent tables survive the scrape as pipe rows. Prose typography makes
          // them unreadable, so they render monospace in their own scroll box.
          const isTable = (text.match(/\|/g)?.length ?? 0) >= 4;
          return { num: m ? m[1] : null, text, isTable };
        });
      out.push({ name: name || "Text", paragraphs });
    }
    buf = [];
  };
  for (const line of text.split("\n")) {
    const m = /^\s{0,3}#{1,6}\s*(.+?)\s*#*$/.exec(line);
    if (m) { flush(); name = m[1]; } else buf.push(line);
  }
  flush();
  return out;
}

// Render plain text with any saved highlight spans wrapped in colored <mark>s.
// Matches are found by substring; overlapping matches keep the earliest one.
// When onHlClick is provided the marks are clickable (used to remove them).
function renderHighlightedText(
  text: string,
  hls: { id: string; quote: string; color: string }[],
  onHlClick?: (id: string, e: React.MouseEvent) => void,
): React.ReactNode {
  if (!hls.length) return text;
  const ranges: { start: number; end: number; color: string; id: string }[] = [];
  for (const h of hls) {
    let from = 0;
    while (from <= text.length) {
      const i = text.indexOf(h.quote, from);
      if (i === -1 || !h.quote) break;
      ranges.push({ start: i, end: i + h.quote.length, color: HL_COLOR_MAP[h.color] ?? h.color, id: h.id });
      from = i + h.quote.length;
    }
  }
  if (!ranges.length) return text;
  ranges.sort((a, b) => a.start - b.start);
  const out: React.ReactNode[] = [];
  let cursor = 0;
  for (const r of ranges) {
    if (r.start < cursor) continue; // overlaps an earlier highlight — skip
    if (r.start > cursor) out.push(text.slice(cursor, r.start));
    out.push(
      <mark
        key={r.start}
        onClick={onHlClick ? (e) => onHlClick(r.id, e) : undefined}
        title={onHlClick ? "Click to remove highlight" : undefined}
        style={{ background: r.color, color: "inherit", borderRadius: 2, padding: "0 1px", cursor: onHlClick ? "pointer" : undefined }}
      >
        {text.slice(r.start, r.end)}
      </mark>,
    );
    cursor = r.end;
  }
  if (cursor < text.length) out.push(text.slice(cursor));
  return out;
}

/** A passage to jump to, handed in when the user clicked an [Sn] from OUTSIDE
 *  Read mode (the research-submode chat). Applied once on arrival, then cleared
 *  by `onSourceConsumed` so re-entering Read mode later doesn't re-jump. */
export interface IncomingSource {
  paperId: string | null;
  page: number;
  quote: string;
  exact: boolean;
}

interface Props {
  paperId: string | null;
  projectId: string;
  onBack: () => void;
  onSelectPaper: (id: string) => void;
  incomingSource?: IncomingSource | null;
  onSourceConsumed?: () => void;
}

export default function ReadMode({ paperId, projectId, onBack, onSelectPaper, incomingSource, onSourceConsumed }: Props) {
  const { researchPapers, setResearchPapers, token, researchLibraryFilters, setResearchLibraryFilters, lockedPaper, setLockedPaper, addResearchChatMessage } = useEditorStore();
  // The reading queue is `researchPapers`, i.e. the active chat's collection.
  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  // canEditText covers note authoring + PDF upload. Both backend endpoints
  // (PUT /research/notes and POST /research/papers/{id}/pdf) reject viewers
  // with 403; this disables the UI so they don't get the "click → error" loop.
  const { canEditText, effectiveRole } = useEntitlements();
  const writeTooltip = effectiveRole === "viewer"
    ? "Viewers can't write notes or upload PDFs. Ask the project owner for editor access."
    : "Action not available with your current role.";
  const { query: queueSearch, filter: queueFilter, sortBy, advPublisher, advQuartile, advMinSjr, advMinCitations, advPaperType } = researchLibraryFilters;
  const setQueueSearch = (v: string) => setResearchLibraryFilters({ query: v });
  const setQueueFilter = (v: string) => setResearchLibraryFilters({ filter: v });
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [activeColor, setActiveColor] = useState("hl-y");
  const [noteFilter, setNoteFilter] = useState<"all" | "paper">("all");
  const [highlightTarget, setHighlightTarget] = useState<{ quote: string; page: number } | null>(null);
  const [pendingQuote, setPendingQuote] = useState<{ text: string; page: number } | null>(null);
  // Transient banner for a citation click that reached the page but couldn't place
  // the highlight — silence would read as a broken link.
  const [sourceNotice, setSourceNotice] = useState<string | null>(null);
  const [notes, setNotes] = useState<{
    id: string; color: string; subject: string; text: string; time: string;
    paper_id?: string; paper_title?: string; quote?: string; page?: number;
  }[]>([]);
  const [highlights, setHighlights] = useState<ResearchHighlight[]>([]);
  const [noteSubject, setNoteSubject] = useState("");
  const [noteText, setNoteText] = useState("");
  const notesLoadedRef = useRef(false);
  const saveNotesTimerRef = useRef<NodeJS.Timeout>(undefined);
  const noteTextareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [askAIContext, setAskAIContext] = useState<{ text: string; page: number; x?: number; y?: number } | null>(null);
  const [abstractPopup, setAbstractPopup] = useState<{ x: number; y: number; text: string } | null>(null);
  const [hlRemovePopup, setHlRemovePopup] = useState<{ x: number; y: number; id: string } | null>(null);
  const lastAbstractSelRef = useRef<string | null>(null);

  // Load papers if store is empty (e.g. navigated directly to Read mode)
  useEffect(() => {
    if (researchPapers.length === 0 && projectId) {
      fetchAllResearchPapers(projectId, undefined, activeConversationId).then((r) => setResearchPapers(r.papers)).catch(() => {});
    }
    // activeConversationId is a dep because switching chats clears researchPapers,
    // and in read submode PaperLibrary isn't mounted to refetch for us.
  }, [projectId, researchPapers.length, activeConversationId, setResearchPapers]);

  // Load persisted notes on mount
  useEffect(() => {
    if (notesLoadedRef.current) return;
    notesLoadedRef.current = true;
    fetchResearchNotes(projectId).then((r) => {
      if (r.notes.length > 0) setNotes(r.notes);
      if (r.highlights.length > 0) setHighlights(r.highlights);
    }).catch(() => {});
  }, [projectId]);

  // Persist notes + highlights whenever they change (debounced, shared payload)
  useEffect(() => {
    if (!notesLoadedRef.current) return;
    if (saveNotesTimerRef.current) clearTimeout(saveNotesTimerRef.current);
    saveNotesTimerRef.current = setTimeout(() => {
      saveResearchNotes(projectId, notes, highlights);
    }, 800);
    return () => { if (saveNotesTimerRef.current) clearTimeout(saveNotesTimerRef.current); };
  }, [projectId, notes, highlights]);

  const paper = researchPapers.find((p: ResearchPaperData) => p.id === paperId) || researchPapers[0];
  const queue = researchPapers;

  // Stream URL computed directly — no fetch needed
  const pdfStreamUrl = paper?.has_pdf ? getPaperStreamUrl(projectId, paper.id) : null;

  // Stored text body — patents have no PDF, but the Firecrawl scrape kept their
  // description + claims. Fetched per paper (it's tens of KB, so it is NOT in the
  // papers list) and only when there's no PDF to show instead.
  const [fullText, setFullText] = useState<string | null>(null);
  const [fullTextLoading, setFullTextLoading] = useState(false);
  const wantsFullText = !!paper && !paper.has_pdf && !!paper.has_full_text;
  useEffect(() => {
    if (!wantsFullText || !paper) { setFullText(null); return; }
    let cancelled = false;
    setFullTextLoading(true);
    fetchPaperFullText(projectId, paper.id)
      .then((r) => { if (!cancelled) setFullText(r.full_text); })
      .catch(() => { if (!cancelled) setFullText(null); })
      .finally(() => { if (!cancelled) setFullTextLoading(false); });
    return () => { cancelled = true; };
  }, [projectId, paper?.id, wantsFullText]);

  const handleUploadClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const isLocked = !!paper && lockedPaper?.id === paper.id;
  const onToggleLock = useCallback(() => {
    if (!paper) return;
    if (isLocked) {
      setLockedPaper(null);
      return;
    }
    const prefix = lockedPaper && lockedPaper.id !== paper.id ? "Now chatting with" : "Chatting with";
    addResearchChatMessage({
      id: crypto.randomUUID(),
      role: "assistant",
      kind: "divider",
      content: `${prefix}: ${paper.title}`,
      timestamp: new Date(),
    });
    setLockedPaper({ id: paper.id, title: paper.title });
  }, [paper, isLocked, lockedPaper, setLockedPaper, addResearchChatMessage]);

  const handleFileChange = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !paper) return;
    e.target.value = "";
    setUploading(true);
    setUploadError(null);
    try {
      await uploadPaperPdf(projectId, paper.id, file);
      // Refresh paper list so has_pdf becomes true
      const refreshed = await fetchAllResearchPapers(projectId, undefined, activeConversationId);
      setResearchPapers(refreshed.papers);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }, [paper, projectId, setResearchPapers]);

  const addNote = useCallback(() => {
    if (!noteText.trim()) return;
    setNotes((ns) => [...ns, {
      id: crypto.randomUUID(),
      color: activeColor,
      subject: noteSubject.trim(),
      text: noteText.trim(),
      time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      paper_id: paper?.id,
      paper_title: paper?.title,
      quote: pendingQuote?.text,
      page: pendingQuote?.page,
    }]);
    setNoteSubject("");
    setNoteText("");
    setPendingQuote(null);
  }, [noteText, noteSubject, activeColor, paper, pendingQuote]);

  const handleTextSelect = useCallback((quote: string, page: number) => {
    setPendingQuote({ text: quote, page });
    setNoteText((t) => t || "");
    // Defer focus so the quote preview renders first
    setTimeout(() => noteTextareaRef.current?.focus(), 50);
  }, []);

  const handleAskWithAI = useCallback((quote: string, page: number, anchor?: { x: number; y: number }) => {
    setAskAIContext({ text: quote, page, x: anchor?.x, y: anchor?.y });
  }, []);

  // An [Sn] marker in an "Ask with AI" answer was clicked: scroll the PDF to that
  // passage and highlight it. A fresh object each time so clicking the same marker
  // twice re-triggers the viewer's effect.
  const handleSourceClick = useCallback((t: { paperId: string | null; page: number; quote: string; exact: boolean }) => {
    // An answer can cite passages from several papers, so a source click may need
    // to switch the open document first. `highlightTarget` is ReadMode state and
    // survives the switch; the viewer's jump effect retries until the new PDF's
    // text layer has rendered, so setting it now is safe.
    const switching = !!t.paperId && t.paperId !== paper?.id;
    if (switching) onSelectPaper(t.paperId!);

    const switched = switching
      ? researchPapers.find((p: ResearchPaperData) => p.id === t.paperId)?.title
      : null;
    setSourceNotice(
      switched
        ? `Opened “${switched}” at p.${t.page}.`
        : t.exact
        ? null
        : `Jumped to p.${t.page} — approximate location, exact passage not found in the PDF.`,
    );
    setHighlightTarget({ quote: t.quote, page: t.page });
  }, [paper?.id, onSelectPaper, researchPapers]);

  // An [Sn] clicked from the research-submode chat: the wrapper switched us here
  // and set the paper, so all that's left is the jump. Runs after `paper` has
  // resolved, and clears itself so returning to Read mode later doesn't re-jump.
  useEffect(() => {
    if (!incomingSource || !paper) return;
    handleSourceClick(incomingSource);
    onSourceConsumed?.();
    // handleSourceClick is stable enough for this one-shot; re-running on its
    // identity would re-fire the jump every time the paper list changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [incomingSource, paper?.id]);

  const handleHighlightMiss = useCallback((t: { quote: string; page: number }) => {
    setSourceNotice(`Showing p.${t.page} — couldn't highlight the exact passage on this page.`);
  }, []);

  // Auto-dismiss the notice; also clears when a later click resolves cleanly.
  useEffect(() => {
    if (!sourceNotice) return;
    const id = setTimeout(() => setSourceNotice(null), 6000);
    return () => clearTimeout(id);
  }, [sourceNotice]);

  // page > 0 → PDF page; page === 0 → abstract.
  const addHighlight = useCallback((quote: string, page: number, color: string) => {
    if (!paper || !quote) return;
    setHighlights((hs) => [...hs, { id: crypto.randomUUID(), paper_id: paper.id, color, quote, page }]);
  }, [paper]);

  const removeHighlight = useCallback((id: string) => {
    setHighlights((hs) => hs.filter((h) => h.id !== id));
    setHlRemovePopup(null);
  }, []);

  const removeNote = useCallback((id: string) => {
    setNotes((ns) => ns.filter((n) => n.id !== id));
  }, []);

  const handleDownloadHighlighted = useCallback(async () => {
    if (!paper) return;
    const blob = await downloadHighlightedPdf(projectId, paper.id);
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = `${paper.title || "paper"}.pdf`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
  }, [projectId, paper]);

  const handleAbstractMouseUp = useCallback(() => {
    const text = window.getSelection()?.toString().trim() ?? "";
    lastAbstractSelRef.current = text.length >= 4 ? text : null;
  }, []);

  const handleAbstractContextMenu = useCallback((e: React.MouseEvent) => {
    const text = lastAbstractSelRef.current;
    if (!text) return;
    e.preventDefault();
    setAbstractPopup({ x: e.clientX, y: e.clientY, text });
  }, []);

  return (
    <div style={{ width: "100%", height: "100%", overflow: "hidden" }}>
      <input
        ref={fileInputRef}
        type="file"
        accept="application/pdf"
        style={{ display: "none" }}
        onChange={handleFileChange}
      />
      {/* Abstract selection popup */}
      {abstractPopup && typeof document !== "undefined" && createPortal(
        <div
          onMouseDown={(e) => e.stopPropagation()}
          onClick={() => setAbstractPopup(null)}
          style={{ position: "fixed", inset: 0, zIndex: 99998 }}
        >
          <div
            onMouseDown={(e) => e.stopPropagation()}
            onClick={(e) => e.stopPropagation()}
            style={{
              position: "fixed", left: abstractPopup.x, top: abstractPopup.y - 48, zIndex: 99999,
              background: "var(--ink)", borderRadius: 8, display: "flex", alignItems: "stretch",
              boxShadow: "var(--shadow-2)", overflow: "hidden",
            }}
          >
            <button
              onClick={() => { handleTextSelect(abstractPopup.text, 0); setAbstractPopup(null); window.getSelection()?.removeAllRanges(); }}
              style={{ appearance: "none", border: "none", background: "transparent", color: "var(--bg)", padding: "6px 11px", fontSize: 11.5, fontFamily: "var(--font-ui)", fontWeight: 600, cursor: "pointer", display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap" }}
            >
              <StickyNote size={12} /> Make note
            </button>
            <span style={{ width: 1, background: "color-mix(in oklab, var(--bg) 20%, transparent)", flexShrink: 0 }} />
            <button
              onClick={() => { handleAskWithAI(abstractPopup.text, 0); setAbstractPopup(null); window.getSelection()?.removeAllRanges(); }}
              style={{ appearance: "none", border: "none", background: "transparent", color: "oklch(80% 0.15 280)", padding: "6px 11px", fontSize: 11.5, fontFamily: "var(--font-ui)", fontWeight: 600, cursor: "pointer", display: "flex", alignItems: "center", gap: 5, whiteSpace: "nowrap" }}
            >
              <Sparkles size={12} /> Ask with AI
            </button>
            {canEditText && (
              <>
                <span style={{ width: 1, background: "color-mix(in oklab, var(--bg) 20%, transparent)", flexShrink: 0 }} />
                <div style={{ display: "flex", alignItems: "center", gap: 5, padding: "6px 11px" }}>
                  <Highlighter size={12} style={{ color: "var(--bg)" }} />
                  {HL_COLORS.map((c) => (
                    <button
                      key={c.id}
                      onClick={() => { addHighlight(abstractPopup.text, 0, c.id); setAbstractPopup(null); window.getSelection()?.removeAllRanges(); }}
                      title={`Highlight — ${c.label}`}
                      style={{ appearance: "none", border: "1px solid color-mix(in oklab, var(--bg) 30%, transparent)", width: 14, height: 14, borderRadius: 4, padding: 0, background: c.color, cursor: "pointer" }}
                    />
                  ))}
                </div>
              </>
            )}
          </div>
        </div>,
        document.body,
      )}

      {/* Remove-highlight popup (abstract) */}
      {hlRemovePopup && typeof document !== "undefined" && createPortal(
        <div
          onMouseDown={(e) => e.stopPropagation()}
          onClick={() => setHlRemovePopup(null)}
          style={{ position: "fixed", inset: 0, zIndex: 99998 }}
        >
          <button
            onClick={(e) => { e.stopPropagation(); removeHighlight(hlRemovePopup.id); }}
            style={{
              position: "fixed", left: hlRemovePopup.x, top: hlRemovePopup.y - 42, zIndex: 99999,
              appearance: "none", border: "none", background: "var(--ink)", color: "var(--bg)",
              borderRadius: 8, padding: "6px 11px", fontSize: 11.5, fontFamily: "var(--font-ui)",
              fontWeight: 600, cursor: "pointer", display: "flex", alignItems: "center", gap: 5,
              whiteSpace: "nowrap", boxShadow: "var(--shadow-2)",
            }}
          >
            <Highlighter size={12} /> Remove highlight
          </button>
        </div>,
        document.body,
      )}

      <Group orientation="horizontal">
      <Panel defaultSize={20} minSize={12}>
      {/* Reading queue sidebar */}
      <aside style={{ height: "100%", background: "var(--bg-2)", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        {/* Header */}
        <div style={{ padding: "10px 10px 8px", borderBottom: "1px solid var(--rule)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
            <button className="btn ghost sm" onClick={onBack} style={{ padding: "4px 8px" }}>
              <ArrowLeft size={11} /> Research
            </button>
            <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{queue.length} papers</span>
          </div>
          {/* Search */}
          <div style={{ position: "relative", marginBottom: 6 }}>
            <Search size={11} style={{ position: "absolute", left: 7, top: 7, color: "var(--ink-4)" }} />
            <input
              className="input"
              value={queueSearch}
              onChange={(e) => setQueueSearch(e.target.value)}
              placeholder="Filter papers…"
              style={{ paddingLeft: 24, fontSize: 11, padding: "5px 8px 5px 24px" }}
            />
          </div>
          {/* Filter pills */}
          <div style={{ display: "flex", gap: 3, marginBottom: 5 }}>
            {([["all", "All"], ["pinned", "Pinned"], ["pdf", "PDF"]] as const).map(([val, label]) => (
              <button
                key={val}
                onClick={() => setQueueFilter(val)}
                style={{
                  appearance: "none", flex: 1, cursor: "pointer", padding: "3px 0",
                  borderRadius: 5, fontSize: 10, fontWeight: 600,
                  border: `1px solid ${queueFilter === val ? "color-mix(in oklab, var(--accent) 35%, var(--rule))" : "var(--rule)"}`,
                  background: queueFilter === val ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                  color: queueFilter === val ? "var(--accent)" : "var(--ink-3)",
                  display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 3,
                }}
              >
                {val === "pinned" && <Star size={9} />}
                {val === "pdf" && <FileText size={9} />}
                {label}
              </button>
            ))}
          </div>
          {/* Advanced filters toggle */}
          <button
            onClick={() => setShowAdvanced(!showAdvanced)}
            style={{
              appearance: "none", width: "100%", cursor: "pointer", padding: "3px 6px",
              borderRadius: 5, fontSize: 10, fontWeight: 500,
              border: `1px solid ${(advPublisher || advQuartile || advMinSjr || advMinCitations || advPaperType) ? "color-mix(in oklab, var(--accent) 40%, var(--rule))" : "var(--rule)"}`,
              background: (advPublisher || advQuartile || advMinSjr || advMinCitations || advPaperType) ? "color-mix(in oklab, var(--accent) 8%, transparent)" : "transparent",
              color: (advPublisher || advQuartile || advMinSjr || advMinCitations || advPaperType) ? "var(--accent)" : "var(--ink-3)",
              display: "flex", alignItems: "center", justifyContent: "space-between",
            }}
          >
            <span style={{ display: "flex", alignItems: "center", gap: 3 }}>
              <SlidersHorizontal size={9} /> Advanced · Sort
            </span>
            <ChevronDown size={9} style={{ transform: showAdvanced ? "rotate(180deg)" : "none", transition: "transform .15s" }} />
          </button>
          {showAdvanced && (
            <div style={{ marginTop: 5, display: "flex", flexDirection: "column", gap: 4 }}>
              {/* Sort */}
              <div style={{ display: "flex", gap: 2 }}>
                {[["relevance", "Rel"], ["year", "Year"], ["citations", "Cites"], ["sjr", "SJR"]].map(([v, l]) => (
                  <button key={v} onClick={() => setResearchLibraryFilters({ sortBy: v })}
                    style={{ appearance: "none", flex: 1, cursor: "pointer", padding: "2px 0", borderRadius: 4, fontSize: 9.5, fontWeight: 600,
                      border: `1px solid ${sortBy === v ? "var(--accent)" : "var(--rule)"}`,
                      background: sortBy === v ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
                      color: sortBy === v ? "var(--accent)" : "var(--ink-3)", fontFamily: "var(--font-mono)",
                    }}>{l}</button>
                ))}
              </div>
              {/* Quartile */}
              <div style={{ display: "flex", gap: 2, flexWrap: "wrap" }}>
                {["Q1","Q2","Q3","Q4","Unranked"].map((q) => (
                  <button key={q} onClick={() => setResearchLibraryFilters({ advQuartile: advQuartile === q ? "" : q })}
                    style={{ appearance: "none", cursor: "pointer", padding: "2px 5px", borderRadius: 4, fontSize: 9.5, fontWeight: 600,
                      border: `1px solid ${advQuartile === q ? "var(--accent)" : "var(--rule)"}`,
                      background: advQuartile === q ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
                      color: advQuartile === q ? "var(--accent)" : "var(--ink-3)", fontFamily: "var(--font-mono)",
                    }}>{q}</button>
                ))}
              </div>
              {/* Type */}
              <div style={{ display: "flex", gap: 2, flexWrap: "wrap" }}>
                {[["", "All types"], ["journal-article", "Journal"], ["proceedings-article", "Conference"]].map(([val, label]) => (
                  <button key={val} onClick={() => setResearchLibraryFilters({ advPaperType: advPaperType === val ? "" : val })}
                    style={{ appearance: "none", cursor: "pointer", padding: "2px 5px", borderRadius: 4, fontSize: 9.5, fontWeight: 600,
                      border: `1px solid ${advPaperType === val && val !== "" ? "var(--accent)" : "var(--rule)"}`,
                      background: advPaperType === val && val !== "" ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
                      color: advPaperType === val && val !== "" ? "var(--accent)" : "var(--ink-3)", fontFamily: "var(--font-mono)",
                    }}>{label}</button>
                ))}
              </div>
              {/* Min citations */}
              <input className="input" type="number" min="0" value={advMinCitations}
                onChange={(e) => setResearchLibraryFilters({ advMinCitations: e.target.value })}
                placeholder="Min citations" style={{ fontSize: 10, padding: "3px 6px" }} />
              {/* Min SJR */}
              <input className="input" type="number" step="0.1" min="0" value={advMinSjr}
                onChange={(e) => setResearchLibraryFilters({ advMinSjr: e.target.value })}
                placeholder="Min SJR score" style={{ fontSize: 10, padding: "3px 6px" }} />
              {(advPublisher || advQuartile || advMinSjr || advMinCitations || advPaperType || sortBy !== "relevance") && (
                <button onClick={() => setResearchLibraryFilters({ advPublisher: "", advQuartile: "", advMinSjr: "", advMinCitations: "", advPaperType: "", sortBy: "relevance" })}
                  style={{ appearance: "none", border: "none", background: "transparent", color: "var(--err)", fontSize: 9.5, cursor: "pointer", padding: 0, textAlign: "left" }}>
                  Clear all
                </button>
              )}
            </div>
          )}
        </div>
        {/* Paper list */}
        <div style={{ flex: 1, overflow: "auto", padding: "4px 6px" }}>
          {(() => {
            const q = queueSearch.toLowerCase();
            let visible = queue.filter((p) => {
              if (q && !p.title.toLowerCase().includes(q) && !p.authors.toLowerCase().includes(q)) return false;
              if (queueFilter === "pinned" && !p.pinned) return false;
              if (queueFilter === "pdf" && !p.has_pdf && !p.has_full_text) return false;
              if (advQuartile) {
                if (advQuartile === "Unranked" && p.sjr_quartile) return false;
                if (advQuartile !== "Unranked" && p.sjr_quartile !== advQuartile) return false;
              }
              if (advMinSjr) { const min = parseFloat(advMinSjr); if (!isNaN(min) && (p.sjr ?? 0) < min) return false; }
              if (advMinCitations) { const min = parseInt(advMinCitations); if (!isNaN(min) && p.citations < min) return false; }
              if (advPaperType && advQuartile !== "Unranked") { if (p.paper_type !== advPaperType) return false; }
              return true;
            });
            if (sortBy === "year") visible.sort((a, b) => (b.year ?? 0) - (a.year ?? 0));
            else if (sortBy === "citations") visible.sort((a, b) => b.citations - a.citations);
            else if (sortBy === "sjr") visible.sort((a, b) => (b.sjr ?? 0) - (a.sjr ?? 0));
            else visible.sort((a, b) => b.score - a.score);

            if (queue.length === 0) return (
              <div style={{ padding: "20px 10px", textAlign: "center", color: "var(--ink-4)", fontSize: 11 }}>
                No papers indexed yet. Use Research mode to search and add papers.
              </div>
            );
            if (visible.length === 0) return (
              <div style={{ padding: "16px 10px", textAlign: "center", color: "var(--ink-4)", fontSize: 11 }}>
                No papers match this filter.
              </div>
            );
            return visible.map((p) => (
              <button
                key={p.id}
                onClick={() => onSelectPaper(p.id)}
                style={{
                  appearance: "none", cursor: "pointer", textAlign: "left", width: "100%",
                  padding: "7px 9px", borderRadius: 6, marginBottom: 2,
                  border: `1px solid ${p.id === paper?.id ? "color-mix(in oklab, var(--accent) 35%, var(--rule))" : "transparent"}`,
                  background: p.id === paper?.id ? "color-mix(in oklab, var(--accent) 8%, var(--paper))" : "transparent",
                  display: "flex", flexDirection: "column", gap: 3,
                }}
              >
                <div style={{ fontSize: 11.5, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3 }}>
                  {p.title.length > 55 ? p.title.slice(0, 55) + "…" : p.title}
                </div>
                <div style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                  {p.authors.split(",")[0]}{p.year ? ` · ${p.year}` : ""}
                </div>
                {p.venue && (
                  <div style={{ fontSize: 9.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {p.venue}{p.sjr_quartile ? ` · ${p.sjr_quartile}` : ""}
                  </div>
                )}
                <div style={{ display: "flex", alignItems: "center", gap: 5 }}>
                  {p.citations > 0 && (
                    <span style={{ fontSize: 9.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
                      cited by {p.citations.toLocaleString()}
                    </span>
                  )}
                  <span style={{ flex: 1 }} />
                  {p.has_pdf
                    ? <FileText size={9} style={{ color: "var(--ok)", flexShrink: 0 }} />
                    : p.has_full_text
                      ? <BookOpen size={9} style={{ color: "var(--ok)", flexShrink: 0 }} />
                      : null}
                  {p.pinned && <Star size={9} style={{ color: "var(--warn)", flexShrink: 0 }} />}
                </div>
              </button>
            ));
          })()}
        </div>
      </aside>
      </Panel>

      <Separator className="w-1 transition-colors hover:bg-[var(--accent-2)]" style={{ backgroundColor: "var(--rule)" }} />

      <Panel defaultSize={40} minSize={20}>
      {/* Paper viewer */}
      <main style={{ height: "100%", overflow: "auto", background: "var(--bg)", display: "flex", justifyContent: "center", padding: "30px 20px 60px", position: "relative" }}>
        {!paper ? (
          /* Empty state — no paper selected */
          <div style={{ width: "min(100%, 720px)", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 16, color: "var(--ink-4)" }}>
            <Upload size={40} style={{ opacity: 0.3 }} />
            <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink-3)" }}>No paper selected</div>
            <div style={{ fontSize: 12, textAlign: "center", lineHeight: 1.5 }}>
              Index papers in Research mode, then come here to read.<br />
              Or upload a PDF directly.
            </div>
            <button
              className="btn"
              style={{ gap: 6 }}
              onClick={handleUploadClick}
              disabled={uploading || !canEditText}
              title={!canEditText ? writeTooltip : undefined}
            >
              <Upload size={13} /> {uploading ? "Uploading…" : "Upload PDF"}
            </button>
          </div>
        ) : (
        <div style={{ width: "min(100%, 720px)" }}>
          {askAIContext && paper && (
            <AskWithAIPanel
              projectId={projectId}
              paperId={paper.id}
              selectedText={askAIContext.text}
              page={askAIContext.page}
              abstract={!paper.has_pdf ? (paper.abstract ?? undefined) : undefined}
              anchor={askAIContext.x != null && askAIContext.y != null ? { x: askAIContext.x, y: askAIContext.y } : undefined}
              onClose={() => setAskAIContext(null)}
            />
          )}
          {/* Floating toolbar */}
          <div style={{
            position: "sticky", top: 0, zIndex: 5, marginBottom: 18,
            background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 9,
            boxShadow: "0 8px 22px -10px rgba(26,24,20,0.25), 0 1px 0 rgba(255,255,255,0.6) inset",
            padding: "8px 12px", display: "flex", alignItems: "center", gap: 8,
          }}>
            <Highlighter size={13} style={{ color: "var(--ink-3)" }} />
            <span style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", textTransform: "uppercase", letterSpacing: ".06em" }}>
              Highlight color
            </span>
            {HL_COLORS.map((c) => (
              <button
                key={c.id}
                onClick={() => setActiveColor(c.id)}
                title={c.label}
                style={{
                  appearance: "none", border: `2px solid ${activeColor === c.id ? "var(--ink)" : "transparent"}`,
                  width: 22, height: 22, borderRadius: 6, padding: 0, background: c.color, cursor: "pointer",
                }}
              />
            ))}
            <span style={{ flex: 1 }} />
            {!paper.has_pdf && !uploading && (
              fullText ? (
                <span style={{ fontSize: 10.5, color: "var(--ok)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 4 }}>
                  <FileText size={11} /> Full text
                </span>
              ) : (
                <span style={{ fontSize: 10.5, color: "var(--warn)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 4 }}>
                  <AlertTriangle size={11} /> No PDF
                </span>
              )
            )}
            {uploadError && (
              <span style={{ fontSize: 10.5, color: "var(--err)", fontFamily: "var(--font-mono)" }}>{uploadError}</span>
            )}
            {/* Chat lock works off the retrieval index, which a scraped patent
                now has just like a PDF — so offer it for both. */}
            {(paper.has_pdf || fullText) && (
              <button
                className="btn ghost sm"
                onClick={onToggleLock}
                title={isLocked ? "Stop chatting with this document" : "Lock chat to this document"}
                style={isLocked ? { background: "color-mix(in oklab, var(--accent) 12%, transparent)", color: "var(--accent)" } : undefined}
              >
                <MessageSquare size={11} /> {isLocked ? "Chatting with this" : "Chat with this"}
              </button>
            )}
            {/* A patent has no PDF to upload — the scrape is its body. */}
            {!fullText && (
              <button className="btn ghost sm" onClick={handleUploadClick} disabled={uploading}>
                <Upload size={11} /> {uploading ? "Uploading…" : paper.has_pdf ? "Replace PDF" : "Upload PDF"}
              </button>
            )}
            {paper.link && (
              <a href={paper.link} target="_blank" rel="noopener noreferrer" className="btn ghost sm">
                <ExternalLink size={11} />
              </a>
            )}
          </div>

          {/* Paper body */}
          <article style={{
            background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
            padding: "48px 56px", boxShadow: "var(--shadow-1)",
            fontFamily: "Georgia, serif", color: "var(--ink-2)", lineHeight: 1.65,
          }}>
            <div style={{ fontFamily: "var(--font-ui)", fontSize: 11, color: "var(--ink-3)", fontWeight: 600, letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 10 }}>
              {paper.venue} · {paper.year}
            </div>
            <h1 style={{ fontFamily: "var(--font-serif)", fontSize: 30, lineHeight: 1.15, margin: "0 0 8px", color: "var(--ink)", fontWeight: 500 }}>
              {paper.title}
            </h1>
            <div style={{ fontSize: 14, color: "var(--ink-3)", marginBottom: 24, fontFamily: "var(--font-ui)" }}>
              {paper.authors}
            </div>

            {paper.abstract && (
              <div
                onMouseUp={handleAbstractMouseUp}
                onContextMenu={handleAbstractContextMenu}
                style={{ padding: "12px 16px", background: "color-mix(in oklab, var(--ink) 4%, transparent)", borderRadius: 8, marginBottom: 22, fontSize: 13.5, lineHeight: 1.6, userSelect: "text", cursor: "text" }}
              >
                <strong style={{ fontFamily: "var(--font-ui)", fontSize: 11, color: "var(--ink-3)", letterSpacing: ".06em", textTransform: "uppercase", display: "block", marginBottom: 5 }}>
                  Abstract
                </strong>
                {renderHighlightedText(
                  paper.abstract,
                  highlights.filter((h) => h.paper_id === paper.id && h.page === 0),
                  canEditText
                    ? (id, e) => {
                        if ((window.getSelection()?.toString().trim().length ?? 0) > 0) return; // mid-selection, not a click
                        e.stopPropagation();
                        setHlRemovePopup({ x: e.clientX, y: e.clientY, id });
                      }
                    : undefined,
                )}
              </div>
            )}

            {!paper.abstract && (
              <div style={{ padding: "16px", background: "color-mix(in oklab, var(--warn) 8%, transparent)", borderRadius: 8, marginBottom: 22, fontSize: 13, color: "var(--ink-3)", fontStyle: "italic", textAlign: "center" }}>
                Abstract not available for this paper.
              </div>
            )}

            {sourceNotice && (
              <div style={{
                padding: "8px 11px", marginBottom: 10, borderRadius: 8, fontSize: 11.5,
                fontFamily: "var(--font-ui)", color: "var(--ink-3)",
                background: "color-mix(in oklab, var(--warn) 10%, transparent)",
                border: "1px solid color-mix(in oklab, var(--warn) 30%, var(--rule))",
                display: "flex", alignItems: "center", gap: 7,
              }}>
                <span style={{ flex: 1 }}>{sourceNotice}</span>
                <button className="btn ghost sm icon" onClick={() => setSourceNotice(null)} title="Dismiss">
                  <X size={11} />
                </button>
              </div>
            )}

            {!pdfStreamUrl && fullText ? (
              /* Scraped body (patents). Same page-0 convention as the abstract
                 block above, so highlights and Ask with AI need no new plumbing. */
              <div
                onMouseUp={handleAbstractMouseUp}
                onContextMenu={handleAbstractContextMenu}
                style={{ userSelect: "text", cursor: "text" }}
              >
                {splitTextSections(fullText).map((sec) => (
                  <section key={sec.name} style={{ marginBottom: 26 }}>
                    <h2 style={{
                      fontFamily: "var(--font-ui)", fontSize: 11, color: "var(--ink-3)", fontWeight: 600,
                      letterSpacing: ".06em", textTransform: "uppercase", margin: "0 0 8px",
                      paddingBottom: 5, borderBottom: "1px solid var(--rule)",
                    }}>
                      {sec.name}
                    </h2>
                    {sec.paragraphs.map((para, i) => {
                      const body = renderHighlightedText(
                        para.text,
                        highlights.filter((h) => h.paper_id === paper.id && h.page === 0),
                        canEditText
                          ? (id, e) => {
                              if ((window.getSelection()?.toString().trim().length ?? 0) > 0) return;
                              e.stopPropagation();
                              setHlRemovePopup({ x: e.clientX, y: e.clientY, id });
                            }
                          : undefined,
                      );
                      return (
                        <div key={i} style={{ display: "flex", gap: 12, margin: "0 0 12px" }}>
                          {/* Paragraph number in the margin — present on patent
                              descriptions, absent on abstracts and claims. */}
                          <span style={{
                            flex: "0 0 44px", textAlign: "right", fontFamily: "var(--font-mono)",
                            fontSize: 10.5, color: "var(--ink-4)", paddingTop: 4, userSelect: "none",
                          }}>
                            {para.num ?? ""}
                          </span>
                          {para.isTable ? (
                            <pre style={{
                              flex: 1, minWidth: 0, overflowX: "auto", margin: 0, padding: "8px 10px",
                              background: "color-mix(in oklab, var(--ink) 4%, transparent)",
                              borderRadius: 6, fontFamily: "var(--font-mono)", fontSize: 11.5,
                              lineHeight: 1.5, whiteSpace: "pre",
                            }}>
                              {body}
                            </pre>
                          ) : (
                            <p style={{ flex: 1, minWidth: 0, margin: 0, fontSize: 14.5, lineHeight: 1.7 }}>
                              {body}
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </section>
                ))}
              </div>
            ) : pdfStreamUrl ? (
              <PaperPdfViewer
                url={pdfStreamUrl}
                token={token ?? ""}
                title={paper.title}
                highlightTarget={highlightTarget}
                highlights={highlights
                  .filter((h) => h.paper_id === paper.id && h.page > 0)
                  .map((h) => ({ id: h.id, quote: h.quote, page: h.page, color: HL_COLOR_MAP[h.color] ?? h.color }))}
                colors={HL_COLORS}
                canHighlight={canEditText}
                hasHighlights={highlights.some((h) => h.paper_id === paper.id && h.page > 0)}
                onTextSelect={handleTextSelect}
                onAskWithAI={handleAskWithAI}
                onHighlight={addHighlight}
                onHighlightMiss={handleHighlightMiss}
                onRemoveHighlight={removeHighlight}
                onDownloadHighlighted={handleDownloadHighlighted}
              />
            ) : (
              <div style={{ fontSize: 13, color: "var(--ink-4)", fontStyle: "italic", textAlign: "center", padding: "40px 0", display: "flex", flexDirection: "column", alignItems: "center", gap: 12 }}>
                <Upload size={28} style={{ opacity: 0.25 }} />
                {paper.has_pdf
                  ? "Loading PDF…"
                  : fullTextLoading
                    ? "Loading text…"
                    : "Upload a PDF to read the full paper here."}
                {!paper.has_pdf && !fullTextLoading && (
                  <button className="btn sm" onClick={handleUploadClick} disabled={uploading}>
                    <Upload size={12} /> {uploading ? "Uploading…" : "Upload PDF"}
                  </button>
                )}
              </div>
            )}
          </article>
        </div>
        )}
      </main>
      </Panel>

      <Separator className="w-1 transition-colors hover:bg-[var(--accent-2)]" style={{ backgroundColor: "var(--rule)" }} />

      <Panel defaultSize={20} minSize={12}>
      {/* Notes panel */}
      <aside style={{ height: "100%", background: "var(--bg-2)", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <div style={{ padding: "10px 10px 8px", borderBottom: "1px solid var(--rule)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
            <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
              Notes · {notes.length}
            </div>
            <Filter size={11} style={{ color: "var(--ink-4)" }} />
          </div>
          {/* Filter tabs */}
          <div style={{ display: "flex", gap: 3 }}>
            {(["all", "paper"] as const).map((f) => (
              <button
                key={f}
                onClick={() => setNoteFilter(f)}
                style={{
                  appearance: "none", flex: 1, cursor: "pointer",
                  padding: "3px 0", borderRadius: 5, fontSize: 10.5, fontWeight: 600,
                  border: `1px solid ${noteFilter === f ? "color-mix(in oklab, var(--accent) 35%, var(--rule))" : "var(--rule)"}`,
                  background: noteFilter === f ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                  color: noteFilter === f ? "var(--accent)" : "var(--ink-3)",
                }}
              >
                {f === "all" ? "All notes" : "This paper"}
              </button>
            ))}
          </div>
        </div>

        {/* Note composer */}
        <div style={{ padding: 10, borderBottom: "1px solid var(--rule)" }}>
          {/* Quote preview from PDF selection */}
          {pendingQuote && (
            <div style={{
              marginBottom: 6, padding: "5px 8px", borderLeft: "2px solid var(--accent)",
              background: "color-mix(in oklab, var(--accent) 6%, transparent)",
              borderRadius: "0 6px 6px 0", fontSize: 10.5, color: "var(--ink-3)",
              display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 4,
            }}>
              <span style={{ lineHeight: 1.4, flex: 1 }}>
                <span style={{ fontWeight: 600, fontFamily: "var(--font-mono)", color: "var(--accent)" }}>p.{pendingQuote.page} · </span>
                "{pendingQuote.text.length > 80 ? pendingQuote.text.slice(0, 80) + "…" : pendingQuote.text}"
              </span>
              <button
                onClick={() => setPendingQuote(null)}
                style={{ appearance: "none", border: "none", background: "transparent", cursor: "pointer", color: "var(--ink-4)", padding: 0, flexShrink: 0, fontSize: 14, lineHeight: 1 }}
              >×</button>
            </div>
          )}
          <div style={{ background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 9 }}>
            <input
              value={noteSubject}
              onChange={(e) => setNoteSubject(e.target.value)}
              placeholder={canEditText ? "Subject (optional)" : "Viewers can't add notes"}
              disabled={!canEditText}
              title={!canEditText ? writeTooltip : undefined}
              style={{ width: "100%", padding: "8px 10px 4px", background: "transparent", border: "none", borderBottom: "1px solid var(--rule)", outline: "none", fontFamily: "var(--font-ui)", fontSize: 11.5, fontWeight: 600, color: "var(--ink)" }}
            />
            <textarea
              ref={noteTextareaRef}
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
              placeholder={canEditText ? "Write your note…" : "Read-only — ask the owner for editor access to add notes."}
              disabled={!canEditText}
              title={!canEditText ? writeTooltip : undefined}
              rows={2}
              style={{ width: "100%", padding: "6px 10px", background: "transparent", border: "none", outline: "none", resize: "none", fontFamily: "var(--font-ui)", fontSize: 12, color: "var(--ink)", minHeight: 44 }}
            />
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "4px 8px 6px" }}>
              <div style={{ display: "flex", gap: 3 }}>
                {HL_COLORS.map((c) => (
                  <button
                    key={c.id}
                    onClick={() => setActiveColor(c.id)}
                    title={c.label}
                    style={{
                      appearance: "none", border: `2px solid ${activeColor === c.id ? "var(--ink)" : "transparent"}`,
                      width: 14, height: 14, borderRadius: 4, padding: 0, background: c.color, cursor: "pointer",
                    }}
                  />
                ))}
              </div>
              <button
                onClick={addNote}
                className="btn sm primary"
                disabled={!noteText.trim() || !canEditText}
                title={!canEditText ? writeTooltip : undefined}
                style={{ padding: "4px 9px" }}
              >
                Save
              </button>
            </div>
          </div>
        </div>

        {/* Notes list */}
        <div style={{ flex: 1, overflow: "auto", padding: "8px 10px", display: "flex", flexDirection: "column", gap: 6 }}>
          {(() => {
            const visible = noteFilter === "paper"
              ? notes.filter((n) => n.paper_id === paper?.id)
              : notes;
            if (visible.length === 0) return (
              <div style={{ padding: "20px 12px", textAlign: "center", color: "var(--ink-4)", fontSize: 12 }}>
                {noteFilter === "paper" ? "No notes for this paper yet." : "No notes yet. Add one above."}
              </div>
            );
            return visible.map((n) => (
              <div
                key={n.id}
                onClick={() => {
                  if (n.quote && n.page) setHighlightTarget({ quote: n.quote, page: n.page });
                }}
                style={{
                  padding: "8px 10px", border: "1px solid var(--rule)", borderRadius: 8,
                  background: "var(--paper)",
                  cursor: n.quote ? "pointer" : "default",
                  transition: "border-color .15s",
                }}
                title={n.quote ? `Click to jump to p.${n.page} in PDF` : undefined}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 5, marginBottom: 4 }}>
                  <span style={{ width: 10, height: 10, borderRadius: 3, flexShrink: 0, background: HL_COLORS.find((c) => c.id === n.color)?.color || "var(--accent)" }} />
                  {n.subject ? (
                    <span style={{ fontSize: 11, fontWeight: 600, color: "var(--ink)", flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {n.subject}
                    </span>
                  ) : <span style={{ flex: 1 }} />}
                  {n.page && (
                    <span style={{ fontSize: 9.5, color: "var(--accent)", fontFamily: "var(--font-mono)", fontWeight: 600 }}>p.{n.page}</span>
                  )}
                  <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{n.time}</span>
                  <button
                    title="Delete note"
                    onClick={(e) => { e.stopPropagation(); removeNote(n.id); }}
                    style={{
                      appearance: "none", border: "none", background: "transparent", cursor: "pointer",
                      color: "var(--ink-4)", padding: 2, marginLeft: 2, display: "grid", placeItems: "center",
                      borderRadius: 4, flexShrink: 0, lineHeight: 0,
                    }}
                    onMouseEnter={(e) => { e.currentTarget.style.color = "var(--err)"; }}
                    onMouseLeave={(e) => { e.currentTarget.style.color = "var(--ink-4)"; }}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
                {n.quote && (
                  <div style={{
                    fontSize: 10.5, color: "var(--ink-3)", fontStyle: "italic",
                    borderLeft: "2px solid var(--accent)", paddingLeft: 6, marginBottom: 5, lineHeight: 1.35,
                  }}>
                    "{n.quote.length > 100 ? n.quote.slice(0, 100) + "…" : n.quote}"
                  </div>
                )}
                <div style={{ fontSize: 12, color: "var(--ink-2)", lineHeight: 1.45 }}>{n.text}</div>
                {noteFilter === "all" && n.paper_title && (
                  <div style={{ marginTop: 4, fontSize: 9.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {n.paper_title.length > 40 ? n.paper_title.slice(0, 40) + "…" : n.paper_title}
                  </div>
                )}
              </div>
            ));
          })()}
        </div>

        <div style={{ padding: "8px 12px", borderTop: "1px solid var(--rule)", fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)", display: "flex", justifyContent: "space-between" }}>
          <span>{notes.length} notes</span>
          <button className="btn ghost sm" style={{ padding: "2px 6px", fontSize: 10 }}><Download size={10} /></button>
        </div>
      </aside>
      </Panel>

      <Separator className="w-1 transition-colors hover:bg-[var(--accent-2)]" style={{ backgroundColor: "var(--rule)" }} />

      <Panel defaultSize={20} minSize={15}>
      {/* Chat panel */}
      <div style={{ height: "100%", overflow: "hidden" }}>
        <ResearchChat projectId={projectId} onSourceClick={handleSourceClick} />
      </div>
      </Panel>
      </Group>
    </div>
  );
}
