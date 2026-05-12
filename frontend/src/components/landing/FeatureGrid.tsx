"use client";

import FeatureCard, { type Mode } from "./FeatureCard";
import type { AnimKind } from "./FeatureAnim";

const FEATURES: Array<{ mode: Mode; icon: string; kind: AnimKind; title: string; text: string }> = [
  { mode: "writing",  icon: "⌥", kind: "codemirror", title: "CodeMirror LaTeX editor",    text: "Syntax highlighting, code folding, bracket matching, multi-file support — built for long manuscripts." },
  { mode: "writing",  icon: "◆", kind: "aichat",     title: "AI chat that edits",          text: "Natural-language instructions edit your document, compile the PDF, and stream results back in place." },
  { mode: "writing",  icon: "@", kind: "scholar",    title: "@scholar",                    text: "Type @ in chat to trigger a paper search via Semantic Scholar. The agent finds papers and cites them automatically." },
  { mode: "writing",  icon: "↹", kind: "diff",       title: "Review diff view",            text: "AI suggestions land as a side-by-side green/red diff. Navigate chunks and accept or reject each one." },
  { mode: "writing",  icon: "◐", kind: "collab",     title: "Live collaboration",          text: "Presence stack, threaded comments on any line, draft → push workflow." },
  { mode: "writing",  icon: "⎘", kind: "files",      title: "File manager",               text: "Project tree with create / rename / delete, drag-to-reorder, ZIP upload for entire codebases." },
  { mode: "writing",  icon: "❝", kind: "comments",   title: "Comments on LaTeX",          text: 'Anchor comments to any line. Open · All · Resolved tabs. Reply, resolve, or click "Fix all with AI" to apply every open thread at once.' },
  { mode: "writing",  icon: "✎", kind: "imgmath",    title: "Image → equation / figure",  text: "Snap a photo of handwritten math or a hand-drawn figure. Sonnet returns clean LaTeX or TikZ, ready to drop in." },
  { mode: "writing",  icon: "⎌", kind: "history",    title: "Version history",            text: "Every save is a commit. Browse a GitHub-style timeline with +/− line counts. Restore any version, diff against now, or branch a what-if." },
  { mode: "research", icon: "⌕", kind: "library",    title: "Paper Library",              text: "Search by title, abstract, or authors. Filter by Pinned, PDF, tags, quartile, min SJR, min citations." },
  { mode: "research", icon: "☰", kind: "queue",      title: "Reading queue",              text: "Shared filters with the library. Each row shows venue, quartile, cited-by count, PDF and pin badges." },
  { mode: "research", icon: "⊞", kind: "makenote",   title: "PDF viewer + Make note",     text: "Right-click selected text → Make note captures the quote and page. Click a note to jump back and highlight the source." },
  { mode: "review",   icon: "◎", kind: "agents",     title: "4 specialist agents",        text: "Novelty, Soundness, Rigor, Clarity each read the full paper independently and draft findings against venue criteria." },
  { mode: "review",   icon: "⊟", kind: "findings",   title: "Findings + Benchmarks",      text: "Issues and strengths in one panel. Comparison against the venue’s acceptance criteria in another." },
  { mode: "review",   icon: "✓", kind: "fixes",      title: "One-click fixes",            text: "Every finding ships with a suggested patch. Apply via the same diff view as Writing — straight into your .tex." },
  { mode: "writing",  icon: "⌬", kind: "models",     title: "Multiple models",             text: "Pick the right brain for each turn — Sonnet 4.6 for hard reasoning, DeepSeek V3.2 for cheap drafts, Qwen 3 235B for free fallback. Same chat, swap mid-thread." },
];

export default function FeatureGrid() {
  return (
    <section id="features" style={{ maxWidth: 1240, margin: "0 auto", padding: "88px 32px 64px" }}>
      <div className="rule-label" style={{ marginBottom: 18, justifyContent: "flex-start" }}>
        <span style={{ flex: "none" }}>features</span>
      </div>
      <h2 style={{ fontFamily: "var(--font-serif)", fontSize: "clamp(36px, 4vw, 56px)", lineHeight: 1.05, letterSpacing: "-0.02em", margin: "0 0 16px", maxWidth: 880, color: "var(--ink)", fontWeight: 400 }}>
        Three modes. <em style={{ fontStyle: "italic", color: "var(--accent)" }}>One workspace.</em>
      </h2>
      <p style={{ color: "var(--ink-3)", fontSize: 17, lineHeight: 1.55, maxWidth: 720, margin: "0 0 40px" }}>
        Read in <strong style={{ color: "var(--ink)" }}>Research mode</strong> — search papers, annotate PDFs, take linked notes that jump back to the source.{" "}
        Draft in <strong style={{ color: "var(--ink)" }}>Writing mode</strong> — Sonnet edits your .tex, runs pdflatex, and cites your library inline.{" "}
        Stress-test in <strong style={{ color: "var(--ink)" }}>Review mode</strong> — four agents catch what reviewers will, before they do.
      </p>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 18 }}>
        {FEATURES.map((f) => (
          <FeatureCard key={f.title} mode={f.mode} icon={f.icon} animKind={f.kind} title={f.title} text={f.text} />
        ))}
      </div>
    </section>
  );
}
