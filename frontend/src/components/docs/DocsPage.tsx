"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Moon, Sun } from "lucide-react";
import FeatureAnim, { type AnimKind } from "@/components/landing/FeatureAnim";
import Mark from "@/components/landing/Mark";
import LandingFooter from "@/components/landing/LandingFooter";
import WorkshopBanner from "@/components/landing/WorkshopBanner";
import { useEditorStore } from "@/store/editorStore";

// ─── Types ────────────────────────────────────────────────────────────────────

type Mode = "research" | "reading" | "writing" | "review";

interface Step { text: string; example?: string }
interface DocSection {
  id: string;
  mode: Mode;
  icon: string;
  title: string;
  animKind: AnimKind;
  description: string;
  steps: Step[];
}

// ─── Content ─────────────────────────────────────────────────────────────────

const MODE_META: Record<Mode, { label: string; color: string; group: string }> = {
  research: { label: "Research", color: "var(--accent-2)", group: "Research" },
  reading:  { label: "Reading",  color: "var(--accent-2)", group: "Reading"  },
  writing:  { label: "Writing",  color: "var(--accent)",   group: "Writing"  },
  review:   { label: "Review",   color: "var(--accent-3)", group: "Review"   },
};

const SIDEBAR_GROUPS: { mode: Mode; items: { id: string; label: string }[] }[] = [
  {
    mode: "research",
    items: [
      { id: "research-chat",    label: "Research Chat" },
      { id: "paper-library",   label: "Paper Library" },
      { id: "pdf-management",  label: "PDF Management" },
    ],
  },
  {
    mode: "reading",
    items: [
      { id: "reading-queue",   label: "Reading Queue" },
      { id: "pdf-viewer",      label: "PDF Viewer" },
      { id: "ask-with-ai",     label: "Ask with AI" },
      { id: "rag-retrieval",   label: "RAG Context Retrieval" },
      { id: "notes",           label: "Notes" },
    ],
  },
  {
    mode: "writing",
    items: [
      { id: "editor",          label: "Editor" },
      { id: "file-manager",    label: "File Manager" },
      { id: "version-history", label: "Version History" },
      { id: "ai-chat",         label: "AI Chat that Edits" },
      { id: "scholar",         label: "@scholar" },
      { id: "image-to-eq",     label: "Image → Equation" },
      { id: "models",          label: "Multiple Models" },
      { id: "diff-view",       label: "Diff View" },
      { id: "collaboration",   label: "Live Collaboration" },
      { id: "comments",        label: "Comments on LaTeX" },
    ],
  },
  {
    mode: "review",
    items: [
      { id: "review-setup",    label: "Setup" },
      { id: "agents",          label: "4 Specialist Agents" },
      { id: "findings",        label: "Findings & Benchmarks" },
      { id: "benchmark-papers", label: "Benchmark Papers" },
      { id: "review-chat",     label: "Review Chat" },
      { id: "applying-fixes",  label: "Applying Fixes" },
    ],
  },
];

const SECTIONS: DocSection[] = [
  // ── Research ───────────────────────────────────────────────────────────────
  {
    id: "research-chat", mode: "research", icon: "◆", animKind: "researchchat",
    title: "Research Chat",
    description: "Your AI research partner. Ask it to find papers, generate comparison tables, explore open problems, and send any output directly into your Writing mode document.",
    steps: [
      { text: "Switch to Research mode from the top navigation bar." },
      { text: "Pick a model for speed vs depth. Gemini 3 Flash (the default) is fast — best for quick paper lookups, structured tables, and brainstorming. Click the Deep Research toggle next to the send button to switch to DeepSeek V4 Pro — slower but more grounded — for multi-paper synthesis, nuanced trade-off analyses, and in-depth literature reviews. The toggle resets to off (Gemini) on every reload, so opt in each session you need it.", example: "Use Gemini for \"Find 10 highly-cited papers on diffusion models from NeurIPS 2024.\" Use Deep Research for \"Compare the assumptions, datasets, and failure modes across these 10 papers and identify open questions.\"" },
      { text: "Ask the AI to find papers on your topic.", example: "Find the top 10 papers on federated learning in mental health" },
      { text: "Request structured output like comparison tables.", example: "Make a table of these papers comparing method, dataset, and F1 score" },
      { text: "Explore open problems or research directions.", example: "What are the main unsolved challenges in non-IID federated learning?" },
      { text: "Click Copy to editor on any response to insert it directly into your Writing mode document." },
      { text: "Use /paper in the chat to ask about the currently open paper.", example: "/paper What is the main contribution of this work?" },
    ],
  },
  {
    id: "paper-library", mode: "research", icon: "⌕", animKind: "library",
    title: "Paper Library",
    description: "Your indexed paper collection with multi-dimensional search and filtering. Papers are added automatically when the AI finds them, or manually by you.",
    steps: [
      { text: "Papers are added automatically when you chat with the Research AI, or click + Add Paper." },
      { text: "Use the search bar to filter by title, abstract, or author names." },
      { text: "Filter pills: Pinned (starred papers), PDF (papers with uploaded PDFs), Tags (custom labels)." },
      { text: "Advanced filters: set minimum SJR score, citation count, or quartile (Q1–Q4)." },
      { text: "Sort by Relevance, Year, Citations, or SJR score." },
    ],
  },
  {
    id: "pdf-management", mode: "research", icon: "📄", animKind: "makenote",
    title: "PDF Management",
    description: "Attach PDFs to any paper in your library to unlock full-text reading, linked notes, and AI Q&A over the paper's content.",
    steps: [
      { text: "Click any paper in the library to open its detail view." },
      { text: "Click Upload PDF to attach a PDF file from your device." },
      { text: "If a paper was auto-indexed without a PDF, open it in Read mode and click Upload PDF in the floating toolbar." },
      { text: "Click Replace PDF to update an existing PDF with a newer version." },
      { text: "Papers with a PDF show a 📄 badge in the library and reading queue." },
    ],
  },

  // ── Reading ────────────────────────────────────────────────────────────────
  {
    id: "reading-queue", mode: "reading", icon: "☰", animKind: "queue",
    title: "Reading Queue",
    description: "Your full paper library in a compact sidebar list. Filters and sort settings are shared with the library view — set them once, they apply everywhere.",
    steps: [
      { text: "Enter Read mode by clicking any paper with a PDF, or clicking Read in the top bar." },
      { text: "The left sidebar shows your full reading queue — click any paper to open it." },
      { text: "Filters and sort are shared with the Library. Pinned papers appear first." },
      { text: "Filter pills, advanced filters, and sort all apply identically to the queue." },
      { text: "PDF-available papers show a 📄 badge; pinned papers show a ★." },
    ],
  },
  {
    id: "pdf-viewer", mode: "reading", icon: "⊞", animKind: "makenote",
    title: "PDF Viewer",
    description: "Full in-browser PDF reader with page navigation, zoom controls, and precise text selection — the foundation for notes and AI Q&A.",
    steps: [
      { text: "Open a paper with an uploaded PDF — the viewer appears in the center panel." },
      { text: "Use ◀ ▶ buttons or keyboard ← → to navigate pages." },
      { text: "Use − + zoom controls to adjust zoom; the percentage is shown between them." },
      { text: "Select any text by clicking and dragging across the PDF." },
      { text: "Right-click selected text to open the action menu (Make note / Ask with AI)." },
      { text: "Download the PDF anytime using the ↓ button in the viewer toolbar." },
    ],
  },
  {
    id: "ask-with-ai", mode: "reading", icon: "✦", animKind: "askwithai",
    title: "Ask with AI",
    description: "Ask the AI a question about any passage in the paper. The answer is grounded in the paper's own content — no hallucination, transparent sourcing.",
    steps: [
      { text: "Select any text in the PDF viewer by clicking and dragging." },
      { text: "Right-click the selection — choose ✦ Ask with AI from the popup." },
      { text: "A compact question panel appears — type your question and press Enter." },
      { text: "The answer streams into the existing chat panel on the right.", example: "What does β = 0.6 control in this experimental setup?" },
      { text: "Try asking cross-section questions — the AI connects results to methodology.", example: "How do these ablation results validate the proposed approach?" },
      { text: "Use /paper in the Research chat for similar queries without selecting text.", example: "/paper What datasets were used and why?" },
    ],
  },
  {
    id: "rag-retrieval", mode: "reading", icon: "🔍", animKind: "ragsteps",
    title: "RAG Context Retrieval",
    description: "Before answering, the AI shows exactly which sections of the paper it used — transparent, auditable reasoning. Hybrid cosine + BM25 search ensures keyword-specific terms (like β or Theorem 4) are always found.",
    steps: [
      { text: "Triggered automatically every time you use Ask with AI." },
      { text: "Watch the steps: Embedding question → Retrieving context → Context ready." },
      { text: "Context ready shows the section names used — e.g. abstract, experimental setup, ablation studies." },
      { text: "The Abstract is always included as a cross-section anchor connecting all parts of the paper." },
      { text: "On first use per paper, sections are extracted and embedded (~3 seconds). Every subsequent ask is instant." },
      { text: "If a section was missed, re-ask with the specific term in your question to improve BM25 keyword recall." },
    ],
  },
  {
    id: "notes", mode: "reading", icon: "📝", animKind: "makenote",
    title: "Notes",
    description: "Linked notes anchored to exact quotes in the PDF. Click any note to jump back to its source page and highlight the quoted text.",
    steps: [
      { text: "Select text in the PDF → right-click → Make note." },
      { text: "The quote and page number appear in the note composer on the right panel." },
      { text: "Optionally add a subject heading, then write your note text." },
      { text: "Choose a highlight color (yellow, pink, blue, green) and click Save." },
      { text: "Click any saved note to jump to its page in the PDF and highlight the source quote." },
      { text: "Filter notes by This paper or All notes across your entire library." },
    ],
  },

  // ── Writing ────────────────────────────────────────────────────────────────
  {
    id: "editor", mode: "writing", icon: "⌥", animKind: "codemirror",
    title: "CodeMirror LaTeX Editor",
    description: "Syntax highlighting, code folding, bracket matching, multi-file support — a full LaTeX editing environment built for long manuscripts.",
    steps: [
      { text: "Open a project from the dashboard to enter Writing mode." },
      { text: "Click any .tex file in the left file tree to open it in the editor." },
      { text: "Use Ctrl+S (Cmd+S) to save and trigger a PDF recompile." },
      { text: "Code folding: click ▾ in the gutter next to any \\begin{} block to collapse it." },
      { text: "Ctrl+/ (Cmd+/) toggles line comments." },
    ],
  },
  {
    id: "file-manager", mode: "writing", icon: "⎘", animKind: "files",
    title: "File Manager",
    description: "Full project tree with create, rename, delete, drag-to-reorder, and ZIP upload. Migrating from Overleaf? Drop your .zip and it unpacks automatically.",
    steps: [
      { text: "The left sidebar shows your project file tree." },
      { text: "Right-click any file or folder for options: Rename, Delete, Duplicate." },
      { text: "Click + New File to create a .tex, .bib, or any other file." },
      { text: "Drag files to reorder — order reflects the pdflatex compilation sequence." },
      { text: "Upload ZIP: click the upload icon and drop your Overleaf .zip export — the entire project unpacks automatically, preserving folder structure." },
    ],
  },
  {
    id: "version-history", mode: "writing", icon: "⎌", animKind: "history",
    title: "Version History",
    description: "Every save is a snapshot. Browse a GitHub-style commit timeline, restore any version, or diff against the current state.",
    steps: [
      { text: "Open the History panel from the top toolbar (clock icon)." },
      { text: "Each row shows a timestamp, auto-generated message, and +/− line count." },
      { text: "Click any version to preview it in read-only mode." },
      { text: "Click Restore to roll back the entire project to that snapshot." },
      { text: "Click Diff to see exactly what changed between that version and now." },
    ],
  },
  {
    id: "ai-chat", mode: "writing", icon: "◆", animKind: "aichat",
    title: "AI Chat that Edits",
    description: "Natural-language instructions edit your .tex document, run pdflatex, and stream results back in place — no copy-pasting required.",
    steps: [
      { text: "Open the chat panel on the right side of the Writing editor." },
      { text: "Type a plain-English instruction.", example: "Tighten the abstract to 150 words and make it more direct" },
      { text: "The AI edits your .tex, compiles it, and streams the result." },
      { text: "Review the diff view — accept or reject each chunk individually." },
      { text: "The PDF recompiles automatically after each accepted change." },
    ],
  },
  {
    id: "scholar", mode: "writing", icon: "@", animKind: "scholar",
    title: "@scholar Citations",
    description: "Type @ in the AI chat to trigger a Semantic Scholar paper search. The agent finds papers and inserts \\cite{} commands and .bib entries automatically.",
    steps: [
      { text: "In the AI chat panel, type @ followed by your search query.", example: "@federated learning privacy 2023" },
      { text: "A dropdown shows matching papers ranked by relevance and citation count.", example: "@attention transformer self-supervised learning" },
      { text: "Select a paper — the AI inserts \\cite{} at your cursor and adds the entry to references.bib." },
      { text: "Duplicate detection is automatic — citing the same paper twice won't create duplicate .bib entries." },
    ],
  },
  {
    id: "image-to-eq", mode: "writing", icon: "✎", animKind: "imgmath",
    title: "Image → Equation / Figure",
    description: "Snap a photo of handwritten math or a hand-drawn diagram. Claude returns clean LaTeX equations or TikZ figures, ready to drop in.",
    steps: [
      { text: "Click the camera / image icon in the AI chat toolbar." },
      { text: "Upload or paste a screenshot or photo of handwritten math or a diagram." },
      { text: "The AI converts it to a \\begin{equation} block or TikZ figure code." },
      { text: "Review the output in the diff view, then accept to insert at your cursor position." },
    ],
  },
  {
    id: "models", mode: "writing", icon: "⌬", animKind: "models",
    title: "Multiple Models",
    description: "Pick the right model for each turn — Sonnet 5 for complex reasoning, DeepSeek V3.2 for fast cheap drafts. Switch mid-thread without losing context.",
    steps: [
      { text: "Open the model picker dropdown at the top of the AI chat panel." },
      { text: "Use Claude Sonnet 5 for complex restructuring, multi-step reasoning, or tricky LaTeX." },
      { text: "Switch to DeepSeek V3.2 for fast, cheap drafting, paraphrasing, or routine edits." },
      { text: "The selection persists per-project; you can swap mid-thread at any time." },
    ],
  },
  {
    id: "diff-view", mode: "writing", icon: "↹", animKind: "diff",
    title: "Diff View",
    description: "Every AI suggestion lands as a side-by-side green/red diff. Navigate chunks individually and accept or reject each one before it touches your document.",
    steps: [
      { text: "After the AI finishes a suggestion, a diff panel opens above the editor." },
      { text: "Use ↑ ↓ buttons to jump between changed chunks." },
      { text: "✓ Accept applies just that chunk to your .tex; ✗ Reject skips it." },
      { text: "Accept All applies every chunk in one click." },
    ],
  },
  {
    id: "collaboration", mode: "writing", icon: "◐", animKind: "collab",
    title: "Live Collaboration",
    description: "Shared presence, threaded comments, and a draft → push workflow. See who is editing in real-time and coordinate changes without conflicts.",
    steps: [
      { text: "Go to Settings → Collaborators → Invite by email to add collaborators." },
      { text: "Connected collaborators appear as avatar bubbles in the top bar." },
      { text: "Edits appear in real-time; each user's cursor is color-coded." },
      { text: "Use the push workflow: draft locally, then push to the shared document when ready." },
    ],
  },
  {
    id: "comments", mode: "writing", icon: "❝", animKind: "comments",
    title: "Comments on LaTeX",
    description: "Anchor comments to any line of your .tex. Open, All, and Resolved tabs. Reply, resolve, or let the AI fix every open thread at once.",
    steps: [
      { text: "Click any line number in the editor gutter to start a comment thread on that line." },
      { text: "Type your feedback and press Ctrl+Enter (Cmd+Enter) to post." },
      { text: "Switch between Open / All / Resolved tabs in the Comments panel." },
      { text: "Click Reply on any comment to continue a thread." },
      { text: "Fix all with AI — applies every open comment as a single AI edit pass, shown in the diff view." },
    ],
  },

  // ── Review ─────────────────────────────────────────────────────────────────
  {
    id: "review-setup", mode: "review", icon: "◎", animKind: "agents",
    title: "Review Setup",
    description: "Configure your review before the agents start: choose the target venue and the depth of analysis. The venue determines the acceptance criteria each agent uses.",
    steps: [
      { text: "Switch to Review mode from the top navigation." },
      { text: "Click Start Review." },
      { text: "Select your target venue — NeurIPS, ICML, ICLR, ACL, EMNLP, and more." },
      { text: "Choose the mode. Speed review reads your whole paper once and gives you four checks, three reviewers and a meta-review in under a minute. Deep review also finds recent papers from your venue and compares yours against them (4–12 minutes)." },
      { text: "Click Start review." },
    ],
  },
  {
    id: "agents", mode: "review", icon: "◎", animKind: "agents",
    title: "4 Specialist Agents",
    description: "Novelty, Soundness, Rigor, and Clarity each read your full paper independently and draft findings against your target venue's acceptance criteria.",
    steps: [
      { text: "Novelty — checks what is new. Deep review compares it with recent papers from the target venue." },
      { text: "Soundness — validates assumptions, proofs, and experimental design." },
      { text: "Rigor — checks statistical significance, baselines, and ablation completeness." },
      { text: "Clarity — flags unclear notation, missing definitions, and structural issues." },
      { text: "In a Deep review each agent runs on its own. In a Speed review one pass does all four, then three reviewers who may disagree." },
      { text: "Progress bars show each agent's status in real-time; the full review appears when the meta-review is done." },
    ],
  },
  {
    id: "findings", mode: "review", icon: "⊟", animKind: "findings",
    title: "Findings & Strengths",
    description: "Issues grouped by severity alongside what the agents flagged as positives. Each finding includes a title, detailed body, and a suggested fix.",
    steps: [
      { text: "After the review, findings are grouped: Critical → Major → Minor." },
      { text: "Click any finding to expand its full body and suggested fix." },
      { text: "Strengths panel shows what the agents flagged positively — useful for your rebuttal." },
      { text: "Scores panel shows how your paper rates on Novelty, Rigor, Clarity vs the venue's acceptance bar." },
    ],
  },
  {
    id: "benchmark-papers", mode: "review", icon: "⊟", animKind: "findings",
    title: "Benchmark Papers",
    description: "Papers the agents compared yours against — recent accepted papers from your target venue used as the quality bar.",
    steps: [
      { text: "Open the Benchmarks panel after a Deep review completes." },
      { text: "Each benchmark shows title, authors, venue, year, and abstract preview." },
      { text: "Click any benchmark to open its full abstract and citation link." },
      { text: "A benchmark's strength becomes direct context when an agent identifies a gap in your paper." },
      { text: "Speed reviews have no benchmark papers: they judge your paper on its own, against the venue's bar." },
    ],
  },
  {
    id: "review-chat", mode: "review", icon: "◆", animKind: "reviewchat",
    title: "Review Chat",
    description: "Ask questions about your review findings, benchmark papers, and strengths. Use @mention syntax to bring specific items into the conversation.",
    steps: [
      { text: "After the review, use the chat to ask questions about your findings.", example: "What is the most impactful issue I should fix before submission?" },
      { text: "Use @F1, @F2 to mention a specific finding.", example: "@F1 What papers support this critique and how do I address it?" },
      { text: "Use @B1, @B2 to reference a benchmark paper.", example: "@B2 How does our method's accuracy compare to theirs on CIFAR-10?" },
      { text: "Use @S1, @S2 to reference a strength.", example: "@S1 How should I highlight this in the rebuttal letter?" },
      { text: "The chat has full context — your paper, all findings, strengths, and all benchmark papers." },
    ],
  },
  {
    id: "applying-fixes", mode: "review", icon: "✓", animKind: "fixes",
    title: "Applying Fixes",
    description: "Every finding ships with a suggested patch. Apply it with one click — the change opens in the diff view in Writing mode for your final review.",
    steps: [
      { text: "Click any finding card to expand its suggested fix." },
      { text: "Click Apply Fix — the change opens in the Writing mode diff view." },
      { text: "Review the green/red diff, then accept or reject the patch." },
      { text: "Fixed findings are marked ✓ and move to the Resolved tab in the Review panel." },
      { text: "Jump back to Review mode at any time to continue applying remaining fixes." },
    ],
  },
];

// ─── Sub-components ───────────────────────────────────────────────────────────

function DocCard({ section }: { section: DocSection }) {
  const meta = MODE_META[section.mode];
  return (
    <section
      id={section.id}
      style={{
        scrollMarginTop: 80,
        padding: "40px 0 48px",
        borderBottom: "1px solid var(--rule)",
      }}
    >
      {/* Mode badge + icon */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 16 }}>
        <div style={{
          width: 32, height: 32, borderRadius: 8, display: "grid", placeItems: "center",
          background: `color-mix(in oklab, ${meta.color} 14%, transparent)`,
          color: meta.color, fontSize: 16,
          border: `1px solid color-mix(in oklab, ${meta.color} 30%, var(--rule))`,
        }}>
          {section.icon}
        </div>
        <span style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: meta.color, letterSpacing: ".08em", textTransform: "uppercase", fontWeight: 700 }}>
          {meta.label} mode
        </span>
      </div>

      {/* Title */}
      <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 28, lineHeight: 1.15, letterSpacing: "-0.01em", margin: "0 0 10px", color: "var(--ink)", fontWeight: 400 }}>
        {section.title}
      </h2>

      {/* Description */}
      <p style={{ color: "var(--ink-3)", fontSize: 14, lineHeight: 1.6, margin: "0 0 20px", maxWidth: 640 }}>
        {section.description}
      </p>

      {/* Animation */}
      <div style={{ maxWidth: 520, zoom: 1.5, marginBottom: 28, borderRadius: 10, overflow: "hidden", border: "1px solid var(--rule)", boxShadow: "var(--shadow-1)" }}>
        <FeatureAnim kind={section.animKind} color={meta.color} />
      </div>

      {/* How to use */}
      <div>
        <div style={{ fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", letterSpacing: ".08em", textTransform: "uppercase", fontWeight: 700, marginBottom: 10 }}>
          How to use
        </div>
        <ol style={{ margin: 0, padding: 0, listStyle: "none", display: "flex", flexDirection: "column", gap: 8 }}>
          {section.steps.map((step, i) => (
            <li key={i} style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
              <span style={{
                flexShrink: 0, width: 20, height: 20, borderRadius: 6,
                background: `color-mix(in oklab, ${meta.color} 12%, transparent)`,
                border: `1px solid color-mix(in oklab, ${meta.color} 25%, var(--rule))`,
                color: meta.color, fontSize: 10, fontFamily: "var(--font-mono)",
                fontWeight: 700, display: "grid", placeItems: "center",
              }}>
                {i + 1}
              </span>
              <div style={{ paddingTop: 1 }}>
                <span style={{ fontSize: 13.5, color: "var(--ink-2)", lineHeight: 1.5 }}>{step.text}</span>
                {step.example && (
                  <div style={{
                    marginTop: 5, padding: "4px 10px", borderRadius: 5,
                    background: `color-mix(in oklab, ${meta.color} 5%, var(--bg-2))`,
                    border: `1px solid color-mix(in oklab, ${meta.color} 18%, var(--rule))`,
                    fontFamily: "var(--font-mono)", fontSize: 11.5,
                    color: "var(--ink-3)", display: "inline-block",
                  }}>
                    <span style={{ color: meta.color, fontWeight: 700, marginRight: 4 }}>eg.</span>
                    {step.example}
                  </div>
                )}
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

// ─── Main Page ────────────────────────────────────────────────────────────────

export default function DocsPage() {
  const router = useRouter();
  const { user, theme, toggleTheme } = useEditorStore();
  const isDark = theme === "obsidian" || theme === "dusk";
  const [activeId, setActiveId] = useState<string>("");

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "" : theme);
  }, [theme]);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({
    research: true, reading: true, writing: true, review: true,
  });

  // Track active section with IntersectionObserver
  useEffect(() => {
    const observers: IntersectionObserver[] = [];
    SECTIONS.forEach((sec) => {
      const el = document.getElementById(sec.id);
      if (!el) return;
      const obs = new IntersectionObserver(
        ([entry]) => { if (entry.isIntersecting) setActiveId(sec.id); },
        { rootMargin: "-20% 0px -70% 0px" }
      );
      obs.observe(el);
      observers.push(obs);
    });
    return () => observers.forEach((o) => o.disconnect());
  }, []);

  const scrollTo = (id: string) => {
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div style={{ height: "100vh", overflowY: "auto", fontFamily: "var(--font-ui)", background: "var(--bg)", color: "var(--ink)" }}>
      <WorkshopBanner />
      <div className="paper-bg" style={{ position: "relative" }}>
        <div
          className="grid-lines"
          style={{ position: "absolute", inset: 0, opacity: 0.35, maskImage: "radial-gradient(ellipse at 50% 0%, black, transparent 70%)", WebkitMaskImage: "radial-gradient(ellipse at 50% 0%, black, transparent 70%)", pointerEvents: "none" }}
        />
        <div style={{ position: "relative", zIndex: 1 }}>

          {/* ── Nav ── */}
          <header style={{
            position: "sticky", top: 0, zIndex: 20,
            background: "color-mix(in oklab, var(--bg) 80%, transparent)",
            backdropFilter: "blur(10px)", WebkitBackdropFilter: "blur(10px)",
            borderBottom: "1px solid var(--rule)",
          }}>
            <div style={{ maxWidth: 1280, margin: "0 auto", padding: "12px 32px", display: "flex", alignItems: "center", gap: 24 }}>
              <Mark />
              <nav style={{ display: "flex", gap: 20, fontSize: 13 }}>
                <a href="/" style={{ color: "var(--ink-3)", textDecoration: "none" }}>Home</a>
                <span style={{ color: "var(--ink)", fontWeight: 600, borderBottom: "2px solid var(--accent)", paddingBottom: 2 }}>Docs</span>
                <a href="/blog" style={{ color: "var(--ink-3)", textDecoration: "none" }}>Blog</a>
              </nav>
              <span style={{ flex: 1 }} />
              <button onClick={toggleTheme} className="btn ghost icon" title="Toggle theme">
                {isDark
                  ? <Sun size={14} style={{ color: "var(--warn)" }} />
                  : <Moon size={14} style={{ color: "var(--ink-3)" }} />}
              </button>
              {user ? (
                <button className="btn primary sm" onClick={() => router.push("/dashboard")}>Open dashboard →</button>
              ) : (
                <button className="btn primary sm" onClick={() => router.push("/login")}>Get started →</button>
              )}
            </div>
          </header>

          {/* ── Hero ── */}
          <div style={{ maxWidth: 1280, margin: "0 auto", padding: "48px 32px 32px" }}>
            <div className="rule-label" style={{ marginBottom: 14, justifyContent: "flex-start" }}>
              <span>documentation</span>
            </div>
            <h1 style={{ fontFamily: "var(--font-serif)", fontSize: "clamp(36px, 4vw, 60px)", lineHeight: 1.08, letterSpacing: "-0.02em", margin: "0 0 14px", color: "var(--ink)", fontWeight: 400 }}>
              Everything in <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>one workspace.</em>
            </h1>
            <p style={{ color: "var(--ink-3)", fontSize: 16, lineHeight: 1.55, maxWidth: 600, margin: 0 }}>
              Complete reference for all features across{" "}
              <span style={{ color: "var(--accent-2)", fontWeight: 600 }}>Research</span>,{" "}
              <span style={{ color: "var(--accent)", fontWeight: 600 }}>Writing</span>, and{" "}
              <span style={{ color: "var(--accent-3)", fontWeight: 600 }}>Review</span> modes — with step-by-step guides and real examples.
            </p>
          </div>

          {/* ── Body: sidebar + content ── */}
          <div style={{ maxWidth: 1280, margin: "0 auto", padding: "0 32px 80px", display: "flex", gap: 0, alignItems: "flex-start" }}>

            {/* Sidebar */}
            <aside style={{
              width: 220, flexShrink: 0, position: "sticky", top: 60,
              maxHeight: "calc(100vh - 60px)", overflowY: "auto",
              paddingRight: 20, paddingTop: 8, paddingBottom: 32,
            }}>
              {SIDEBAR_GROUPS.map((group) => {
                const meta = MODE_META[group.mode];
                const open = openGroups[group.mode];
                return (
                  <div key={group.mode} style={{ marginBottom: 4 }}>
                    <button
                      onClick={() => setOpenGroups((s) => ({ ...s, [group.mode]: !s[group.mode] }))}
                      style={{
                        appearance: "none", width: "100%", border: "none", background: "transparent",
                        cursor: "pointer", display: "flex", alignItems: "center", justifyContent: "space-between",
                        padding: "6px 8px", borderRadius: 6, marginBottom: 2,
                        fontFamily: "var(--font-mono)", fontSize: 10.5, fontWeight: 700,
                        color: meta.color, letterSpacing: ".08em", textTransform: "uppercase",
                      }}
                    >
                      {meta.group}
                      <span style={{ fontSize: 9, opacity: 0.7, transform: open ? "rotate(0deg)" : "rotate(-90deg)", transition: "transform .2s" }}>▾</span>
                    </button>
                    {open && (
                      <div style={{ marginBottom: 10 }}>
                        {group.items.map((item) => {
                          const isActive = activeId === item.id;
                          return (
                            <button
                              key={item.id}
                              onClick={() => scrollTo(item.id)}
                              style={{
                                appearance: "none", width: "100%", border: "none", cursor: "pointer",
                                textAlign: "left", padding: "5px 8px 5px 16px", borderRadius: 5,
                                fontSize: 12.5, fontFamily: "var(--font-ui)",
                                background: isActive ? `color-mix(in oklab, ${meta.color} 10%, transparent)` : "transparent",
                                color: isActive ? meta.color : "var(--ink-3)",
                                fontWeight: isActive ? 600 : 400,
                                borderLeft: `2px solid ${isActive ? meta.color : "transparent"}`,
                                transition: "all .15s",
                              }}
                            >
                              {item.label}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </aside>

            {/* Main content */}
            <main style={{ flex: 1, minWidth: 0, paddingLeft: 48, borderLeft: "1px solid var(--rule)" }}>
              {SECTIONS.map((sec) => (
                <DocCard key={sec.id} section={sec} />
              ))}
            </main>
          </div>
        </div>
      </div>
      <LandingFooter />
    </div>
  );
}
