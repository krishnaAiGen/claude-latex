"use client";

import type { ReviewStrength, BenchmarkPaper } from "@/lib/types";

const SIGNIFICANCE_META: Record<string, { label: string; color: string }> = {
  groundbreaking: { label: "Groundbreaking", color: "var(--ok)" },
  major:          { label: "Major",          color: "var(--accent-2)" },
  minor:          { label: "Minor",          color: "var(--ink-4)" },
};

/** Parse text and make [PL1], [PG3] etc. clickable links */
function CitedText({ text, benchmarks }: { text: string; benchmarks?: BenchmarkPaper[] }) {
  if (!benchmarks || benchmarks.length === 0) return <>{text}</>;

  const parts = text.split(/(\[(?:PL|PG|PM|NL|B|F|V)\d+\])/g);
  return (
    <>
      {parts.map((part, i) => {
        const match = part.match(/^\[((?:PL|PG|PM|NL|B|F|V)\d+)\]$/);
        if (match) {
          const id = match[1];
          const paper = benchmarks.find(b => b.id === id);
          if (paper?.link) {
            return (
              <a key={i} href={paper.link} target="_blank" rel="noopener noreferrer"
                onClick={e => e.stopPropagation()}
                style={{ color: "var(--ok)", fontWeight: 600, textDecoration: "underline", textDecorationColor: "color-mix(in oklab, var(--ok) 40%, transparent)", cursor: "pointer" }}
                title={paper.title}
              >[{id}]</a>
            );
          }
          return <span key={i} style={{ fontWeight: 600, color: "var(--ok)" }}>[{id}]</span>;
        }
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

interface Props {
  strength: ReviewStrength;
  benchmarks?: BenchmarkPaper[];
}

export default function StrengthCard({ strength: s, benchmarks }: Props) {
  const sig = SIGNIFICANCE_META[s.significance] || SIGNIFICANCE_META.minor;

  return (
    <div
      className="fadein"
      style={{
        textAlign: "left", padding: "10px 12px", borderRadius: 7, width: "100%",
        background: "color-mix(in oklab, var(--ok) 3%, var(--bg-2))",
        border: "1px solid color-mix(in oklab, var(--ok) 20%, var(--rule))",
        display: "flex", flexDirection: "column", gap: 5,
      }}
    >
      {/* Top row: significance + agent */}
      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
        <span style={{
          fontSize: 10, fontWeight: 700, letterSpacing: ".06em", textTransform: "uppercase",
          color: sig.color, padding: "1px 6px", borderRadius: 3,
          background: `color-mix(in oklab, ${sig.color} 12%, transparent)`,
        }}>
          {sig.label}
        </span>
        {s.agent && (
          <span style={{ fontSize: 10.5, fontWeight: 600, color: "var(--ink-3)", padding: "1px 6px", borderRadius: 3, background: "var(--bg-2)" }}>
            {s.agent}
          </span>
        )}
      </div>

      {/* Title */}
      <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3 }}>
        {s.title}
      </div>

      {/* Body with citations */}
      <div style={{ fontSize: 12, color: "var(--ink-3)", lineHeight: 1.45 }}>
        <CitedText text={s.body} benchmarks={benchmarks} />
      </div>

      {/* Related benchmarks */}
      {s.relatedBenchmarks && s.relatedBenchmarks.length > 0 && (
        <div style={{ display: "flex", gap: 4, alignItems: "center", fontSize: 11, color: "var(--ink-3)", marginTop: 2 }}>
          <span style={{ fontFamily: "var(--font-mono)" }}>cited:</span>
          {s.relatedBenchmarks.map(bid => {
            const paper = benchmarks?.find(b => b.id === bid);
            return paper?.link ? (
              <a key={bid} href={paper.link} target="_blank" rel="noopener noreferrer"
                className="chip" style={{ fontSize: 10, padding: "1px 6px", borderColor: "var(--ok)", color: "var(--ok)", cursor: "pointer", textDecoration: "none" }}
                title={paper.title}
              >{bid}</a>
            ) : (
              <span key={bid} className="chip" style={{ fontSize: 10, padding: "1px 6px", borderColor: "var(--ok)", color: "var(--ok)" }}>{bid}</span>
            );
          })}
        </div>
      )}
    </div>
  );
}
