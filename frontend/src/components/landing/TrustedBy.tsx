"use client";

const ORGS: Array<{ name: string; italic?: boolean }> = [
  { name: "Stanford" },
  { name: "MIT", italic: true },
  { name: "DeepMind" },
  { name: "INRIA", italic: true },
  { name: "KAIST" },
  { name: "Melbourne", italic: true },
  { name: "ETH Zürich" },
];

export default function TrustedBy() {
  return (
    <section
      style={{
        borderTop: "1px solid var(--rule)",
        borderBottom: "1px solid var(--rule)",
        background: "var(--bg-2)",
      }}
    >
      <div
        className="trusted-by-row"
        style={{
          maxWidth: 1240,
          margin: "0 auto",
          padding: "22px 32px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 24,
          flexWrap: "wrap",
        }}
      >
        <div
          style={{
            fontSize: 11,
            fontFamily: "var(--font-mono)",
            color: "var(--ink-3)",
            letterSpacing: ".1em",
            textTransform: "uppercase",
          }}
        >
          Trusted by researchers at
        </div>
        <div
          style={{
            display: "flex",
            gap: 36,
            alignItems: "center",
            flexWrap: "wrap",
            fontFamily: "var(--font-serif)",
            fontSize: 20,
            color: "var(--ink-3)",
            letterSpacing: "-0.01em",
          }}
        >
          {ORGS.map((o) => (
            <span key={o.name} style={{ fontStyle: o.italic ? "italic" : "normal" }}>
              {o.name}
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}
