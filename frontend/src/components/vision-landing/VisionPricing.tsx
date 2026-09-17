"use client";

import { VISION_LOOP_TIER } from "./visionData";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

/**
 * Forked from loop-landing/LoopPricing when the public page dropped the
 * Scripta-plans paragraph and the "Experiment agent runs the experiments"
 * line. /vision keeps both, since they explain the business model.
 *
 * TrustedByOrgs and LoopFinalCTA are unchanged and still shared from
 * loop-landing — only the tier card diverges.
 */
export function VisionPricing({ onJoinWaitlist }: { onJoinWaitlist: () => void }) {
  return (
    <section id="pricing" style={{ marginTop: 70, padding: "76px 28px", background: "#efeee9", borderTop: "1px solid rgba(20,23,26,.08)", scrollMarginTop: 70 }}>
      <div style={{ maxWidth: 1280, margin: "0 auto", display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,380px),1fr))", gap: 48, alignItems: "center" }}>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", textTransform: "uppercase", color: "#5c6169" }}>Pricing</div>
          <h2 style={{ margin: "14px 0 0", fontFamily: SERIF, fontWeight: 400, fontSize: "clamp(30px,3.6vw,44px)", lineHeight: 1.1, letterSpacing: "-.015em" }}>
            Free to start, <span style={{ fontStyle: "italic", color: "var(--a1)" }}>no card required.</span>
          </h2>
          <p style={{ margin: "14px 0 0", maxWidth: "54ch", fontSize: 15.5, lineHeight: 1.6, color: "#3f454c" }}>
            The three live agents are covered by Scripta&rsquo;s plans — start free, upgrade when a paper
            demands it. The fully autonomous loop lands as its own tier, and the waitlist gets it first.
          </p>
          <div style={{ marginTop: 20, display: "flex", gap: 12, flexWrap: "wrap" }}>
            <a className="ll-btn-outline" href="/pricing" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "11px 17px", borderRadius: 10, border: "1px solid rgba(20,23,26,.2)", color: "#14171a", fontSize: 14, fontWeight: 500 }}>
              See Scripta plans <span style={{ opacity: 0.6 }}>→</span>
            </a>
            <a className="ll-btn-dark" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "11px 17px", borderRadius: 10, background: "#14171a", color: "#fff", fontSize: 14, fontWeight: 500 }}>
              Start free on Scripta <span style={{ opacity: 0.6 }}>→</span>
            </a>
          </div>
        </div>

        {/* The one plan this page owns — hero-sized Loop tier card */}
        <div style={{ minWidth: 0, maxWidth: 520, justifySelf: "center", width: "100%", display: "flex", flexDirection: "column", gap: 14, padding: "26px 24px", borderRadius: 16, background: "#fdf8ef", border: "1px solid rgba(166,112,26,.4)", boxShadow: "0 24px 56px -32px rgba(122,85,20,.45)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <span style={{ fontFamily: MONO, fontSize: 11, letterSpacing: ".12em", textTransform: "uppercase", color: "#a6701a" }}>{VISION_LOOP_TIER.tier}</span>
            <span style={{ fontFamily: MONO, fontSize: 10, letterSpacing: ".1em", textTransform: "uppercase", color: "#a6701a" }}>{VISION_LOOP_TIER.badge}</span>
          </div>
          <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
            <span style={{ fontFamily: SERIF, fontSize: 42, color: "#a6701a" }}>{VISION_LOOP_TIER.price}</span>
            <span style={{ fontFamily: MONO, fontSize: 11, color: "#8b9096" }}>{VISION_LOOP_TIER.per}</span>
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {VISION_LOOP_TIER.items.map((it) => (
              <div key={it} style={{ display: "flex", gap: 8, fontSize: 14, lineHeight: 1.5, color: "#3f454c" }}>
                <span style={{ color: "var(--a1)" }}>✓</span><span>{it}</span>
              </div>
            ))}
          </div>
          <a
            href="#waitlist"
            onClick={(e) => { e.preventDefault(); onJoinWaitlist(); }}
            style={{ marginTop: 6, textAlign: "center", padding: "12px 16px", borderRadius: 10, background: "#a6701a", color: "#fff", fontSize: 14, fontWeight: 600 }}
          >
            Join the loop waitlist
          </a>
        </div>
      </div>
    </section>
  );
}
