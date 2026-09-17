"use client";

import { useState } from "react";
import ContactModal from "../ContactModal";
import LoopHero from "./LoopHero";
import ProblemSection from "./ProblemSection";
import WaitlistModal from "./WaitlistModal";
import WhatRunsToday from "./WhatRunsToday";
import { LoopFinalCTA, LoopPricing, TrustedByOrgs } from "./LoopPricing";

const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

/**
 * sagitra.com root — the autonomous research loop story. The workspace product
 * (Scripta) has its own landing at /scripta; every workspace CTA points there.
 *
 * This page is deliberately outcome-level: it shows what the loop produces, not
 * how any stage is built. The unabridged version — full stage protocol, agent
 * message passing, calibrated review scores — is archived at /vision for
 * investor conversations. Keep new copy on the same side of that line.
 *
 * All motion is pure CSS keyframes on 9s/18s tracks — no JS animation.
 */
export default function LoopLandingPage() {
  const [contactOpen, setContactOpen] = useState(false);
  const [waitlistOpen, setWaitlistOpen] = useState(false);

  return (
    <div
      className="loop-landing"
      style={{
        height: "100vh",
        overflowY: "auto",
        background: "#f4f3ef",
        color: "#14171a",
        fontFamily: "var(--font-loop-sans), 'Instrument Sans', system-ui, sans-serif",
        WebkitFontSmoothing: "antialiased",
        // Emerald theme tokens from the mockup, scoped to this page.
        ["--a1" as string]: "#0C6B47",
        ["--a2" as string]: "#12A06A",
        ["--a3" as string]: "#E6F4EC",
        ["--a4" as string]: "#5FD6A4",
        ["--dk" as string]: "#0E1512",
        ["--dk2" as string]: "#0A2019",
        ["--on2" as string]: "#062A1E",
      }}
    >
      <style>{KEYFRAMES}</style>

      <div style={{ minHeight: "100vh", overflowX: "hidden" }}>
        <header style={{ position: "sticky", top: 0, zIndex: 40, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 24, padding: "14px 28px", background: "rgba(244,243,239,.86)", backdropFilter: "blur(12px)", WebkitBackdropFilter: "blur(12px)", borderBottom: "1px solid rgba(20,23,26,.08)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div style={{ width: 26, height: 26, borderRadius: 7, background: "linear-gradient(150deg,var(--a2),var(--a1) 60%,#a6701a)", display: "flex", alignItems: "center", justifyContent: "center", fontFamily: SERIF, fontStyle: "italic", fontSize: 15, color: "#fff" }}>S</div>
            <span style={{ fontSize: 16, fontWeight: 500, letterSpacing: "-.01em" }}>Sagitra</span>
          </div>
          <nav style={{ display: "flex", alignItems: "center", gap: 22, fontSize: 13.5, color: "#5c6169", flexWrap: "wrap", justifyContent: "center" }}>
            <a className="ll-nav" href="#why" style={{ color: "#14171a", fontWeight: 500 }}>The problem</a>
            <a className="ll-nav" href="#loop" style={{ color: "#5c6169" }}>The loop</a>
            <a className="ll-nav" href="#pricing" style={{ color: "#5c6169" }}>Pricing</a>
          </nav>
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <a className="ll-nav" href="/scripta" style={{ fontSize: 13.5, color: "#5c6169" }}>Sign in</a>
            <a className="ll-btn-dark" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 7, padding: "9px 15px", borderRadius: 9, background: "#14171a", color: "#fff", fontSize: 13.5, fontWeight: 500 }}>
              Open workspace <span style={{ opacity: 0.6 }}>→</span>
            </a>
          </div>
        </header>

        {/* Announcement strip — the workspace layer is live today */}
        <a className="ll-banner" href="/scripta" style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: 10, flexWrap: "wrap", padding: "11px 20px", background: "var(--a1)", color: "#fff", fontSize: 13.5 }}>
          <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
            <span style={{ width: 6, height: 6, borderRadius: "50%", background: "var(--a4)", animation: "sgPulse 1.8s ease-in-out infinite" }} />
            <strong style={{ fontWeight: 600 }}>The workspace is live</strong>
          </span>
          <span style={{ color: "rgba(255,255,255,.85)" }}>AI-assisted research that turns months of work into days, free for your first paper.</span>
          <span style={{ fontWeight: 600, textDecoration: "underline", textUnderlineOffset: 3 }}>Open the workspace →</span>
        </a>

        <LoopHero />
        <ProblemSection />
        <WhatRunsToday />
        <TrustedByOrgs />
        <LoopPricing onJoinWaitlist={() => setWaitlistOpen(true)} />
        <LoopFinalCTA />

        <footer style={{ padding: "36px 28px 48px", borderTop: "1px solid rgba(20,23,26,.08)" }}>
          <div style={{ maxWidth: 1280, margin: "0 auto", display: "flex", gap: 24, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <div style={{ width: 22, height: 22, borderRadius: 6, background: "linear-gradient(150deg,var(--a2),var(--a1) 60%,#a6701a)", display: "flex", alignItems: "center", justifyContent: "center", fontFamily: SERIF, fontStyle: "italic", fontSize: 13, color: "#fff" }}>S</div>
              <span style={{ fontSize: 14, color: "#5c6169" }}>Building the autonomous research loop, so discovery arrives sooner.</span>
            </div>
            <div style={{ display: "flex", gap: 18, flexWrap: "wrap", fontSize: 13.5 }}>
              <a className="ll-link" href="#why">The problem</a>
              <a className="ll-link" href="#loop">The loop</a>
              <a className="ll-link" href="#pricing">Pricing</a>
              <a className="ll-link" href="/docs">Docs</a>
              <a className="ll-link" href="#contact" onClick={(e) => { e.preventDefault(); setContactOpen(true); }}>Contact</a>
            </div>
          </div>
        </footer>
      </div>

      {contactOpen && <ContactModal onClose={() => setContactOpen(false)} />}
      {waitlistOpen && <WaitlistModal onClose={() => setWaitlistOpen(false)} />}
    </div>
  );
}

// Keyframe choreography + hover states, verbatim from the mockup. Everything is
// namespaced (sg* / ll-*) so nothing leaks into the rest of the app.
const KEYFRAMES = `
.loop-landing a{text-decoration:none;color:inherit}
.loop-landing .ll-link{color:var(--a1)}
.loop-landing .ll-link:hover{color:var(--a2)}
.loop-landing .ll-nav:hover{color:var(--a1)!important}
.loop-landing .ll-btn-dark{transition:background .15s}
.loop-landing .ll-btn-dark:hover{background:var(--a1)!important}
.loop-landing .ll-btn-green{transition:background .15s}
.loop-landing .ll-btn-green:hover{background:var(--a2)!important}
.loop-landing .ll-btn-outline{transition:border-color .15s,color .15s}
.loop-landing .ll-btn-outline:hover{border-color:var(--a1)!important;color:var(--a1)!important}
.loop-landing .ll-btn-bright{transition:filter .15s}
.loop-landing .ll-btn-bright:hover{filter:brightness(1.1)}
.loop-landing .ll-btn-amber{transition:background .15s}
.loop-landing .ll-btn-amber:hover{background:rgba(227,181,102,.12)}
.loop-landing .ll-banner{transition:filter .15s}
.loop-landing .ll-banner:hover{filter:brightness(1.08)}
@media (max-width: 900px){.loop-landing .ll-hero-sticky{position:static!important}}
@keyframes sgPulse{0%,100%{opacity:.55;transform:scale(1)}50%{opacity:1;transform:scale(1.35)}}
@keyframes sgBlink{0%,49%{opacity:1}50%,100%{opacity:0}}
@keyframes sgGrowX{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes sgHuman{0%,37.62%{opacity:0;transform:translateY(3px)}38.52%{opacity:1;transform:none}45.2%{opacity:1;transform:none}45.8%{opacity:0;transform:translateY(3px)}72.34%{opacity:0;transform:translateY(3px)}73.24%{opacity:1;transform:none}79.9%{opacity:1;transform:none}80.5%,100%{opacity:0;transform:translateY(3px)}}
@keyframes sgPopA{0%,37.62%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}38.62%,45.3%{opacity:1;transform:translateY(0) scale(1);visibility:visible}45.8%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgPopB{0%,72.34%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}73.34%,80%{opacity:1;transform:translateY(0) scale(1);visibility:visible}80.5%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt0{0%,3.4%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}4.3%,19.7%{opacity:1;transform:translateY(0) scale(1);visibility:visible}20.2%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt1{0%,29.1%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}30%,36.9%{opacity:1;transform:translateY(0) scale(1);visibility:visible}37.4%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt2{0%,46.6%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}47.5%,50.3%{opacity:1;transform:translateY(0) scale(1);visibility:visible}50.8%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt4{0%,51%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}51.9%,54.4%{opacity:1;transform:translateY(0) scale(1);visibility:visible}54.9%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt3{0%,55.2%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}56.1%,63.1%{opacity:1;transform:translateY(0) scale(1);visibility:visible}63.6%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgScroll{0%,55.08%{transform:translateY(0)}63.76%{transform:translateY(-26px)}72.44%{transform:translateY(-52px)}81.12%,100%{transform:translateY(-78px)}}
@keyframes sgVB{0%,81.02%{opacity:0;transform:translateY(6px)}82.32%,100%{opacity:1;transform:none}}
@keyframes sgL0{0%,2.90%{opacity:0;transform:translateY(5px)}4.00%,100%{opacity:1;transform:none}}
@keyframes sgL1{0%,11.58%{opacity:0;transform:translateY(5px)}12.68%,100%{opacity:1;transform:none}}
@keyframes sgL2{0%,20.26%{opacity:0;transform:translateY(5px)}21.36%,100%{opacity:1;transform:none}}
@keyframes sgL3{0%,28.94%{opacity:0;transform:translateY(5px)}30.04%,100%{opacity:1;transform:none}}
@keyframes sgL4{0%,37.62%{opacity:0;transform:translateY(5px)}38.72%,100%{opacity:1;transform:none}}
@keyframes sgL5{0%,46.30%{opacity:0;transform:translateY(5px)}47.40%,100%{opacity:1;transform:none}}
@keyframes sgL6{0%,54.98%{opacity:0;transform:translateY(5px)}56.08%,100%{opacity:1;transform:none}}
@keyframes sgL7{0%,63.66%{opacity:0;transform:translateY(5px)}64.76%,100%{opacity:1;transform:none}}
@keyframes sgL8{0%,72.34%{opacity:0;transform:translateY(5px)}73.44%,100%{opacity:1;transform:none}}
@keyframes sgL9{0%,81.02%{opacity:0;transform:translateY(5px)}82.12%,100%{opacity:1;transform:none}}
@keyframes sgDead{0%{opacity:0;transform:translateX(-8px)}10%{opacity:1;transform:none}54%{opacity:1}70%,100%{opacity:.72}}
@keyframes sgStrike{0%,56%{transform:scaleX(0)}72%,100%{transform:scaleX(1)}}
@keyframes sgNoStrike{0%,100%{transform:scaleX(0)}}
@keyframes sgAlive{0%{opacity:0;transform:translateX(-8px)}10%{opacity:1;transform:none}68%{background:rgba(255,255,255,.05);border-color:rgba(255,255,255,.12)}84%,100%{background:color-mix(in srgb, var(--a2) 18%, transparent);border-color:color-mix(in srgb, var(--a2) 60%, transparent)}}
@keyframes sgFill{0%{transform:scaleX(0)}18%,100%{transform:scaleX(1)}}
@keyframes sgSurvivor{0%,74%{opacity:0;transform:translateY(5px)}86%,100%{opacity:1;transform:none}}
`;
