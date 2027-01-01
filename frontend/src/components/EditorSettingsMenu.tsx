"use client";

import { useEffect, useRef, useState } from "react";
import { Settings, Settings2, Sparkles, ChevronRight } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import type { ParaphraserParams } from "@/store/editorStore";

// A toggle switch styled with the app's CSS variables.
function Toggle({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label?: string }) {
  return (
    <button
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={() => onChange(!on)}
      style={{
        width: 34,
        height: 19,
        borderRadius: 999,
        border: "none",
        padding: 2,
        cursor: "pointer",
        background: on ? "var(--accent)" : "color-mix(in oklab, var(--ink) 22%, transparent)",
        display: "inline-flex",
        alignItems: "center",
        justifyContent: on ? "flex-end" : "flex-start",
        transition: "background .15s",
        flexShrink: 0,
      }}
    >
      <span style={{ width: 15, height: 15, borderRadius: "50%", background: "#fff", display: "block" }} />
    </button>
  );
}

const INTENSITIES: ParaphraserParams["intensity"][] = ["light", "moderate", "heavy"];
const REGISTERS = ["academic", "formal", "neutral", "plain"];
const READING_LEVELS = ["undergraduate", "graduate", "expert", "general"];

const labelStyle: React.CSSProperties = {
  fontSize: 11,
  color: "var(--ink-3)",
  textTransform: "uppercase",
  letterSpacing: ".06em",
  fontFamily: "var(--font-ui)",
};

const selectStyle: React.CSSProperties = {
  fontSize: 12,
  padding: "4px 6px",
  borderRadius: 8,
  border: "1px solid var(--rule)",
  background: "var(--paper)",
  color: "var(--ink)",
  width: "100%",
};

/** Toolbar "Editor settings" gear. Currently houses the AI Paraphraser toggle + its
 *  parameters; built to grow (more editor settings later). */
export default function EditorSettingsMenu() {
  const { paraphraserEnabled, setParaphraserEnabled, paraphraserParams, setParaphraserParams,
    activeSkill, setShowSkillsModal, refreshActiveSkill } =
    useEditorStore();
  const [open, setOpen] = useState(false);
  const [paramsOpen, setParamsOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  // Load the account-wide active skill once so the label reflects a prior selection.
  useEffect(() => { refreshActiveSkill(); }, [refreshActiveSkill]);

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((v) => !v)}
        className="btn icon ghost sm"
        title="Editor settings"
        aria-label="Editor settings"
        style={{ color: "var(--ink-3)" }}
      >
        <Settings size={15} />
      </button>

      {open && (
        <div
          className="card absolute right-0 top-full mt-1 z-50 menu-pop from-right"
          style={{ width: 268, padding: 0, overflow: "hidden" }}
        >
          <div style={{ padding: "9px 12px", borderBottom: "1px solid var(--rule)" }}>
            <span style={{ ...labelStyle, fontSize: 10 }}>Editor settings</span>
          </div>

          {/* AI Paraphraser row */}
          <div style={{ padding: "10px 12px", display: "flex", alignItems: "center", gap: 8 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, color: "var(--ink)", fontWeight: 600 }}>AI Paraphraser</div>
              <div style={{ fontSize: 11, color: "var(--ink-4)" }}>
                Rephrase selections & polish AI-written text
              </div>
            </div>
            <button
              onClick={() => setParamsOpen((v) => !v)}
              className="btn icon ghost sm"
              title="Paraphraser parameters"
              aria-label="Paraphraser parameters"
              style={{ color: paramsOpen ? "var(--accent)" : "var(--ink-3)" }}
            >
              <Settings2 size={14} />
            </button>
            <Toggle on={paraphraserEnabled} onChange={setParaphraserEnabled} label="Enable AI Paraphraser" />
          </div>

          {/* Parameters sub-panel */}
          {paramsOpen && (
            <div
              style={{
                padding: "10px 12px 12px",
                borderTop: "1px solid var(--rule)",
                background: "var(--bg-2)",
                display: "flex",
                flexDirection: "column",
                gap: 10,
              }}
            >
              {/* Intensity — segmented control */}
              <div>
                <div style={{ ...labelStyle, marginBottom: 5 }}>Intensity</div>
                <div style={{ display: "flex", gap: 4 }}>
                  {INTENSITIES.map((it) => {
                    const active = paraphraserParams.intensity === it;
                    return (
                      <button
                        key={it}
                        onClick={() => setParaphraserParams({ intensity: it })}
                        className="btn sm"
                        style={{
                          flex: 1,
                          textTransform: "capitalize",
                          ...(active
                            ? { background: "var(--accent)", color: "#fff", borderColor: "var(--accent)" }
                            : {}),
                        }}
                      >
                        {it}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <div style={{ ...labelStyle, marginBottom: 5 }}>Register</div>
                <select
                  style={selectStyle}
                  value={paraphraserParams.register}
                  onChange={(e) => setParaphraserParams({ register: e.target.value })}
                >
                  {REGISTERS.map((r) => (
                    <option key={r} value={r}>{r}</option>
                  ))}
                </select>
              </div>

              <div>
                <div style={{ ...labelStyle, marginBottom: 5 }}>Reading level</div>
                <select
                  style={selectStyle}
                  value={paraphraserParams.readingLevel}
                  onChange={(e) => setParaphraserParams({ readingLevel: e.target.value })}
                >
                  {READING_LEVELS.map((r) => (
                    <option key={r} value={r}>{r}</option>
                  ))}
                </select>
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{ flex: 1, fontSize: 12, color: "var(--ink-2)" }}>
                  Preserve technical terminology
                </span>
                <Toggle
                  on={paraphraserParams.preserveTerms}
                  onChange={(v) => setParaphraserParams({ preserveTerms: v })}
                  label="Preserve technical terminology"
                />
              </div>
            </div>
          )}

          {/* Skills row — opens the Skills modal. A selected skill adds constraints
              to how the AI writes/generates/searches (resolved server-side). */}
          <button
            onClick={() => { setShowSkillsModal(true); setOpen(false); }}
            style={{
              width: "100%", padding: "10px 12px", display: "flex", alignItems: "center", gap: 8,
              background: "transparent", border: "none", borderTop: "1px solid var(--rule)",
              cursor: "pointer", textAlign: "left",
            }}
          >
            <Sparkles size={14} style={{ color: "var(--accent)", flexShrink: 0 }} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, color: "var(--ink)", fontWeight: 600 }}>Skills</div>
              <div style={{ fontSize: 11, color: "var(--ink-4)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {activeSkill ? activeSkill.name : "None selected"}
              </div>
            </div>
            <ChevronRight size={14} style={{ color: "var(--ink-3)", flexShrink: 0 }} />
          </button>
        </div>
      )}
    </div>
  );
}
