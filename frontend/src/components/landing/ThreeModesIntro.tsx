"use client";

import StatusPill from "./StatusPill";

const MODES = [
  {
    cls: "research",
    target: "research",
    tag: "Mode 01 · Research",
    title: "Find, index, understand.",
    desc: "Ask in natural language. Search top-tier venues, index hundreds of papers, then read, annotate and link them like a single library.",
    items: [
      "Natural-language venue search",
      "Auto-synthesized tables & gaps",
      "PDF highlight + ask-AI on the page",
    ],
    foot: "Explore Research",
  },
  {
    cls: "writing",
    target: "writing",
    tag: "Mode 02 · Writing",
    title: "Draft with citations baked in.",
    desc: "Publication-ready LaTeX, auto-generated BibTeX, snap-to-LaTeX equations, and a clean diff view for every AI change.",
    items: [
      "Streaming diff · accept or reject",
      "Git-style versioning on every push",
      "Snap handwritten notes to LaTeX",
    ],
    foot: "Explore Writing",
  },
  {
    cls: "review",
    target: "review",
    tag: "Mode 03 · Review",
    title: "Venue-calibrated peer review.",
    desc: "Pick a venue, get a benchmark from recent accepts, and four specialist agents grade your draft before reviewers ever see it.",
    items: [
      "32,000+ venues across every discipline",
      "Novelty · Soundness · Rigor · Clarity",
      "Auto-fix any finding in your draft",
    ],
    foot: "Explore Review",
  },
];

export default function ThreeModesIntro() {
  const handleClick = (e: React.MouseEvent<HTMLAnchorElement>, target: string) => {
    e.preventDefault();
    document.getElementById(target)?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <section className="lhs-section surface">
      <div className="lhs-section-inner">
        <div className="lhs-sec-head" data-reveal style={{ textAlign: "center", margin: "0 auto 64px" }}>
          <div className="lhs-kicker" style={{ justifyContent: "center" }}>
            <span className="pulse" />
            Live today · the foundation
            <StatusPill state="live" />
          </div>
          <h2>
            The workspace the loop <span className="accent">runs on</span>.
          </h2>
          <p className="sub" style={{ margin: "0 auto" }}>
            The first layer of the loop is live now, namely three modes, Research, Writing, and Review, connected by a
            shared knowledge layer. Use it today while we build the agents that run it for you.
          </p>
        </div>
        <div className="modes-grid" data-reveal-group>
          {MODES.map((m, i) => (
            <a
              key={m.cls}
              href={`#${m.target}`}
              onClick={(e) => handleClick(e, m.target)}
              className={`mode-card ${m.cls}`}
              aria-label={`${m.foot}, jump to detail section`}
              data-reveal-item
              style={{ "--reveal-i": i } as React.CSSProperties}
            >
              <div className="mc-head">
                <div className="mc-tag"><span className="mcd" />{m.tag}</div>
                <StatusPill state="live" />
              </div>
              <h3>{m.title}</h3>
              <p>{m.desc}</p>
              <ul>
                {m.items.map((it) => (
                  <li key={it}><span className="ck">✓</span> {it}</li>
                ))}
              </ul>
              <div className="mc-foot">{m.foot} <span>→</span></div>
            </a>
          ))}
        </div>
      </div>
    </section>
  );
}
