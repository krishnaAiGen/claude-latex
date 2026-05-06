"use client";

import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { Check } from "lucide-react";

interface Plan {
  name: string;
  price: string;
  period: string;
  cta: string;
  highlighted: boolean;
  features: string[];
}

const PLANS: Plan[] = [
  {
    name: "Free",
    price: "$0",
    period: "forever",
    cta: "Start free",
    highlighted: false,
    features: [
      "1,000 credits / month",
      "All three modes — Research, Writing, Review",
      "CodeMirror editor + Tiptap notes",
      "PDF viewer with Make-note linking",
      "Live compile + diff view",
      "Sonnet 4.5 · @google_scholar",
    ],
  },
  {
    name: "Pro",
    price: "$20",
    period: "per researcher/mo",
    cta: "Go Pro",
    highlighted: true,
    features: [
      "15,000 credits / month",
      "Unlimited projects across all modes",
      "4 specialist review agents + Top-20 prior art",
      "Priority compile queue",
      "Threaded comments + version history",
      "5 themes · BYO API key",
    ],
  },
];

export default function Pricing() {
  const router = useRouter();
  const user = useEditorStore((s) => s.user);

  const handleClick = () => {
    router.push(user ? "/dashboard" : "/login");
  };

  return (
    <section id="pricing" style={{ padding: "88px 32px", maxWidth: 1240, margin: "0 auto", width: "100%" }}>
      <div
        className="pricing-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "1fr 1.4fr",
          gap: 56,
          alignItems: "center",
        }}
      >
        <div>
          <div className="rule-label" style={{ marginBottom: 16, maxWidth: 200 }}>
            <span>get started</span>
          </div>
          <h2
            style={{
              fontFamily: "var(--font-serif)",
              fontSize: "clamp(36px, 4vw, 56px)",
              lineHeight: 1.05,
              letterSpacing: "-0.02em",
              margin: 0,
              color: "var(--ink)",
              fontWeight: 400,
            }}
          >
            Free, every month,{" "}
            <em style={{ fontStyle: "italic", color: "var(--accent)" }}>forever.</em>
          </h2>
          <p style={{ fontSize: 17, color: "var(--ink-3)", lineHeight: 1.6, margin: "16px 0 28px", maxWidth: 460 }}>
            <strong style={{ color: "var(--ink)" }}>1,000 credits every month</strong>, no card required. Unlimited compiles, all three modes, full diff view. Upgrade to Pro for 15,000 credits and unlimited projects when you need more room.
          </p>
          <button
            className="btn primary"
            onClick={handleClick}
            style={{ padding: "12px 18px", gap: 8 }}
          >
            {user ? "Open dashboard" : "Create your account"}
            <span style={{ fontSize: 14 }}>→</span>
          </button>
        </div>

        <div
          className="plans-grid"
          style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}
        >
          {PLANS.map((p) => (
            <div
              key={p.name}
              className="card rise"
              style={{
                padding: 24,
                display: "flex",
                flexDirection: "column",
                gap: 14,
                position: "relative",
                borderColor: p.highlighted
                  ? "color-mix(in oklab, var(--accent) 40%, var(--rule))"
                  : "var(--rule)",
                boxShadow: p.highlighted ? "var(--shadow-2)" : "var(--shadow-1)",
              }}
            >
              {p.highlighted && (
                <span
                  style={{
                    position: "absolute",
                    top: -10,
                    right: 16,
                    padding: "3px 10px",
                    fontFamily: "var(--font-mono)",
                    fontSize: 10,
                    color: "var(--accent-fg)",
                    background: "var(--accent)",
                    borderRadius: 999,
                    letterSpacing: ".08em",
                    textTransform: "uppercase",
                    fontWeight: 600,
                  }}
                >
                  Popular
                </span>
              )}
              <div>
                <div
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: 11,
                    color: "var(--ink-3)",
                    letterSpacing: ".08em",
                    textTransform: "uppercase",
                  }}
                >
                  {p.name}
                </div>
                <div style={{ display: "flex", alignItems: "baseline", gap: 6, marginTop: 4 }}>
                  <span style={{ fontFamily: "var(--font-serif)", fontSize: 44, color: "var(--ink)", lineHeight: 1, letterSpacing: "-0.02em" }}>
                    {p.price}
                  </span>
                  <span style={{ fontSize: 12, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                    {p.period}
                  </span>
                </div>
              </div>

              <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 10 }}>
                {p.features.map((f) => (
                  <li key={f} style={{ display: "flex", alignItems: "flex-start", gap: 8, fontSize: 13, color: "var(--ink-2)", lineHeight: 1.45 }}>
                    <Check size={14} style={{ color: p.highlighted ? "var(--accent)" : "var(--ok)", marginTop: 2, flexShrink: 0 }} />
                    <span>{f}</span>
                  </li>
                ))}
              </ul>

              <button
                className={p.highlighted ? "btn accent" : "btn"}
                onClick={handleClick}
                style={{ width: "100%", justifyContent: "center", padding: "10px 14px", marginTop: "auto" }}
              >
                {p.cta}
              </button>
            </div>
          ))}
        </div>
      </div>

      <style jsx>{`
        @media (max-width: 960px) {
          :global(.pricing-grid) {
            grid-template-columns: 1fr !important;
            gap: 40px !important;
          }
        }
        @media (max-width: 540px) {
          :global(.plans-grid) {
            grid-template-columns: 1fr !important;
          }
        }
      `}</style>
    </section>
  );
}
