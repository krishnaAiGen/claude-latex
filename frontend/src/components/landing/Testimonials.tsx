"use client";

import { Star } from "lucide-react";

interface Testimonial {
  initials: string;
  name: string;
  org: string;
  role: string;
  rating: number;
  quote: string;
  accent: string;
}

const TESTIMONIALS: Testimonial[] = [
  {
    initials: "AS",
    name: "Dr. Aditi Sharma",
    org: "Stanford University",
    role: "Asst. Professor, CS",
    rating: 5,
    quote:
      "The novelty audit caught a subsumption I would have missed at submission. It now runs before every preprint goes out of our lab.",
    accent: "var(--accent)",
  },
  {
    initials: "MC",
    name: "Marcus Chen",
    org: "MIT CSAIL",
    role: "PhD Candidate",
    rating: 5,
    quote:
      "Selection-to-AI is the only AI editor that respects my equations. It rewrites \\theta into the right form, not into \\Theta.",
    accent: "var(--accent-2)",
  },
  {
    initials: "ER",
    name: "Prof. Elena Rossi",
    org: "INRIA",
    role: "Research Director",
    rating: 4,
    quote:
      "Review mode found three issues my coauthors had circled in red — in eight minutes, on a sixty-page draft. Worth the price by chapter two.",
    accent: "var(--accent-3)",
  },
  {
    initials: "YA",
    name: "Yusuf Adeyemi",
    org: "DeepMind",
    role: "Research Scientist",
    rating: 5,
    quote:
      "The four-agent split (novelty, soundness, rigor, clarity) maps cleanly to how I actually review for NeurIPS. Less hand-waving than other tools.",
    accent: "var(--accent)",
  },
  {
    initials: "HP",
    name: "Dr. Hana Park",
    org: "KAIST",
    role: "Asst. Professor",
    rating: 5,
    quote:
      "My students draft in this. I review in this. We meet in the middle on the same diff. That alone replaced two of our weekly meetings.",
    accent: "var(--accent-2)",
  },
  {
    initials: "LO",
    name: "Liam O'Connor",
    org: "University of Melbourne",
    role: "Senior Lecturer",
    rating: 4,
    quote:
      "BibTeX-aware citation suggestions are surprisingly good. It pulled a 2017 paper I had genuinely forgotten existed.",
    accent: "var(--accent-3)",
  },
];

function StarRow({ value, size = 14 }: { value: number; size?: number }) {
  return (
    <div style={{ display: "flex", gap: 1 }}>
      {[1, 2, 3, 4, 5].map((i) => (
        <Star
          key={i}
          size={size}
          fill={i <= value ? "var(--warn)" : "transparent"}
          stroke={i <= value ? "var(--warn)" : "var(--ink-4)"}
          strokeWidth={1.5}
        />
      ))}
    </div>
  );
}

export default function Testimonials() {
  return (
    <section
      id="testimonials"
      style={{
        padding: "88px 32px",
        maxWidth: 1240,
        margin: "0 auto",
        width: "100%",
      }}
    >
      <div
        className="testimonials-header"
        style={{
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "space-between",
          gap: 24,
          marginBottom: 48,
          flexWrap: "wrap",
        }}
      >
        <div style={{ minWidth: 0, flex: "1 1 480px" }}>
          <div className="rule-label" style={{ marginBottom: 16, maxWidth: 280 }}>
            <span>what researchers say</span>
          </div>
          <h2
            style={{
              fontFamily: "var(--font-serif)",
              fontSize: "clamp(36px, 4vw, 56px)",
              lineHeight: 1.05,
              letterSpacing: "-0.02em",
              margin: 0,
              color: "var(--ink)",
              fontWeight: 400,
            }}
          >
            From the people{" "}
            <em style={{ fontStyle: "italic", color: "var(--accent-3)" }}>who write the papers.</em>
          </h2>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 12, paddingBottom: 6 }}>
          <StarRow value={5} size={18} />
          <span style={{ fontFamily: "var(--font-serif)", fontSize: 24, color: "var(--ink)", letterSpacing: "-0.01em" }}>
            4.8
          </span>
          <span style={{ fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--ink-3)", letterSpacing: ".04em" }}>
            · 412 reviews
          </span>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
          gap: 18,
        }}
      >
        {TESTIMONIALS.map((t, i) => (
          <figure
            key={t.name}
            className="card rise"
            style={{
              padding: 24,
              margin: 0,
              display: "flex",
              flexDirection: "column",
              gap: 14,
              animationDelay: `${(i % 3) * 80}ms`,
            }}
          >
            <StarRow value={t.rating} size={14} />
            <blockquote
              style={{
                fontFamily: "var(--font-serif)",
                fontSize: 19,
                lineHeight: 1.4,
                letterSpacing: "-0.005em",
                margin: 0,
                color: "var(--ink)",
                flex: 1,
              }}
            >
              “{t.quote}”
            </blockquote>
            <figcaption
              style={{
                display: "flex",
                alignItems: "center",
                gap: 12,
                paddingTop: 12,
                borderTop: "1px solid var(--rule)",
              }}
            >
              <div
                style={{
                  width: 42,
                  height: 42,
                  borderRadius: "50%",
                  background: `conic-gradient(from 210deg, ${t.accent}, var(--accent-2), var(--accent-3), ${t.accent})`,
                  color: "white",
                  display: "grid",
                  placeItems: "center",
                  fontSize: 13,
                  fontWeight: 700,
                  flexShrink: 0,
                  fontFamily: "var(--font-ui)",
                }}
              >
                {t.initials}
              </div>
              <div style={{ minWidth: 0, flex: 1 }}>
                <div style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)", lineHeight: 1.2 }}>
                  {t.name}
                </div>
                <div
                  style={{
                    fontSize: 12,
                    color: "var(--ink-3)",
                    marginTop: 2,
                  }}
                >
                  {t.role} · {t.org}
                </div>
              </div>
            </figcaption>
          </figure>
        ))}
      </div>
    </section>
  );
}
