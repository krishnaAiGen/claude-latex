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
          <span className="pulse" /> Stop guessing. Start publishing.
        </div>
        <h2>
          Try <em>Sagitra</em> today.
        </h2>
        <p>
          Free for the first paper. No card required. From research question to submission in one workspace.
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
