"use client";

import { useRef } from "react";
import LandingNav from "./LandingNav";
import LandingHero from "./LandingHero";
import TrustedBy from "./TrustedBy";
import FeatureGrid from "./FeatureGrid";
// import Testimonials from "./Testimonials";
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
      <div className="paper-bg" style={{ position: "relative" }}>
        <div
          className="grid-lines"
          style={{
            position: "absolute",
            inset: 0,
            opacity: 0.45,
            maskImage: "radial-gradient(ellipse at 50% 0%, black, transparent 70%)",
            WebkitMaskImage: "radial-gradient(ellipse at 50% 0%, black, transparent 70%)",
            pointerEvents: "none",
          }}
        />
        <div style={{ position: "relative", zIndex: 1 }}>
          <LandingNav scrollRef={scrollRef} />
          <main>
            <LandingHero />
            <TrustedBy />
            <FeatureGrid />
            {/* <Testimonials /> */}
            <Pricing />
          </main>
        </div>
      </div>
      <LandingFooter />
    </div>
  );
}
