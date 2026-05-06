"use client";

import FeatureAnim, { type AnimKind } from "./FeatureAnim";

export type Mode = "writing" | "research" | "review";

const MODE_COLOR: Record<Mode, string> = {
  writing: "var(--accent)",
  research: "var(--accent-2)",
  review: "var(--accent-3)",
};

interface Props {
  mode: Mode;
  icon: string;
  title: string;
  text: string;
  animKind: AnimKind;
}

export default function FeatureCard({ mode, icon, title, text, animKind }: Props) {
  const c = MODE_COLOR[mode];

  return (
    <div className="card" style={{ padding: 0, display: "flex", flexDirection: "column", position: "relative", overflow: "hidden" }}>
      <div style={{ padding: "22px 22px 0", display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div style={{ width: 34, height: 34, borderRadius: 8, display: "grid", placeItems: "center", background: `color-mix(in oklab, ${c} 14%, transparent)`, color: c, fontFamily: "var(--font-serif)", fontSize: 18, border: `1px solid color-mix(in oklab, ${c} 30%, var(--rule))` }}>
            {icon}
          </div>
          <span style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: c, letterSpacing: ".08em", textTransform: "uppercase", fontWeight: 700 }}>
            {mode} mode
          </span>
        </div>
        <h3 style={{ fontFamily: "var(--font-serif)", fontSize: 22, lineHeight: 1.15, letterSpacing: "-0.01em", margin: "4px 0 0", color: "var(--ink)" }}>
          {title}
        </h3>
        <p style={{ color: "var(--ink-3)", fontSize: 14, lineHeight: 1.55, margin: "0 0 14px" }}>
          {text}
        </p>
      </div>
      <FeatureAnim kind={animKind} color={c} />
    </div>
  );
}
