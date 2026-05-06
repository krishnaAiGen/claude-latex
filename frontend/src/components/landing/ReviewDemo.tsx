"use client";

import { useEffect, useState } from "react";

const PAPERS = [
  { id: "B12", title: "FedNova: Normalized Averaging for Heterogeneity", authors: "Wang et al.", year: 2020, venue: "NeurIPS", sim: 0.81 },
  { id: "B3", title: "SCAFFOLD: Stochastic Controlled Averaging", authors: "Karimireddy", year: 2020, venue: "ICML", sim: 0.74 },
  { id: "B19", title: "Federated Optimization in Heterogeneous Networks", authors: "Li et al.", year: 2018, venue: "arXiv", sim: 0.72 },
  { id: "B15", title: "Adaptive Methods for Federated Learning", authors: "Reddi et al.", year: 2021, venue: "ICLR", sim: 0.71 },
  { id: "B1", title: "FedProx: Heterogeneous Federated Optimization", authors: "Li et al.", year: 2020, venue: "MLSys", sim: 0.69 },
  { id: "B7", title: "FedAvg with Non-IID Data", authors: "Zhao et al.", year: 2018, venue: "arXiv", sim: 0.62 },
];

const AGENTS = [
  { id: "novelty", label: "Novelty", color: "var(--accent)", chunks: ["Loading B12 (FedNova), B3 (SCAFFOLD), B19 (FedProx) — canonical priors.", "B12 normalizes by Σ τ_i p_i. Your §1.2 frames this as new.", "But §3.2 adds variance reduction — that piece is genuinely new.", "F1 drafted: novelty claim partially subsumed. Confidence 0.88."] },
  { id: "soundness", label: "Soundness", color: "var(--accent-2)", chunks: ["Reading §3.1. A3 requires bounded gradient dissimilarity σ².", "§4.1 says non-IID with arbitrary client distributions.", "Contradiction. Theorem 1 silently uses A3 in App. B.1.", "F2 drafted: critical, confidence 0.92."] },
  { id: "rigor", label: "Rigor", color: "var(--accent-3)", chunks: ["Auditing §4.2 Table 2 — all numbers single-run.", "Sampled 5 benchmark papers: every one reports mean ± std.", "F3 drafted: no variance across seeds. Major."] },
  { id: "clarity", label: "Clarity", color: "#7C6CF6", chunks: ["Notation drift: τ_i in §3, t_i in §4.1, τ in App. B.", "Eq. (6) drops a 1/n factor — supp. code uses 1/n.", "F11 drafted: typo, easy fix."] },
];

const FINDINGS = [
  { sev: "critical", tag: "novelty", title: "Novelty claim partially subsumed by FedNova", sec: "§1 Introduction · L42" },
  { sev: "critical", tag: "soundness", title: "Assumption A3 contradicts non-IID setting", sec: "§3.1 · L128" },
  { sev: "major", tag: "rigor", title: "No variance across seeds in Table 2", sec: "§4.2 · L201" },
];

type Phase = "searching" | "agents" | "verdict";

type AgentProgress = Record<string, number>;

export default function ReviewDemo() {
  const [phase, setPhase] = useState<Phase>("searching");
  const [paperCount, setPaperCount] = useState(0);
  const [agentProgress, setAgentProgress] = useState<AgentProgress>({ novelty: 0, soundness: 0, rigor: 0, clarity: 0 });
  const [findingsShown, setFindingsShown] = useState(0);

  useEffect(() => {
    if (phase !== "searching") return;
    setPaperCount(0);
    let i = 0;
    const id = setInterval(() => { i++; setPaperCount(i); if (i >= PAPERS.length) { clearInterval(id); setTimeout(() => setPhase("agents"), 700); } }, 280);
    return () => clearInterval(id);
  }, [phase]);

  useEffect(() => {
    if (phase !== "agents") return;
    setAgentProgress({ novelty: 0, soundness: 0, rigor: 0, clarity: 0 });
    const timers: ReturnType<typeof setTimeout>[] = [];
    AGENTS.forEach((ag, agIdx) => {
      ag.chunks.forEach((_, ci) => {
        timers.push(setTimeout(() => {
          setAgentProgress((p) => ({ ...p, [ag.id]: ci + 1 }));
        }, 250 + agIdx * 180 + ci * 620));
      });
    });
    const maxDelay = 250 + (AGENTS.length - 1) * 180 + (Math.max(...AGENTS.map((a) => a.chunks.length)) - 1) * 620 + 700;
    timers.push(setTimeout(() => setPhase("verdict"), maxDelay));
    return () => timers.forEach(clearTimeout);
  }, [phase]);

  useEffect(() => {
    if (phase !== "verdict") return;
    setFindingsShown(0);
    const timers: ReturnType<typeof setTimeout>[] = [];
    FINDINGS.forEach((_, i) => timers.push(setTimeout(() => setFindingsShown(i + 1), 220 + i * 260)));
    timers.push(setTimeout(() => setPhase("searching"), 4400));
    return () => timers.forEach(clearTimeout);
  }, [phase]);

  const headerLabel = phase === "searching" ? "reviewing · neurips 2026" : phase === "agents" ? "reviewing · 4 agents · streaming" : "reviewing · 12 findings drafted";

  return (
    <div className="card rise" style={{ padding: 0, maxWidth: 540, position: "relative", overflow: "hidden" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "12px 16px", borderBottom: "1px solid var(--rule)", background: "color-mix(in oklab, var(--accent-3) 6%, transparent)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", fontSize: 11, letterSpacing: ".08em", textTransform: "uppercase" }}>
          <div style={{ width: 18, height: 18, borderRadius: 5, background: "conic-gradient(from 30deg, var(--accent-3), var(--accent), var(--accent-2), var(--accent-3))" }} />
          <span>{headerLabel}</span>
        </div>
        <div style={{ display: "flex", gap: 4 }}>
          {(["searching", "agents", "verdict"] as Phase[]).map((p) => (
            <span key={p} style={{ width: phase === p ? 14 : 5, height: 5, borderRadius: 3, background: phase === p ? "var(--accent-3)" : "color-mix(in oklab, var(--ink) 18%, transparent)", transition: "all .4s var(--ease)" }} />
          ))}
        </div>
      </div>

      <div style={{ padding: "14px 16px", minHeight: 296 }}>
        {phase === "searching" && (
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10, fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)", letterSpacing: ".06em", textTransform: "uppercase" }}>
              <span style={{ position: "relative", display: "inline-flex", width: 8, height: 8 }}>
                <span style={{ position: "absolute", inset: 0, borderRadius: "50%", background: "var(--accent-3)" }} />
                <span style={{ position: "absolute", inset: 0, borderRadius: "50%", background: "var(--accent-3)", animation: "searchPulse 1.4s ease-out infinite" }} />
              </span>
              Searching prior art · top {PAPERS.length} of 1,847
              <span style={{ flex: 1 }} />
              <span className="caret" style={{ background: "var(--accent-3)" }} />
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
              {PAPERS.slice(0, paperCount).map((p, i) => (
                <div key={p.id} className="search-row" style={{ display: "grid", gridTemplateColumns: "auto 1fr auto auto", gap: 10, alignItems: "center", padding: "7px 10px", borderRadius: 6, background: i === 0 && paperCount >= PAPERS.length ? "color-mix(in oklab, var(--accent-3) 8%, transparent)" : "color-mix(in oklab, var(--ink) 3%, transparent)", border: `1px solid ${i === 0 && paperCount >= PAPERS.length ? "color-mix(in oklab, var(--accent-3) 30%, var(--rule))" : "var(--rule)"}`, fontSize: 11.5 }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-4)", minWidth: 24 }}>{p.id}</span>
                  <div style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    <span style={{ color: "var(--ink)", fontWeight: 500 }}>{p.title}</span>
                    <span style={{ color: "var(--ink-4)", marginLeft: 6 }}>· {p.authors} {p.year}</span>
                  </div>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-3)" }}>{p.venue}</span>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, padding: "2px 6px", borderRadius: 3, background: `color-mix(in oklab, var(--accent-3) ${Math.round(p.sim * 22)}%, transparent)`, color: "var(--ink)", fontWeight: 600, minWidth: 36, textAlign: "center" }}>{p.sim.toFixed(2)}</span>
                </div>
              ))}
              {Array.from({ length: Math.max(0, PAPERS.length - paperCount) }).map((_, i) => (
                <div key={"g" + i} style={{ height: 30, borderRadius: 6, background: "color-mix(in oklab, var(--ink) 2%, transparent)", border: "1px dashed var(--rule)" }} />
              ))}
            </div>
          </div>
        )}

        {phase === "agents" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {AGENTS.map((ag) => {
              const done = agentProgress[ag.id] >= ag.chunks.length;
              const visible = ag.chunks.slice(Math.max(0, agentProgress[ag.id] - 2), agentProgress[ag.id]);
              const lastIdx = visible.length - 1;
              return (
                <div key={ag.id} style={{ padding: "8px 10px", borderRadius: 6, background: `color-mix(in oklab, ${ag.color} 5%, var(--bg))`, border: `1px solid color-mix(in oklab, ${ag.color} 20%, var(--rule))` }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", fontSize: 10, fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
                    <span style={{ display: "flex", alignItems: "center", gap: 6, color: ag.color, fontWeight: 700 }}>
                      <span style={{ display: "inline-block", width: 5, height: 5, borderRadius: "50%", background: ag.color, animation: done ? "none" : "pulseDot 1.4s ease-in-out infinite", color: ag.color }} />
                      {ag.label}
                    </span>
                    <span style={{ color: "var(--ink-4)" }}>{done ? `✓ ${ag.chunks.length} steps` : `${agentProgress[ag.id]}/${ag.chunks.length} streaming…`}</span>
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: 10.5, lineHeight: 1.45, color: "var(--ink-2)", marginTop: 4, minHeight: 30, WebkitMaskImage: "linear-gradient(to bottom, transparent 0%, black 40%, black 100%)", maskImage: "linear-gradient(to bottom, transparent 0%, black 40%, black 100%)", overflow: "hidden" }}>
                    {visible.length === 0 ? (
                      <span style={{ color: "var(--ink-4)" }}>preparing…</span>
                    ) : visible.map((c, i) => (
                      <div key={agentProgress[ag.id] - visible.length + i} style={{ marginBottom: 2 }}>
                        {c}
                        {i === lastIdx && !done && <span style={{ display: "inline-block", width: 5, height: 9, background: ag.color, marginLeft: 2, verticalAlign: "-1px", animation: "caretBlink 1s steps(2) infinite" }} />}
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {phase === "verdict" && (
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12, padding: "10px 12px", borderRadius: 8, background: "color-mix(in oklab, var(--warn) 12%, transparent)", border: "1px solid color-mix(in oklab, var(--warn) 35%, var(--rule))" }}>
              <div style={{ width: 32, height: 32, borderRadius: 8, background: "color-mix(in oklab, var(--warn) 22%, transparent)", display: "grid", placeItems: "center", fontSize: 18, color: "var(--warn)" }}>◇</div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 11, fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", color: "var(--ink-3)" }}>verdict</div>
                <div style={{ fontFamily: "var(--font-serif)", fontSize: 18, lineHeight: 1.15, letterSpacing: "-0.01em" }}>Borderline — leaning weak accept</div>
              </div>
              <div style={{ textAlign: "right" }}>
                <div style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-3)" }}>FINDINGS</div>
                <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, lineHeight: 1, letterSpacing: "-0.01em" }}>12</div>
              </div>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {FINDINGS.slice(0, findingsShown).map((f, i) => {
                const sevColor = f.sev === "critical" ? "var(--err)" : f.sev === "major" ? "var(--warn)" : "var(--ink-3)";
                const agentColor = AGENTS.find((a) => a.id === f.tag)?.color || "var(--accent)";
                return (
                  <div key={i} className="search-row" style={{ display: "grid", gridTemplateColumns: "auto 1fr auto", gap: 10, alignItems: "center", padding: "8px 10px", borderRadius: 6, background: "var(--bg-2)", border: "1px solid var(--rule)" }}>
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: 9.5, padding: "2px 6px", borderRadius: 3, background: `color-mix(in oklab, ${sevColor} 15%, transparent)`, color: sevColor, fontWeight: 700, letterSpacing: ".06em", textTransform: "uppercase" }}>{f.sev}</span>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 12, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{f.title}</div>
                      <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)" }}>{f.sec}</div>
                    </div>
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: 9.5, color: agentColor, fontWeight: 700, letterSpacing: ".06em", textTransform: "uppercase" }}>{f.tag}</span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 14px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-3)" }}>
        <span>main.tex · 12 findings</span>
        <span className="prism-text" style={{ fontWeight: 600 }}>◆ AI · 4 specialist agents</span>
      </div>

      {phase === "searching" && <div className="prism-bar" style={{ position: "absolute", top: 0, left: 0, right: 0 }} />}
    </div>
  );
}
