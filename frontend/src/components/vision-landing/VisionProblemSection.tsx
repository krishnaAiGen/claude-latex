"use client";

import { HYPS } from "../loop-landing/loopData";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

/**
 * Forked from loop-landing/ProblemSection when the public page dropped the two
 * narrative paragraphs ("That is how discovery works…" / "Nine of those ten…").
 * /vision keeps the full argument for investor conversations.
 */
export default function VisionProblemSection() {
  return (
    <section id="why" style={{ padding: "76px 28px", background: "var(--dk)", color: "#fff", scrollMarginTop: 70 }}>
      <div style={{ maxWidth: 1280, margin: "0 auto", display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,380px),1fr))", gap: 52, alignItems: "center" }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", textTransform: "uppercase", color: "var(--a4)" }}>The problem</div>
          <h2 style={{ margin: "14px 0 0", fontFamily: SERIF, fontWeight: 400, fontSize: "clamp(30px,3.6vw,44px)", lineHeight: 1.08, letterSpacing: "-.015em", color: "#fff" }}>
            Ten hypotheses go in. <span style={{ fontStyle: "italic", color: "#e3b566" }}>One comes out.</span>
          </h2>
          <p style={{ margin: "18px 0 0", maxWidth: "54ch", fontSize: 16, lineHeight: 1.65, color: "rgba(255,255,255,.78)" }}>
            That is how discovery works. A scientist chases ten plausible ideas to land one real result, and today
            each idea eats weeks of reading, designing, drafting and waiting before anyone can say it is dead.
          </p>
          <p style={{ margin: "14px 0 0", maxWidth: "54ch", fontSize: 16, lineHeight: 1.65, color: "rgba(255,255,255,.78)" }}>
            Nine of those ten are paid for in full and thrown away. The bottleneck on discovery is not the thinking.
            It is the months spent finding out which idea was worth thinking about.
          </p>
          <div style={{ marginTop: 26, display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,190px),1fr))", gap: 14 }}>
            <div style={{ padding: 16, borderRadius: 12, background: "rgba(255,255,255,.05)", border: "1px solid rgba(255,255,255,.12)" }}>
              <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: ".12em", textTransform: "uppercase", color: "rgba(255,255,255,.55)" }}>By hand, today</div>
              <div style={{ marginTop: 8, fontFamily: SERIF, fontSize: 32, lineHeight: 1, color: "#fff" }}>~6 months</div>
              <div style={{ marginTop: 7, fontSize: 13.5, lineHeight: 1.5, color: "rgba(255,255,255,.7)" }}>to take ten hypotheses to a verdict, most of it spent on the nine that fail.</div>
            </div>
            <div style={{ padding: 16, borderRadius: 12, background: "color-mix(in srgb, var(--a2) 14%, transparent)", border: "1px solid color-mix(in srgb, var(--a2) 50%, transparent)" }}>
              <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: ".12em", textTransform: "uppercase", color: "var(--a4)" }}>Through the loop</div>
              <div style={{ marginTop: 8, fontFamily: SERIF, fontSize: 32, lineHeight: 1, color: "#fff" }}>~1 week</div>
              <div style={{ marginTop: 7, fontSize: 13.5, lineHeight: 1.5, color: "rgba(255,255,255,.8)" }}>one prompt per hypothesis, days to a verdict, with you deciding at every checkpoint.</div>
            </div>
          </div>
        </div>

        {/* Hypothesis batch — 5 in, 1 out, on a 9s loop */}
        <div style={{ minWidth: 0, padding: "20px 18px", borderRadius: 16, background: "rgba(255,255,255,.03)", border: "1px solid rgba(255,255,255,.1)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, fontFamily: MONO, fontSize: 10, letterSpacing: ".12em", textTransform: "uppercase", color: "rgba(255,255,255,.5)" }}>
            <span>Hypothesis batch</span><span style={{ color: "var(--a4)" }}>5 in · 1 out</span>
          </div>
          <div style={{ marginTop: 14, display: "flex", flexDirection: "column", gap: 7 }}>
            {HYPS.map((h) => (
              <div key={h.id} style={{ position: "relative", display: "flex", flexDirection: "column", gap: 8, padding: "11px 12px", borderRadius: 9, background: "rgba(255,255,255,.05)", border: "1px solid rgba(255,255,255,.12)", animation: `${h.anim} 9s linear ${h.delay} infinite both` }}>
                <div style={{ position: "relative", display: "flex", alignItems: "baseline", gap: 10 }}>
                  <span style={{ flex: "none", fontFamily: MONO, fontSize: 10.5, color: h.idTone }}>{h.id}</span>
                  <span style={{ flex: 1, minWidth: 0, fontSize: 13, lineHeight: 1.4, color: h.descTone, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{h.desc}</span>
                  <span style={{ flex: "none", display: "inline-flex", alignItems: "center", gap: 6, fontFamily: MONO, fontSize: 10, letterSpacing: ".06em", textTransform: "uppercase", color: h.tone }}>
                    <span style={{ fontSize: 12, color: h.markTone }}>{h.mark}</span>{h.verdict}
                  </span>
                  <span style={{ position: "absolute", left: 0, right: 0, top: "52%", height: 1, background: "rgba(255,255,255,.5)", transformOrigin: "left", animation: `${h.strike} 9s linear ${h.delay} infinite both` }} />
                </div>
                <span style={{ position: "relative", display: "block", height: 4, borderRadius: 999, background: "rgba(255,255,255,.09)", overflow: "hidden" }}>
                  <span style={{ position: "absolute", inset: 0, borderRadius: 999, background: h.fill, transformOrigin: "left", animation: `sgFill 9s cubic-bezier(.3,.8,.3,1) ${h.delay} infinite both` }} />
                </span>
              </div>
            ))}
          </div>
          <div style={{ marginTop: 14, padding: 13, borderRadius: 10, background: "color-mix(in srgb, var(--a2) 14%, transparent)", border: "1px solid color-mix(in srgb, var(--a2) 45%, transparent)", animation: "sgSurvivor 9s linear infinite both" }}>
            <div style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: ".12em", textTransform: "uppercase", color: "var(--a4)" }}>✓ h03 survives</div>
            <p style={{ margin: "6px 0 0", fontSize: 13.5, lineHeight: 1.5, color: "rgba(255,255,255,.88)" }}>The one hypothesis worth months of your time, found in days, before you spend them.</p>
          </div>
        </div>
      </div>
    </section>
  );
}
