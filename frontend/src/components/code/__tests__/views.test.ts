import { Blob as NodeBlob } from "node:buffer";

import { describe, expect, it, vi } from "vitest";

import { iconName } from "../FileIcon";
import { besides, isBinary, mimeOf, viewOf } from "../views";
import { isNumber, parseTable } from "../views/table";
import { bundlePage } from "../views/WebView";

vi.mock("@/lib/api", () => ({ API_BASE: "" }));

describe("tables", () => {
  it("read quotes, line breaks in quotes, and uneven rows", () => {
    expect(parseTable('a,b\r\n"x, ""y""","two\nlines"\r\n1\r\n\r\n,\n')).toEqual([
      ["a", "b"], ['x, "y"', "two\nlines"], ["1"], ["", ""],
    ]);
    expect(parseTable("\uFEFFa;b\n1,5;2")).toEqual([["a", "b"], ["1,5", "2"]]);
    expect(parseTable("a b\tc\n1\t2", true)).toEqual([["a b", "c"], ["1", "2"]]);
    expect(parseTable("")).toEqual([]);
    expect(parseTable('a\n"never closed')).toEqual([["a"], ["never closed"]]);
  });

  it("stay quick with many rows", () => {
    const start = performance.now();
    expect(parseTable("a,b,c\n" + '1,"two",3\n'.repeat(200_000))).toHaveLength(200_001);
    expect(performance.now() - start).toBeLessThan(3000);
  });

  it("know a number", () => {
    for (const n of ["1", "-2.5", "1,234", "3e-4", "12%", ".5"]) expect(isNumber(n)).toBe(true);
    for (const n of ["", "1a", "2024-01-02", "-"]) expect(isNumber(n)).toBe(false);
  });
});

describe("files", () => {
  it("are found from where they are mentioned, never outside the project", () => {
    expect(besides("docs/a.md", "img/p%20q.png?x#y")).toBe("docs/img/p q.png");
    expect(besides("docs/a.md", "../b.png")).toBe("b.png");
    expect(besides("docs/a.md", "/b.png")).toBe("b.png");
    for (const l of ["../../b.png", "https://x.y/z.png", "//x/y", "data:abc", "#top", ""]) expect(besides("docs/a.md", l)).toBeNull();
  });

  it("have a view and an icon", () => {
    expect(["a.PNG", "a.pdf", "a.csv", "a.ipynb", "a.md", "a.html", "a.py"].map(viewOf))
      .toEqual(["image", "pdf", "table", "notebook", "markdown", "web", null]);
    expect([isBinary("a.png"), isBinary("a.svg"), isBinary("a.csv")]).toEqual([true, false, false]);
    expect(mimeOf("x/y.svg")).toBe("image/svg+xml");
    expect(["a.py", "x/b.csv", "README.md", "Dockerfile", ".env.local", ".gitignore", "package.json", "a.weird", "noending"].map(iconName))
      .toEqual(["python", "table", "markdown", "docker", "settings", "git", "npm", "other", "other"]);
  });
});

it("a page gets its own styles and scripts put inside", async () => {
  const files: Record<string, string> = { "web/s.css": "body{color:red}", "web/a.js": "go()" };
  const html = await bundlePage(
    '<link rel="stylesheet" href="s.css"><link rel="stylesheet" href="https://x.y/z.css"><script src="a.js" defer></script><p>hi</p>',
    "web/index.html",
    async (path) => { if (!files[path]) throw new Error("not found"); return new NodeBlob([files[path]]) as unknown as Blob; /* jsdom's has no text() */ },
  );
  expect(html).toContain("body{color:red}");
  expect(html).toContain("https://x.y/z.css");
  expect(html).toMatch(/<script src="data:text\/javascript;base64,[^"]+" defer=""/);
});
