"use client";

const SCHOLAR_URL = "https://scholar.google.com/citations?user=y6-LtiIAAAAJ&hl=en";
const LINKEDIN_URL = "https://www.linkedin.com/in/krishna-yadav-434324192/";

const linkStyle: React.CSSProperties = {
  color: "var(--accent)",
  textDecoration: "none",
  fontWeight: 600,
};

// Subtle founder-credibility strip. Sits between SocialProof and FinalCTA so it
// reads as "trusted by researchers → built by one of them." Intentionally
// understated: one muted sentence + two verifiable links, no card or photo.
export default function FounderNote() {
  return (
    <section style={{ padding: "8px 24px 48px", textAlign: "center" }}>
      <div data-reveal style={{ maxWidth: 640, margin: "0 auto" }}>
        <p style={{ fontSize: 15, color: "var(--ink-2)", lineHeight: 1.6, margin: "0 0 10px" }}>
          <strong style={{ color: "var(--ink)" }}>Built by a researcher, for researchers.</strong>{" "}
          Krishna Yadav — 11 peer-reviewed papers at venues like AAAI, INFOCOM, and Computer &amp;
          Security, with 550+ citations. Sagitra is the workflow I wanted for my own research.
        </p>
        <div style={{ fontSize: 13, color: "var(--ink-3)", display: "flex", gap: 14, justifyContent: "center", alignItems: "center", flexWrap: "wrap" }}>
          <a href={SCHOLAR_URL} target="_blank" rel="noopener noreferrer" style={linkStyle}>
            Google Scholar ↗
          </a>
          <span style={{ opacity: 0.5 }}>·</span>
          <a href={LINKEDIN_URL} target="_blank" rel="noopener noreferrer" style={linkStyle}>
            LinkedIn ↗
          </a>
        </div>
      </div>
    </section>
  );
}
