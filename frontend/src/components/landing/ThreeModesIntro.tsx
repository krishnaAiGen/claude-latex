"use client";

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
            Three modes · one shared brain
          </div>
          <h2>
            One workspace for the <em>whole</em> <span className="accent">paper lifecycle</span>.
          </h2>
          <p className="sub" style={{ margin: "0 auto" }}>
            Discovery, writing, and peer review — all in one place, connected by a shared knowledge layer.
            Every paper, note, citation, and insight carries seamlessly across modes.
          </p>
        </div>
        <div className="modes-grid" data-reveal-group>
          {MODES.map((m, i) => (
            <a
              key={m.cls}
              href={`#${m.target}`}
              onClick={(e) => handleClick(e, m.target)}
              className={`mode-card ${m.cls}`}
              aria-label={`${m.foot} — jump to detail section`}
              data-reveal-item
              style={{ "--reveal-i": i } as React.CSSProperties}
            >
              <div className="mc-tag"><span className="mcd" />{m.tag}</div>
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
