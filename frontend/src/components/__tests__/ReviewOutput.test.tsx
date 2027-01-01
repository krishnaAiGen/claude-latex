import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ReviewOutput from "@/components/review/ReviewOutput";
import { useEditorStore } from "@/store/editorStore";
import type { BenchmarkPaper, MetaRecommendation } from "@/lib/types";

vi.mock("@/lib/api", () => ({}));
afterEach(cleanup);

const meta: MetaRecommendation = {
  verdict: "major_revision", confidence: 0.8, overall: 2.1, summary: "Leakage decided it.",
  strengths: [], weaknesses: [], actionPlan: [],
};

it("shows a speed review's reviewers, and no comparison it never made", () => {
  useEditorStore.setState({
    reviewConfig: { venue: "PLOS ONE", topic: "t", mode: "speed" },
    reviewOutputTab: "benchmark", // left open by an earlier deep review
    reviewBenchmarkPapers: [],
    reviewMetaRecommendation: {
      ...meta, venue_expects: "Sound work.",
      reviewers: [{ id: "R1", role: "Domain expert", score: 2.5, confidence: 0.9, summary: "Known idea.", accept_because: "Useful.", reject_because: "Leakage.", questions: ["Why?"] }],
    },
  });
  render(<ReviewOutput />);
  expect(screen.getByText("Domain expert")).toBeTruthy();
  expect(screen.getByText("Leakage decided it.")).toBeTruthy();
  expect(screen.getByText(/Speed review/)).toBeTruthy();
  expect(screen.queryByText("Benchmark comparison")).toBeNull();
});

it("keeps the comparison for a deep review", () => {
  useEditorStore.setState({
    reviewConfig: { venue: "PLOS ONE", topic: "t", mode: "depth" }, reviewOutputTab: "meta", reviewMetaRecommendation: meta,
    reviewBenchmarkPapers: [{ id: "B1", title: "A", authors: "", venue: "", year: 2020, citations: 1, similarity: 1, tags: [] } as BenchmarkPaper],
  });
  render(<ReviewOutput />);
  expect(screen.getByText("Benchmark comparison")).toBeTruthy();
  expect(screen.queryByText("Reviewer reports")).toBeNull();
});
