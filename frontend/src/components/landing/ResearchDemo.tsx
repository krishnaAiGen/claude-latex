"use client";

import { Fragment, useEffect, useState } from "react";

const QUERY = "mechanistic interpretability of LLMs";

const PAPERS = [
  { id: "P1", short: "Anthropic", title: "Toy Models of Superposition", year: 2022, method: "Sparse coding · MLP toy nets", finding: "Features stored in superposition along non-orthogonal directions", limitation: "Toy MLPs only — no real LLM scale" },
  { id: "P2", short: "Anthropic", title: "Towards Monosemanticity (SAE features)", year: 2023, method: "Sparse autoencoders on residual stream", finding: "SAEs recover ~10⁴ interpretable, mostly monosemantic features", limitation: "Single layer, single small model" },
  { id: "P3", short: "Anthropic", title: "Scaling Monosemanticity (Claude 3 Sonnet)", year: 2024, method: "SAEs at production-LM scale", finding: "Cross-layer feature dictionary with abstract & multilingual concepts", limitation: "Compute-heavy; coverage still partial" },
  { id: "P4", short: "OpenAI", title: "Language models can explain neurons", year: 2023, method: "GPT-4 narrates GPT-2 neurons", finding: "Auto-explanations correlate with human ratings on simple neurons", limitation: "Polysemantic neurons score poorly" },
  { id: "P5", short: "DeepMind", title: "Circuits in the wild: induction heads", year: 2022, method: "Activation patching + path tracing", finding: "Two-layer circuit implements in-context copy → drives ICL onset", limitation: "Hand-found; doesn't scale to whole models" },
  { id: "P6", short: "Stanford", title: "Interpretability illusions in transformers", year: 2023, method: "Probing-control comparisons", finding: "Many probing claims survive on random features → spurious", limitation: "Critique only; no replacement method" },
];

const THESES = [
  { title: "Cross-Layer Feature Stitching for SAE Dictionaries", desc: "Train one shared SAE across the residual stream of every layer with tied codes; measure feature drift vs. layer.", novelty: 0.82, severity: 0.71, refs: ["P2", "P3", "P5"] },
  { title: "Causal Falsification of Auto-Explanations", desc: "Run GPT-4 explanations of neurons through a patching benchmark; reject any explanation a counterfactual edit doesn't move.", novelty: 0.74, severity: 0.88, refs: ["P4", "P5", "P6"] },
  { title: "Circuits-as-Programs: Decompiling Induction", desc: "Map known circuits (induction, IOI) to a typed DSL; ask whether unseen circuits in larger models elaborate the same primitives.", novelty: 0.91, severity: 0.62, refs: ["P1", "P5", "P6"] },
];

type Phase = "searching" | "summarizing" | "theses";

export default function ResearchDemo() {
  const [phase, setPhase] = useState<Phase>("searching");
  const [paperCount, setPaperCount] = useState(0);
  const [tableCol, setTableCol] = useState(0);
  const [thesisShown, setThesisShown] = useState(0);
  const [queryChars, setQueryChars] = useState(0);

  useEffect(() => {
    if (phase !== "searching") return;
    setQueryChars(0);
    let i = 0;
    const id = setInterval(() => { i += 2; setQueryChars(Math.min(i, QUERY.length)); if (i >= QUERY.length) clearInterval(id); }, 30);
    return () => clearInterval(id);
  }, [phase]);

  useEffect(() => {
    if (phase !== "searching") return;
    setPaperCount(0);
    const start = setTimeout(() => {
      let i = 0;
      const id = setInterval(() => { i++; setPaperCount(i); if (i >= PAPERS.length) { clearInterval(id); setTimeout(() => setPhase("summarizing"), 700); } }, 240);
      return () => clearInterval(id);
    }, QUERY.length * 30 + 380);
    return () => clearTimeout(start);
  }, [phase]);

  useEffect(() => {
    if (phase !== "summarizing") return;
    setTableCol(0);
    const timers: ReturnType<typeof setTimeout>[] = [];
    [1, 2, 3, 4].forEach((c, i) => timers.push(setTimeout(() => setTableCol(c), 350 + i * 620)));
    timers.push(setTimeout(() => setPhase("theses"), 350 + 4 * 620 + 700));
    return () => timers.forEach(clearTimeout);
  }, [phase]);

  useEffect(() => {
    if (phase !== "theses") return;
    setThesisShown(0);
    const timers: ReturnType<typeof setTimeout>[] = [];
    [1, 2, 3].forEach((n, i) => timers.push(setTimeout(() => setThesisShown(n), 240 + i * 520)));
    timers.push(setTimeout(() => setPhase("searching"), 240 + 3 * 520 + 4200));
    return () => timers.forEach(clearTimeout);
  }, [phase]);

  const headerLabel = phase === "searching" ? "researching · indexing scholar" : phase === "summarizing" ? "summarizing · 6 papers" : "thesis ideas · scored by novelty × severity";

  return (
    <div className="card rise" style={{ padding: 0, maxWidth: 540, position: "relative", overflow: "hidden" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "12px 16px", borderBottom: "1px solid var(--rule)", background: "color-mix(in oklab, var(--accent-2) 6%, transparent)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", fontSize: 11, letterSpacing: ".08em", textTransform: "uppercase" }}>
          <div style={{ width: 18, height: 18, borderRadius: 5, background: "conic-gradient(from 120deg, var(--accent-2), var(--accent-3), var(--accent), var(--accent-2))" }} />
          <span>{headerLabel}</span>
        </div>
        <div style={{ display: "flex", gap: 4 }}>
          {(["searching", "summarizing", "theses"] as Phase[]).map((p) => (
            <span key={p} style={{ width: phase === p ? 14 : 5, height: 5, borderRadius: 3, background: phase === p ? "var(--accent-2)" : "color-mix(in oklab, var(--ink) 18%, transparent)", transition: "all .4s var(--ease)" }} />
          ))}
        </div>
      </div>

      {/* search bar */}
      <div style={{ padding: "10px 16px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 8, background: "var(--bg-2)" }}>
        <span style={{ color: "var(--accent-2)", fontFamily: "var(--font-mono)", fontSize: 13 }}>⌕</span>
        <span style={{ flex: 1, fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--ink-2)" }}>
          {phase === "searching" ? <>{QUERY.slice(0, queryChars)}<span className="caret" style={{ background: "var(--accent-2)" }} /></> : QUERY}
        </span>
        <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-4)" }}>scholar · arxiv</span>
      </div>

      <div style={{ padding: "12px 14px", minHeight: 296 }}>
        {phase === "searching" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
            <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 4, display: "flex", alignItems: "center", gap: 6 }}>
              <span style={{ position: "relative", display: "inline-flex", width: 7, height: 7 }}>
                <span style={{ position: "absolute", inset: 0, borderRadius: "50%", background: "var(--accent-2)" }} />
                <span style={{ position: "absolute", inset: 0, borderRadius: "50%", background: "var(--accent-2)", animation: "searchPulse 1.4s ease-out infinite" }} />
              </span>
              found {paperCount} of 6 · ranked by relevance
            </div>
            {PAPERS.slice(0, paperCount).map((p) => (
              <div key={p.id} className="search-row" style={{ display: "grid", gridTemplateColumns: "auto 1fr auto", gap: 10, alignItems: "center", padding: "7px 10px", borderRadius: 6, background: "color-mix(in oklab, var(--ink) 3%, transparent)", border: "1px solid var(--rule)", fontSize: 11.5 }}>
                <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--accent-2)", fontWeight: 700, minWidth: 22 }}>{p.id}</span>
                <div style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  <span style={{ color: "var(--ink)", fontWeight: 500 }}>{p.title}</span>
                  <span style={{ color: "var(--ink-4)", marginLeft: 6 }}>· {p.short} {p.year}</span>
                </div>
                <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-3)" }}>arxiv</span>
              </div>
            ))}
            {Array.from({ length: Math.max(0, PAPERS.length - paperCount) }).map((_, i) => (
              <div key={"g" + i} style={{ height: 30, borderRadius: 6, background: "color-mix(in oklab, var(--ink) 2%, transparent)", border: "1px dashed var(--rule)" }} />
            ))}
          </div>
        )}

        {phase === "summarizing" && (
          <div style={{ display: "flex", flexDirection: "column" }}>
            <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 6 }}>
              summary table · {Math.min(tableCol, 4)}/4 columns synthesized
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "46px 38px 1.2fr 1.6fr 1.2fr", gap: 0, fontSize: 10.5, lineHeight: 1.35, border: "1px solid var(--rule)", borderRadius: 6, overflow: "hidden", background: "var(--paper)" }}>
              {["Paper", "Year", "Method", "Key finding", "Limitation"].map((h, ci) => (
                <div key={h} style={{ padding: "6px 8px", fontFamily: "var(--font-mono)", fontSize: 9, letterSpacing: ".06em", textTransform: "uppercase", color: ci === 0 ? "var(--ink-3)" : ci <= tableCol ? "var(--accent-2)" : "var(--ink-4)", fontWeight: 700, background: "var(--bg-2)", borderBottom: "1px solid var(--rule)", transition: "color .35s var(--ease)" }}>{h}</div>
              ))}
              {PAPERS.map((p, ri) => (
                <Fragment key={p.id}>
                  <div style={{ padding: "6px 8px", fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--accent-2)", fontWeight: 700, borderBottom: ri < PAPERS.length - 1 ? "1px solid var(--rule)" : "none" }}>{p.id}</div>
                  {[{ v: String(p.year), col: 1 }, { v: p.method, col: 2 }, { v: p.finding, col: 3 }, { v: p.limitation, col: 4 }].map((cell, ci) => (
                    <div key={ci} style={{ padding: "6px 8px", borderBottom: ri < PAPERS.length - 1 ? "1px solid var(--rule)" : "none", borderLeft: "1px solid var(--rule)", color: cell.col <= tableCol ? "var(--ink)" : "transparent", background: cell.col === tableCol ? "color-mix(in oklab, var(--accent-2) 8%, transparent)" : "transparent", transition: "all .4s var(--ease)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {cell.col <= tableCol ? cell.v : <span style={{ display: "inline-block", height: 8, width: "70%", borderRadius: 2, background: "color-mix(in oklab, var(--ink) 8%, transparent)" }} />}
                    </div>
                  ))}
                </Fragment>
              ))}
            </div>
          </div>
        )}

        {phase === "theses" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 7 }}>
            <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 2, display: "flex", justifyContent: "space-between" }}>
              <span>3 thesis directions · scored novelty × severity</span>
              <span style={{ color: "var(--accent-2)" }}>◇ AI-generated</span>
            </div>
            {THESES.slice(0, thesisShown).map((th, i) => {
              const score = th.novelty * 0.55 + th.severity * 0.45;
              return (
                <div key={i} className="search-row" style={{ padding: "9px 11px", borderRadius: 6, background: "color-mix(in oklab, var(--accent-2) 5%, transparent)", border: "1px solid color-mix(in oklab, var(--accent-2) 25%, var(--rule))" }}>
                  <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 7, minWidth: 0, flex: 1 }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: 9, color: "var(--accent-2)", fontWeight: 700 }}>T{i + 1}</span>
                      <span style={{ fontFamily: "var(--font-serif)", fontSize: 13.5, lineHeight: 1.2, letterSpacing: "-0.005em", color: "var(--ink)" }}>{th.title}</span>
                    </div>
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: 9.5, padding: "2px 6px", borderRadius: 3, background: "var(--ink)", color: "var(--bg)", fontWeight: 700 }}>{score.toFixed(2)}</span>
                  </div>
                  <div style={{ fontSize: 11, color: "var(--ink-3)", lineHeight: 1.45, marginBottom: 6 }}>{th.desc}</div>
                  <div style={{ display: "flex", gap: 10, alignItems: "center", fontFamily: "var(--font-mono)", fontSize: 9.5, color: "var(--ink-3)" }}>
                    {([["novelty", th.novelty, "var(--accent-2)"], ["severity", th.severity, "var(--accent-3)"]] as const).map(([label, v, col]) => (
                      <div key={label} style={{ display: "flex", alignItems: "center", gap: 5, flex: 1 }}>
                        <span style={{ textTransform: "uppercase", letterSpacing: ".06em", minWidth: 48 }}>{label}</span>
                        <div style={{ flex: 1, height: 4, borderRadius: 2, background: "color-mix(in oklab, var(--ink) 8%, transparent)", overflow: "hidden" }}>
                          <div style={{ width: `${v * 100}%`, height: "100%", background: col, transition: "width .6s var(--ease)" }} />
                        </div>
                        <span style={{ color: "var(--ink-2)", fontWeight: 700 }}>{v.toFixed(2)}</span>
                      </div>
                    ))}
                    <div style={{ display: "flex", gap: 3 }}>
                      {th.refs.map((r) => <span key={r} style={{ padding: "1px 5px", borderRadius: 3, background: "color-mix(in oklab, var(--ink) 6%, transparent)", color: "var(--ink-3)", fontSize: 9 }}>{r}</span>)}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 14px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-3)" }}>
        <span>indexed library · 47 papers</span>
        <span className="prism-text" style={{ fontWeight: 600 }}>◆ Sonnet 4.5 · @google_scholar</span>
      </div>

      {(phase === "searching" || phase === "summarizing") && <div className="prism-bar" style={{ position: "absolute", top: 0, left: 0, right: 0 }} />}
    </div>
  );
}
