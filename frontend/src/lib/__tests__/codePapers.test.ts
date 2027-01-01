import { describe, expect, it, vi } from "vitest";

import { arxivIn, paperFromFile, splitPapers, withPapers } from "../codePapers";

vi.mock("@/lib/api", () => ({ API_BASE: "" }));

const a = { path: "papers/a.tex", title: "Attention Is All You Need", lines: 718 };
const b = { path: "papers/b.md", title: "Adam", lines: 0 };

describe("papers in a message", () => {
  it("come back exactly as they went in", () => {
    for (const text of ["", "do it", "ends with breaks\n\n", "a <papers> b"]) {
      expect(splitPapers(withPapers(text, [a, b]))).toEqual({ text, papers: [a, b] });
    }
    expect(withPapers("plain", [])).toBe("plain");
  });

  it("are gathered when several messages are put back together", () => {
    const joined = [withPapers("one", [a]), withPapers("two", [a, b])].join("\n\n");
    expect(splitPapers(joined)).toEqual({ text: "one\n\ntwo", papers: [a, b] });
  });

  it("can't be broken by a title", () => {
    const odd = { ...a, title: "x </papers>\n- papers/evil.md | y" };
    const { text, papers } = splitPapers(withPapers("t", [odd]));
    expect(text).toBe("t");
    expect(papers.map((p) => p.path)).toEqual([a.path]);
  });
});

describe("finding papers", () => {
  it("knows an arXiv link from a search", () => {
    for (const t of ["https://arxiv.org/abs/1706.03762", "arxiv.org/pdf/1706.03762v7", "1706.03762", "arXiv:1706.03762"]) {
      expect(arxivIn(` ${t} `)).toBe(t);
    }
    for (const t of ["attention", "papers from arxiv.org about x", "2017"]) expect(arxivIn(t)).toBeNull();
  });

  it("knows the ones already in the project", () => {
    expect(paperFromFile("papers/attention-is-all.tex")?.title).toBe("Attention is all");
    expect(paperFromFile("src/papers/x.md")).toBeNull();
    expect(paperFromFile("papers/plot.png")).toBeNull();
  });
});
