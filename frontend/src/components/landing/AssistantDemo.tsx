"use client";

import { useEffect, useState } from "react";
import Typed from "./Typed";
import KatexLine from "./KatexLine";

const SCENES = [
  {
    label: "rewrite · theorem 3.2",
    prompt: "Rewrite Maxwell's equations more compactly",
    before: "\\nabla \\cdot \\mathbf{E} = \\tfrac{\\rho}{\\varepsilon_0}, \\quad \\nabla \\times \\mathbf{B} - \\mu_0\\varepsilon_0 \\tfrac{\\partial \\mathbf{E}}{\\partial t} = \\mu_0 \\mathbf{J}",
    after: "\\partial_\\mu F^{\\mu\\nu} = \\mu_0\\, J^{\\nu}",
    note: "Folded into covariant form · preserved label eq:maxwell",
    kind: "math",
  },
  {
    label: "tighten · introduction",
    prompt: "Tighten this paragraph",
    before: "In this paper, we attempt to carefully investigate, in some detail, the many various properties of hexagonal lattices under weak magnetic fields.",
    after: "We study hexagonal lattices under weak magnetic fields.",
    note: "Cut 18 words · clarity +42%",
    kind: "prose",
  },
  {
    label: "prove · lemma 1",
    prompt: "Sketch a proof",
    before: "\\text{Lemma 1: } \\|x\\|_2 \\leq \\|x\\|_1 \\leq \\sqrt{n}\\,\\|x\\|_2",
    after: "\\|x\\|_1 = \\sum_i |x_i| \\leq \\sqrt{n}\\,\\sqrt{\\sum_i x_i^2} = \\sqrt{n}\\,\\|x\\|_2",
    note: "Cauchy–Schwarz applied · ready for \\proof env",
    kind: "math",
  },
  {
    label: "cite · related work",
    prompt: "Find a citation for this claim",
    before: "Transformers dominate NLP benchmarks.",
    after: "Transformers dominate NLP benchmarks \\cite{vaswani2017attention}.",
    note: "Matched in references.bib · 1 result",
    kind: "prose",
  },
];

type Phase = "prompt" | "thinking" | "diff" | "done";

export default function AssistantDemo() {
  const [scene, setScene] = useState(0);
  const [phase, setPhase] = useState<Phase>("prompt");
  const s = SCENES[scene];

  useEffect(() => {
    if (phase !== "done") return;
    const t = setTimeout(() => {
      setScene((x) => (x + 1) % SCENES.length);
      setPhase("prompt");
    }, 2600);
    return () => clearTimeout(t);
  }, [phase]);

  useEffect(() => {
    if (phase === "thinking") {
      const t = setTimeout(() => setPhase("diff"), 1100);
      return () => clearTimeout(t);
    }
    if (phase === "diff") {
      const t = setTimeout(() => setPhase("done"), 2200);
      return () => clearTimeout(t);
    }
  }, [phase]);

  const onPromptDone = () => setTimeout(() => setPhase("thinking"), 380);
  const prose = s.kind === "prose";
  const showDiff = phase === "diff" || phase === "done";

  return (
    <div className="card rise" style={{ padding: 0, maxWidth: 540, position: "relative", overflow: "hidden" }}>
      {/* header */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "12px 16px", borderBottom: "1px solid var(--rule)", background: "color-mix(in oklab, var(--accent) 5%, transparent)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", fontSize: 11, letterSpacing: ".08em", textTransform: "uppercase" }}>
          <div style={{ width: 18, height: 18, borderRadius: 5, background: "conic-gradient(from 210deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))" }} />
          <span>{s.label}</span>
        </div>
        <div style={{ display: "flex", gap: 4 }}>
          {SCENES.map((_, i) => (
            <span key={i} style={{ width: i === scene ? 14 : 5, height: 5, borderRadius: 3, background: i === scene ? "var(--accent)" : "color-mix(in oklab, var(--ink) 18%, transparent)", transition: "all .4s var(--ease)" }} />
          ))}
        </div>
      </div>

      {/* prompt row */}
      <div style={{ padding: "12px 16px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "flex-start", gap: 10, minHeight: 52 }}>
        <div style={{ width: 22, height: 22, borderRadius: 6, background: "var(--ink)", color: "var(--bg)", display: "grid", placeItems: "center", fontSize: 11, fontWeight: 700, flexShrink: 0 }}>AL</div>
        <div style={{ flex: 1, fontSize: 13.5, color: "var(--ink)", fontFamily: "var(--font-ui)", lineHeight: 1.5, minHeight: 20 }}>
          {phase === "prompt" ? <Typed key={scene} text={s.prompt} onDone={onPromptDone} /> : <span>{s.prompt}</span>}
        </div>
      </div>

      {/* body: before / after */}
      <div style={{ padding: "14px 16px 10px" }}>
        <div style={{ position: "relative", padding: "10px 12px", borderRadius: 8, background: phase === "prompt" ? "color-mix(in oklab, var(--ink) 4%, transparent)" : "color-mix(in oklab, var(--err) 10%, transparent)", border: "1px dashed " + (phase === "prompt" ? "var(--rule)" : "color-mix(in oklab, var(--err) 40%, var(--rule))"), transition: "all .4s var(--ease)", opacity: phase === "done" ? 0.5 : 1, textDecorationLine: showDiff ? "line-through" : "none", textDecorationColor: "color-mix(in oklab, var(--err) 60%, transparent)", textDecorationThickness: "2px" }}>
          <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-3)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 6 }}>before</div>
          <KatexLine expr={s.before} prose={prose} />
        </div>

        <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: 28, gap: 8, margin: "2px 0" }}>
          {phase === "thinking" ? (
            <>
              <span className="td" /><span className="td" /><span className="td" />
              <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-3)" }}>AI is editing…</span>
            </>
          ) : showDiff ? (
            <div className="fadein" style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--accent)", fontFamily: "var(--font-mono)", fontSize: 11, letterSpacing: ".08em", textTransform: "uppercase" }}>
              <div className="prism-bar" style={{ width: 40 }} />
              applied
              <div className="prism-bar" style={{ width: 40 }} />
            </div>
          ) : (
            <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-4)" }}>↓</span>
          )}
        </div>

        <div style={{ padding: "10px 12px", borderRadius: 8, background: showDiff ? "color-mix(in oklab, var(--ok) 12%, transparent)" : "color-mix(in oklab, var(--ink) 4%, transparent)", border: "1px solid " + (showDiff ? "color-mix(in oklab, var(--ok) 40%, var(--rule))" : "var(--rule)"), transition: "all .45s var(--spring)", transform: showDiff ? "translateY(0)" : "translateY(4px)", opacity: showDiff ? 1 : 0.4, filter: showDiff ? "none" : "blur(2px)" }}>
          <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-3)", letterSpacing: ".08em", textTransform: "uppercase", marginBottom: 6, display: "flex", justifyContent: "space-between" }}>
            <span>after</span>
            {showDiff && <span style={{ color: "var(--ok)" }}>✓ {s.note}</span>}
          </div>
          {showDiff ? <KatexLine key={scene + "-after"} expr={s.after} prose={prose} /> : <div style={{ height: 24 }} />}
        </div>
      </div>

      {/* footer */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 14px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--ink-3)" }}>
        <span>main.tex · line 42</span>
        <span className="prism-text" style={{ fontWeight: 600 }}>◆ AI · Sonnet 4.6</span>
      </div>

      {phase === "thinking" && <div className="prism-bar" style={{ position: "absolute", top: 0, left: 0, right: 0 }} />}
    </div>
  );
}
