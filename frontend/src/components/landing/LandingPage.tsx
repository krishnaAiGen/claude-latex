"use client";

import { useRef } from "react";
import { useScrollReveal } from "./useScrollReveal";
import LandingNav from "./LandingNav";
import LandingHero from "./LandingHero";
import DemoSection from "./DemoSection";
import TrustedBy from "./TrustedBy";
import OldWay from "./OldWay";
import ThreeModesIntro from "./ThreeModesIntro";
import ModeSections from "./ModeSections";
import KnowledgeLayer from "./KnowledgeLayer";
import SocialProof from "./SocialProof";
import FounderNote from "./FounderNote";
import FinalCTA from "./FinalCTA";
import Pricing from "./Pricing";
import LandingFooter from "./LandingFooter";

export default function LandingPage() {
  const scrollRef = useRef<HTMLDivElement>(null);
  useScrollReveal(scrollRef);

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
          <DemoSection />
          <TrustedBy />
          <OldWay />
          <ThreeModesIntro />
          <ModeSections />
          <KnowledgeLayer />
          <SocialProof />
          <FounderNote />
          <FinalCTA />
        </main>
      </div>
      <Pricing />
      <LandingFooter />
    </div>
  );
}
