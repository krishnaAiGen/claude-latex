"use client";

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { Search, Library, Upload, Star, FileText, RefreshCw, SlidersHorizontal, ChevronDown, Lock, Loader2, FileSearch, Boxes } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { fetchAllResearchPapers, deleteResearchPaper, updatePaper, fetchPaperPdfFromSource, refreshPdfAvailability } from "@/lib/api";
import PaperRow from "./PaperRow";
import UploadPaperModal from "./UploadPaperModal";
import AttachPdfModal from "./AttachPdfModal";
import type { ResearchPaperData } from "@/lib/types";

interface Props {
  projectId: string;
  highlightPaperId?: string | null;
  onOpenVisualize?: () => void;
  onReadPaper?: (paperId: string) => void;
}

export default function PaperLibrary({ projectId, highlightPaperId, onOpenVisualize, onReadPaper }: Props) {
  const { researchPapers, setResearchPapers, removeResearchPaper, researchLibraryFilters, setResearchLibraryFilters } = useEditorStore();
  // The library shows the ACTIVE CHAT's papers. Switching tabs bumps
  // researchPapersVersion (see setActiveResearchConversation), which refetches below.
  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  const { query, filter, sortBy, advPublisher, advQuartile, advMinSjr, advMinCitations, advPaperType, advCoreRank } = researchLibraryFilters;
  const setQuery = (v: string) => setResearchLibraryFilters({ query: v });
  const setFilter = (v: string) => setResearchLibraryFilters({ filter: v });
  const setSortBy = (v: string) => setResearchLibraryFilters({ sortBy: v });
  const setAdvPublisher = (v: string) => setResearchLibraryFilters({ advPublisher: v });
  const setAdvQuartile = (v: string) => setResearchLibraryFilters({ advQuartile: v });
  const setAdvPaperType = (v: string) => setResearchLibraryFilters({ advPaperType: v });
  const setAdvCoreRank = (v: string) => setResearchLibraryFilters({ advCoreRank: v });
  const setAdvMinSjr = (v: string) => setResearchLibraryFilters({ advMinSjr: v });
  const setAdvMinCitations = (v: string) => setResearchLibraryFilters({ advMinCitations: v });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showUpload, setShowUpload] = useState(false);
  const [attachPaper, setAttachPaper] = useState<ResearchPaperData | null>(null);
  const [findingPdfs, setFindingPdfs] = useState(false);
  const [findResult, setFindResult] = useState<string | null>(null);
  const rowRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  // Viewers can browse + filter the paper collection but can't add / delete /
  // pin / edit. Backend already returns 403 for those mutations; this gates
  // the UI so they aren't clickable in the first place.
  const { canEditText, effectiveRole, hasFeature, canFetchPdfs } = useEntitlements();
  // Advanced research filters (Q1/SJR/citations/publisher) are a Pro feature.
  // Filtering is client-side, so this is the only gate — lock the control and
  // never open the panel for non-Pro users.
  const canUseAdvFilters = hasFeature("research_filters_advanced");
  // Knowledge graph ("Visualize papers") is a Plus+ feature (plus/pro/unlimited).
  const canUseGraph = hasFeature("research_graph");
  const canMutate = canEditText;
  const mutateTooltip = effectiveRole === "viewer"
    ? "Viewers can't modify the research collection. Ask the project owner for editor access."
    : "Action not available with your current role.";

  // When a citation is clicked, expand + scroll to the highlighted paper
  useEffect(() => {
    if (!highlightPaperId) return;
    setSelectedId(highlightPaperId);
    // Clear filters so the paper is visible
    setResearchLibraryFilters({ query: "", filter: "all" });
    setTimeout(() => {
      rowRefs.current.get(highlightPaperId)?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 80);
  }, [highlightPaperId, setResearchLibraryFilters]);

  const conversationsLoaded = useEditorStore((s) => s.researchConversationsLoaded);
  const loadPapers = useCallback(() => {
    // WAIT for the conversation to resolve before fetching. `activeConversationId`
    // is null both while the conversation list is still loading and when there
    // genuinely isn't one, and the API reads a missing conversation_id as "the
    // whole project" (research.py — writing mode depends on that fallback). So
    // fetching during the loading window returns EVERY paper in the project,
    // including ones belonging to other chats and ones the post-answer prune
    // already unlinked from this one. A moment later the conversation resolves,
    // the scoped refetch runs, and they all vanish.
    //
    // That is the "papers show up and then disappear, reload brings them back"
    // report: the reload is showing the wrong, wider set, and the narrowing is
    // the correct answer arriving late.
    if (!conversationsLoaded) return;
    // Scoped to the ACTIVE CHAT: each chat has its own collection, so a new chat shows
    // an empty library until papers are found or imported.
    fetchAllResearchPapers(projectId, undefined, activeConversationId)
      .then((r) => setResearchPapers(r.papers))
      .catch(() => {});
  }, [projectId, activeConversationId, conversationsLoaded, setResearchPapers]);

  // Refetch on mount AND whenever the backend bumps the version (post-answer
  // prune deletes uncited papers server-side).
  const researchPapersVersion = useEditorStore((s) => s.researchPapersVersion);
  useEffect(() => { loadPapers(); }, [loadPapers, researchPapersVersion]);

  // Refresh when research processing ENDS — but only on a real true→false
  // transition, not on the initial false (which would double-fetch on mount,
  // adding to the load-time connection burst). The mount effect above already
  // does the first load.
  const isProcessing = useEditorStore((s) => s.isResearchProcessing);
  const wasProcessingRef = useRef(false);
  useEffect(() => {
    const was = wasProcessingRef.current;
    wasProcessingRef.current = isProcessing;
    if (was && !isProcessing) {
      const t = setTimeout(loadPapers, 1000);
      return () => clearTimeout(t);
    }
  }, [isProcessing, loadPapers]);

  // Auto-resolve PDF availability for papers indexed without it — e.g. saved
  // from chat by the agent, which doesn't check OpenAlex. Runs a FAST, DOI-only
  // pass (one free batch call, no slow title search) whenever the set of
  // unresolved papers changes, so the "Get PDF" button appears on chat-indexed
  // papers without the user clicking "Find PDFs". The signature guard stops it
  // re-running once the resolvable papers are handled (no-PDF rows stay stable).
  const autoResolveSigRef = useRef("");
  useEffect(() => {
    if (!canFetchPdfs) return; // owner/editor only — skip for roles without collection access.
    // Skip anything already readable — a patent with scraped text has no PDF to
    // find anywhere, so hunting one for it is a wasted lookup on every load.
    const pending = researchPapers.filter((p) => !p.has_pdf && !p.pdf_url && !p.has_full_text && (p.doi || p.title));
    if (pending.length === 0) return;
    const sig = `${pending.length}:${pending.slice(0, 3).map((p) => p.id).join(",")}`;
    if (sig === autoResolveSigRef.current) return;
    autoResolveSigRef.current = sig;
    refreshPdfAvailability(projectId, { titleFallback: false })
      .then((r) => { if (r.updated > 0) loadPapers(); })
      .catch(() => {});
  }, [researchPapers, canFetchPdfs, projectId, loadPapers]);

  // Compute tag counts
  const tagCounts = useMemo(() => {
    const c: Record<string, number> = {};
    researchPapers.forEach((p) => (p.tags || []).forEach((t) => (c[t] = (c[t] || 0) + 1)));
    return c;
  }, [researchPapers]);

  // Unique publishers for dropdown
  const publishers = useMemo(() => {
    const set = new Set<string>();
    researchPapers.forEach((p) => { if (p.publisher) set.add(p.publisher); });
    return [...set].sort();
  }, [researchPapers]);

  const activeAdvFilterCount = [advPublisher, advQuartile, advMinSjr, advMinCitations, advPaperType /*, advCoreRank*/].filter(Boolean).length;

  // Filter + sort
  const visible = useMemo(() => {
    let xs = [...researchPapers];
    // Text search
    if (query) {
      const q = query.toLowerCase();
      xs = xs.filter((p) => p.title.toLowerCase().includes(q) || (p.abstract || "").toLowerCase().includes(q) || p.authors.toLowerCase().includes(q));
    }
    // Category filter
    if (filter === "pinned") xs = xs.filter((p) => p.pinned);
    // "Readable" = has a body to open in Read Mode: a PDF, or scraped patent text.
    else if (filter === "pdf") xs = xs.filter((p) => p.has_pdf || p.has_full_text);
    else if (filter.startsWith("tag:")) {
      const tag = filter.slice(4);
      xs = xs.filter((p) => (p.tags || []).includes(tag));
    }
    // Advanced filters (Pro-only) — skip entirely for non-Pro so stale persisted
    // filters from a prior Pro period don't keep silently filtering after downgrade.
    if (canUseAdvFilters) {
      if (advPublisher) xs = xs.filter((p) => p.publisher === advPublisher);
      if (advQuartile) {
        if (advQuartile === "Unranked") xs = xs.filter((p) => !p.sjr_quartile);
        else xs = xs.filter((p) => p.sjr_quartile === advQuartile);
      }
      if (advMinSjr) { const min = parseFloat(advMinSjr); if (!isNaN(min)) xs = xs.filter((p) => (p.sjr || 0) >= min); }
      if (advMinCitations) { const min = parseInt(advMinCitations); if (!isNaN(min)) xs = xs.filter((p) => p.citations >= min); }
      if (advPaperType && advQuartile !== "Unranked") xs = xs.filter((p) => p.paper_type === advPaperType);
      // if (advCoreRank) xs = xs.filter((p) => p.core_rank === advCoreRank); // disabled — logic needs refinement
    }
    // Sort
    if (sortBy === "year") xs.sort((a, b) => (b.year || 0) - (a.year || 0));
    else if (sortBy === "citations") xs.sort((a, b) => b.citations - a.citations);
    else if (sortBy === "sjr") xs.sort((a, b) => (b.sjr || 0) - (a.sjr || 0));
    else xs.sort((a, b) => b.score - a.score);
    return xs;
  }, [researchPapers, query, filter, sortBy, advPublisher, advQuartile, advMinSjr, advMinCitations, advPaperType, advCoreRank, canUseAdvFilters]);

  const handleDelete = async (id: string) => {
    try { await deleteResearchPaper(projectId, id, activeConversationId); removeResearchPaper(id); } catch { /* */ }
  };
  // Fetch + store the open-access PDF, then refresh so has_pdf flips to true.
  // Errors propagate to PaperRow, which surfaces them inline (Retry PDF).
  const handleFetchPdf = async (paper: ResearchPaperData) => {
    await fetchPaperPdfFromSource(projectId, paper.id);
    loadPapers();
  };
  // Batch-check the whole collection for open-access PDFs and store their URLs,
  // so "Get PDF" buttons appear on papers that actually have one.
  const handleFindPdfs = async () => {
    if (findingPdfs) return;
    setFindingPdfs(true);
    setFindResult(null);
    try {
      const r = await refreshPdfAvailability(projectId);
      setFindResult(r.updated > 0 ? `${r.updated} PDF${r.updated === 1 ? "" : "s"} found` : "No new PDFs found");
      if (r.updated > 0) loadPapers();
    } catch {
      setFindResult("Check failed");
    } finally {
      setFindingPdfs(false);
      setTimeout(() => setFindResult(null), 4000);
    }
  };

  const handlePin = async (paper: ResearchPaperData) => {
    try {
      await updatePaper(projectId, paper.id, { pinned: !paper.pinned });
      loadPapers();
    } catch { /* */ }
  };

  const pinnedCount = researchPapers.filter((p) => p.pinned).length;
  const pdfCount = researchPapers.filter((p) => p.has_pdf || p.has_full_text).length;

  const FilterPill = ({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) => (
    <button
      onClick={onClick}
      style={{
        appearance: "none",
        border: `1px solid ${on ? "color-mix(in oklab, var(--accent) 35%, var(--rule))" : "var(--rule)"}`,
        background: on ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
        color: on ? "var(--accent)" : "var(--ink-3)",
        padding: "3px 9px", borderRadius: 999, fontSize: 11, fontWeight: 500, cursor: "pointer",
        display: "inline-flex", alignItems: "center", gap: 4, transition: "all .12s",
      }}
    >
      {children}
    </button>
  );

  return (
    <div style={{ height: "100%", display: "flex", flexDirection: "column", background: "var(--bg-2)", overflow: "hidden" }}>
      {/* Header + search */}
      <div style={{ padding: "12px 12px 8px", borderBottom: "1px solid var(--rule)" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
            Paper Collection
          </div>
          <button
            className="btn icon ghost sm"
            disabled={!canMutate}
            onClick={() => setShowUpload(true)}
            title={canMutate ? "Manual upload" : mutateTooltip}
          >
            <Upload size={12} />
          </button>
        </div>
        <div style={{ position: "relative" }}>
          <Search size={13} style={{ position: "absolute", left: 9, top: 9, color: "var(--ink-4)" }} />
          <input
            className="input"
            style={{ paddingLeft: 30, fontSize: 12.5 }}
            placeholder={`Filter ${researchPapers.length} papers…`}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>

      {/* Filter pills */}
      <div style={{ padding: "8px 10px 6px", display: "flex", gap: 4, flexWrap: "wrap", borderBottom: "1px solid var(--rule)" }}>
        <FilterPill on={filter === "all"} onClick={() => setFilter("all")}>All</FilterPill>
        <FilterPill on={filter === "pinned"} onClick={() => setFilter("pinned")}><Star size={10} /> Pinned</FilterPill>
        <FilterPill on={filter === "pdf"} onClick={() => setFilter("pdf")}><FileText size={10} /> PDF</FilterPill>
        {/* Visualize — opens the 3D knowledge graph. Plus+ only; locked pill routes to billing. */}
        <button
          onClick={() => { if (canUseGraph) onOpenVisualize?.(); else window.location.href = "/billing"; }}
          title={canUseGraph ? "Visualize your papers as a 3D knowledge graph" : "The paper knowledge graph is a Plus feature. Upgrade to Plus or Pro to visualize your library."}
          style={{
            appearance: "none",
            border: `1px solid ${canUseGraph ? "color-mix(in oklab, var(--accent) 35%, var(--rule))" : "var(--rule)"}`,
            background: canUseGraph ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
            color: canUseGraph ? "var(--accent)" : "var(--ink-3)",
            padding: "3px 9px", borderRadius: 999, fontSize: 11, fontWeight: 500, cursor: "pointer",
            display: "inline-flex", alignItems: "center", gap: 4, transition: "all .12s",
            opacity: canUseGraph ? 1 : 0.7,
          }}
        >
          {canUseGraph ? <Boxes size={10} /> : <Lock size={10} />} Visualize
          {!canUseGraph && (
            <span style={{ background: "var(--accent)", color: "white", borderRadius: 99, padding: "0 5px", fontSize: 9, fontWeight: 700, letterSpacing: ".04em" }}>
              PLUS
            </span>
          )}
        </button>
        {Object.entries(tagCounts).slice(0, 3).map(([t, n]) => (
          <FilterPill key={t} on={filter === `tag:${t}`} onClick={() => setFilter(filter === `tag:${t}` ? "all" : `tag:${t}`)}>
            {t} <span style={{ opacity: 0.5 }}>{n}</span>
          </FilterPill>
        ))}
      </div>

      {/* Advanced filters toggle + dropdown */}
      <div style={{ padding: "4px 10px", borderBottom: "1px solid var(--rule)" }}>
        <button
          onClick={() => { if (canUseAdvFilters) setShowAdvanced(!showAdvanced); else window.location.href = "/billing"; }}
          title={canUseAdvFilters ? undefined : "Advanced research filters are a Pro feature. Upgrade to filter by quartile, SJR and citations."}
          style={{
            appearance: "none", border: `1px solid ${activeAdvFilterCount > 0 ? "color-mix(in oklab, var(--accent) 40%, var(--rule))" : "var(--rule)"}`,
            background: activeAdvFilterCount > 0 ? "color-mix(in oklab, var(--accent) 8%, transparent)" : "transparent",
            color: activeAdvFilterCount > 0 ? "var(--accent)" : "var(--ink-3)",
            padding: "3px 8px", borderRadius: 6, fontSize: 11, fontWeight: 500, cursor: "pointer",
            display: "inline-flex", alignItems: "center", gap: 4, width: "100%", justifyContent: "space-between",
            opacity: canUseAdvFilters ? 1 : 0.6,
          }}
        >
          <span style={{ display: "flex", alignItems: "center", gap: 4 }}>
            {canUseAdvFilters ? <SlidersHorizontal size={11} /> : <Lock size={11} />}
            Advanced Filters
            {!canUseAdvFilters && (
              <span style={{ background: "var(--accent)", color: "white", borderRadius: 99, padding: "0 5px", fontSize: 9, fontWeight: 700, letterSpacing: ".04em" }}>
                PRO
              </span>
            )}
            {canUseAdvFilters && activeAdvFilterCount > 0 && (
              <span style={{ background: "var(--accent)", color: "white", borderRadius: 99, padding: "0 5px", fontSize: 9, fontWeight: 700 }}>
                {activeAdvFilterCount}
              </span>
            )}
          </span>
          <ChevronDown size={10} style={{ transform: showAdvanced ? "rotate(180deg)" : "none", transition: "transform .15s" }} />
        </button>

        {canUseAdvFilters && showAdvanced && (
          <div style={{ marginTop: 6, display: "flex", flexDirection: "column", gap: 6, paddingBottom: 4 }}>
            {/* Publisher */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>Publisher</label>
              <select
                value={advPublisher}
                onChange={(e) => setAdvPublisher(e.target.value)}
                className="input"
                style={{ flex: 1, fontSize: 11, padding: "3px 6px" }}
              >
                <option value="">All</option>
                {publishers.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </div>

            {/* Quartile */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>Quartile</label>
              <div style={{ display: "flex", gap: 3 }}>
                {["Q1", "Q2", "Q3", "Q4", "Unranked"].map((q) => (
                  <button
                    key={q}
                    onClick={() => setAdvQuartile(advQuartile === q ? "" : q)}
                    style={{
                      appearance: "none", border: `1px solid ${advQuartile === q ? "var(--accent)" : "var(--rule)"}`,
                      background: advQuartile === q ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "var(--paper)",
                      color: advQuartile === q ? "var(--accent)" : "var(--ink-3)",
                      padding: "2px 7px", borderRadius: 4, fontSize: 10, fontWeight: 600, cursor: "pointer",
                      fontFamily: "var(--font-mono)",
                    }}
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>

            {/* Type */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>Type</label>
              <div style={{ display: "flex", gap: 3 }}>
                {[["journal-article", "Journal"], ["proceedings-article", "Conference"]].map(([val, label]) => (
                  <button key={val} onClick={() => setAdvPaperType(advPaperType === val ? "" : val)}
                    style={{
                      appearance: "none", border: `1px solid ${advPaperType === val ? "var(--accent)" : "var(--rule)"}`,
                      background: advPaperType === val ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "var(--paper)",
                      color: advPaperType === val ? "var(--accent)" : "var(--ink-3)",
                      padding: "2px 7px", borderRadius: 4, fontSize: 10, fontWeight: 600, cursor: "pointer",
                      fontFamily: "var(--font-mono)",
                    }}>{label}</button>
                ))}
              </div>
            </div>

            {/* CS Rank (CORE) */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>CS Rank</label>
              <div style={{ display: "flex", gap: 3, flexWrap: "wrap", alignItems: "center" }}>
                {(["A+", "A", "B", "C"] as const).map((r) => (
                  <button key={r} disabled
                    style={{
                      appearance: "none", cursor: "not-allowed", padding: "2px 7px", borderRadius: 4, fontSize: 10, fontWeight: 700,
                      border: "1px solid var(--rule)", background: "var(--paper)", color: "var(--ink-4)",
                      fontFamily: "var(--font-mono)", opacity: 0.45,
                    }}>{r} (CS)</button>
                ))}
                <span style={{ fontSize: 9, fontFamily: "var(--font-mono)", color: "var(--accent-2)", letterSpacing: ".04em", padding: "1px 5px", borderRadius: 3, border: "1px solid color-mix(in oklab, var(--accent-2) 30%, transparent)", background: "color-mix(in oklab, var(--accent-2) 8%, transparent)" }}>
                  coming soon
                </span>
              </div>
            </div>

            {/* Min SJR */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>Min SJR</label>
              <input
                className="input"
                type="number"
                step="0.1"
                min="0"
                value={advMinSjr}
                onChange={(e) => setAdvMinSjr(e.target.value)}
                placeholder="e.g. 1.0"
                style={{ flex: 1, fontSize: 11, padding: "3px 6px" }}
              />
            </div>

            {/* Min Citations */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>Min Cites</label>
              <input
                className="input"
                type="number"
                min="0"
                value={advMinCitations}
                onChange={(e) => setAdvMinCitations(e.target.value)}
                placeholder="e.g. 50"
                style={{ flex: 1, fontSize: 11, padding: "3px 6px" }}
              />
            </div>

            {/* Sort */}
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <label style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", minWidth: 55 }}>Sort by</label>
              <div style={{ display: "flex", gap: 3, flexWrap: "wrap" }}>
                {[["relevance", "Relevance"], ["year", "Year"], ["citations", "Citations"], ["sjr", "SJR"]].map(([val, label]) => (
                  <button
                    key={val}
                    onClick={() => setSortBy(val)}
                    style={{
                      appearance: "none", border: `1px solid ${sortBy === val ? "var(--accent)" : "var(--rule)"}`,
                      background: sortBy === val ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "var(--paper)",
                      color: sortBy === val ? "var(--accent)" : "var(--ink-3)",
                      padding: "2px 7px", borderRadius: 4, fontSize: 10, fontWeight: 600, cursor: "pointer",
                      fontFamily: "var(--font-mono)",
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {/* Clear */}
            {(activeAdvFilterCount > 0 || sortBy !== "relevance") && (
              <button
                onClick={() => { setAdvPublisher(""); setAdvQuartile(""); setAdvPaperType(""); setAdvCoreRank(""); setAdvMinSjr(""); setAdvMinCitations(""); setSortBy("relevance"); }}
                style={{ appearance: "none", border: "none", background: "transparent", color: "var(--err)", fontSize: 10, cursor: "pointer", padding: 0, textAlign: "left" }}
              >
                Clear all filters
              </button>
            )}
          </div>
        )}
      </div>

      {/* Count bar */}
      <div style={{ padding: "5px 12px", fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
        {visible.length} shown
      </div>

      {/* Paper list */}
      <div style={{ flex: 1, overflow: "auto", padding: "2px 8px 12px" }}>
        {isProcessing && (
          <div style={{ padding: 12, display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ fontSize: 12, color: "var(--accent)", display: "flex", alignItems: "center", gap: 8, fontFamily: "var(--font-mono)" }}>
              <RefreshCw size={12} className="animate-spin" />
              Indexing papers…
            </div>
            {[...Array(4)].map((_, i) => (
              <div key={i} style={{ padding: 10, border: "1px solid var(--rule)", borderRadius: 8, background: "var(--paper)" }}>
                <div style={{ height: 11, borderRadius: 3, width: `${60 + Math.random() * 30}%`, background: "var(--bg-3)", marginBottom: 6 }} />
                <div style={{ height: 9, borderRadius: 3, width: `${40 + Math.random() * 25}%`, background: "var(--bg-3)" }} />
              </div>
            ))}
          </div>
        )}
        {visible.map((p) => (
          <div key={p.id} ref={(el) => { if (el) rowRefs.current.set(p.id, el); else rowRefs.current.delete(p.id); }}>
            <PaperRow
              paper={p}
              selected={selectedId === p.id}
              onSelect={() => setSelectedId(selectedId === p.id ? null : p.id)}
              onPin={() => handlePin(p)}
              onDelete={() => handleDelete(p.id)}
              onOpenRead={(p.has_pdf || p.has_full_text) && onReadPaper ? () => onReadPaper(p.id) : undefined}
              onFetchPdf={canFetchPdfs ? () => handleFetchPdf(p) : undefined}
              onManualPdf={canFetchPdfs ? () => setAttachPaper(p) : undefined}
              canMutate={canMutate}
              mutateTooltip={mutateTooltip}
            />
          </div>
        ))}
        {visible.length === 0 && !isProcessing && (
          <div style={{ padding: "30px 12px", textAlign: "center", color: "var(--ink-4)" }}>
            <div style={{ fontSize: 13, marginBottom: 6 }}>
              {researchPapers.length === 0 ? "No papers yet. Use the chat to search and index papers." : "No papers match this filter."}
            </div>
            {filter !== "all" && (
              <button className="btn sm" onClick={() => setFilter("all")}>Clear filter</button>
            )}
          </div>
        )}
      </div>

      {/* Footer */}
      <div style={{ padding: "8px 12px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
        <span>{pinnedCount} pinned · {pdfCount} readable</span>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {findResult && <span style={{ color: "var(--ink-4)" }}>{findResult}</span>}
          {canFetchPdfs && (
            <button
              className="btn ghost sm"
              onClick={handleFindPdfs}
              disabled={findingPdfs}
              title="Check the collection for open-access PDFs and enable one-click download"
            >
              {findingPdfs ? <Loader2 size={11} className="animate-spin" /> : <FileSearch size={11} />}
              {findingPdfs ? "Finding…" : "Find PDFs"}
            </button>
          )}
          <button className="btn ghost sm" onClick={loadPapers}><RefreshCw size={11} /> Refresh</button>
        </div>
      </div>

      {showUpload && (
        <UploadPaperModal
          projectId={projectId}
          onClose={() => setShowUpload(false)}
          onAdded={loadPapers}
        />
      )}

      {attachPaper && (
        <AttachPdfModal
          projectId={projectId}
          paperId={attachPaper.id}
          paperTitle={attachPaper.title}
          onClose={() => setAttachPaper(null)}
          onDone={loadPapers}
        />
      )}
    </div>
  );
}
