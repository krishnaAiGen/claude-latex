import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import ThinkingBlock from "@/components/ThinkingBlock";

afterEach(cleanup);

it("shows a few lines while live, one line when done, and more when opened", () => {
  const { rerender } = render(<ThinkingBlock text="Let me re-read." live />);
  expect(screen.getByText("Let me re-read.").style.maxHeight).toBe("88px");
  rerender(<ThinkingBlock text="Let me re-read." label="Thought for 4s" />);
  const fold = screen.getByText("Let me re-read.").closest("[inert]");
  expect(fold).not.toBeNull(); // folded away: not readable, not focusable
  fireEvent.click(screen.getByText("Thought for 4s"));
  expect(screen.getByText("Let me re-read.").style.maxHeight).toBe("320px");
  expect(fold!.hasAttribute("inert")).toBe(false);
});
