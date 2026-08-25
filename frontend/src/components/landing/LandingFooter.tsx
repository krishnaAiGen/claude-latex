"use client";

import Mark from "./Mark";

// `target` scrolls to a section id; `action: "contact"` opens the contact modal
// mounted in LandingPage. Neither → a placeholder link, dimmed and inert.
type FooterLink = { label: string; target?: string; action?: "contact" };

const COLUMNS: Array<{ title: string; links: FooterLink[] }> = [
  {
    title: "Product",
    links: [
      { label: "Research mode", target: "research" },
      { label: "Writing mode", target: "writing" },
      { label: "Review mode", target: "review" },
      { label: "Pricing", target: "pricing" },
      { label: "Changelog" },
    ],
  },
  {
    title: "Company",
    links: [
      { label: "About" },
      { label: "Blog" },
      { label: "Careers" },
      { label: "Contact", action: "contact" },
    ],
  },
  {
    title: "Legal",
    links: [
      { label: "Terms of Service" },
      { label: "Privacy Policy" },
      { label: "Acceptable Use" },
      { label: "Data & Security" },
    ],
  },
];

export default function LandingFooter() {
  return (
    <footer
      style={{
        background: "var(--bg-2)",
        borderTop: "1px solid var(--rule)",
        marginTop: 40,
      }}
    >
      <div style={{ maxWidth: 1240, margin: "0 auto", padding: "48px 32px 24px" }}>
        <div
          className="footer-grid"
          data-reveal-group
          style={{
            display: "grid",
            gridTemplateColumns: "1.5fr 1fr 1fr 1fr",
            gap: 32,
            paddingBottom: 32,
            borderBottom: "1px solid var(--rule)",
          }}
        >
          <div data-reveal-item style={{ "--reveal-i": 0 } as React.CSSProperties}>
            <Mark size={26} />
            <p style={{ fontSize: 13, color: "var(--ink-3)", lineHeight: 1.55, margin: "16px 0 0", maxWidth: 320 }}>
              Building the autonomous research loop for scientists. The research workspace is live today.
            </p>
          </div>
          {COLUMNS.map((col, i) => (
            <div key={col.title} data-reveal-item style={{ "--reveal-i": i + 1 } as React.CSSProperties}>
              <div
                style={{
                  fontFamily: "var(--font-mono)",
                  fontSize: 11,
                  letterSpacing: ".08em",
                  textTransform: "uppercase",
                  color: "var(--ink-3)",
                  marginBottom: 14,
                }}
              >
                {col.title}
              </div>
              <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 8 }}>
                {col.links.map((link) => {
                  const hasTarget = Boolean(link.target) || Boolean(link.action);
                  return (
                    <li key={link.label}>
                      <a
                        href={link.action ? "#contact" : link.target ? `#${link.target}` : "#"}
                        onClick={(e) => {
                          e.preventDefault();
                          if (link.action === "contact") {
                            window.dispatchEvent(new CustomEvent("sagitra:open-contact"));
                          } else if (link.target) {
                            document.getElementById(link.target)?.scrollIntoView({ behavior: "smooth", block: "start" });
                          }
                        }}
                        style={{
                          fontSize: 13,
                          color: "var(--ink-2)",
                          textDecoration: "none",
                          cursor: hasTarget ? "pointer" : "default",
                          opacity: hasTarget ? 1 : 0.6,
                          transition: "color .15s var(--ease)",
                        }}
                        onMouseEnter={(e) => { if (hasTarget) e.currentTarget.style.color = "var(--accent)"; }}
                        onMouseLeave={(e) => { e.currentTarget.style.color = "var(--ink-2)"; }}
                      >
                        {link.label}
                      </a>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>

        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            paddingTop: 20,
            gap: 16,
            flexWrap: "wrap",
          }}
        >
          <div
            style={{
              fontFamily: "var(--font-mono)",
              fontSize: 11,
              color: "var(--ink-3)",
              letterSpacing: ".06em",
              display: "flex",
              gap: 8,
              alignItems: "center",
              flexWrap: "wrap",
            }}
          >
            <span>© 2026 Academic OS, Inc. All rights reserved. · v1.0.0</span>
            <span style={{ opacity: 0.5 }}>·</span>
            <span>
              Built by Krishna Yadav ·{" "}
              <a
                href="https://scholar.google.com/citations?user=y6-LtiIAAAAJ&hl=en"
                target="_blank"
                rel="noopener noreferrer"
                style={{ color: "var(--ink-2)", textDecoration: "none" }}
              >
                Google Scholar
              </a>{" "}
              ·{" "}
              <a
                href="https://www.linkedin.com/in/krishna-yadav-434324192/"
                target="_blank"
                rel="noopener noreferrer"
                style={{ color: "var(--ink-2)", textDecoration: "none" }}
              >
                LinkedIn
              </a>
            </span>
          </div>
          <div
            style={{
              fontFamily: "var(--font-mono)",
              fontSize: 11,
              color: "var(--ink-3)",
              letterSpacing: ".06em",
            }}
          >
            SOC 2 Type II · GDPR · FERPA
          </div>
        </div>
      </div>

      <style jsx>{`
        @media (max-width: 760px) {
          :global(.footer-grid) {
            grid-template-columns: 1fr 1fr !important;
          }
        }
      `}</style>
    </footer>
  );
}
