"use client";

import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { Check } from "lucide-react";
import StatusPill from "./StatusPill";

type Tier = "free" | "plus" | "pro";

interface Plan {
  name: string;
  tier: Tier;
  price: string;
  period: string;
  note?: string;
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
      "250 one-time credits, roughly 25 to 50 conversations",
      "DeepSeek V4 Flash only",
      "All three modes, namely Research, Writing, Review",
      "AI access while credits last. 1 Speed Review/mo, Deep is paid",
      "Latex editor and research editor are always free",
      "CodeMirror editor + Tiptap notes + PDF viewer",
      "Live compile + diff view",
      "4 projects across writing and research modes · 1 external collaborator",
    ],
  },
  {
    name: "Plus",
    tier: "plus",
    price: "$12",
    period: "/ month",
    note: "$10 / month billed annually",
    cta: "Go Plus",
    features: [
      "6,000 credits / month",
      "Mid-tier models, namely Gemini, DeepSeek, Kimi",
      "All three modes, full access",
      "Speed Review 5 / mo · Deep Review 2 / mo",
      "AI chat + agent edits",
      "Voice dictation, speak to the chat in every mode",
      "Rewind, undo agent edits turn by turn",
      "10 projects · 2 collaborators",
    ],
  },
  {
    name: "Pro",
    tier: "pro",
    price: "$25",
    period: "/ month",
    cta: "Go Pro",
    badge: "Most popular",
    features: [
      "13,000 credits / month",
      "All model families, incl. Claude Sonnet 5",
      "Speed & Deep Review, unlimited",
      "Everything in Plus, plus Pro-only:",
      "AI-assisted fix-all comments",
      "Parse handwritten notes & equations to LaTeX",
      "Research filters, namely Q1/A* venues, SJR, publisher",
      "Version history · Export review as PDF",
      "Unlimited projects · 5 collaborators",
    ],
  },
];

export default function Pricing() {
  const router = useRouter();
  const user = useEditorStore((s) => s.user);

  const handleClick = () => {
    if (user) {
      router.push("/dashboard");
      return;
    }
    document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <section id="pricing" style={{ padding: "88px 32px", maxWidth: 1480, margin: "0 auto", width: "100%" }}>
      <div
        className="pricing-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(280px, 0.85fr) 2.15fr",
          gap: 64,
          alignItems: "center",
        }}
      >
        <div data-reveal>
          <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 16 }}>
            <div className="rule-label" style={{ maxWidth: 200 }}>
              <span>get started</span>
            </div>
            <StatusPill state="live" />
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
          <p style={{ fontSize: 17, color: "var(--ink-3)", lineHeight: 1.6, margin: "16px 0 14px", maxWidth: 460 }}>
            <strong style={{ color: "var(--ink)" }}>250 one-time credits</strong> on signup, no card required. All three modes, AI access while credits last. Upgrade to Plus for 6,000/month or Pro for 13,000/month when you need more.
          </p>
          <p style={{ fontSize: 14, color: "var(--ink-3)", lineHeight: 1.6, margin: "0 0 14px", maxWidth: 460 }}>
            Pricing covers the workspace that&rsquo;s live today. Loop features roll out to existing plans as they ship.
          </p>
          {/* Full feature comparison across Free / Plus / Pro. Own line so it sits
              in the gap above the CTA rather than beside it. */}
          <div style={{ marginBottom: 16 }}>
            <button
              onClick={() => router.push("/pricing")}
              className="btn ghost sm"
              style={{
                gap: 4,
                fontSize: 15,
                color: "var(--accent)",
                padding: 0,
                background: "transparent",
              }}
            >
              See detailed pricing <span style={{ fontSize: 15 }}>→</span>
            </button>
          </div>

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
          data-reveal-group
          style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 20 }}
        >
          {PLANS.map((p, i) => {
            const isPro = p.tier === "pro";
            const isPlus = p.tier === "plus";
            const accentColor = isPro ? "var(--accent)" : isPlus ? "var(--accent)" : "var(--ink-3)";
            return (
              <div
                key={p.name}
                className="card"
                data-reveal-item
                style={{
                  "--reveal-i": i,
                  padding: 24,
                  display: "flex",
                  flexDirection: "column",
                  gap: 14,
                  position: "relative",
                  borderColor: isPro
                    ? "color-mix(in oklab, var(--accent) 50%, var(--rule))"
                    : isPlus
                      ? "color-mix(in oklab, var(--accent) 25%, var(--rule))"
                      : "var(--rule)",
                  boxShadow: isPro
                    ? "var(--shadow-2), 0 0 0 1px color-mix(in oklab, var(--accent) 20%, transparent)"
                    : isPlus ? "var(--shadow-2)" : "var(--shadow-1)",
                  background: isPro
                    ? "color-mix(in oklab, var(--accent) 4%, var(--paper))"
                    : "var(--paper)",
                } as React.CSSProperties}
              >
                {p.badge && (
                  <span style={{
                    position: "absolute", top: -10, right: 16,
                    padding: "3px 10px", fontFamily: "var(--font-mono)", fontSize: 10,
                    color: "#fff", background: "var(--accent)",
                    borderRadius: 999, letterSpacing: ".08em", textTransform: "uppercase", fontWeight: 600,
                  }}>
                    {p.badge}
                  </span>
                )}

                <div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: isPro ? "var(--accent)" : isPlus ? "var(--accent)" : "var(--ink-3)", letterSpacing: ".08em", textTransform: "uppercase", fontWeight: isPro ? 700 : 400 }}>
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
                  {p.note && (
                    <div style={{ fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginTop: 3 }}>
                      {p.note}
                    </div>
                  )}
                </div>

                <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 10 }}>
                  {p.features.map((f) => (
                    <li key={f} style={{ display: "flex", alignItems: "flex-start", gap: 8, fontSize: 13, color: f === "Everything in Plus, plus:" ? "var(--ink-4)" : "var(--ink-2)", lineHeight: 1.45, fontStyle: f === "Everything in Plus, plus:" ? "italic" : "normal" }}>
                      {f !== "Everything in Plus, plus:" && <Check size={14} style={{ color: accentColor, marginTop: 2, flexShrink: 0 }} />}
                      <span>{f}</span>
                    </li>
                  ))}
                </ul>

                <button
                  className={isPro || isPlus ? "btn accent" : "btn"}
                  onClick={handleClick}
                  style={{ width: "100%", justifyContent: "center", padding: "10px 14px", marginTop: "auto" }}
                >
                  {p.cta}
                </button>
              </div>
            );
          })}
        </div>
      </div>

      <style jsx>{`
        @media (max-width: 1200px) {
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
