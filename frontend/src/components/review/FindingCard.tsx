"use client";

import { useState } from "react";
import { Sparkles, Code, ChevronRight } from "lucide-react";
import type { ReviewFinding, BenchmarkPaper } from "@/lib/types";
import { REVIEW_AGENTS, FALLBACK_AGENT } from "@/lib/reviewConstants";

const SEVERITY_META: Record<ReviewFinding["severity"], { label: string; color: string }> = {
  critical: { label: "Critical", color: "var(--err)" },
  major:    { label: "Major",    color: "var(--warn)" },
  minor:    { label: "Minor",    color: "var(--accent-2)" },
  nit:      { label: "Nit",      color: "var(--ink-4)" },
};

/** Parse text and make [PL1], [PG3], [PM2], [NL1], [B3] etc. clickable links */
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
              <a
                key={i}
                href={paper.link}
                target="_blank"
                rel="noopener noreferrer"
                onClick={e => e.stopPropagation()}
                style={{
                  color: "var(--accent-3)", fontWeight: 600, textDecoration: "underline",
                  textDecorationColor: "color-mix(in oklab, var(--accent-3) 40%, transparent)",
                  cursor: "pointer",
                }}
                title={paper.title}
              >
                [{id}]
              </a>
            );
          }
          return <span key={i} style={{ fontWeight: 600, color: "var(--accent-2)" }}>[{id}]</span>;
        }
        return <span key={i}>{part}</span>;
      })}
    </>
  );
}

interface Props {
  finding: ReviewFinding;
  active: boolean;
  onClick: () => void;
  compact?: boolean;
  benchmarks?: BenchmarkPaper[];
}

export default function FindingCard({ finding: f, active, onClick, compact, benchmarks }: Props) {
  const agent = REVIEW_AGENTS.find(a => a.id === f.agent) ?? FALLBACK_AGENT;
  const sev = SEVERITY_META[f.severity];

  const [showComingSoon, setShowComingSoon] = useState(false);
  const handleAutoFix = (e: React.MouseEvent) => {
    e.stopPropagation();
    setShowComingSoon(true);
    setTimeout(() => setShowComingSoon(false), 3000);
  };

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(); } }}
      className="fadein"
      style={{
        textAlign: "left", padding: "10px 12px", borderRadius: 9, cursor: "pointer", width: "100%",
        background: active ? "var(--bg-2)" : "transparent",
        border: `1px solid ${active ? agent.color : "var(--rule)"}`,
        boxShadow: active ? `0 0 0 3px color-mix(in oklab, ${agent.color} 12%, transparent)` : "none",
        display: "flex", flexDirection: "column", gap: 5,
        transition: "var(--soft)",
      }}
      onMouseEnter={e => { if (!active) e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 3%, transparent)"; }}
      onMouseLeave={e => { if (!active) e.currentTarget.style.background = "transparent"; }}
    >
      {/* Top row: id + severity + agent + section + confidence */}
      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
        <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-3)", fontWeight: 600 }}>
          {f.id}
        </span>
        <span style={{
          fontSize: 10, fontWeight: 700, letterSpacing: ".06em", textTransform: "uppercase",
          color: sev.color, padding: "1px 6px", borderRadius: 5,
          background: `color-mix(in oklab, ${sev.color} 12%, transparent)`,
        }}>
          {sev.label}
        </span>
        <span style={{
          fontSize: 10.5, fontWeight: 600, color: agent.color, padding: "1px 6px", borderRadius: 5,
          background: `color-mix(in oklab, ${agent.color} 10%, transparent)`,
        }}>
          {agent.label}
        </span>
        <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          {f.section}
        </span>
        <span style={{ marginLeft: "auto", fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          conf {f.confidence.toFixed(2)}
        </span>
      </div>

      {/* Title */}
      <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3 }}>
        {f.title}
      </div>

      {!compact && (
        <>
          {/* Body */}
          <div style={{ fontSize: 12, color: "var(--ink-3)", lineHeight: 1.45 }}>
            <CitedText text={f.body} benchmarks={benchmarks} />
          </div>

          {f.quote && (
            <div style={{
              fontSize: 12, color: "var(--ink-3)", fontStyle: "italic", lineHeight: 1.45, overflowWrap: "anywhere",
              padding: "6px 10px", borderRadius: 10, background: "color-mix(in oklab, var(--ink) 4%, transparent)",
            }}>
              “{f.quote}”
            </div>
          )}

          {/* Expanded: fix + actions */}
          {active && (
            <div className="fadein" style={{
              marginTop: 6, paddingTop: 8,
              borderTop: "1px dashed var(--rule)",
              display: "flex", flexDirection: "column", gap: 8,
            }}>
              <div style={{ fontSize: 11, color: agent.color, fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
                suggested fix
              </div>
              <div style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.5 }}>
                <CitedText text={f.fix} benchmarks={benchmarks} />
              </div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                <button
                  className="btn sm"
                  onClick={handleAutoFix}
                  style={{ background: agent.color, color: "white", borderColor: agent.color, gap: 5 }}
                >
                  <Sparkles size={12} /> Open auto-fix in diff
                </button>
                {f.line != null && (
                  <button
                    className="btn ghost sm"
                    onClick={e => e.stopPropagation()}
                    style={{ gap: 5 }}
                  >
                    <Code size={12} /> Jump to §{f.section.split(" ")[0]}
                  </button>
                )}
                {f.relatedBenchmarks.length > 0 && (
                  <div style={{ display: "flex", gap: 4, alignItems: "center", fontSize: 11, color: "var(--ink-3)", marginLeft: "auto" }}>
                    <span style={{ fontFamily: "var(--font-mono)" }}>related:</span>
                    {f.relatedBenchmarks.map(bid => {
                      const paper = benchmarks?.find(b => b.id === bid);
                      return paper?.link ? (
                        <a key={bid} href={paper.link} target="_blank" rel="noopener noreferrer"
                          onClick={e => e.stopPropagation()}
                          className="chip" style={{ fontSize: 10, padding: "1px 6px", cursor: "pointer", textDecoration: "none", color: "var(--accent-3)", borderColor: "var(--accent-3)" }}
                          title={paper.title}
                        >{bid}</a>
                      ) : (
                        <span key={bid} className="chip" style={{ fontSize: 10, padding: "1px 6px" }}>{bid}</span>
                      );
                    })}
                  </div>
                )}
              </div>
              {showComingSoon && (
                <div className="fadein" style={{ fontSize: 11, color: "var(--accent-2)", fontFamily: "var(--font-mono)", marginTop: 6 }}>
                  Coming soon — auto-fix with diff view is under development.
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* Compact: just chevron hint when not expanded */}
      {compact && (
        <div style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          <ChevronRight size={11} /> {f.section}
        </div>
      )}
    </div>
  );
}
