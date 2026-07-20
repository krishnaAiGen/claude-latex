"use client";

import { useState, useEffect, Fragment } from "react";
import { ChevronDown } from "lucide-react";

const linkStyle: React.CSSProperties = {
  color: "var(--accent)",
  textDecoration: "none",
  fontWeight: 600,
};

type Founder = {
  name: string;
  role: string;
  photo: string;
  alt: string;
  desc: string;
  links?: { label: string; url: string }[];
};

const FOUNDERS: Founder[] = [
  {
    name: "Krishna Yadav",
    role: "Founder & CEO",
    photo: "/founders/krishna.png",
    alt: "Krishna Yadav",
    desc: "AI researcher and entrepreneur with five years of experience across academic and industry research. Published at leading A* conferences and Q1 journals, with 550+ citations. Building Sagitra to transform how researchers discover, write, and review scientific work.",
    links: [
      { label: "Google Scholar", url: "https://scholar.google.com/citations?user=y6-LtiIAAAAJ&hl=en" },
      { label: "LinkedIn", url: "https://www.linkedin.com/in/krishna-yadav-434324192/" },
    ],
  },
  {
    name: "Himashree Deka",
    role: "COO",
    photo: "/founders/himashree_deka.png",
    alt: "Himashree Deka",
    desc: "Final-year PhD candidate at IIT Guwahati specializing in AI-driven biomedical research. RISE Fellow and researcher at Johns Hopkins University, USA, focused on advancing AI-driven research workflows.",
    links: [
      { label: "LinkedIn", url: "https://www.linkedin.com/in/himashree-d-084466172/" },
    ],
  },
  {
    name: "Prof. B. B. Gupta",
    role: "Advisor",
    photo: "/founders/bb_gupta.png",
    alt: "Prof. B. B. Gupta",
    desc: "Director of the CCRI Lab and Distinguished Professor at Asia University, Taiwan, with an Adjunct Professorship at the University of Ottawa, Canada. A leading academic with 20+ years of research experience, 500+ publications, and 30,000+ citations.",
    links: [
      { label: "Website", url: "https://aicybersecuritycenter.com/index.php/director/" },
    ],
  },
];

// Team / founder-credibility section. Sits between SocialProof and FinalCTA. An
// understated "Built by researchers, for researchers" intro with a "Meet the
// team" toggle that expands the team cards (photo, role, bio, per-person links).
export default function Founders() {
  const [open, setOpen] = useState(false);

  // The top nav's "Team" link dispatches this event to expand the cards when it
  // scrolls the user here.
  useEffect(() => {
    const openTeam = () => setOpen(true);
    window.addEventListener("sagitra:open-team", openTeam);
    return () => window.removeEventListener("sagitra:open-team", openTeam);
  }, []);

  return (
    <section id="team" style={{ padding: "32px 24px 64px" }}>
      <div style={{ maxWidth: 1100, margin: "0 auto" }}>
        {/* Collapsed intro + toggle */}
        <div data-reveal style={{ textAlign: "center", maxWidth: 640, margin: "0 auto" }}>
          <h2
            style={{
              fontFamily: "var(--font-serif)",
              fontSize: "clamp(28px, 3vw, 44px)",
              lineHeight: 1.08,
              letterSpacing: "-0.02em",
              margin: "0 0 12px",
              color: "var(--ink)",
              fontWeight: 400,
            }}
          >
            Built by researchers, for researchers.
          </h2>
          <p style={{ fontSize: 15, color: "var(--ink-3)", lineHeight: 1.6, margin: "0 0 20px" }}>
            Sagitra is the research workflow we wanted for ourselves — built by people who live in
            papers, reviews, and citations every day.
          </p>
          {/* "Meet the team" toggle temporarily hidden — re-enable alongside the Team nav link in a few days. */}
          {false && (
            <button
              type="button"
              className="btn"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              aria-controls="team-cards"
              style={{ gap: 7 }}
            >
              {open ? "Hide team" : "Meet the team"}
              <ChevronDown
                size={15}
                style={{ transform: open ? "rotate(180deg)" : "none", transition: "transform .3s var(--ease)" }}
              />
            </button>
          )}
        </div>

        {/* Expandable team cards — grid-rows 0fr→1fr animates the height open */}
        <div
          id="team-cards"
          aria-hidden={!open}
          style={{
            display: "grid",
            gridTemplateRows: open ? "1fr" : "0fr",
            opacity: open ? 1 : 0,
            transition: "grid-template-rows .45s var(--spring), opacity .35s var(--ease)",
          }}
        >
          <div style={{ overflow: "hidden", minHeight: 0 }}>
            <div
              className="team-grid"
              style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 18, paddingTop: 32 }}
            >
              {FOUNDERS.map((f) => (
                <div
                  key={f.name}
                  className="card"
                  style={{
                    padding: 18,
                    display: "flex",
                    flexDirection: "column",
                    gap: 12,
                    // Subtle green tint + accent border + deeper shadow so the card
                    // reads as themed rather than a flat near-white block.
                    background: "color-mix(in oklab, var(--accent) 5%, var(--paper))",
                    borderColor: "color-mix(in oklab, var(--accent) 28%, var(--rule))",
                    boxShadow: "var(--shadow-2)",
                  }}
                >
                  <img
                    src={f.photo}
                    alt={f.alt}
                    loading="lazy"
                    decoding="async"
                    style={{
                      width: "100%",
                      aspectRatio: "1 / 1",
                      objectFit: "cover",
                      objectPosition: "center top",
                      borderRadius: "var(--r)",
                      background: "var(--bg-2)",
                      border: "1px solid color-mix(in oklab, var(--accent) 18%, var(--rule))",
                    }}
                  />
                  <div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: 11, color: "var(--accent)", letterSpacing: ".08em", textTransform: "uppercase", fontWeight: 600 }}>
                      {f.role}
                    </div>
                    <div style={{ fontSize: 16, fontWeight: 600, color: "var(--ink)", marginTop: 3, lineHeight: 1.2 }}>
                      {f.name}
                    </div>
                  </div>
                  <p style={{ fontSize: 13, color: "var(--ink-2)", lineHeight: 1.5, margin: 0 }}>
                    {f.desc}
                  </p>
                  {f.links && f.links.length > 0 && (
                    <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap", fontSize: 12, marginTop: "auto", paddingTop: 4 }}>
                      {f.links.map((l, idx) => (
                        <Fragment key={l.label}>
                          {idx > 0 && <span style={{ opacity: 0.5 }}>·</span>}
                          <a href={l.url} target="_blank" rel="noopener noreferrer" style={linkStyle}>
                            {l.label} ↗
                          </a>
                        </Fragment>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      <style jsx>{`
        @media (max-width: 560px) {
          :global(.team-grid) {
            grid-template-columns: 1fr !important;
          }
        }
      `}</style>
    </section>
  );
}
