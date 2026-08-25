"use client";

import { useRef } from "react";
import { useScrollReveal } from "./useScrollReveal";
import LandingNav from "./LandingNav";
import WorkshopBanner from "./WorkshopBanner";
import LandingHero from "./LandingHero";
import DemoSection from "./DemoSection";
import TrustedBy from "./TrustedBy";
import OldWay from "./OldWay";
import AutonomousLoop from "./AutonomousLoop";
// Three-modes intro and the shared knowledge layer are parked while the page
// leads on the loop. Restore both imports alongside the JSX below to bring back.
// import ThreeModesIntro from "./ThreeModesIntro";
import ModeSections from "./ModeSections";
// import KnowledgeLayer from "./KnowledgeLayer";
import SocialProof from "./SocialProof";
import Founders from "./Founders";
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
        {/* Banner + nav stick together as one stack. The id is how LandingNav
            measures the real offset for anchor scrolling — the banner is not
            always present (it hides itself when no workshop is open). */}
        <div id="landing-sticky" style={{ position: "sticky", top: 0, zIndex: 20 }}>
          <WorkshopBanner />
          <LandingNav scrollRef={scrollRef} />
        </div>
        <main>
          <LandingHero />
          <DemoSection />
          <TrustedBy />
          <AutonomousLoop />
          <OldWay />
          {/* <ThreeModesIntro /> */}
          <ModeSections />
          {/* <KnowledgeLayer /> */}
          <SocialProof />
          <Founders />
          <FinalCTA />
        </main>
      </div>
      <Pricing />
      <LandingFooter />
    </div>
  );
}
