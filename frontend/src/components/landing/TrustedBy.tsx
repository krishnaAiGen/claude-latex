"use client";

// Ordered for visual scanning: most-recognized names occupy the high-attention
// zones (far-left, center, far-right); lesser-known ones fill the interior.
const ORGS: Array<{ name: string; file: string }> = [
  { name: "IIT Guwahati", file: "iitg.png" }, // left anchor (seen first)
  { name: "National Yang Ming Chiao Tung University", file: "nycu.png" },
  { name: "National Central University", file: "ncu.png" },
  { name: "Amazon Research", file: "amazon.png" }, // ── center trio ──
  { name: "Imperial College London", file: "imperial.png" },
  { name: "Microsoft Research", file: "msr.png" }, // ──────────────
  { name: "Asia University", file: "asia.png" },
  { name: "Flipkart", file: "flipkart.png" }, // right anchor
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
        style={{
          maxWidth: 1400,
          margin: "0 auto",
          padding: "28px 20px",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 18,
        }}
      >
        <div
          style={{
            fontSize: 11,
            fontFamily: "var(--font-mono)",
            color: "var(--ink-3)",
            letterSpacing: ".12em",
            textTransform: "uppercase",
          }}
        >
          Trusted by researchers at
        </div>
        <div className="trusted-by-row">
          {ORGS.map((o) => (
            <div key={o.name} className="tb-chip" title={o.name}>
              <img className="tb-logo" src={`/logos/${o.file}`} alt={o.name} loading="lazy" decoding="async" />
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
