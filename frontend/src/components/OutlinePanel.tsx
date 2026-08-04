"use client";

import { useEditorStore } from "@/store/editorStore";

interface OutlineEntry {
  level: 1 | 2 | 3;
  title: string;
  line: number;
}

const LEVEL_COLORS = ["var(--ink)", "var(--ink-2)", "var(--ink-3)"];

const UNTITLED_FRAME = "(untitled frame)";

export default function OutlinePanel() {
  const { latexContent, currentProjectKind } = useEditorStore();

  const entries: OutlineEntry[] = [];
  const lines = latexContent.split("\n");
  // Index into `entries` of a frame that opened without a title, waiting for a
  // \frametitle on a later line to name it.
  let pendingFrame: number | null = null;
  let frameCount = 0;
  lines.forEach((line, i) => {
    const s = line.match(/^\\section\*?\{(.+?)\}/);
    const ss = line.match(/^\\subsection\*?\{(.+?)\}/);
    const sss = line.match(/^\\subsubsection\*?\{(.+?)\}/);
    // \begin{frame}[opts]{Title} — options and title both optional. Mirrors
    // latex_parser._FRAME_BEGIN_RE on the backend so the panel and the outline
    // the agent reads agree on what a slide is.
    const f = line.match(/^\\begin\{frame\}(?:\[[^\]]*\])*\s*(?:\{(.+)\})?\s*$/);
    const ft = line.match(/^\\frametitle\{(.+)\}\s*$/);
    const shortF = line.match(/^\\frame\{(.+)\}\s*$/);

    if (s) { entries.push({ level: 1, title: s[1], line: i + 1 }); pendingFrame = null; }
    else if (ss) { entries.push({ level: 2, title: ss[1], line: i + 1 }); pendingFrame = null; }
    else if (sss) { entries.push({ level: 3, title: sss[1], line: i + 1 }); pendingFrame = null; }
    else if (f) {
      const title = (f[1] || "").trim();
      entries.push({ level: 2, title: title || UNTITLED_FRAME, line: i + 1 });
      pendingFrame = title ? null : entries.length - 1;
      frameCount++;
    } else if (ft && pendingFrame !== null) {
      entries[pendingFrame].title = ft[1].trim();
      pendingFrame = null;
    } else if (shortF) {
      // \frame{\titlepage} and friends open and close on one line.
      entries.push({
        level: 2,
        title: shortF[1].includes("\\titlepage") ? "Title page" : shortF[1].trim(),
        line: i + 1,
      });
      frameCount++;
    }
  });

  const isDeck = currentProjectKind === "ppt" || frameCount > 0;

  return (
    <>
      <div style={{ padding: "12px 12px 8px" }}>
        <div
          style={{
            fontSize: 11,
            color: "var(--ink-3)",
            fontFamily: "var(--font-mono)",
            letterSpacing: ".08em",
            textTransform: "uppercase",
          }}
        >
          Outline
        </div>
        <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 2, fontFamily: "var(--font-mono)" }}>
          main.tex · {isDeck ? `${frameCount} slide${frameCount === 1 ? "" : "s"}` : `${entries.length} entries`}
        </div>
      </div>

      <div style={{ flex: 1, overflowY: "auto", padding: "4px 6px", borderTop: "1px solid var(--rule)" }}>
        {entries.length === 0 && (
          <div style={{ padding: "28px 12px", textAlign: "center", color: "var(--ink-4)", fontSize: 12 }}>
            {isDeck ? "No slides found" : "No sections found"}
          </div>
        )}
        {entries.map((e, i) => (
          <div
            key={i}
            className="tree-row"
            style={{ paddingLeft: 8 + (e.level - 1) * 14 }}
          >
            <span
              style={{
                width: 5,
                height: 5,
                borderRadius: "50%",
                background: LEVEL_COLORS[e.level - 1],
                flexShrink: 0,
                display: "inline-block",
              }}
            />
            <span
              style={{
                flex: 1,
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
                fontSize: 12.5,
              }}
            >
              {e.title}
            </span>
            <span
              style={{
                fontSize: 10,
                color: "var(--ink-4)",
                fontFamily: "var(--font-mono)",
                flexShrink: 0,
              }}
            >
              {e.line}
            </span>
          </div>
        ))}
      </div>
    </>
  );
}
