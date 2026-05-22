"use client";

import { useState } from "react";
import { Star, Trash2, ExternalLink, Upload, BookOpen, AlertTriangle, FileText } from "lucide-react";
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
  canMutate = true,
  mutateTooltip = "",
}: Props) {
  const [showFullAbstract, setShowFullAbstract] = useState(false);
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
      </div>

      {/* Tags + status */}
      <div style={{ display: "flex", alignItems: "center", gap: 5, marginTop: 6, flexWrap: "wrap" }}>
        {(paper.tags || []).slice(0, 2).map((t) => (
          <span key={t} style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ink) 6%, transparent)", color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
            {t}
          </span>
        ))}
        {paper.has_pdf ? (
          <span style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ok) 12%, transparent)", color: "var(--ok)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 3 }}>
            <FileText size={9} /> PDF
          </span>
        ) : (
          <span style={{ fontSize: 9.5, padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--warn) 14%, transparent)", color: "var(--warn)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 3 }}>
            <AlertTriangle size={9} /> No PDF
          </span>
        )}
        {paper.core_rank ? (
          <span style={{
            fontSize: 9, padding: "1px 5px", borderRadius: 3, fontFamily: "var(--font-mono)", fontWeight: 700,
            background: paper.core_rank === "A+" ? "color-mix(in oklab, var(--ok) 14%, transparent)"
              : paper.core_rank === "A" ? "color-mix(in oklab, var(--accent) 12%, transparent)"
              : paper.core_rank === "B" ? "color-mix(in oklab, var(--accent-2) 14%, transparent)"
              : "color-mix(in oklab, var(--ink) 6%, transparent)",
            color: paper.core_rank === "A+" ? "var(--ok)"
              : paper.core_rank === "A" ? "var(--accent)"
              : paper.core_rank === "B" ? "var(--accent-2)"
              : "var(--ink-3)",
          }}>
            {paper.core_rank} (CS)
          </span>
        ) : paper.sjr_quartile ? (
          <span style={{
            fontSize: 9, padding: "1px 5px", borderRadius: 3, fontFamily: "var(--font-mono)", fontWeight: 600,
            background: paper.sjr_quartile === "Q1" ? "color-mix(in oklab, var(--ok) 14%, transparent)"
              : paper.sjr_quartile === "Q2" ? "color-mix(in oklab, var(--accent) 12%, transparent)"
              : "color-mix(in oklab, var(--ink) 6%, transparent)",
            color: paper.sjr_quartile === "Q1" ? "var(--ok)"
              : paper.sjr_quartile === "Q2" ? "var(--accent)"
              : "var(--ink-3)",
          }}>
            {paper.sjr_quartile}
          </span>
        ) : null}
        {paper.sjr != null && (
          <span style={{ fontSize: 9, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
            SJR {paper.sjr.toFixed(1)}
          </span>
        )}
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
