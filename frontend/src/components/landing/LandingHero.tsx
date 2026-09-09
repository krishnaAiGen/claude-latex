"use client";

import { useState } from "react";
import { Users } from "lucide-react";

import Link from "next/link";

import CommunityModal from "@/components/CommunityButtons";
import HeroAuthCard from "./HeroAuthCard";
import { BANNER_WORKSHOP_CODE } from "./WorkshopBanner";

export default function LandingHero() {
  // One button opening a chooser, rather than two buttons in the CTA row —
  // the row already carries the primary action and shouldn't compete with it.
  const [communityOpen, setCommunityOpen] = useState(false);

  return (
    <section
      className="hero-grid"
      style={{ display: "grid", gridTemplateColumns: "1.05fr .95fr", minHeight: "calc(100vh - 60px)" }}
    >
      {/* LEFT — editorial */}
      <div
        className="hero-left"
        style={{ position: "relative", padding: "56px 64px 48px", display: "flex", flexDirection: "column", overflow: "hidden" }}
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
            Scripta · The workspace is live
          </div>

          <h1
            className="animate-fadeInUp"
            style={{
              fontFamily: "var(--font-serif)",
              fontWeight: 500,
              fontSize: "clamp(32px, 3.8vw, 52px)",
              lineHeight: 1.02,
              letterSpacing: "-0.03em",
              margin: "18px 0 0",
              color: "var(--ink)",
              animationDelay: "0.12s",
            }}
          >
            Scripta, the{" "}
            <span className="gradient-ital">AI research workspace</span>{" "}
            <span className="amber-ital">for scientists.</span>
          </h1>

          <p className="animate-fadeInUp" style={{ marginTop: 18, maxWidth: "52ch", fontSize: 16, lineHeight: 1.6, color: "var(--ink-2)", animationDelay: "0.2s" }}>
            Research, write and review in one place: literature search across millions of papers,
            a collaborative LaTeX editor whose citations resolve to real DOIs, and venue-calibrated
            review before a human reviewer ever sees your draft.
          </p>

          <div className="animate-fadeInUp" style={{ marginTop: 32, display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center", animationDelay: "0.28s" }}>
            {/* TEMPORARY while the workshop is open — remove this button (and the
                BANNER_WORKSHOP_CODE import) after the event, and restore
                "Try the workspace free" to lhs-btn-dark as the primary CTA. */}
            <a className="lhs-btn-dark" href={`/workshop/${encodeURIComponent(BANNER_WORKSHOP_CODE)}?src=hero`}>
              Register for workshop <span className="arr">→</span>
            </a>
            <a
              className="lhs-btn-amber"
              href="#auth-card"
              onClick={(e) => {
                e.preventDefault();
                document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth" });
              }}
            >
              Try the workspace free <span className="arr">→</span>
            </a>
            {/* The loop story lives on the root landing now — link out, not down. */}
            <Link className="lhs-btn-amber" href="/">
              See the autonomous loop we&rsquo;re building
            </Link>
            <button
              onClick={() => setCommunityOpen(true)}
              style={{
                fontSize: 14, color: "var(--ink-3)", background: "none", border: "none",
                cursor: "pointer", padding: "0 4px", display: "inline-flex", alignItems: "center", gap: 6,
                fontFamily: "inherit",
              }}
            >
              <Users size={14} aria-hidden /> Join the community
            </button>
            <a
              href="https://calendly.com/research-ykrishna/30min"
              target="_blank"
              rel="noopener noreferrer"
              style={{ fontSize: 14, color: "var(--ink-3)", textDecoration: "none", padding: "0 4px" }}
            >
              Book a 30-min demo <span style={{ fontSize: 13 }}>→</span>
            </a>
          </div>

          {communityOpen && <CommunityModal onClose={() => setCommunityOpen(false)} />}

          <div className="hook-card animate-fadeInUp" style={{ animationDelay: "0.36s" }}>
            <div className="hook bad">
              <div className="h-label">Before Sagitra</div>
              <div className="h-num">~12 wks</div>
              <div className="h-cap">paper to submission</div>
            </div>
            <div className="hook">
              <div className="h-label">With the workspace</div>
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
