"use client";

import { useEditorStore } from "@/store/editorStore";

type ThemeName = "light" | "obsidian" | "parchment" | "slate" | "dusk";

const THEMES: { id: ThemeName; name: string; meta: string; bg: string; surface: string; ink: string; accent: string; accent2: string }[] = [
  { id: "light", name: "Mist", meta: "default · forest", bg: "#eef2f6", surface: "#f7fafd", ink: "#0f1722", accent: "oklch(52% 0.14 150)", accent2: "oklch(68% 0.14 180)" },
  { id: "obsidian", name: "Obsidian", meta: "low-light", bg: "#12110f", surface: "#1a1815", ink: "#f3ece0", accent: "oklch(68% 0.14 150)", accent2: "oklch(75% 0.12 180)" },
  { id: "parchment", name: "Parchment", meta: "warm cream", bg: "#e8e1d4", surface: "#faf5ec", ink: "#1c1710", accent: "oklch(55% 0.14 65)", accent2: "oklch(60% 0.13 40)" },
  { id: "slate", name: "Slate", meta: "cool violet", bg: "#eeecf5", surface: "#f8f7fc", ink: "#1a1628", accent: "oklch(50% 0.18 280)", accent2: "oklch(62% 0.16 220)" },
  { id: "dusk", name: "Dusk", meta: "navy + coral", bg: "#0d0f1c", surface: "#141728", ink: "#eef0ff", accent: "oklch(68% 0.18 22)", accent2: "oklch(72% 0.14 195)" },
];

export default function ThemeShowcase() {
  const theme = useEditorStore((s) => s.theme);
  const setTheme = useEditorStore((s) => s.setTheme);

  return (
    <section
      id="themes"
      style={{
        padding: "80px 64px",
        background: "var(--bg)",
        borderTop: "1px solid var(--rule)",
      }}
    >
      <div style={{ maxWidth: 1240, margin: "0 auto" }}>
        <div style={{ maxWidth: 680, marginBottom: 36 }}>
          <div className="rule-label" style={{ marginBottom: 18 }}>
            <span>dark theme · five moods</span>
          </div>
          <h2
            style={{
              fontFamily: "var(--font-serif)",
              fontSize: "clamp(32px, 4vw, 52px)",
              lineHeight: 1.1,
              letterSpacing: "-0.02em",
              margin: "0 0 14px",
              fontWeight: 400,
              color: "var(--ink)",
            }}
          >
            One workspace, <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>five moods.</em>
          </h2>
          <p style={{ color: "var(--ink-3)", fontSize: 15, lineHeight: 1.6, margin: 0, maxWidth: 540 }}>
            Mist by day, Obsidian at night. Pick the theme that suits your eyes — your choice persists across the editor, dashboard, and review pages.
          </p>
        </div>

        <div
          className="theme-tiles-grid"
          style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 14 }}
        >
          {THEMES.map((t) => {
            const active = theme === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setTheme(t.id)}
                className={`theme-tile${active ? " active" : ""}`}
                style={{ background: t.bg, color: t.ink, textAlign: "left" }}
                aria-pressed={active}
              >
                <div className="tt-preview" style={{ background: t.surface, color: t.ink }}>
                  <div className="tt-stripe" style={{ background: t.accent }} />
                  <div className="tt-stripe" style={{ background: t.accent2 }} />
                  <div className="tt-stripe" style={{ background: t.ink, opacity: 0.18 }} />
                </div>
                <div>
                  <div className="tt-name" style={{ color: t.ink }}>{t.name}</div>
                  <div className="tt-meta" style={{ color: t.ink, opacity: 0.55 }}>{t.meta}</div>
                </div>
                {active && (
                  <div
                    style={{
                      position: "absolute",
                      top: 10,
                      right: 10,
                      width: 22,
                      height: 22,
                      borderRadius: 999,
                      background: "var(--accent)",
                      color: "#fff",
                      display: "grid",
                      placeItems: "center",
                      fontSize: 12,
                      fontWeight: 700,
                    }}
                  >
                    ✓
                  </div>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );
}
