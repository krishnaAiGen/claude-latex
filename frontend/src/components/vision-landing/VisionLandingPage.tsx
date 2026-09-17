"use client";

import { useState } from "react";
import ContactModal from "../ContactModal";
import WaitlistModal from "../loop-landing/WaitlistModal";
import { LoopFinalCTA, TrustedByOrgs } from "../loop-landing/LoopPricing";
import VisionHero from "./VisionHero";
import { VisionPricing } from "./VisionPricing";
import VisionProblemSection from "./VisionProblemSection";
import VisionWhatRunsToday from "./VisionWhatRunsToday";

const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

/**
 * /vision — the unabridged autonomous-loop story, kept for investor and hiring
 * conversations. This is what sagitra.com/ looked like before the public page
 * was reduced to outcome-level claims: the full stage-by-stage run trace, the
 * agent-to-agent message passing, the PRD and router artifacts, the calibrated
 * review scores. The route is noindex (see app/vision/page.tsx) — it is shared
 * by link, not discovered.
 *
 * Sections untouched by that reduction (problem, pricing, trusted-by, final
 * CTA, modals) are imported from loop-landing rather than copied, so routine
 * copy edits land on both pages. Only the reduced pieces are duplicated, in
 * VisionHero / VisionWhatRunsToday / visionData.
 *
 * All motion is pure CSS keyframes on 9s/18s/20s tracks — no JS animation. The
 * KEYFRAMES block below is the original full choreography and must stay in sync
 * with this page's components, NOT with loop-landing's reduced versions.
 */
export default function VisionLandingPage() {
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

        <VisionHero />
        <VisionProblemSection />
        <VisionWhatRunsToday />
        <TrustedByOrgs />
        <VisionPricing onJoinWaitlist={() => setWaitlistOpen(true)} />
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
@keyframes sgP1{0%,56.61%{opacity:1}56.71%,100%{opacity:0}}
@keyframes sgP2{0%,56.61%{opacity:0}56.71%,100%{opacity:1}}
@keyframes sgHuman{0%{opacity:0;transform:translateY(3px)}27.31%{opacity:0;transform:translateY(3px)}28.21%{opacity:1;transform:none}31.69%{opacity:1;transform:none}32.29%{opacity:0;transform:translateY(3px)}51.72%{opacity:0;transform:translateY(3px)}52.62%{opacity:1;transform:none}56.10%{opacity:1;transform:none}56.70%{opacity:0;transform:translateY(3px)}100%{opacity:0;transform:translateY(3px)}}
@keyframes sgPopA{0%,27.31%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}28.31%,31.79%{opacity:1;transform:translateY(0) scale(1);visibility:visible}32.29%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgPopB{0%,51.72%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}52.72%,56.20%{opacity:1;transform:translateY(0) scale(1);visibility:visible}56.70%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt0{0%,3.4%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}4.3%,12.1%{opacity:1;transform:translateY(0) scale(1);visibility:visible}12.6%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt1{0%,22.6%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}23.5%,26.7%{opacity:1;transform:translateY(0) scale(1);visibility:visible}27.2%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt2{0%,32.5%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}33.4%,36.5%{opacity:1;transform:translateY(0) scale(1);visibility:visible}37%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt3{0%,37.3%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}38.2%,41.5%{opacity:1;transform:translateY(0) scale(1);visibility:visible}42%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgArt4{0%,66.6%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}67.5%,75.5%{opacity:1;transform:translateY(0) scale(1);visibility:visible}76%,100%{opacity:0;transform:translateY(8px) scale(.97);visibility:hidden}}
@keyframes sgScroll{0%,3%{transform:translateY(0)}3%{transform:translateY(0px)}7.88%{transform:translateY(0px)}12.76%{transform:translateY(0px)}17.65%{transform:translateY(0px)}22.53%{transform:translateY(0px)}27.41%{transform:translateY(0px)}32.29%{transform:translateY(0px)}37.18%{transform:translateY(0px)}42.06%{transform:translateY(0px)}46.94%{transform:translateY(0px)}51.82%{transform:translateY(0px)}56.71%{transform:translateY(0px)}61.59%{transform:translateY(-26px)}66.47%{transform:translateY(-52px)}71.35%{transform:translateY(-78px)}76.24%{transform:translateY(-104px)}81.12%{transform:translateY(-130px)}100%{transform:translateY(-130px)}}
@keyframes sgVA{0%,46.84%{opacity:0;transform:translateY(6px)}48.14%,56.51%{opacity:1;transform:none}56.71%,100%{opacity:0;transform:translateY(6px)}}
@keyframes sgVB{0%,81.02%{opacity:0;transform:translateY(6px)}82.32%,100%{opacity:1;transform:none}}
@keyframes sgL0{0%,2.90%{opacity:0;transform:translateY(5px)}4.00%,100%{opacity:1;transform:none}}
@keyframes sgL1{0%,7.78%{opacity:0;transform:translateY(5px)}8.88%,100%{opacity:1;transform:none}}
@keyframes sgL2{0%,12.66%{opacity:0;transform:translateY(5px)}13.76%,100%{opacity:1;transform:none}}
@keyframes sgL3{0%,17.55%{opacity:0;transform:translateY(5px)}18.65%,100%{opacity:1;transform:none}}
@keyframes sgL4{0%,22.43%{opacity:0;transform:translateY(5px)}23.53%,100%{opacity:1;transform:none}}
@keyframes sgL5{0%,27.31%{opacity:0;transform:translateY(5px)}28.41%,100%{opacity:1;transform:none}}
@keyframes sgL6{0%,32.19%{opacity:0;transform:translateY(5px)}33.29%,100%{opacity:1;transform:none}}
@keyframes sgL7{0%,37.08%{opacity:0;transform:translateY(5px)}38.18%,100%{opacity:1;transform:none}}
@keyframes sgL8{0%,41.96%{opacity:0;transform:translateY(5px)}43.06%,100%{opacity:1;transform:none}}
@keyframes sgL9{0%,46.84%{opacity:0;transform:translateY(5px)}47.94%,100%{opacity:1;transform:none}}
@keyframes sgL10{0%,51.72%{opacity:0;transform:translateY(5px)}52.82%,100%{opacity:1;transform:none}}
@keyframes sgL11{0%,56.61%{opacity:0;transform:translateY(5px)}57.71%,100%{opacity:1;transform:none}}
@keyframes sgL12{0%,61.49%{opacity:0;transform:translateY(5px)}62.59%,100%{opacity:1;transform:none}}
@keyframes sgL13{0%,66.37%{opacity:0;transform:translateY(5px)}67.47%,100%{opacity:1;transform:none}}
@keyframes sgL14{0%,71.25%{opacity:0;transform:translateY(5px)}72.35%,100%{opacity:1;transform:none}}
@keyframes sgL15{0%,76.14%{opacity:0;transform:translateY(5px)}77.24%,100%{opacity:1;transform:none}}
@keyframes sgL16{0%,81.02%{opacity:0;transform:translateY(5px)}82.12%,100%{opacity:1;transform:none}}
@keyframes sgMsg0{0%,3%{opacity:0;transform:translateY(9px);max-height:0}6.5%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg1{0%,14.5%{opacity:0;transform:translateY(9px);max-height:0}18%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg2{0%,26%{opacity:0;transform:translateY(9px);max-height:0}29.5%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg3{0%,37.5%{opacity:0;transform:translateY(9px);max-height:0}41%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg4{0%,49%{opacity:0;transform:translateY(9px);max-height:0}52.5%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg5{0%,60.5%{opacity:0;transform:translateY(9px);max-height:0}64%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg6{0%,72%{opacity:0;transform:translateY(9px);max-height:0}75.5%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgMsg7{0%,83.5%{opacity:0;transform:translateY(9px);max-height:0}87%,100%{opacity:1;transform:none;max-height:640px}}
@keyframes sgBars{0%,62%{transform:scaleY(0)}67%,100%{transform:scaleY(1)}}
@keyframes sgDead{0%{opacity:0;transform:translateX(-8px)}10%{opacity:1;transform:none}54%{opacity:1}70%,100%{opacity:.72}}
@keyframes sgStrike{0%,56%{transform:scaleX(0)}72%,100%{transform:scaleX(1)}}
@keyframes sgNoStrike{0%,100%{transform:scaleX(0)}}
@keyframes sgAlive{0%{opacity:0;transform:translateX(-8px)}10%{opacity:1;transform:none}68%{background:rgba(255,255,255,.05);border-color:rgba(255,255,255,.12)}84%,100%{background:color-mix(in srgb, var(--a2) 18%, transparent);border-color:color-mix(in srgb, var(--a2) 60%, transparent)}}
@keyframes sgFill{0%{transform:scaleX(0)}18%,100%{transform:scaleX(1)}}
@keyframes sgSurvivor{0%,74%{opacity:0;transform:translateY(5px)}86%,100%{opacity:1;transform:none}}
`;
