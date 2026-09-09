"use client";

import { CALENDLY_URL, ORGS, PLANS } from "./loopData";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

export function TrustedByOrgs() {
  return (
    <section style={{ padding: "64px 28px 6px", maxWidth: 1280, margin: "0 auto" }}>
      <div style={{ textAlign: "center" }}>
        <div style={{ fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", textTransform: "uppercase", color: "#5c6169" }}>Trusted by researchers at</div>
        <div style={{ marginTop: 20, display: "flex", gap: 10, flexWrap: "wrap", justifyContent: "center" }}>
          {ORGS.map((o) => (
            <div key={o} style={{ padding: "12px 18px", background: "#fff", border: "1px solid rgba(20,23,26,.1)", borderRadius: 10, fontSize: 13.5, color: "#3f454c" }}>{o}</div>
          ))}
        </div>
      </div>
    </section>
  );
}

export function LoopPricing({ onJoinWaitlist }: { onJoinWaitlist: () => void }) {
  return (
    <section id="pricing" style={{ marginTop: 70, padding: "76px 28px", background: "#efeee9", borderTop: "1px solid rgba(20,23,26,.08)", scrollMarginTop: 70 }}>
      <div style={{ maxWidth: 1280, margin: "0 auto" }}>
        <div style={{ maxWidth: "56ch" }}>
          <div style={{ fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", textTransform: "uppercase", color: "#5c6169" }}>Pricing</div>
          <h2 style={{ margin: "14px 0 0", fontFamily: SERIF, fontWeight: 400, fontSize: "clamp(30px,3.6vw,44px)", lineHeight: 1.1, letterSpacing: "-.015em" }}>
            Free to start, <span style={{ fontStyle: "italic", color: "var(--a1)" }}>no card required.</span>
          </h2>
          <p style={{ margin: "14px 0 0", fontSize: 15.5, lineHeight: 1.6, color: "#3f454c" }}>
            Today&rsquo;s plans cover the three live agents. New stages reach existing plans as they ship; the fully
            autonomous loop lands as its own tier.
          </p>
        </div>
        <div style={{ marginTop: 34, display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,240px),1fr))", gap: 16, alignItems: "stretch" }}>
          {PLANS.map((p) => (
            <div key={p.tier} style={{ display: "flex", flexDirection: "column", gap: 12, padding: "22px 20px", borderRadius: 14, background: p.bg, border: `1px solid ${p.border}` }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
                <span style={{ fontFamily: MONO, fontSize: 10.5, letterSpacing: ".12em", textTransform: "uppercase", color: p.tagColor }}>{p.tier}</span>
                <span style={{ fontFamily: MONO, fontSize: 9.5, letterSpacing: ".1em", textTransform: "uppercase", color: p.badgeColor }}>{p.badge}</span>
              </div>
              <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                <span style={{ fontFamily: SERIF, fontSize: 36, color: p.priceColor }}>{p.price}</span>
                <span style={{ fontFamily: MONO, fontSize: 11, color: "#8b9096" }}>{p.per}</span>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 7 }}>
                {p.items.map((it) => (
                  <div key={it} style={{ display: "flex", gap: 8, fontSize: 13.5, lineHeight: 1.5, color: p.itemColor }}>
                    <span style={{ color: "var(--a1)" }}>✓</span><span>{it}</span>
                  </div>
                ))}
              </div>
              <a
                href={p.href === "waitlist" ? "#waitlist" : p.href}
                onClick={p.href === "waitlist" ? (e) => { e.preventDefault(); onJoinWaitlist(); } : undefined}
                style={{ marginTop: "auto", textAlign: "center", padding: "10px 14px", borderRadius: 9, background: p.ctaBg, color: p.ctaColor, border: `1px solid ${p.ctaBorder}`, fontSize: 13.5, fontWeight: 600 }}
              >
                {p.cta}
              </a>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

export function LoopFinalCTA() {
  return (
    <section id="start" style={{ padding: "80px 28px 84px", maxWidth: 1280, margin: "0 auto", scrollMarginTop: 70 }}>
      <div style={{ position: "relative", overflow: "hidden", borderRadius: 20, padding: "64px 32px", textAlign: "center", background: "radial-gradient(600px 300px at 50% 0%,color-mix(in srgb, var(--a2) 28%, transparent),transparent 70%),var(--dk2)" }}>
        <div style={{ position: "relative" }}>
          <div style={{ fontFamily: MONO, fontSize: 11, letterSpacing: ".14em", textTransform: "uppercase", color: "var(--a4)" }}>Get started</div>
          <h2 style={{ margin: "16px auto 0", maxWidth: "26ch", fontFamily: SERIF, fontWeight: 400, fontSize: "clamp(30px,4vw,50px)", lineHeight: 1.06, color: "#fff" }}>
            Spend your months on the idea <span style={{ fontStyle: "italic", color: "#e3b566" }}>that survives.</span>
          </h2>
          <p style={{ margin: "18px auto 0", maxWidth: "56ch", fontSize: 15.5, lineHeight: 1.6, color: "rgba(255,255,255,.78)" }}>
            Free for your first paper, no card required. Put one hypothesis through the loop and see the verdict in days.
          </p>
          <div style={{ marginTop: 26, display: "flex", gap: 12, justifyContent: "center", flexWrap: "wrap" }}>
            <a className="ll-btn-bright" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "13px 22px", borderRadius: 10, background: "var(--a2)", color: "var(--on2)", fontSize: 14.5, fontWeight: 600 }}>
              Try Scripta, our AI research workspace <span style={{ opacity: 0.6 }}>→</span>
            </a>
            <a className="ll-btn-amber" href={CALENDLY_URL} target="_blank" rel="noopener noreferrer" style={{ display: "inline-flex", alignItems: "center", gap: 8, padding: "13px 22px", borderRadius: 10, border: "1px solid rgba(227,181,102,.55)", color: "#e3b566", fontSize: 14.5, fontWeight: 600 }}>
              Book a 30-min demo
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}
