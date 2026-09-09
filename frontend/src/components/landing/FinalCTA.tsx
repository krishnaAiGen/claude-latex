"use client";

import Link from "next/link";

export default function FinalCTA() {
  const scrollToAuth = (e: React.MouseEvent) => {
    e.preventDefault();
    document.getElementById("auth-card")?.scrollIntoView({ behavior: "smooth" });
  };

  return (
    <section className="cta">
      <div className="cta-inner" data-reveal>
        <div className="cta-kicker">
          <span className="pulse" /> Get started
        </div>
        <h2>
          Your first paper is <em>free.</em>
        </h2>
        <p>
          Research, write and review in one workspace, no card required. Curious where this is heading?{" "}
          <Link href="/" style={{ textDecoration: "underline", textUnderlineOffset: 3, color: "inherit" }}>
            See the autonomous research loop we&rsquo;re building →
          </Link>
        </p>
        <div className="cta-actions">
          <a className="cta-btn" href="#auth-card" onClick={scrollToAuth}>
            Start free <span className="arr">→</span>
          </a>
          <a className="cta-btn amber" href="https://calendly.com/research-ykrishna/30min" target="_blank" rel="noopener noreferrer">
            Book a 30-min demo
          </a>
        </div>
      </div>
    </section>
  );
}
