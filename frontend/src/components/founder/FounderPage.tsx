"use client";

import { useEffect } from "react";
import { Moon, Sun, Mail, GraduationCap, ExternalLink, FileText } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";

// lucide-react no longer ships brand icons; inline the two we need.
function Github({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.55v-2.17c-3.2.7-3.87-1.36-3.87-1.36-.52-1.33-1.28-1.68-1.28-1.68-1.04-.71.08-.7.08-.7 1.15.08 1.76 1.19 1.76 1.19 1.03 1.75 2.69 1.25 3.34.95.11-.74.4-1.25.73-1.54-2.55-.29-5.23-1.28-5.23-5.68 0-1.26.45-2.28 1.19-3.09-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.18 1.18a11.1 11.1 0 0 1 5.79 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.59.23 2.76.11 3.05.74.81 1.19 1.83 1.19 3.09 0 4.41-2.69 5.38-5.25 5.66.41.36.78 1.06.78 2.14v3.17c0 .31.21.67.8.55A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z" />
    </svg>
  );
}

function Linkedin({ size = 18 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M20.45 20.45h-3.55v-5.57c0-1.33-.03-3.04-1.85-3.04-1.86 0-2.14 1.45-2.14 2.94v5.67H9.35V9h3.41v1.56h.05a3.74 3.74 0 0 1 3.37-1.85c3.6 0 4.27 2.37 4.27 5.46v6.28ZM5.34 7.43a2.06 2.06 0 1 1 0-4.12 2.06 2.06 0 0 1 0 4.12ZM7.12 20.45H3.56V9h3.56v11.45ZM22.22 0H1.77C.79 0 0 .77 0 1.72v20.55C0 23.23.79 24 1.77 24h20.45c.98 0 1.78-.77 1.78-1.73V1.72C24 .77 23.2 0 22.22 0Z" />
    </svg>
  );
}

// ─── Data ─────────────────────────────────────────────────────────────────────

const SOCIALS = [
  { label: "Email", href: "mailto:krishna.nitkkr1@gmail.com", Icon: Mail },
  { label: "GitHub", href: "https://github.com/krishnaAiGen", Icon: Github },
  { label: "Google Scholar", href: "https://scholar.google.com/citations?user=y6-LtiIAAAAJ", Icon: GraduationCap },
  { label: "LinkedIn", href: "https://www.linkedin.com/in/krishna-yadav-434324192/", Icon: Linkedin },
];

const NAV = [
  { label: "Biography", href: "#biography" },
  { label: "Experience", href: "#experience" },
  { label: "Research", href: "#research" },
  { label: "Publications", href: "#publications" },
  { label: "Awards", href: "#awards" },
];

const EXPERIENCE = [
  {
    org: "Sagitra",
    url: "https://sagitra.com",
    role: "Founder",
    where: "Remote",
    when: "April 2026 – Present",
    desc: "Building the autonomous research loop for scientists: a live research workspace (agentic literature search, collaborative LaTeX editing with an AI co-author, specialist-agent peer review) and an autonomous loop that takes a research idea from one prompt through literature, experiments, drafting, and review. Live since June 2026 with 80+ researchers and 8 paying, across Yale, Northwestern, IIT Bombay, and IIT Guwahati.",
  },
  {
    org: "Polkassembly",
    url: "https://polkassembly.io",
    role: "Founding AI Engineer",
    where: "Singapore (Remote)",
    when: "May 2024 – November 2025",
    desc: "Led enterprise conversational AI for the Polkadot governance ecosystem: hybrid RAG, text-to-SQL over on-chain data, a ReAct agent loop, and an autonomous multi-agent delegate system that improved proposal success rates by 40%.",
  },
  {
    org: "Zyod",
    role: "Machine Learning Engineer",
    where: "Gurgaon, India",
    when: "December 2023 – May 2024",
    desc: "Production image search over 18,000+ images (ResNet-50), a 400K-image data pipeline, and 8× faster tree-based retrieval; awarded Best Use of AI Technology at the IREC Awards 2024.",
  },
  {
    org: "Clearwater Analytics",
    role: "Software Engineer",
    where: "Noida, India",
    when: "June 2022 – November 2023",
    desc: "Raised code coverage from 30% to 81% across 7,000+ lines on Project Phoebe and cut financial report generation time by 50%.",
  },
];

const RESEARCH = [
  {
    org: "Secure and Artificial Intelligence Lab (SAI Lab)",
    role: "Founder and Principal Researcher",
    where: "Remote, Taiwan",
    when: "June 2021 – Present",
    desc: "Federated learning research spanning adaptive reparameterization, vertical FL, machine unlearning, data-poisoning attacks, and phishing detection — published at INFOCOM, ICDM, AAAI workshops, and in SCI-indexed journals.",
  },
  {
    org: "Sagitra R&D — LLM reviewer benchmarking",
    url: "/blog/benchmarking-sagitra",
    role: "Lead author",
    where: "Remote",
    when: "2026",
    desc: "Benchmarked a multi-agent reviewer head-to-head against the field-standard single-agent baseline on 50 ICLR submissions, and showed the standard evaluation instrument fails test–retest reliability. Three papers under review at NeurIPS AI4Science 2026.",
  },
];

const PUBLICATIONS = [
  {
    authors: ["Krishna Yadav", "Kwok Tai Chui", "Brij B. Gupta"],
    title: "Verifying the Verifier: Agreement with Human Reviewers Does Not Measure the Validity of LLM-Generated Reviews",
    venue: "Under review at NeurIPS AI4Science 2026",
    link: "/papers/verifying-the-verifier.pdf",
  },
  {
    authors: ["Krishna Yadav", "Kwok Tai Chui", "Brij B. Gupta"],
    title: "Severity Is Signal, Confidence Is Noise: Auditing the Verbalized Self-Assessments of an LLM Reviewer",
    venue: "Under review at NeurIPS AI4Science 2026",
    link: "/papers/severity-is-signal-confidence-is-noise.pdf",
  },
  {
    authors: ["Krishna Yadav", "Kwok Tai Chui", "Brij B. Gupta"],
    title: "Measure the Instrument First: The Standard Evaluation of LLM-Generated Reviews Fails Test–Retest Reliability",
    venue: "Under review at NeurIPS AI4Science 2026",
    link: "/papers/measure-the-instrument-first.pdf",
  },
  {
    authors: ["Krishna Yadav", "Varala Nandu Swapnik", "Dhruv Chawla", "et al."],
    title: "Overcoming Data Skew: Adaptive Federated Reparameterization in Edge Intelligence",
    venue: "INFOCOM IEILM 2025",
    link: "https://drive.google.com/file/d/1iZ1x_F4uB-7BasyZYrpNIFwKCrztsbJv/view?usp=sharing",
  },
  {
    authors: ["Krishna Yadav", "Varala Nandu Swapnik", "Kwok Tai Chui", "Brij Bhooshan Gupta"],
    title: "Federated Unlearning via Subparameter Space Partitioning and Selective Freezing",
    venue: "DATASAFE workshop at AAAI 2025",
    link: "https://drive.google.com/file/d/1Rsh1eHz13WJzgyXGdbozvOleJQD1m4Az/view?usp=sharing",
  },
  {
    authors: ["Krishna Yadav", "Harshit Chaubey", "Rajesh Sah"],
    title: "Enhancing IoT Intrusion Detection through Vertical Federated Learning and Latent Space Mapping",
    venue: "ml4cyber at IEEE ICDM 2024",
    link: "https://drive.google.com/file/d/1b29dKCIKXatC_QlWFad-4MbGxDO1Wo-f/view?usp=sharing",
  },
  {
    authors: ["Prajjwal Gupta", "Krishna Yadav", "Brij B. Gupta", "et al."],
    title: "A Novel Data Poisoning Attack in Federated Learning based on Inverted Loss Function",
    venue: "Computers & Security 130 (2023): 103270",
    link: "https://drive.google.com/file/d/1IMJ1wizO1VNC1SAcrkoWCIeELcJVQIMW/view?usp=sharing",
  },
  {
    authors: ["Brij B. Gupta", "Krishna Yadav", "Imran Razzak", "et al."],
    title: "A novel approach for phishing URLs detection using lexical based machine learning",
    venue: "Computer Communications 175 (2021): 47–57",
    link: "https://drive.google.com/file/d/117jg_yXsCSHbpJEDi2xCc93G4cPzBzOv/view?usp=sharing",
  },
];

const AWARDS = [
  {
    title: "Session Chair — INFOCOM IEILM Workshop 2025",
    desc: "Chaired the federated learning and edge intelligence track.",
    link: "https://infocom2025.ieee-infocom.org/2nd-workshop-integrating-edge-intelligence-and-large-model-next-generation-networks-ieilm-program",
  },
  {
    title: "Honourable Mention — Solana × Crossmint Hackathon",
    desc: "For building an MCP server during the hackathon.",
    link: "https://x.com/sendaifun/status/1902788136117407948",
  },
  {
    title: "Multi-Agent Delegation System Award",
    desc: "Awarded USD 5,000 for developing an autonomous delegation system.",
  },
  {
    title: "Best Use of AI Technology — IREC Awards 2024",
    desc: "For advanced AI solutions built at Zyod.",
    link: "https://www.linkedin.com/feed/update/urn:li:activity:7196041616229376000/",
  },
  {
    title: "First Student Publication Recognition — NIT Kurukshetra",
    desc: "First student of the 2018–2022 Computer Engineering batch to publish an SCI-indexed peer-reviewed journal paper.",
  },
];

// ─── Local primitives ─────────────────────────────────────────────────────────

function SectionHeader({ id, children }: { id: string; children: React.ReactNode }) {
  return (
    <div id={id} style={{ display: "flex", alignItems: "center", gap: 18, margin: "56px 0 26px", scrollMarginTop: 80 }}>
      <span style={{ flex: 1, height: 1, background: "var(--rule)" }} />
      <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 24, fontWeight: 400, letterSpacing: "-0.01em", color: "var(--ink)", margin: 0, whiteSpace: "nowrap" }}>
        {children}
      </h2>
      <span style={{ flex: 1, height: 1, background: "var(--rule)" }} />
    </div>
  );
}

function EntryRow({ org, url, role, where, when, desc }: {
  org: string; url?: string; role: string; where: string; when: string; desc?: string;
}) {
  return (
    <div style={{ display: "flex", gap: 16, padding: "14px 0", borderBottom: "1px solid var(--rule)", alignItems: "flex-start", flexWrap: "wrap" }}>
      <div style={{ flex: "1 1 380px", minWidth: 260 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontWeight: 600, fontSize: 15, color: "var(--ink)" }}>{org}</span>
          {url && (
            <a href={url} target={url.startsWith("/") ? undefined : "_blank"} rel="noopener" title={`Visit ${org}`} style={{ color: "var(--ink-4)", display: "inline-flex" }}>
              <ExternalLink size={13} />
            </a>
          )}
        </div>
        <div style={{ fontSize: 13.5, color: "var(--ink-3)", marginTop: 3 }}>{role}</div>
        {desc && <div style={{ fontSize: 13, color: "var(--ink-3)", lineHeight: 1.6, marginTop: 7, maxWidth: 560 }}>{desc}</div>}
      </div>
      <div style={{ textAlign: "right", fontSize: 12.5, color: "var(--ink-4)", lineHeight: 1.7, marginLeft: "auto", whiteSpace: "nowrap" }}>
        <div style={{ color: "var(--ink-3)" }}>{where}</div>
        <div>{when}</div>
      </div>
    </div>
  );
}

// ─── Page ─────────────────────────────────────────────────────────────────────

export default function FounderPage() {
  const { theme, toggleTheme } = useEditorStore();
  const isDark = theme === "obsidian" || theme === "dusk";

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "" : theme);
  }, [theme]);

  return (
    <div style={{ height: "100vh", overflowY: "auto", scrollBehavior: "smooth", fontFamily: "var(--font-ui)", background: "var(--bg)", color: "var(--ink)" }}>

      <header style={{
        position: "sticky", top: 0, zIndex: 20,
        background: "color-mix(in oklab, var(--bg) 82%, transparent)",
        backdropFilter: "blur(10px)", WebkitBackdropFilter: "blur(10px)",
        borderBottom: "1px solid var(--rule)",
      }}>
        <div style={{ maxWidth: 1060, margin: "0 auto", padding: "13px 28px", display: "flex", alignItems: "center", gap: 22 }}>
          <a href="#biography" style={{ fontWeight: 700, fontSize: 15, color: "var(--ink)", textDecoration: "none", whiteSpace: "nowrap" }}>
            Krishna Yadav
          </a>
          <span style={{ flex: 1 }} />
          <nav style={{ display: "flex", gap: 18, fontSize: 13, flexWrap: "wrap" }}>
            {NAV.map((item) => (
              <a key={item.href} href={item.href} style={{ color: "var(--ink-3)", textDecoration: "none" }}>
                {item.label}
              </a>
            ))}
          </nav>
          <button onClick={toggleTheme} className="btn ghost icon" title="Toggle theme">
            {isDark
              ? <Sun size={14} style={{ color: "var(--warn)" }} />
              : <Moon size={14} style={{ color: "var(--ink-3)" }} />}
          </button>
        </div>
      </header>

      <main style={{ maxWidth: 860, margin: "0 auto", padding: "56px 28px 96px" }}>

        {/* ── Hero ── */}
        <div id="biography" style={{ display: "flex", gap: 34, alignItems: "center", flexWrap: "wrap", scrollMarginTop: 80 }}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/founders/krishna.png"
            alt="Portrait of Krishna Yadav"
            style={{ width: 158, height: 158, borderRadius: "50%", objectFit: "cover", border: "1px solid var(--rule)", boxShadow: "var(--shadow-1)" }}
          />
          <div style={{ flex: "1 1 380px", minWidth: 280 }}>
            <h1 style={{ fontFamily: "var(--font-serif)", fontSize: "clamp(34px, 4.6vw, 46px)", fontWeight: 400, letterSpacing: "-0.02em", margin: "0 0 8px", color: "var(--ink)" }}>
              Krishna Yadav
            </h1>
            <p style={{ fontSize: 16, color: "var(--ink-3)", margin: "0 0 16px", lineHeight: 1.5 }}>
              Founder at Sagitra — building the autonomous research loop for scientists
            </p>
            <div style={{ display: "flex", gap: 14 }}>
              {SOCIALS.map(({ label, href, Icon }) => (
                <a key={label} href={href} target="_blank" rel="noopener noreferrer" title={label} style={{ color: "var(--ink-3)", display: "inline-flex" }}>
                  <Icon size={18} />
                </a>
              ))}
            </div>
          </div>
        </div>

        {/* ── Bio ── */}
        <div style={{ marginTop: 36, fontSize: 15, lineHeight: 1.75, color: "var(--ink-2)", display: "flex", flexDirection: "column", gap: 16 }}>
          <p style={{ margin: 0 }}>
            I am a founder at <a href="https://sagitra.com" style={{ color: "var(--accent)" }}>Sagitra</a>, where
            we are building the autonomous research loop for scientists.{" "}
            <strong style={{ color: "var(--ink)", fontWeight: 600 }}>
              Describe a research idea in one prompt, and agents validate it end to end — compressing the research
              cycle from months to days.
            </strong>
          </p>
          <p style={{ margin: 0 }}>
            The product is built in three layers. The first is the live workspace, in production today: agentic
            literature search across millions of papers from OpenAlex, Semantic Scholar, Google Scholar, and Google
            Patents; a real-time collaborative LaTeX editor with an AI co-author that pulls every citation from a
            real paper rather than inventing it; and peer review by specialist agents that score a draft against a
            benchmark built from papers the target venue actually accepted — surfacing the objections that get
            papers rejected before submission, not months after. The second is the autonomous loop we are building
            on top: from a single prompt it searches the literature for prior work that supports or kills the idea,
            turns what survives into an experiment plan, writes and runs the code, drafts the paper from the
            results, and reviews it — objections flow back into literature and code until the idea holds or dies.
            The third is the data moat: running that loop captures how a strong researcher reasons — which
            assumptions they test first, why an idea dies — data that is not on the internet and cannot be
            synthesized, which we use to train future research agents that inherit that judgment.
          </p>
          <p style={{ margin: 0 }}>
            Sagitra has been live since June 2026, with 80+ researchers and 8 paying across Yale, Northwestern,
            IIT Bombay, and IIT Guwahati. Our benchmarking of LLM-generated reviews — and the measurement problems
            it surfaced — is written up in three papers under review at <em>NeurIPS AI4Science 2026</em> (see{" "}
            <a href="/blog/benchmarking-sagitra" style={{ color: "var(--accent)" }}>the benchmark write-up</a>).
            I have published at venues including <em>AAAI</em>, <em>INFOCOM</em>, and <em>IEEE ICDM</em>, with 500+
            citations (<a href="https://scholar.google.com/citations?user=y6-LtiIAAAAJ" target="_blank" rel="noopener noreferrer" style={{ color: "var(--accent)" }}>Google Scholar</a>).
          </p>
          <p style={{ margin: 0 }}>
            Previously, I led AI engineering at Polkassembly — turning the Polkadot governance ecosystem into an
            AI-first platform — built production computer-vision systems at Zyod, and worked on financial analytics
            at Clearwater Analytics. I founded the Secure and Artificial Intelligence Lab (SAI Lab), where I continue
            research on federated learning and AI security. I graduated with a B.Tech in Computer Engineering from
            NIT Kurukshetra.
          </p>
        </div>

        {/* ── Education ── */}
        <SectionHeader id="education">Education</SectionHeader>
        <EntryRow
          org="National Institute of Technology, Kurukshetra"
          role="B.Tech in Computer Engineering"
          where="India"
          when="August 2018 – May 2022"
        />

        {/* ── Experience ── */}
        <SectionHeader id="experience">Professional Experience</SectionHeader>
        {EXPERIENCE.map((e) => <EntryRow key={e.org} {...e} />)}

        {/* ── Research ── */}
        <SectionHeader id="research">Research Experience</SectionHeader>
        {RESEARCH.map((e) => <EntryRow key={e.org} {...e} />)}

        {/* ── Publications ── */}
        <SectionHeader id="publications">Publications</SectionHeader>
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          {PUBLICATIONS.map((p) => (
            <div key={p.title} style={{ fontSize: 13.5, lineHeight: 1.65, color: "var(--ink-3)" }}>
              {p.authors.map((a, i) => (
                <span key={a + i}>
                  {i > 0 && ", "}
                  {a === "Krishna Yadav"
                    ? <strong style={{ color: "var(--ink)", fontWeight: 600 }}>{a}</strong>
                    : a}
                </span>
              ))}
              {". "}
              <a
                href={p.link}
                target="_blank"
                rel="noopener"
                style={{ color: "var(--ink-2)", textDecoration: "underline", textDecorationColor: "color-mix(in oklab, var(--accent) 40%, transparent)", textUnderlineOffset: 3 }}
              >
                {p.title}
              </a>
              {". "}
              <em>{p.venue}</em>
              <a href={p.link} target="_blank" rel="noopener" title="Open paper" style={{ color: "var(--accent)", display: "inline-flex", verticalAlign: "-2px", marginLeft: 7 }}>
                <FileText size={13} />
              </a>
            </div>
          ))}
        </div>

        {/* ── Awards ── */}
        <SectionHeader id="awards">Honors &amp; Awards</SectionHeader>
        <div style={{ display: "flex", flexDirection: "column" }}>
          {AWARDS.map((a) => (
            <div key={a.title} style={{ padding: "13px 0", borderBottom: "1px solid var(--rule)" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ fontWeight: 600, fontSize: 14, color: "var(--ink)" }}>{a.title}</span>
                {a.link && (
                  <a href={a.link} target="_blank" rel="noopener noreferrer" title="Link" style={{ color: "var(--ink-4)", display: "inline-flex" }}>
                    <ExternalLink size={13} />
                  </a>
                )}
              </div>
              <div style={{ fontSize: 13, color: "var(--ink-3)", marginTop: 4, lineHeight: 1.6 }}>{a.desc}</div>
            </div>
          ))}
        </div>

        <p style={{ marginTop: 56, fontSize: 12.5, color: "var(--ink-4)", textAlign: "center" }}>
          © {new Date().getFullYear()} Krishna Yadav ·{" "}
          <a href="/" style={{ color: "var(--ink-4)" }}>sagitra.com</a>
        </p>
      </main>
    </div>
  );
}
