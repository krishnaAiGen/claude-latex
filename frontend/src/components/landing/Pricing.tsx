"use client";

import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { Check } from "lucide-react";

type Tier = "free" | "pro" | "max";

interface Plan {
  name: string;
  tier: Tier;
  price: string;
  period: string;
  cta: string;
  badge?: string;
  features: string[];
}

const PLANS: Plan[] = [
  {
    name: "Free",
    tier: "free",
    price: "$0",
    period: "",
    cta: "Start free",
    features: [
      "2,000 credits",
      "All three modes — Research, Writing, Review",
      "CodeMirror editor + Tiptap notes",
      "PDF viewer with Make-note linking",
      "Live compile + diff view",
      "Sonnet 4.6 · @google_scholar",
    ],
  },
  {
    name: "Pro",
    tier: "pro",
    price: "$24",
    period: "/ month",
    cta: "Go Pro",
    badge: "Popular",
    features: [
      "15,000 credits / month",
      "Unlimited projects across all modes",
      "4 specialist review agents + Top-20 prior art",
      "Priority compile queue",
      "Threaded comments + version history",
      "5 themes · BYO API key",
    ],
  },
  {
    name: "Max",
    tier: "max",
    price: "$49",
    period: "/ month",
    cta: "Go Max",
    badge: "Best value",
    features: [
      "32,000 credits / month",
      "Everything in Pro",
      "Highest priority compile queue",
      "Early access to new models & features",
      "Extended version history (90 days)",
      "Dedicated support",
    ],
  },
];

export default function Pricing() {
  const router = useRouter();
  const user = useEditorStore((s) => s.user);

  const handleClick = () => {
    router.push("/login");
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
            Free to start,{" "}
            <em style={{ fontStyle: "italic", color: "var(--accent)" }}>no card required.</em>
          </h2>
          <p style={{ fontSize: 17, color: "var(--ink-3)", lineHeight: 1.6, margin: "16px 0 28px", maxWidth: 460 }}>
            <strong style={{ color: "var(--ink)" }}>2,000 credits</strong> included on signup, no card required. Unlimited compiles, all three modes, full diff view. Upgrade to Pro for 15,000 or Max for 32,000 credits when you need more room.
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
          style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 16 }}
        >
          {PLANS.map((p) => {
            const isPro = p.tier === "pro";
            const isMax = p.tier === "max";
            const accentColor = isMax ? "var(--accent-3)" : "var(--accent)";
            return (
              <div
                key={p.name}
                className="card rise"
                style={{
                  padding: 24,
                  display: "flex",
                  flexDirection: "column",
                  gap: 14,
                  position: "relative",
                  borderColor: isMax
                    ? "color-mix(in oklab, var(--accent-3) 50%, var(--rule))"
                    : isPro
                    ? "color-mix(in oklab, var(--accent) 40%, var(--rule))"
                    : "var(--rule)",
                  boxShadow: isMax ? "var(--shadow-2), 0 0 0 1px color-mix(in oklab, var(--accent-3) 20%, transparent)" : isPro ? "var(--shadow-2)" : "var(--shadow-1)",
                  background: isMax
                    ? "color-mix(in oklab, var(--accent-3) 4%, var(--paper))"
                    : "var(--paper)",
                }}
              >
                {p.badge && (
                  <span style={{
                    position: "absolute", top: -10, right: 16,
                    padding: "3px 10px", fontFamily: "var(--font-mono)", fontSize: 10,
                    color: "#fff",
                    background: isMax ? "var(--accent-3)" : "var(--accent)",
                    borderRadius: 999, letterSpacing: ".08em", textTransform: "uppercase", fontWeight: 600,
                  }}>
                    {p.badge}
                  </span>
                )}

                <div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: isMax ? "var(--accent-3)" : isPro ? "var(--accent)" : "var(--ink-3)", letterSpacing: ".08em", textTransform: "uppercase", fontWeight: isMax ? 700 : 400 }}>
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
                      <Check size={14} style={{ color: accentColor, marginTop: 2, flexShrink: 0 }} />
                      <span>{f}</span>
                    </li>
                  ))}
                </ul>

                <button
                  className={isMax || isPro ? "btn accent" : "btn"}
                  onClick={handleClick}
                  style={{
                    width: "100%", justifyContent: "center", padding: "10px 14px", marginTop: "auto",
                    ...(isMax ? { background: "var(--accent-3)", borderColor: "var(--accent-3)" } : {}),
                  }}
                >
                  {p.cta}
                </button>
              </div>
            );
          })}
        </div>
      </div>

      <style jsx>{`
        @media (max-width: 1100px) {
          :global(.pricing-grid) {
            grid-template-columns: 1fr !important;
            gap: 40px !important;
          }
        }
        @media (max-width: 720px) {
          :global(.plans-grid) {
            grid-template-columns: 1fr 1fr !important;
          }
        }
        @media (max-width: 480px) {
          :global(.plans-grid) {
            grid-template-columns: 1fr !important;
          }
        }
      `}</style>
    </section>
  );
}
