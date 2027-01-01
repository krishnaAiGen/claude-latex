"use client";

import type { ReviewFinding, ReviewStrength, MetaRecommendation, DimensionScore, BenchmarkPaper } from "@/lib/types";
import { REVIEW_AGENTS, FALLBACK_AGENT } from "@/lib/reviewConstants";
import FindingCard from "./FindingCard";
import StrengthCard from "./StrengthCard";

interface Props {
  findings: ReviewFinding[];
  all: ReviewFinding[];
  meta: MetaRecommendation;
  scores: Record<string, DimensionScore>;
  active: string | null;
  setActive: (id: string | null) => void;
  benchmarks?: BenchmarkPaper[];
  strengths?: ReviewStrength[];
}

export default function MetaReviewTab({ findings, all, meta, scores, active, setActive, benchmarks, strengths }: Props) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1fr", gap: 24, maxWidth: 1200, margin: "0 auto" }}>
      {/* Left: scores + strengths/weaknesses */}
      <div>
        {/* Overall score + verdict */}
        <div className="card" style={{ padding: 18, marginBottom: 16, background: "var(--bg-2)" }}>
          <div style={{ display: "flex", alignItems: "flex-start", gap: 20 }}>
            <div>
              <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
                overall score
              </div>
              <div style={{ fontFamily: "var(--font-serif)", fontSize: 56, lineHeight: 1, letterSpacing: "-0.02em" }}>
                {meta.overall.toFixed(1)}
                <span style={{ color: "var(--ink-4)", fontSize: 24 }}> / 5</span>
              </div>
              <div style={{
                marginTop: 6, fontSize: 13, fontWeight: 700, letterSpacing: ".04em", textTransform: "uppercase",
                fontFamily: "var(--font-mono)",
                color: meta.overall >= 3.8 ? "var(--ok)" : meta.overall >= 2.5 ? "var(--warn)" : "var(--err)",
              }}>
                {meta.verdict.replace(/_/g, " ")}
              </div>
            </div>
            <div style={{ flex: 1, paddingBottom: 8 }}>
              <div style={{ fontSize: 13, color: "var(--ink-2)", lineHeight: 1.55 }}>
                {meta.summary}
              </div>
              {meta.venue_expects && (
                <div style={{ fontSize: 12, color: "var(--ink-3)", lineHeight: 1.5, marginTop: 8 }}>
                  <b style={{ color: "var(--ink-2)" }}>The bar here:</b> {meta.venue_expects}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* The three reviewers of a speed review */}
        {meta.reviewers && meta.reviewers.length > 0 && (
          <div style={{ marginBottom: 22 }}>
            <h3 style={{ margin: "0 0 10px", fontSize: 13, fontWeight: 600, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
              Reviewer reports
            </h3>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {meta.reviewers.map(r => (
                <div key={r.id} className="card" style={{ padding: 14, fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.55 }}>
                  <div style={{ display: "flex", alignItems: "baseline", gap: 8, marginBottom: 4 }}>
                    <span style={{ fontSize: 13.5, fontWeight: 600, color: "var(--ink)" }}>{r.role}</span>
                    <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>confidence {r.confidence.toFixed(2)}</span>
                    <span style={{ marginLeft: "auto", fontFamily: "var(--font-serif)", fontSize: 22, lineHeight: 1, color: "var(--ink)" }}>
                      {r.score.toFixed(1)}<span style={{ color: "var(--ink-4)", fontSize: 12 }}>/5</span>
                    </span>
                  </div>
                  <div>{r.summary}</div>
                  {r.accept_because && <div style={{ marginTop: 6 }}><b style={{ color: "var(--ok)" }}>For:</b> {r.accept_because}</div>}
                  {r.reject_because && <div style={{ marginTop: 4 }}><b style={{ color: "var(--err)" }}>Against:</b> {r.reject_because}</div>}
                  {r.questions.length > 0 && (
                    <ul style={{ margin: "6px 0 0", paddingLeft: 18, listStyle: "disc", color: "var(--ink-3)" }}>
                      {r.questions.map((q, i) => <li key={i}>{q}</li>)}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Acceptance Criteria */}
        {meta.acceptance_criteria && meta.acceptance_criteria.length > 0 && (
          <div className="card" style={{
            padding: 16, marginBottom: 16,
            background: "color-mix(in oklab, var(--accent-3) 4%, var(--bg-2))",
            borderColor: "color-mix(in oklab, var(--accent-3) 25%, var(--rule))",
          }}>
            <div style={{ fontSize: 11, color: "var(--accent-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 10, display: "flex", alignItems: "center", gap: 6 }}>
              <span>What&apos;s needed to get accepted</span>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {meta.acceptance_criteria.map((c, i) => (
                <div key={i} style={{ display: "flex", gap: 8, fontSize: 13, color: "var(--ink-2)", lineHeight: 1.55 }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--accent-3)", fontWeight: 700, flexShrink: 0, marginTop: 2 }}>{i + 1}.</span>
                  <span>{c}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Dimension scores */}
        <h3 style={{ margin: "0 0 10px", fontSize: 13, fontWeight: 600, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
          Dimension scores
        </h3>
        <div style={{ display: "flex", flexDirection: "column", gap: 10, marginBottom: 22 }}>
          {REVIEW_AGENTS.map(a => {
            const s = scores[a.id];
            if (!s) return null;
            const count = all.filter(f => f.agent === a.id).length;
            return (
              <div key={a.id} className="card" style={{ padding: 12 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ width: 8, height: 8, borderRadius: 2, background: a.color }} />
                    <span style={{ fontSize: 13.5, fontWeight: 600, color: "var(--ink)" }}>{a.label}</span>
                    <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>· {count} finding{count === 1 ? "" : "s"}</span>
                  </div>
                  <span style={{ fontFamily: "var(--font-serif)", fontSize: 22, color: "var(--ink)" }}>
                    {s.score.toFixed(1)}<span style={{ color: "var(--ink-4)", fontSize: 12 }}>/{s.of}</span>
                  </span>
                </div>
                <div style={{ height: 5, background: "var(--bg-2)", borderRadius: 5, overflow: "hidden", marginBottom: 6 }}>
                  <div style={{ height: "100%", width: `${(s.score / s.of) * 100}%`, background: a.color, borderRadius: 5 }} />
                </div>
                <div style={{ fontSize: 12, color: "var(--ink-3)", lineHeight: 1.4 }}>{s.label}</div>
              </div>
            );
          })}
        </div>

        {/* Structured Strengths */}
        {strengths && strengths.length > 0 && (
          <div style={{ marginBottom: 16 }}>
            <h3 style={{ margin: "0 0 10px", fontSize: 13, fontWeight: 600, color: "var(--ok)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
              Strengths ({strengths.length})
            </h3>
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {strengths.map((s, i) => (
                <StrengthCard key={i} strength={s} benchmarks={benchmarks} />
              ))}
            </div>
          </div>
        )}

        {/* Meta summary strengths/weaknesses (fallback if no structured strengths) */}
        {(!strengths || strengths.length === 0) && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 16 }}>
            <div className="card" style={{ padding: 14, background: "color-mix(in oklab, var(--ok) 5%, var(--bg-2))", borderColor: "color-mix(in oklab, var(--ok) 20%, var(--rule))" }}>
              <div style={{ fontSize: 11, color: "var(--ok)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 8 }}>strengths</div>
              <ul style={{ margin: 0, paddingLeft: 16, fontSize: 13, color: "var(--ink-2)", lineHeight: 1.55, display: "flex", flexDirection: "column", gap: 5 }}>
                {meta.strengths.map((s, i) => <li key={i}>{s}</li>)}
              </ul>
            </div>
            <div className="card" style={{ padding: 14, background: "color-mix(in oklab, var(--warn) 6%, var(--bg-2))", borderColor: "color-mix(in oklab, var(--warn) 24%, var(--rule))" }}>
              <div style={{ fontSize: 11, color: "var(--warn)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 8 }}>weaknesses</div>
              <ul style={{ margin: 0, paddingLeft: 16, fontSize: 13, color: "var(--ink-2)", lineHeight: 1.55, display: "flex", flexDirection: "column", gap: 5 }}>
                {meta.weaknesses.map((w, i) => <li key={i}>{w}</li>)}
              </ul>
            </div>
          </div>
        )}
      </div>

      {/* Right: action plan + findings list */}
      <div>
        {/* Action plan */}
        <h3 style={{ margin: "0 0 10px", fontSize: 13, fontWeight: 600, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
          Action plan
        </h3>
        <div style={{ display: "flex", flexDirection: "column", gap: 10, marginBottom: 20 }}>
          {meta.actionPlan.map((group, gi) => (
            <div key={gi} className="card" style={{ padding: "10px 12px" }}>
              <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginBottom: 6 }}>{group.label}</div>
              <div style={{ display: "flex", gap: 5, flexWrap: "wrap" }}>
                {group.items.map(fid => {
                  const f = all.find(x => x.id === fid);
                  if (!f) return null;
                  const agent = REVIEW_AGENTS.find(a => a.id === f.agent) ?? FALLBACK_AGENT;
                  return (
                    <button
                      key={fid}
                      onClick={() => setActive(active === fid ? null : fid)}
                      className="chip"
                      style={{ cursor: "pointer", fontSize: 10.5, borderColor: agent.color, color: agent.color, background: `color-mix(in oklab, ${agent.color} 8%, transparent)` }}
                    >
                      {fid}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        {/* Findings */}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 }}>
          <h3 style={{ margin: 0, fontSize: 13, fontWeight: 600, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>
            Findings ({findings.length})
          </h3>
          <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>click any to open auto-fix</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {findings.map(f => (
            <FindingCard
              key={f.id}
              finding={f}
              active={active === f.id}
              onClick={() => setActive(active === f.id ? null : f.id)}
              benchmarks={benchmarks}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
