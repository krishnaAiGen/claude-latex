import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

vi.mock("@/components/FeedbackButtons", () => ({ default: () => null }));

import ChatMessage from "@/components/ChatMessage";
import { preprocessLatex } from "@/lib/preprocessLatex";

const TEX = [
  "\\begin{equation}\\label{eq:a}", "  \\textbf{x} = 1 \\\\", "\\end{equation}", "See \\ref{eq:a} and \\cite{b}.",
].join("\n");
const PIXEL = "data:image/png;base64,iVBORw0KGgo=";
const show = (content: string, extra = {}) =>
  render(<ChatMessage message={{ id: "1", role: "assistant", content, timestamp: new Date(), ...extra }} />);

it("copies TeX exactly as written", () => {
  const writeText = vi.fn();
  Object.assign(navigator, { clipboard: { writeText } });
  show(`Paste this:\n\n\`\`\`latex\n${TEX}\n\`\`\`\n`);
  fireEvent.click(screen.getByText("Copy TeX"));
  expect(writeText).toHaveBeenCalledWith(TEX);
});

it("still converts TeX outside code, and leaves inline and unclosed code alone", () => {
  expect(preprocessLatex("\\textbf{a} `\\ref{x}` \\ref{y}")).toBe("**a** `\\ref{x}` (y)");
  expect(preprocessLatex("hi\n```latex\n\\label{z}")).toBe("hi\n```latex\n\\label{z}");
});

it("keeps thinking closed until it is opened", () => {
  show("The answer.", { reasoning: "Wait, let me re-read." });
  expect(screen.queryByText("Wait, let me re-read.")).toBeNull();
  fireEvent.click(screen.getByText("Thinking"));
  expect(screen.getByText("Wait, let me re-read.")).toBeTruthy();
});

it("shows the compiled picture and no other data URL", () => {
  show(`![Compiled](preview:0) ![x](javascript:alert(1)) ![y](preview:7)`, { previews: [PIXEL] });
  expect(screen.getAllByRole("img").map((i) => i.getAttribute("src"))).toEqual([PIXEL]);
});
