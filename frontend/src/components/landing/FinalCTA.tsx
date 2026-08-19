"use client";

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
          Start with the workspace. <em>Grow into the loop.</em>
        </h2>
        <p>
          The workspace is free for your first paper, no card required. The autonomous loop is what we&rsquo;re building
          next, and you&rsquo;ll be first in line.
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
