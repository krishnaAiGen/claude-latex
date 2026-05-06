"use client";

import TriModeHero from "./TriModeHero";
import HeroAuthCard from "./HeroAuthCard";

const CHIPS = ["CodeMirror LaTeX", "@google_scholar", "Tiptap notes", "PDF → Make note", "4 review agents", "Top-20 prior art"];

export default function LandingHero() {
  return (
    <section className="hero-grid" style={{ display: "grid", gridTemplateColumns: "1.1fr 1fr", minHeight: "calc(100vh - 60px)" }}>
      {/* LEFT — editorial */}
      <div className="hero-left" style={{ position: "relative", padding: "48px 56px 32px", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <div
          className="grid-lines"
          style={{ position: "absolute", inset: 0, opacity: 0.5, maskImage: "radial-gradient(ellipse at 30% 40%, black, transparent 70%)", WebkitMaskImage: "radial-gradient(ellipse at 30% 40%, black, transparent 70%)", pointerEvents: "none" }}
        />
        <div style={{ flex: 1, display: "grid", alignContent: "center", position: "relative", zIndex: 1, paddingRight: 40, maxWidth: 640 }}>
          <div className="rule-label" style={{ marginBottom: 22 }}>
            <span>now in public beta · v1.0</span>
          </div>
          <h1 style={{ fontFamily: "var(--font-serif)", fontSize: "clamp(44px, 5.5vw, 76px)", lineHeight: 1.08, letterSpacing: "-0.02em", margin: "0 0 28px", color: "var(--ink)", fontWeight: 400 }}>
            The whole paper<br />
            <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>lifecycle, in</em>{" "}
            <span className="prism-text">one workspace</span>.
          </h1>
          <p style={{ color: "var(--ink-3)", fontSize: 17, lineHeight: 1.55, maxWidth: 540, margin: "0 0 24px" }}>
            Read the literature, write the draft, stress-test it before submission. Three modes — <strong style={{ color: "var(--ink)" }}>Research</strong>, <strong style={{ color: "var(--ink)" }}>Writing</strong>, <strong style={{ color: "var(--ink)" }}>Review</strong> — sharing one library, one editor, and one AI that knows your paper end to end.
          </p>

          <TriModeHero />

          <div style={{ display: "flex", gap: 10, marginTop: 24, flexWrap: "wrap" }}>
            {CHIPS.map((c) => <span key={c} className="chip">{c}</span>)}
          </div>
        </div>
      </div>

      {/* RIGHT — auth card */}
      <div
        id="auth-card"
        className="hero-right"
        style={{ display: "grid", placeItems: "center", padding: "48px 32px", background: "linear-gradient(180deg, transparent, color-mix(in oklab, var(--accent) 5%, transparent))" }}
      >
        <HeroAuthCard />
      </div>
    </section>
  );
}
