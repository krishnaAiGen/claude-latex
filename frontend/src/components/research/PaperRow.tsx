"use client";

import { useState } from "react";
import { Star, Trash2, ExternalLink, Upload, BookOpen, AlertTriangle, FileText, Download, Loader2 } from "lucide-react";
import type { ResearchPaperData } from "@/lib/types";

const SOURCE_COLORS: Record<string, string> = {
  "arXiv": "#B31B1B",
  "IEEE Xplore": "#00629B",
  "PubMed": "#326295",
  "Springer": "#000000",
  "ACM": "#0085CA",
  "Nature": "#006633",
};

interface Props {
  paper: ResearchPaperData;
  selected: boolean;
  onSelect: () => void;
  onPin: () => void;
  onDelete: () => void;
  onOpenRead?: () => void;
  // Fetch the open-access PDF from source and store it (no manual upload).
  // Resolves + downloads server-side; rejects with a readable message when no
  // PDF is available. Omitted (undefined) for viewers so the button hides.
  onFetchPdf?: () => Promise<void>;
  // Manual PDF fallback: open the "attach PDF" modal (upload file / paste URL) for
  // a paper with no auto-resolvable PDF. Omitted for viewers so the "No PDF" chip
  // stays a static badge.
  onManualPdf?: () => void;
  // Set to false for viewer role — disables Pin and Delete with a tooltip
  // explaining why. Pin = PATCH /research/papers/{id}; Delete = DELETE same.
  // Backend rejects both for viewers; this just keeps the UI consistent.
  canMutate?: boolean;
  mutateTooltip?: string;
}

export default function PaperRow({
  paper,
  selected,
  onSelect,
  onPin,
  onDelete,
  onOpenRead,
  onFetchPdf,
  onManualPdf,
  canMutate = true,
  mutateTooltip = "",
}: Props) {
  const [showFullAbstract, setShowFullAbstract] = useState(false);
  const [fetchingPdf, setFetchingPdf] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);

  const handleFetchPdf = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!onFetchPdf || fetchingPdf) return;
    setFetchingPdf(true);
    setPdfError(null);
    try {
      await onFetchPdf();
    } catch (err) {
      setPdfError(err instanceof Error ? err.message : "Couldn't fetch PDF");
    } finally {
      setFetchingPdf(false);
    }
  };

  // Show the one-click fetch button only when an open-access PDF is actually
  // known to exist (pdf_url populated at save time or by "Find PDFs"). Gating on
  // pdf_url — not doi — keeps the button off papers that have no PDF, and means
  // the click just downloads a known URL (no live Semantic Scholar lookup).
  const canFetchPdf = !!onFetchPdf && !paper.has_pdf && !!paper.pdf_url && !paper.has_full_text;
  // A patent has no PDF anywhere, but its scraped description + claims are stored
  // and readable — so it gets the same Read affordance a PDF paper gets, and
  // never a "Get PDF" button for a file that doesn't exist.
  const isReadable = paper.has_pdf || !!paper.has_full_text;
  const sourceColor = SOURCE_COLORS[paper.source || ""] || "var(--ink-3)";
  const firstAuthor = paper.authors.split(",")[0];
  const hasMoreAuthors = paper.authors.includes(",");

  return (
    <div
      onClick={onSelect}
      style={{
        padding: "9px 10px",
        borderRadius: 8,
        marginBottom: 4,
        cursor: "pointer",
        border: `1px solid ${selected ? "color-mix(in oklab, var(--accent) 40%, var(--rule))" : "transparent"}`,
        background: selected ? "color-mix(in oklab, var(--accent) 8%, var(--paper))" : "transparent",
        transition: "background .12s, border-color .12s",
      }}
      onMouseEnter={(e) => { if (!selected) e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 3%, var(--paper))"; }}
      onMouseLeave={(e) => { if (!selected) e.currentTarget.style.background = "transparent"; }}
    >
      {/* Title + source badge */}
      <div style={{ display: "flex", alignItems: "flex-start", gap: 6 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--ink)", lineHeight: 1.32 }}>
            {paper.pinned && <Star size={10} fill="var(--accent-3)" style={{ color: "var(--accent-3)", marginRight: 4, verticalAlign: "baseline" }} />}
            {paper.title}
          </div>
          <div style={{ fontSize: 11, color: "var(--ink-3)", marginTop: 2, fontFamily: "var(--font-mono)", display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <span>{firstAuthor}{hasMoreAuthors ? " et al." : ""}</span>
            <span>·</span>
            <span>{paper.year}</span>
            <span>·</span>
            <span>{paper.venue}</span>
          </div>
        </div>
        {paper.source && (
          <span style={{
            fontSize: 9, padding: "1px 6px", borderRadius: 3, fontFamily: "var(--font-mono)", fontWeight: 500,
            color: sourceColor, border: `1px solid ${sourceColor}33`, background: "transparent", flexShrink: 0,
            letterSpacing: ".04em", textTransform: "uppercase",
          }}>
            {paper.source}
          </span>
        )}
        {/* One-click Read — jumps straight to reading mode. Shown for anything
            with a readable body: a stored PDF, or scraped patent text. */}
        {isReadable && onOpenRead && (
          <button
            onClick={(e) => { e.stopPropagation(); onOpenRead(); }}
            title={paper.has_pdf ? "Read PDF" : "Read full text"}
            style={{
              appearance: "none", cursor: "pointer", flexShrink: 0,
              display: "inline-flex", alignItems: "center", justifyContent: "center",
              width: 22, height: 22, borderRadius: 5,
              border: "1px solid color-mix(in oklab, var(--accent) 35%, var(--rule))",
              background: "color-mix(in oklab, var(--accent) 10%, transparent)",
              color: "var(--accent)",
            }}
          >
            <BookOpen size={12} />
          </button>
        )}
      </div>

      {/* Tags + status */}
      <div style={{ display: "flex", alignItems: "center", gap: 5, marginTop: 6, flexWrap: "wrap" }}>
        {(paper.tags || []).slice(0, 2).map((t) => (
          <span key={t} style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ink) 6%, transparent)", color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
            {t}
          </span>
        ))}
        {/* A readable paper that's already been chunked+embedded is instant to
            deep-read; an un-indexed one costs a few seconds on first read. The dot
            explains that latency difference before the user hits it. */}
        {isReadable && paper.sections_json && (
          <span
            title="Indexed — the assistant can read inside this instantly"
            style={{ fontSize: 9.5, color: "var(--ok)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 3 }}
          >
            ● indexed
          </span>
        )}
        {paper.has_pdf ? (
          <span style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ok) 12%, transparent)", color: "var(--ok)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 3 }}>
            <FileText size={9} /> PDF
          </span>
        ) : paper.has_full_text ? (
          /* Scraped body (patents). Reads like the PDF badge because it means the
             same thing to the user: the whole document is here to read. */
          <span style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ok) 12%, transparent)", color: "var(--ok)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 3 }}>
            <BookOpen size={9} /> Full text
          </span>
        ) : canFetchPdf ? (
          <button
            onClick={handleFetchPdf}
            disabled={fetchingPdf}
            title={pdfError || "Download the open-access PDF and sync it to this paper"}
            style={{
              appearance: "none", cursor: fetchingPdf ? "default" : "pointer",
              fontSize: 9.5, padding: "1px 6px", borderRadius: 3, fontFamily: "var(--font-mono)",
              display: "inline-flex", alignItems: "center", gap: 3,
              border: `1px solid ${pdfError ? "var(--err)" : "color-mix(in oklab, var(--accent) 40%, var(--rule))"}`,
              background: "color-mix(in oklab, var(--accent) 8%, transparent)",
              color: pdfError ? "var(--err)" : "var(--accent)",
            }}
          >
            {fetchingPdf
              ? <><Loader2 size={9} className="animate-spin" /> Fetching…</>
              : pdfError
                ? <><AlertTriangle size={9} /> Retry PDF</>
                : <><Download size={9} /> Get PDF</>}
          </button>
        ) : onManualPdf ? (
          <button
            onClick={(e) => { e.stopPropagation(); onManualPdf(); }}
            title="Attach a PDF — upload a file or fetch from a URL"
            style={{
              appearance: "none", cursor: "pointer",
              fontSize: 9.5, padding: "1px 6px", borderRadius: 3, fontFamily: "var(--font-mono)",
              display: "inline-flex", alignItems: "center", gap: 3,
              border: "1px solid color-mix(in oklab, var(--warn) 30%, var(--rule))",
              background: "color-mix(in oklab, var(--warn) 14%, transparent)", color: "var(--warn)",
            }}
          >
            <Upload size={9} /> Add PDF
          </button>
        ) : (
          <span style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--warn) 14%, transparent)", color: "var(--warn)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 3 }}>
            <AlertTriangle size={9} /> No PDF
          </span>
        )}
        {/* SJR quartile / value badges hidden — the SCImago metadata is currently
            unreliable, so showing Q1/Q2/SJR would mislead. Re-enable once the
            venue-ranking lookup is trustworthy. */}
        <span style={{ fontSize: 9.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginLeft: "auto" }}>
          cited by {paper.citations.toLocaleString()}
        </span>
      </div>

      {/* Expanded section when selected */}
      {selected && (
        <div className="fadein" style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid color-mix(in oklab, var(--ink) 8%, transparent)" }}>
          {paper.abstract ? (
            <div style={{ fontSize: 11.5, color: "var(--ink-2)", lineHeight: 1.5, marginBottom: 8 }}>
              {showFullAbstract ? paper.abstract : paper.abstract.slice(0, 120) + (paper.abstract.length > 120 ? "…" : "")}
              {paper.abstract.length > 120 && (
                <button
                  onClick={(e) => { e.stopPropagation(); setShowFullAbstract(!showFullAbstract); }}
                  style={{ appearance: "none", border: "none", background: "transparent", color: "var(--accent)", fontSize: 11.5, cursor: "pointer", marginLeft: 4, padding: 0 }}
                >
                  {showFullAbstract ? "less" : "more"}
                </button>
              )}
            </div>
          ) : (
            <div style={{ fontSize: 11, color: "var(--ink-4)", marginBottom: 8, fontStyle: "italic" }}>Abstract not retrieved.</div>
          )}
          <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
            {onOpenRead && (
              <button className="btn sm" onClick={(e) => { e.stopPropagation(); onOpenRead(); }}>
                <BookOpen size={11} /> Read
              </button>
            )}
            <button
              className="btn sm"
              onClick={(e) => { e.stopPropagation(); onPin(); }}
              disabled={!canMutate}
              title={canMutate ? undefined : mutateTooltip}
            >
              <Star size={11} fill={paper.pinned ? "var(--accent-3)" : "none"} style={{ color: paper.pinned ? "var(--accent-3)" : "currentColor" }} />
              {paper.pinned ? "Pinned" : "Pin"}
            </button>
            {paper.link && (
              <a href={paper.link} target="_blank" rel="noopener noreferrer" className="btn sm" onClick={(e) => e.stopPropagation()}>
                <ExternalLink size={11} /> Source
              </a>
            )}
            <button
              className="btn sm ghost"
              onClick={(e) => { e.stopPropagation(); onDelete(); }}
              disabled={!canMutate}
              title={canMutate ? undefined : mutateTooltip}
              style={{ color: "var(--err)", marginLeft: "auto", opacity: canMutate ? 1 : 0.4 }}
            >
              <Trash2 size={11} />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
