"use client";

/**
 * Detailed pricing comparison page (informational only).
 *
 * Reached via the "See detailed pricing →" links on /billing and the landing
 * page, and the "Pricing" nav item. Renders a grouped Free/Plus/Pro feature
 * matrix (Usage & limits · Core Editor · Models · Plus+ Features · Pro-Only).
 *
 * Purely presentational — it does NOT call the API or gate anything. It reflects
 * the *target* tier split; backend enforcement lives elsewhere. Numbers (papers
 * cap, lifetime trials) are proposed defaults — edit the consts below to change.
 */
import { Fragment, useEffect } from "react";
import { useRouter } from "next/navigation";
import { Check, X, ArrowLeft, ArrowRight } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import WorkshopBanner from "@/components/landing/WorkshopBanner";

type Tier = "free" | "plus" | "pro";

// A cell is a boolean (renders ✓ / ✗) or a string (renders the text verbatim,
// e.g. "6,000 / mo", "3 lifetime uses"). Cells can be mixed within a row — e.g.
// Deep Reviews is ✗ on Free but "5 / mo" on Plus.
interface Row {
  feature: string;
  desc: string;
  free: string | boolean;
  plus: string | boolean;
  pro: string | boolean;
}

interface Section {
  title: string;
  rows: Row[];
}

const SECTIONS: Section[] = [
  {
    title: "Usage & limits",
    rows: [
      { feature: "Monthly AI credits", desc: "1,000 credits ≈ 100 conversations.", free: "250 (one-time)", plus: "6,000 / mo", pro: "13,000 / mo" },
      { feature: "Speed Reviews", desc: "Three reviewers and a meta-review, in under a minute.", free: "1 / mo", plus: "5 / mo", pro: "Unlimited" },
      { feature: "Deep Reviews", desc: "Compared against recent papers from your venue, in 4–12 min.", free: false, plus: "2 / mo", pro: "Unlimited" },
      { feature: "Projects", desc: "How many projects you can own.", free: "4", plus: "10", pro: "Unlimited" },
      { feature: "Collaborators", desc: "People you can invite per project.", free: "1", plus: "2", pro: "5" },
    ],
  },
  {
    title: "Core Editor — all tiers",
    rows: [
      { feature: "LaTeX editor", desc: "Full LaTeX editor — always free.", free: "Free lifetime", plus: true, pro: true },
      { feature: "AI chat + agent edits", desc: "Chat plus an agent that edits your LaTeX.", free: true, plus: true, pro: true },
      { feature: "LaTeX compile + PDF preview", desc: "Compile and preview the PDF in-app.", free: true, plus: true, pro: true },
      { feature: "SyncTeX (PDF ↔ source)", desc: "Jump between the PDF and the source line.", free: true, plus: true, pro: true },
      { feature: "Threaded comments", desc: "Line-anchored comments with replies.", free: true, plus: true, pro: true },
      { feature: "Selection toolbar AI", desc: "Highlight text and ask AI inline.", free: true, plus: true, pro: true },
      { feature: "Draft system (personal branches)", desc: "Private branch; edit, then push to main.", free: true, plus: true, pro: true },
    ],
  },
  {
    title: "Models",
    rows: [
      { feature: "DeepSeek V4 Flash", desc: "Fast, low-cost everyday model.", free: true, plus: true, pro: true },
      { feature: "Mid-tier (DeepSeek V4 Pro, Gemini Flash)", desc: "Stronger models for harder work.", free: false, plus: true, pro: true },
      { feature: "Premium (Claude Sonnet 5)", desc: "Top-quality reasoning and prose.", free: false, plus: false, pro: true },
    ],
  },
  {
    title: "Plus+ Features",
    rows: [
      { feature: "Rewind (undo agent edits)", desc: "Undo the agent's edits turn by turn.", free: false, plus: true, pro: true },
      { feature: "Voice dictation", desc: "Speak into the chat — mic to text at your cursor, in every mode.", free: false, plus: true, pro: true },
    ],
  },
  {
    title: "Pro-Only Features",
    rows: [
      { feature: "Premium models (Claude Sonnet 5)", desc: "Top-tier models for the best output.", free: false, plus: false, pro: true },
      { feature: "Advanced research filters (Q1 / SJR)", desc: "Filter papers by quartile, SJR, citations.", free: false, plus: false, pro: true },
      { feature: "Version history + restore", desc: "Full push timeline with one-click restore.", free: false, plus: false, pro: true },
      { feature: "OCR handwriting → LaTeX", desc: "Photo of handwritten math → clean LaTeX.", free: "3 lifetime uses", plus: false, pro: true },
      { feature: "Fix-All-Comments AI", desc: "Apply every open comment at once with AI.", free: false, plus: false, pro: true },
      { feature: "Export review as PDF", desc: "Download a review as a formatted PDF.", free: false, plus: false, pro: true },
    ],
  },
];

// Per-tier presentation, mirroring the landing pricing cards: Plus/Pro in the
// accent colour, Pro emphasised as "most popular" with a tinted column.
const TIER_LABELS: {
  key: Tier;
  label: string;
  color: string;
  weight: number;
  badge?: string;
  highlight?: boolean;
}[] = [
    { key: "free", label: "Free", color: "var(--ink-3)", weight: 500 },
    { key: "plus", label: "Plus", color: "var(--accent)", weight: 600 },
    { key: "pro", label: "Pro", color: "var(--accent)", weight: 700, badge: "Popular", highlight: true },
  ];

// Subtle accent wash on the Pro column — matches the Pro card background on the
// landing page (`color-mix(in oklab, var(--accent) 4%, var(--paper))`).
const PRO_TINT = "color-mix(in oklab, var(--accent) 5%, transparent)";

function Cell({ value }: { value: string | boolean }) {
  if (typeof value === "boolean") {
    return value ? (
      <Check size={16} style={{ color: "var(--ok)" }} aria-label="Included" />
    ) : (
      <X size={16} style={{ color: "var(--ink-4)" }} aria-label="Not available" />
    );
  }
  return <span style={{ fontSize: 13, color: "var(--ink-2)" }}>{value}</span>;
}

const th: React.CSSProperties = {
  textAlign: "left",
  padding: "12px 16px",
  fontSize: 13,
  fontWeight: 600,
  color: "var(--ink)",
  borderBottom: "1px solid var(--rule)",
};
const thCenter: React.CSSProperties = { ...th, textAlign: "center", width: "16%" };
const td: React.CSSProperties = {
  padding: "11px 16px",
  fontSize: 13,
  color: "var(--ink-2)",
  borderBottom: "1px solid var(--rule)",
};
const tdCenter: React.CSSProperties = { ...td, textAlign: "center", verticalAlign: "middle" };
const sectionHeader: React.CSSProperties = {
  padding: "10px 16px",
  fontFamily: "var(--font-mono)",
  fontSize: 11,
  fontWeight: 600,
  letterSpacing: ".06em",
  textTransform: "uppercase",
  color: "var(--ink-3)",
  background: "var(--bg-2)",
  borderBottom: "1px solid var(--rule)",
};

export default function PricingDetailPage() {
  const router = useRouter();
  const theme = useEditorStore((s) => s.theme);

  // This standalone route isn't wrapped by the landing nav, so nothing else
  // applies the persisted theme. Mirror LandingNav's effect so dark themes
  // carry over when navigating here.
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "" : theme);
  }, [theme]);

  return (
    <div
      style={{
        // Body is `overflow-hidden` globally (the editor relies on that), so this
        // tall page owns its own vertical scroll — same pattern as /billing.
        height: "100vh",
        overflowY: "auto",
        background: "var(--bg)",
      }}
    >
      <WorkshopBanner />
      <div style={{ maxWidth: 980, margin: "0 auto", padding: "40px 24px" }}>
        <button
          onClick={() => router.back()}
          className="btn ghost sm"
          style={{ marginBottom: 24, gap: 6 }}
        >
          <ArrowLeft size={14} /> Back
        </button>

        <div style={{ textAlign: "center", marginBottom: 32 }}>
          <h1
            style={{
              fontSize: 32,
              fontFamily: "var(--font-serif)",
              fontWeight: 600,
              color: "var(--ink)",
              marginBottom: 8,
            }}
          >
            Detailed pricing
          </h1>
          <p style={{ fontSize: 14, color: "var(--ink-3)" }}>
            Every feature, side by side across Free, Plus, and Pro.
          </p>
        </div>

        {/* Grouped comparison matrix. Section-title rows span all columns. */}
        <div className="card" style={{ padding: 0, overflow: "hidden", marginBottom: 40 }}>
          <table style={{ width: "100%", borderCollapse: "collapse", tableLayout: "fixed" }}>
            <thead>
              <tr>
                <th style={{ ...th, width: "20%" }}>Feature</th>
                <th style={{ ...th, width: "32%" }}>What it does</th>
                {TIER_LABELS.map((t) => (
                  <th
                    key={t.key}
                    style={{
                      ...thCenter,
                      color: t.color,
                      fontWeight: t.weight,
                      background: t.highlight ? PRO_TINT : undefined,
                    }}
                  >
                    {t.label}
                    {t.badge && (
                      <span
                        style={{
                          display: "block",
                          marginTop: 3,
                          fontFamily: "var(--font-mono)",
                          fontSize: 9,
                          fontWeight: 600,
                          letterSpacing: ".08em",
                          textTransform: "uppercase",
                          color: "var(--accent)",
                        }}
                      >
                        {t.badge}
                      </span>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {SECTIONS.map((section) => (
                <Fragment key={section.title}>
                  <tr>
                    <td colSpan={2 + TIER_LABELS.length} style={sectionHeader}>
                      {section.title}
                    </td>
                  </tr>
                  {section.rows.map((row) => (
                    <tr key={row.feature}>
                      <td style={{ ...td, color: "var(--ink)", fontWeight: 500 }}>{row.feature}</td>
                      <td style={{ ...td, color: "var(--ink-3)" }}>{row.desc}</td>
                      {TIER_LABELS.map((t) => (
                        <td
                          key={t.key}
                          style={{ ...tdCenter, background: t.highlight ? PRO_TINT : undefined }}
                        >
                          <Cell value={row[t.key]} />
                        </td>
                      ))}
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>

        {/* Free-tier blurb + dashboard CTA — closes the page. */}
        <div style={{ textAlign: "center", marginBottom: 8 }}>
          <p style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)", marginBottom: 8 }}>
            Free to start, no card required.
          </p>
          <p
            style={{
              fontSize: 13,
              color: "var(--ink-2)",
              lineHeight: 1.6,
              maxWidth: 620,
              margin: "0 auto 20px",
            }}
          >
            250 one-time credits on signup, no card required. All three modes, AI access while
            credits last. Upgrade to Plus for 6,000/month or Pro for 13,000/month when you need more.
          </p>
          <button
            onClick={() => router.push("/dashboard")}
            className="btn accent"
            style={{ gap: 6 }}
          >
            Open dashboard <ArrowRight size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}
