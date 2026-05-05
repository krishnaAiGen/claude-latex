"use client";

import { Trash2, ExternalLink, FileText } from "lucide-react";
import type { ResearchPaperData } from "@/lib/types";

interface Props {
  paper: ResearchPaperData;
  onDelete: (id: string) => void;
  onClick: (paper: ResearchPaperData) => void;
}

export default function PaperCard({ paper, onDelete, onClick }: Props) {
  const hasAbstract = paper.abstract && paper.abstract.length > 0;

  return (
    <div
      onClick={() => onClick(paper)}
      style={{
        padding: "10px 12px",
        borderBottom: "1px solid var(--rule)",
        cursor: "pointer",
        transition: "background .15s",
      }}
      onMouseEnter={(e) => (e.currentTarget.style.background = "color-mix(in oklab, var(--accent-2) 6%, transparent)")}
      onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
    >
      {/* Title */}
      <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3, marginBottom: 4 }}>
        <FileText size={11} style={{ color: "var(--accent-2)", marginRight: 4, verticalAlign: "-1px" }} />
        {paper.title.length > 80 ? paper.title.slice(0, 80) + "..." : paper.title}
      </div>

      {/* Meta line */}
      <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
        {paper.year && <span>{paper.year}</span>}
        {paper.venue && (
          <span style={{
            padding: "1px 4px", borderRadius: 3, fontSize: 9,
            background: "color-mix(in oklab, var(--accent-2) 12%, transparent)",
            color: "var(--accent-2)",
          }}>
            {paper.venue.length > 20 ? paper.venue.slice(0, 20) + "..." : paper.venue}
          </span>
        )}
        {paper.citations > 0 && <span>{paper.citations} cit.</span>}
        <div style={{ flex: 1 }} />
        {paper.link && (
          <a
            href={paper.link}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(e) => e.stopPropagation()}
            style={{ color: "var(--ink-4)" }}
          >
            <ExternalLink size={10} />
          </a>
        )}
        <button
          onClick={(e) => { e.stopPropagation(); onDelete(paper.id); }}
          style={{ background: "none", border: "none", cursor: "pointer", padding: 0, color: "var(--ink-4)" }}
          title="Remove from collection"
        >
          <Trash2 size={10} />
        </button>
      </div>

      {/* Abstract preview */}
      {hasAbstract && (
        <div style={{ fontSize: 10, color: "var(--ink-3)", marginTop: 4, lineHeight: 1.4, overflow: "hidden", maxHeight: 28 }}>
          {paper.abstract!.slice(0, 120)}...
        </div>
      )}
    </div>
  );
}
