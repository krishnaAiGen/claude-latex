"use client";

import { useEffect, useRef } from "react";
import StatusPill from "./StatusPill";

// Mirrors VIDEO_SRC in DemoVideoModal.tsx (the kept /demo modal route).
const VIDEO_SRC = "https://claude--latex.s3.us-east-1.amazonaws.com/marketing/scholarsk-demo.mp4";

export default function DemoSection() {
  const videoRef = useRef<HTMLVideoElement>(null);

  // Play only while on screen — don't decode the video off-screen.
  useEffect(() => {
    const el = videoRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          el.play().catch(() => { });
        } else {
          el.pause();
        }
      },
      { threshold: 0.25 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);

  return (
    <section className="lhs-section tight demo-section">
      <div className="lhs-section-inner">
        <div className="demo-head" data-reveal>
          <div className="lhs-kicker" style={{ justifyContent: "center" }}>
            <span className="pulse" /> demo
            <StatusPill state="live" />
          </div>
          <h2>
            See Sagitra go from <em>question</em> to draft.
          </h2>
        </div>

        <div className="demo-frame" data-reveal>
          <div className="demo-ratio">
            <video
              ref={videoRef}
              src={VIDEO_SRC}
              width={1280}
              height={720}
              autoPlay
              muted
              loop
              playsInline
              controls
              preload="metadata"
            />
          </div>
        </div>
      </div>
    </section>
  );
}
