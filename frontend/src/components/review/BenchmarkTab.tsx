"use client";

import { useState } from "react";
import { ExternalLink } from "lucide-react";
import type { BenchmarkPaper, DimensionScore } from "@/lib/types";
import { REVIEW_AGENTS } from "@/lib/reviewConstants";

const FIELD_AVG: Record<string, number> = {
  novelty: 3.4, rigor: 3.6, clarity: 3.2, soundness: 3.5,
};

type SubTab = "references" | "category" | "comparison";
type SortKey = "similarity" | "year" | "citations";

const CONTEXT_LABELS: Record<string, { label: string; color: string; description: string }> = {
  paper_local: { label: "Paper Local", color: "var(--accent)", description: "Same topic, same venue" },
  paper_global: { label: "Paper Global", color: "var(--accent-2)", description: "Same topic, any venue" },
  paper_methodology: { label: "Methodology", color: "var(--accent-3)", description: "Same method, any venue" },
  not_paper_local: { label: "Venue Standard", color: "var(--warn)", description: "Different topic, same venue" },
};

interface Props {
  benchmarks: BenchmarkPaper[];
  scores: Record<string, DimensionScore>;
}

export default function BenchmarkTab({ benchmarks, scores }: Props) {
  const [subTab, setSubTab] = useState<SubTab>("references");
  const [sort, setSort] = useState<SortKey>("citations");

  const sorted = [...benchmarks].sort((a, b) =>
    sort === "year" ? b.year - a.year :
    sort === "citations" ? b.citations - a.citations :
    b.similarity - a.similarity
  );

  // Group by context type
  const groups: Record<string, BenchmarkPaper[]> = {};
  for (const p of benchmarks) {
    const ct = p.context_type || "paper_global";
    if (!groups[ct]) groups[ct] = [];
    groups[ct].push(p);
  }

  return (
    <div style={{ maxWidth: 1200, margin: "0 auto" }}>
      {/* Sub-tab selector */}
      <div style={{ display: "flex", gap: 3, background: "var(--bg-2)", border: "1px solid var(--rule)", borderRadius: 7, padding: 3, marginBottom: 16, width: "fit-content" }}>
        {([
          { id: "references" as SubTab, label: "References" },
          { id: "category" as SubTab, label: "By Category" },
          { id: "comparison" as SubTab, label: "Comparison" },
        ]).map(t => {
          const on = subTab === t.id;
          return (
            <button key={t.id} onClick={() => setSubTab(t.id)} style={{
              padding: "6px 14px", borderRadius: 5, border: "none", cursor: "pointer",
              fontSize: 12, fontWeight: 600,
              background: on ? "var(--bg)" : "transparent",
              color: on ? "var(--ink)" : "var(--ink-3)",
              boxShadow: on ? "0 0 0 1px var(--rule)" : "none",
            }}>
              {t.label}
            </button>
          );
        })}
      </div>

      {/* Sub-tab: References — numbered list of all papers */}
      {subTab === "references" && (
        <div>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
            <h3 style={{ margin: 0, fontFamily: "var(--font-serif)", fontSize: 24, letterSpacing: "-0.01em" }}>
              {benchmarks.length} benchmark papers
            </h3>
            <div style={{ display: "flex", gap: 3, background: "var(--bg-2)", border: "1px solid var(--rule)", borderRadius: 7, padding: 3 }}>
              {(["citations", "similarity", "year"] as SortKey[]).map(id => {
                const on = sort === id;
                return (
                  <button key={id} onClick={() => setSort(id)} style={{
                    padding: "4px 10px", borderRadius: 5, border: "none", cursor: "pointer",
                    fontSize: 11, fontFamily: "var(--font-mono)", fontWeight: 600,
                    background: on ? "var(--bg)" : "transparent",
                    color: on ? "var(--ink)" : "var(--ink-3)",
                    boxShadow: on ? "0 0 0 1px var(--rule)" : "none",
                    textTransform: "capitalize",
                  }}>
                    {id}
                  </button>
                );
              })}
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {sorted.map((p, i) => {
              const ctx = CONTEXT_LABELS[p.context_type || "paper_global"];
              return (
                <div key={p.id} className="card" style={{ padding: "10px 14px", display: "flex", alignItems: "flex-start", gap: 12 }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--ink-4)", fontWeight: 600, minWidth: 24, textAlign: "right", paddingTop: 2 }}>
                    {i + 1}.
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 3, flexWrap: "wrap" }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: ctx?.color || "var(--ink-4)", fontWeight: 700, padding: "1px 5px", borderRadius: 3, background: `color-mix(in oklab, ${ctx?.color || "var(--ink-4)"} 12%, transparent)` }}>
                        {p.id}
                      </span>
                      <span style={{ fontSize: 11, color: "var(--ink-2)", fontFamily: "var(--font-mono)" }}>{p.venue} · {p.year}</span>
                      <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{p.citations.toLocaleString()} cites</span>
                    </div>
                    <div style={{ fontSize: 13.5, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3, marginBottom: 2 }}>
                      {p.link ? (
                        <a href={p.link} target="_blank" rel="noopener noreferrer" style={{ color: "var(--ink)", textDecoration: "none" }}
                          onMouseEnter={e => { e.currentTarget.style.color = "var(--accent-3)"; }}
                          onMouseLeave={e => { e.currentTarget.style.color = "var(--ink)"; }}
                        >
                          {p.title} <ExternalLink size={11} style={{ display: "inline", verticalAlign: "middle", opacity: 0.5 }} />
                        </a>
                      ) : p.title}
                    </div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>{p.authors}</div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Sub-tab: By Category — grouped by context_type */}
      {subTab === "category" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
          {(["paper_local", "paper_global", "paper_methodology", "not_paper_local"] as const).map(ct => {
            const papers = groups[ct];
            if (!papers || papers.length === 0) return null;
            const ctx = CONTEXT_LABELS[ct];
            return (
              <div key={ct}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
                  <span style={{ width: 8, height: 8, borderRadius: 2, background: ctx.color }} />
                  <span style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)" }}>{ctx.label}</span>
                  <span style={{ fontSize: 11, color: "var(--ink-3)" }}>— {ctx.description}</span>
                  <span className="chip" style={{ fontSize: 10, marginLeft: 4 }}>{papers.length}</span>
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(290px, 1fr))", gap: 8 }}>
                  {papers.map(p => (
                    <div key={p.id} className="card" style={{ padding: 12 }}>
                      <div style={{ display: "flex", alignItems: "baseline", gap: 6, marginBottom: 4 }}>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: ctx.color, fontWeight: 600 }}>{p.id}</span>
                        <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{p.year} · {p.citations} cites</span>
                      </div>
                      <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3, marginBottom: 2 }}>
                        {p.link ? (
                          <a href={p.link} target="_blank" rel="noopener noreferrer" style={{ color: "var(--ink)", textDecoration: "none" }}
                            onMouseEnter={e => { e.currentTarget.style.color = "var(--accent-3)"; }}
                            onMouseLeave={e => { e.currentTarget.style.color = "var(--ink)"; }}
                          >
                            {p.title} <ExternalLink size={10} style={{ display: "inline", verticalAlign: "middle", opacity: 0.5 }} />
                          </a>
                        ) : p.title}
                      </div>
                      <div style={{ fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>{p.authors}</div>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Sub-tab: Comparison — visual chart (existing) */}
      {subTab === "comparison" && (
        <div className="card" style={{ padding: 20, background: "var(--bg-2)" }}>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 12 }}>
            your paper vs the field
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 16 }}>
            {REVIEW_AGENTS.map(a => {
              const you = scores[a.id]?.score ?? 0;
              const maxScore = scores[a.id]?.of ?? 5;
              const field = FIELD_AVG[a.id] ?? 3.5;
              const delta = you - field;
              const pctYou = (you / maxScore) * 100;
              const pctField = (field / maxScore) * 100;
              return (
                <div key={a.id}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 6 }}>
                    <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>{a.label}</div>
                    <div style={{ fontSize: 11, color: delta >= 0 ? "var(--ok)" : "var(--err)", fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                      {delta >= 0 ? "+" : ""}{delta.toFixed(1)}
                    </div>
                  </div>
                  <div style={{ position: "relative", height: 30, background: "var(--bg)", borderRadius: 4, border: "1px solid var(--rule)", overflow: "hidden" }}>
                    <div style={{ position: "absolute", left: `${Math.max(0, pctField - 15)}%`, width: "30%", top: 0, bottom: 0, background: `color-mix(in oklab, ${a.color} 15%, transparent)` }} />
                    <div style={{ position: "absolute", left: `${pctField}%`, top: 0, bottom: 0, width: 1, background: "var(--ink-3)" }} />
                    <div style={{ position: "absolute", left: `${pctYou}%`, top: 0, bottom: 0, width: 3, background: a.color, transform: "translateX(-50%)", boxShadow: `0 0 0 3px color-mix(in oklab, ${a.color} 25%, transparent)`, borderRadius: 2 }} />
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginTop: 3 }}>
                    <span>you {you.toFixed(1)}</span>
                    <span>field {field.toFixed(1)}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
