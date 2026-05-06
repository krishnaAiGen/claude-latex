"use client";

import { useEffect, useState } from "react";
import ResearchDemo from "./ResearchDemo";
import AssistantDemo from "./AssistantDemo";
import ReviewDemo from "./ReviewDemo";

const MODES = [
  { id: "research", label: "Research", sub: "read · annotate · link", color: "var(--accent-2)", dur: 11000, Comp: ResearchDemo },
  { id: "writing", label: "Writing", sub: "edit · cite · diff", color: "var(--accent)", dur: 13000, Comp: AssistantDemo },
  { id: "review", label: "Review", sub: "audit · agents · verdict", color: "var(--accent-3)", dur: 14000, Comp: ReviewDemo },
] as const;

export default function TriModeHero() {
  const [idx, setIdx] = useState(0);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    if (paused) return;
    const t = setTimeout(() => setIdx((i) => (i + 1) % MODES.length), MODES[idx].dur);
    return () => clearTimeout(t);
  }, [idx, paused]);

  const M = MODES[idx];
  const Comp = M.Comp;

  return (
    <div
      style={{ maxWidth: 540, position: "relative" }}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
    >
      {/* Mode tabs */}
      <div style={{ display: "flex", gap: 6, marginBottom: 12, padding: 4, background: "var(--bg-2)", borderRadius: 10, border: "1px solid var(--rule)" }}>
        {MODES.map((m, i) => {
          const active = i === idx;
          return (
            <button
              key={m.id}
              type="button"
              onClick={() => setIdx(i)}
              style={{ flex: 1, position: "relative", padding: "8px 10px", borderRadius: 7, border: "none", cursor: "pointer", textAlign: "left", background: active ? "var(--paper)" : "transparent", boxShadow: active ? "var(--shadow-1)" : "none", color: active ? "var(--ink)" : "var(--ink-3)", transition: "all .25s var(--ease)", overflow: "hidden" }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 12, fontWeight: 700, letterSpacing: "-0.005em" }}>
                <span style={{ width: 8, height: 8, borderRadius: 2, background: active ? m.color : "color-mix(in oklab, var(--ink) 22%, transparent)", boxShadow: active ? `0 0 0 3px color-mix(in oklab, ${m.color} 22%, transparent)` : "none", transition: "all .25s var(--ease)" }} />
                {m.label}
              </div>
              <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", marginTop: 2, letterSpacing: ".04em" }}>
                {m.sub}
              </div>
              {active && !paused && (
                <span
                  key={"p" + idx}
                  style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: 2, background: m.color, transformOrigin: "left", animation: `triProgress ${M.dur}ms linear forwards` }}
                />
              )}
            </button>
          );
        })}
      </div>

      {/* Demo panel — keyed to remount cleanly per mode */}
      <div key={M.id} className="fadein">
        <Comp />
      </div>
    </div>
  );
}
