import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const decide = vi.hoisted(() => vi.fn());
vi.mock("@/lib/features", async (o) => ({ ...(await o<object>()), CHAT_SSE: true }));
vi.mock("@/hooks/useChatStream", () => ({ decideChatSSE: decide }));
vi.mock("@/hooks/useWebSocket", () => ({ sendEditDecision: vi.fn() }));
vi.mock("@/hooks/useEntitlements", () => ({ useEntitlements: () => ({ canEditText: true, effectiveRole: "owner" }) }));

import UnifiedReviewBanner from "@/components/UnifiedReviewBanner";
import { reviewFromEvent, textBefore } from "@/lib/editReview";
import { useEditorStore } from "@/store/editorStore";

const show = (event: Record<string, unknown>) => {
  useEditorStore.setState({
    currentProjectId: "p", autoAcceptEdits: false,
    unifiedReview: reviewFromEvent({ edit_id: "e", tool: "edit_file", file_path: "main.tex", ...event }),
  });
  render(<UnifiedReviewBanner />);
};

beforeEach(() => decide.mockClear());

it("answers a question with the chosen option, once", () => {
  show({ tool: "ask_user", question: "Which venue?", options: ["ACL", "NeurIPS"] });
  fireEvent.click(screen.getByText("ACL"));
  fireEvent.click(screen.getByText("NeurIPS"));
  expect(decide.mock.calls).toEqual([["p", "e", "accept", "ACL"]]);
});

it("answers a question with typed text", () => {
  show({ tool: "ask_user", question: "Which venue?", options: ["ACL", "NeurIPS"] });
  fireEvent.change(screen.getByLabelText("Your own answer"), { target: { value: " EMNLP " } });
  fireEvent.click(screen.getByText("Send"));
  expect(decide).toHaveBeenCalledWith("p", "e", "accept", "EMNLP");
});

it("sends the reason with a rejection", () => {
  show({ note: "Drawn by an AI image model." });
  expect(screen.getByText("Drawn by an AI image model.")).toBeTruthy();
  fireEvent.click(screen.getByText("Reject"));
  expect(decide).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("What should change"), { target: { value: "thicker arrows" } });
  fireEvent.click(screen.getByText("Reject and revise"));
  expect(decide).toHaveBeenCalledWith("p", "e", "reject", "thicker arrows");
});

it("records every file a multi-file change touches, and nothing for a new picture", () => {
  const files = { "a.tex": "A", "b.tex": "B" };
  expect(textBefore(reviewFromEvent({ tool: "rename_symbol", file_path: "a.tex", files }))).toEqual(files);
  expect(textBefore(reviewFromEvent({ tool: "run_python", file_path: "f.pdf" }))).toEqual({});
});
