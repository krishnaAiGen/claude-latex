"use client";

import Link from "next/link";
import HeroAuthCard from "./HeroAuthCard";

export default function LandingHero() {
  return (
    <section
      className="hero-grid"
      style={{ display: "grid", gridTemplateColumns: "1.05fr .95fr", minHeight: "calc(100vh - 60px)" }}
    >
      {/* LEFT — editorial */}
      <div
        className="hero-left"
        style={{ position: "relative", padding: "80px 64px 60px", display: "flex", flexDirection: "column", overflow: "hidden" }}
      >
        <div
          className="grid-lines"
          style={{
            position: "absolute",
            inset: 0,
            opacity: 0.4,
            maskImage: "radial-gradient(ellipse at 30% 40%, black, transparent 70%)",
            WebkitMaskImage: "radial-gradient(ellipse at 30% 40%, black, transparent 70%)",
            pointerEvents: "none",
          }}
        />
        <div
          style={{
            flex: 1,
            display: "grid",
            alignContent: "center",
            position: "relative",
            zIndex: 1,
            paddingRight: 32,
            maxWidth: 720,
          }}
        >
          <div className="lhs-kicker animate-fadeInUp" style={{ marginBottom: 0, animationDelay: "0.05s" }}>
            <span className="pulse" />
            now in public beta · v1.0
          </div>

          <h1
            className="animate-fadeInUp"
            style={{
              fontFamily: "var(--font-serif)",
              fontWeight: 500,
              fontSize: "clamp(44px, 6vw, 84px)",
              lineHeight: 0.96,
              letterSpacing: "-0.03em",
              margin: "24px 0 0",
              color: "var(--ink)",
              animationDelay: "0.12s",
            }}
          >
            From research question to{" "}
            <span className="gradient-ital">peer-reviewed</span>{" "}
            <span className="ital">draft —</span>{" "}
            <span className="amber-ital">in one sitting.</span>
          </h1>

          <p
            className="lead animate-fadeInUp"
            style={{
              marginTop: 28,
              fontSize: 18,
              lineHeight: 1.55,
              color: "var(--ink-2)",
              maxWidth: 560,
              animationDelay: "0.2s",
            }}
          >
            Stop hunting for papers across thirty tabs, writing sections paragraph by paragraph, and guessing what reviewers will say.{" "}
            <b style={{ color: "var(--ink)" }}>Sagitra</b> is the AI-powered research workspace where{" "}
            <b style={{ color: "var(--ink)" }}>discovery, writing, and peer review</b> happen in one place — connected by a shared knowledge layer.
          </p>

          <div className="animate-fadeInUp" style={{ marginTop: 32, display: "flex", gap: 12, flexWrap: "wrap", animationDelay: "0.28s" }}>
            <a
              className="lhs-btn-dark"
              href="#auth-card"
              onClick={(e) => {
                e.preventDefault();
                document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth" });
              }}
            >
              Try Sagitra free <span className="arr">→</span>
            </a>
            <Link
              className="lhs-btn-teal"
              href="/demo"
              scroll={false}
            >
              Watch 90-sec demo
            </Link>
            <a
              className="lhs-btn-amber"
              href="https://calendly.com/research-ykrishna/30min"
              target="_blank"
              rel="noopener noreferrer"
            >
              Book a 30-min demo
            </a>
          </div>

          <div className="hook-card animate-fadeInUp" style={{ animationDelay: "0.36s" }}>
            <div className="hook bad">
              <div className="h-label">Before Sagitra</div>
              <div className="h-num">~12 wks</div>
              <div className="h-cap">paper to submission</div>
            </div>
            <div className="hook">
              <div className="h-label">With Sagitra</div>
              <div className="h-num" style={{ color: "var(--accent-ink)" }}>~6 hrs</div>
              <div className="h-cap">research → reviewed draft</div>
            </div>
            <div className="hook">
              <div className="h-label">Reject rate ↓</div>
              <div className="h-num" style={{ color: "oklch(45% .15 150)" }}>−47%</div>
              <div className="h-cap">after venue-calibrated review</div>
            </div>
          </div>
        </div>
      </div>

      {/* RIGHT — auth card */}
      <div
        id="auth-card"
        className="hero-right"
        style={{
          display: "grid",
          placeItems: "center",
          padding: "56px 32px",
          background: "linear-gradient(180deg, transparent, color-mix(in oklab, var(--accent) 6%, transparent))",
        }}
      >
        <HeroAuthCard />
      </div>

    </section>
  );
}
