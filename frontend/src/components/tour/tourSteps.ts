// Step definitions for the first-run product tour. Anchors reference data-tour-id
// attributes set on dashboard elements; null means a centered welcome card with
// no DOM target.

export type TourPlacement = "bottom" | "top" | "right" | "left";

export interface TourStep {
  id: string;
  anchor: string | null;
  title: string;
  body: string;          // plain text with **markdown-style bold** spans
  placement?: TourPlacement;
}

export const TOUR_STEPS: TourStep[] = [
  {
    id: "welcome",
    anchor: null,
    title: "Quick tour?",
    body:
      "ScholarSK has three modes: Research, Writing, Review. " +
      "~60 seconds to see how they fit together.",
  },
  {
    id: "research",
    anchor: "research-tab",
    title: "1 · Research",
    body:
      "Find papers (Semantic Scholar), curate a collection, ask questions of PDFs. " +
      "Everything you add here becomes a citation source later.",
    placement: "bottom",
  },
  {
    id: "writing",
    anchor: "writing-tab",
    title: "2 · Writing",
    body:
      "Draft your paper in LaTeX with the AI assistant. Two ways to cite: " +
      "type **@scholar** in the chat to search the entire web, or " +
      "**/research/<project>** to cite from your curated collection.",
    placement: "bottom",
  },
  {
    id: "review",
    anchor: "review-tab",
    title: "3 · Review",
    body:
      "Get a structured critique from specialist agents — novelty, soundness, rigor, clarity.",
    placement: "bottom",
  },
  {
    id: "cta",
    anchor: "new-project-cta",
    title: "Start here",
    body: "Pick a mode above, then click **New project**.",
    placement: "bottom",
  },
  {
    id: "tutorial",
    anchor: "tutorial-button",
    title: "Want the full walkthrough?",
    body: "Click **Tutorial** any time for a 35-minute video covering every feature across all three modes.",
    placement: "bottom",
  },
  {
    id: "docs",
    anchor: "docs-button",
    title: "Prefer to read?",
    body: "**Docs** has a written reference for everything. That's it — happy writing.",
    placement: "bottom",
  },
];
