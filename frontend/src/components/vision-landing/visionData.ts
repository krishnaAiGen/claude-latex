/**
 * Data for the /vision page — the full-detail archive of the autonomous-loop
 * story as it was originally built.
 *
 * WHY THIS FILE DUPLICATES loopData: the public landing at sagitra.com/ was
 * deliberately reduced to outcome-level claims (no stage protocol, no scores,
 * no agent message-passing detail). This page keeps the original, unabridged
 * version for investor conversations. The two must be able to drift apart, so
 * the pieces that were cut are copied here rather than imported.
 *
 * Only the cut pieces live here. Everything untouched by that reduction — HYPS,
 * LOOP_TIER, CALENDLY_URL, RUN_PROMPT, and the ProblemSection / LoopPricing /
 * WaitlistModal components — is still imported from loop-landing, so ordinary
 * copy edits don't have to be made twice.
 */

import type { LogLine } from "../loop-landing/loopData";

// The per-agent mode cards are a /vision-only concern now — the public page no
// longer carries a "what runs today" section, so this type lives here.
export interface Mode {
  n: string;
  name: string;
  desc: string;
  bg: string;
  border: string;
  chipBg: string;
  chipColor: string;
}

// The hero's terminal feed: one 18s pass through the loop, including the two
// human checkpoints (◆ YOU rows) and the objection that re-enters stage 01.
export const VISION_LOG_LINES: LogLine[] = [
  { tag: "SEARCH", text: "openalex · semantic scholar → 1,284 candidates screened", anim: "sgL0", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "INDEX", text: "148 papers indexed · 6 venues · CORE A*, Q1", anim: "sgL1", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "GAP", text: "MoE routing untested under non-IID client drift", anim: "sgL2", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "CONFLICT", text: "2 papers contradict the premise · both single-client", anim: "sgL3", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "PLAN", text: "3 arms · CIFAR-100 split · 40 clients · 5 seeds", anim: "sgL4", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "◆ YOU", text: "you keep the drift regime · scope locked to your question", anim: "sgL5", tone: "#e3b566", textTone: "#f4e3c4", rowBg: "rgba(227,181,102,.15)" },
  { tag: "BASELINE", text: "FedAvg + EWC, FedProx, MoE-FL (2026), within your scope", anim: "sgL6", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "DRAFT", text: "LaTeX · 8 sections · 34 citations resolved to real DOIs", anim: "sgL7", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "REVIEW", text: "4 specialist agents vs NeurIPS accepted-paper benchmark", anim: "sgL8", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "OBJECTION", text: "novelty 4.1, Table 2 baseline is not the strongest published", anim: "sgL9", tone: "#e3b566", textTone: "#fff", rowBg: "transparent" },
  { tag: "◆ YOU", text: "you approve one more pass · reject two off-thesis suggestions", anim: "sgL10", tone: "#e3b566", textTone: "#f4e3c4", rowBg: "rgba(227,181,102,.15)" },
  { tag: "↺ RETURN", text: "objection re-enters stage 01 · query scoped to 2026 baselines", anim: "sgL11", tone: "#e3b566", textTone: "#fff", rowBg: "transparent" },
  { tag: "GAP", text: "stronger baseline located · claim narrowed, thesis unchanged", anim: "sgL12", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "RERUN", text: "arm 4 added · 5 seeds · 2.1 h on background workers", anim: "sgL13", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "DRAFT", text: "Table 2 replaced · claim + abstract rewritten", anim: "sgL14", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "REVIEW", text: "objections resolved · 4/4 agents above the venue bar", anim: "sgL15", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
  { tag: "VERDICT", text: "hypothesis holds · submission-ready in 2 days, not 5 months", anim: "sgL16", tone: "var(--a4)", textTone: "#fff", rowBg: "transparent" },
];

// The Loop tier as originally sold, including the experiment-agent line the
// public page no longer lists.
export const VISION_LOOP_TIER = {
  tier: "Loop",
  badge: "in build",
  price: "$50+",
  per: "/ month",
  items: [
    "One prompt → verdict, autonomous passes",
    "Experiment agent runs the experiments",
    "Human checkpoints you configure",
    "Priced against the researcher months it saves",
  ],
};

export const VISION_MODES: Mode[] = [
  { n: "01", name: "Research agent, live", desc: "Ask in plain English. Hundreds of papers indexed and synthesised into methodology / results / gaps tables.", bg: "#fff", border: "rgba(20,23,26,.10)", chipBg: "var(--a3)", chipColor: "var(--a1)" },
  { n: "02", name: "Writing agent, live", desc: "Real-time collaborative LaTeX, agent edits you can rewind turn by turn, citations that resolve to real papers.", bg: "#fff", border: "rgba(20,23,26,.10)", chipBg: "var(--a3)", chipColor: "var(--a1)" },
  { n: "03", name: "Review agents, live", desc: "Venue-calibrated review by specialist agents, with the objections that actually get papers rejected there.", bg: "#fff", border: "rgba(20,23,26,.10)", chipBg: "var(--a3)", chipColor: "var(--a1)" },
  { n: "04", name: "Experiment agent, in build", desc: "Runs the experiment it designed, on background workers, and brings the numbers back into the draft.", bg: "#fdf8ef", border: "rgba(166,112,26,.32)", chipBg: "#f6ead4", chipColor: "#a6701a" },
];
