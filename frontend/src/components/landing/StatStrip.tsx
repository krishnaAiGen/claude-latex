"use client";

const STATS = [
  { label: "Before ScholarSK", value: "~12 wks", sub: "paper to submission", tone: "bad" as const },
  { label: "With ScholarSK", value: "~6 hrs", sub: "research → reviewed draft", tone: "good" as const },
  { label: "Reject rate ↓", value: "−47%", sub: "after venue-calibrated review", tone: "good" as const },
];

export default function StatStrip() {
  return (
    <section
      className="login-hero-scope stat-strip"
      style={{ padding: "32px 64px 56px", background: "var(--bg-cream)" }}
    >
      <div
        className="stat-strip-grid"
        style={{ maxWidth: 1240, margin: "0 auto", display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 16 }}
      >
        {STATS.map((s) => (
          <div key={s.label} className={`hook-card${s.tone === "bad" ? " bad" : ""}`}>
            <div className="h-label">{s.label}</div>
            <div className="h-num">{s.value}</div>
            <div className="h-sub">{s.sub}</div>
          </div>
        ))}
      </div>
    </section>
  );
}
