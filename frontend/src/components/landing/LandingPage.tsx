"use client";

import { useRef } from "react";
import LandingNav from "./LandingNav";
import LandingHero from "./LandingHero";
import WaitlistSection from "./WaitlistSection";
import OldWay from "./OldWay";
import ThreeModesIntro from "./ThreeModesIntro";
import ModeSections from "./ModeSections";
import KnowledgeLayer from "./KnowledgeLayer";
import SocialProof from "./SocialProof";
import FinalCTA from "./FinalCTA";
import Pricing from "./Pricing";
import LandingFooter from "./LandingFooter";

export default function LandingPage() {
  const scrollRef = useRef<HTMLDivElement>(null);

  return (
    <div
      ref={scrollRef}
      style={{
        height: "100vh",
        overflowY: "auto",
        fontFamily: "var(--font-ui)",
        background: "var(--bg)",
        color: "var(--ink)",
      }}
    >
      <div className="login-hero-scope" style={{ position: "relative" }}>
        <LandingNav scrollRef={scrollRef} />
        <main>
          <LandingHero />
          <WaitlistSection />
          <OldWay />
          <ThreeModesIntro />
          <ModeSections />
          <KnowledgeLayer />
          <SocialProof />
          <FinalCTA />
        </main>
      </div>
      <Pricing />
      <LandingFooter />
    </div>
  );
}
