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
  expect(screen.getByText("Wait, let me re-read.").closest("[inert]")).not.toBeNull();
  fireEvent.click(screen.getByText("Thinking"));
  expect(screen.getByText("Wait, let me re-read.").closest("[inert]")).toBeNull();
});

it("shows the compiled picture and no other data URL", () => {
  show(`![Compiled](preview:0) ![x](javascript:alert(1)) ![y](preview:7)`, { previews: [PIXEL] });
  expect(screen.getAllByRole("img").map((i) => i.getAttribute("src"))).toEqual([PIXEL]);
});

const maths = (content: string) => {
  const { container } = show(content);
  expect(container.innerHTML).not.toContain("katex-error");
  return [...container.querySelectorAll("annotation")].map((a) => a.textContent);
};

it.each([
  ["money", "from $10 to $11 costs $5 per worker, or $1,200", []],
  ["money beside maths", "It costs $5 while $x^2$ grows by $3.", ["x^2"]],
  ["percent and Greek", "a rate $\\alpha_i = 5\\%$ and \\(f(x)\\)", ["\\alpha_i = 5\\%", "f(x)"]],
  ["chemistry", "gives $\\ce{2 H2 + O2 -> 2 H2O}$", ["\\ce{2 H2 + O2 -> 2 H2O}"]],
  ["a matrix on one line", "$$\\begin{pmatrix} a & b \\\\ c & \\textbf{d} \\end{pmatrix}$$", ["\\begin{pmatrix} a & b \\\\ c & \\textbf{d} \\end{pmatrix}"]],
  ["cases", "\\[ f = \\begin{cases} 1 & x>0 \\\\ 0 & x \\le 0 \\end{cases} \\]", ["f = \\begin{cases} 1 & x>0 \\\\ 0 & x \\le 0 \\end{cases}"]],
  ["aligned equations", "\\begin{align*}\na &= b \\\\\nc &= d\n\\end{align*}", ["\\begin{aligned}\na &= b \\\\\nc &= d\n\\end{aligned}"]],
  ["Chinese", "公式 $x^2$ 表示损失", ["x^2"]],
])("shows %s", (_name, content, expected) => {
  expect(maths(content as string)).toEqual(expected);
});

it("keeps the text around money", () => {
  const { container } = show("Raising it from $10 to $11 costs $5.");
  expect(container.textContent).toContain("Raising it from $10 to $11 costs $5.");
});
