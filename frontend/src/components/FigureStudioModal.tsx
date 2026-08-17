"use client";

import { useState } from "react";
import { X, Sparkles, Loader2, Download, RefreshCw, ImageIcon, Wand2 } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { editorViewRef } from "@/hooks/useDocument";
import { generateFigure, uploadFile, type FigureGenerateBody } from "@/lib/api";

// Keys MUST match STYLE_PRESETS in backend app/services/figure_gen.py.
const STYLES: [string, string][] = [
  ["architecture", "Architecture"],
  ["flowchart", "Flowchart"],
  ["pipeline", "Pipeline"],
  ["concept_map", "Concept map"],
  ["schematic", "Schematic"],
  ["graphical_abstract", "Graphical abstract"],
];

type Scope = "paper" | "selection" | "section" | "freeform";

const SCOPES: [Scope, string][] = [
  ["paper", "Whole paper"],
  ["selection", "Current selection"],
  ["section", "A section"],
  ["freeform", "Freeform prompt"],
];

// ~39 credits/image + a small planner call. Shown so the cost isn't a surprise.
const CREDITS_HINT = "~40 credits per figure";

function base64ToFile(b64: string, filename: string): File {
  const bytes = atob(b64);
  const arr = new Uint8Array(bytes.length);
  for (let i = 0; i < bytes.length; i++) arr[i] = bytes.charCodeAt(i);
  return new File([arr], filename, { type: "image/png" });
}

// Insert the figure block at a sensible spot. The cursor is usually at position 0
// (the user was in this modal, not the editor), which would drop the figure ABOVE
// \documentclass — invalid LaTeX. So: never insert into the preamble; if the cursor
// isn't in the body, place it just before \end{document}. Insert on whole-line
// boundaries with a single blank line of separation (no stacked blanks).
function insertFigureLatex(code: string): boolean {
  const view = editorViewRef.current;
  if (!view) return false;
  const doc = view.state.doc;
  const text = doc.toString();
  const beginIdx = text.indexOf("\\begin{document}");
  const endIdx = text.lastIndexOf("\\end{document}");
  const bodyStart = beginIdx >= 0 ? beginIdx + "\\begin{document}".length : 0;

  let pos = view.state.selection.main.head;
  if (pos < bodyStart) pos = endIdx >= 0 ? endIdx : doc.length; // in preamble → before \end{document}
  else if (endIdx >= 0 && pos > endIdx) pos = endIdx;           // past the body → before \end{document}

  const at = doc.lineAt(pos).from;
  const lead = at > 0 ? "\n" : "";
  view.dispatch({ changes: { from: at, insert: `${lead}${code}\n\n` } });
  view.focus();
  return true;
}

interface Props {
  onClose: () => void;
}

export default function FigureStudioModal({ onClose }: Props) {
  const { currentProjectId, figureSeed, selectedText } = useEditorStore();

  const seededSelection = figureSeed?.selectionText || selectedText || "";
  const [scope, setScope] = useState<Scope>(figureSeed?.scope === "selection" ? "selection" : "paper");
  const [style, setStyle] = useState("architecture");
  const [prompt, setPrompt] = useState("");
  const [sectionName, setSectionName] = useState(figureSeed?.sectionName || "");
  const [instruction, setInstruction] = useState("");

  const [imageB64, setImageB64] = useState<string | null>(null);
  const [figureId, setFigureId] = useState<string>("");
  const [history, setHistory] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [inserting, setInserting] = useState(false);

  const selectionMissing = scope === "selection" && !seededSelection.trim();
  const freeformMissing = scope === "freeform" && !prompt.trim();
  const canGenerate = !!currentProjectId && !busy && !selectionMissing && !freeformMissing;

  async function runGenerate(refine: boolean) {
    if (!currentProjectId) return;
    setBusy(true);
    setError(null);
    setStep(scope === "freeform" ? "Generating image…" : "Planning the diagram…");
    try {
      const body: FigureGenerateBody = { scope, style, prompt };
      if (scope === "selection") body.selection_text = seededSelection;
      if (scope === "section") body.section_name = sectionName;
      if (refine && imageB64) {
        body.prev_image_base64 = imageB64;
        body.instruction = instruction;
      }
      // Flip the label to the second phase after a beat. Harmless if the request
      // already resolved — `step` is only shown while `busy`, which finally clears.
      if (scope !== "freeform") setTimeout(() => setStep("Generating image…"), 600);
      const res = await generateFigure(currentProjectId, body);
      if (imageB64) setHistory((h) => [imageB64, ...h].slice(0, 6));
      setImageB64(res.image_base64);
      setFigureId(res.figure_id);
      setInstruction("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Generation failed");
    } finally {
      setBusy(false);
      setStep("");
    }
  }

  function download() {
    if (!imageB64) return;
    const url = URL.createObjectURL(base64ToFile(imageB64, `figure-${figureId}.png`));
    const a = document.createElement("a");
    a.href = url;
    a.download = `figure-${figureId}.png`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function insertIntoPaper() {
    if (!imageB64 || !currentProjectId) return;
    setInserting(true);
    try {
      const file = base64ToFile(imageB64, `gen_${figureId}.png`);
      const path = await uploadFile(currentProjectId, file, "figures");
      const code =
        `\\begin{figure}[h]\n` +
        `  \\centering\n` +
        `  \\includegraphics[width=\\linewidth]{${path}}\n` +
        `  \\caption{}\n` +
        `  \\label{fig:${figureId}}\n` +
        `\\end{figure}`;
      // Smart placement (never in the preamble). Falls back to the generic insert
      // event only when the editor view isn't mounted (e.g. a media file is open).
      if (!insertFigureLatex(code)) {
        window.dispatchEvent(new CustomEvent("insert-latex-from-chat", { detail: { code } }));
      }
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not insert figure");
    } finally {
      setInserting(false);
    }
  }

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed",
        inset: 0,
        background: "color-mix(in oklab, var(--ink) 45%, transparent)",
        backdropFilter: "blur(4px)",
        zIndex: 100,
        display: "grid",
        placeItems: "center",
        padding: 20,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        style={{
          width: "min(900px, 100%)",
          maxHeight: "90vh",
          display: "flex",
          flexDirection: "column",
          animation: "rise .28s var(--spring)",
          padding: 0,
          overflow: "hidden",
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: "18px 20px 14px",
            borderBottom: "1px solid var(--rule)",
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, letterSpacing: "-0.01em", display: "flex", alignItems: "center", gap: 8 }}>
              <Sparkles size={18} style={{ color: "var(--accent)" }} /> Figure Studio
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3 }}>
              AI diagrams for your paper · generate, refine, and insert
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {/* Body: two columns */}
        <div style={{ display: "flex", flex: 1, minHeight: 0 }}>
          {/* Controls */}
          <div style={{ width: 320, flexShrink: 0, borderRight: "1px solid var(--rule)", overflow: "auto", padding: "16px 18px" }}>
            <Label>Source</Label>
            <div style={{ display: "flex", flexDirection: "column", gap: 4, marginBottom: 14 }}>
              {SCOPES.map(([v, l]) => (
                <label key={v} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, color: "var(--ink-2)", cursor: "pointer" }}>
                  <input type="radio" name="fig-scope" checked={scope === v} onChange={() => setScope(v)} />
                  {l}
                </label>
              ))}
            </div>

            {scope === "section" && (
              <input
                className="input"
                placeholder="Section name (e.g. Method)"
                value={sectionName}
                onChange={(e) => setSectionName(e.target.value)}
                style={{ marginBottom: 14, fontSize: 13 }}
              />
            )}
            {scope === "selection" && (
              <div style={{ fontSize: 11, color: selectionMissing ? "var(--warn)" : "var(--ink-3)", fontFamily: "var(--font-mono)", marginBottom: 14, lineHeight: 1.5 }}>
                {selectionMissing
                  ? "No text selected — highlight part of your paper first."
                  : `From selection · ${seededSelection.length} chars`}
              </div>
            )}

            <Label>Style</Label>
            <select
              value={style}
              onChange={(e) => setStyle(e.target.value)}
              style={{ width: "100%", padding: "9px 11px", borderRadius: 10, border: "1px solid var(--rule)", background: "var(--bg)", color: "var(--ink)", font: "500 13px var(--font-ui)", cursor: "pointer", marginBottom: 14 }}
            >
              {STYLES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>

            <Label>{scope === "freeform" ? "Describe the figure" : "Notes (optional)"}</Label>
            <textarea
              className="input"
              placeholder={scope === "freeform" ? "e.g. a 3-stage encoder–decoder training pipeline" : "Anything to emphasize or include…"}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={4}
              style={{ resize: "vertical", fontSize: 13, marginBottom: 14 }}
            />

            <button className="btn accent" onClick={() => runGenerate(false)} disabled={!canGenerate} style={{ width: "100%", justifyContent: "center", gap: 6 }}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />}
              {imageB64 ? "Regenerate" : "Generate"}
            </button>
            {error && (
              <div style={{ marginTop: 10, fontSize: 11, color: "var(--err)", fontFamily: "var(--font-mono)", lineHeight: 1.5 }}>{error}</div>
            )}
          </div>

          {/* Preview */}
          <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", padding: "16px 18px", overflow: "auto" }}>
            <div
              style={{
                flex: 1,
                minHeight: 260,
                borderRadius: 12,
                border: "1px dashed var(--rule)",
                background: "var(--bg-2)",
                display: "grid",
                placeItems: "center",
                overflow: "hidden",
                padding: 12,
              }}
            >
              {busy ? (
                <div style={{ textAlign: "center", color: "var(--ink-3)" }}>
                  <Loader2 size={26} className="animate-spin" style={{ color: "var(--accent)" }} />
                  <div style={{ fontSize: 12, marginTop: 10, fontFamily: "var(--font-mono)" }}>{step}</div>
                </div>
              ) : imageB64 ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={`data:image/png;base64,${imageB64}`} alt="Generated figure" style={{ maxWidth: "100%", maxHeight: "48vh", objectFit: "contain" }} />
              ) : (
                <div style={{ textAlign: "center", color: "var(--ink-4)" }}>
                  <ImageIcon size={30} />
                  <div style={{ fontSize: 12, marginTop: 8 }}>Your figure will appear here</div>
                </div>
              )}
            </div>

            {imageB64 && !busy && (
              <>
                <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
                  <button className="btn sm" onClick={() => runGenerate(false)} style={{ gap: 5 }}>
                    <RefreshCw size={12} /> Regenerate
                  </button>
                  <button className="btn sm" onClick={download} style={{ gap: 5 }}>
                    <Download size={12} /> Download
                  </button>
                </div>
                {/* Refine */}
                <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                  <input
                    className="input"
                    placeholder="Refine: e.g. make the arrows blue, add a legend…"
                    value={instruction}
                    onChange={(e) => setInstruction(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && instruction.trim() && runGenerate(true)}
                    style={{ flex: 1, fontSize: 13 }}
                  />
                  <button className="btn sm accent" onClick={() => runGenerate(true)} disabled={!instruction.trim()} style={{ gap: 5 }}>
                    <Wand2 size={12} /> Refine
                  </button>
                </div>
                {/* History */}
                {history.length > 0 && (
                  <div style={{ display: "flex", gap: 6, marginTop: 12, flexWrap: "wrap" }}>
                    {history.map((h, i) => (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        key={i}
                        src={`data:image/png;base64,${h}`}
                        alt={`Previous ${i + 1}`}
                        onClick={() => { setHistory((cur) => [imageB64!, ...cur.filter((x) => x !== h)].slice(0, 6)); setImageB64(h); }}
                        style={{ width: 48, height: 48, objectFit: "cover", borderRadius: 6, border: "1px solid var(--rule)", cursor: "pointer" }}
                      />
                    ))}
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        {/* Footer */}
        <div style={{ padding: "12px 20px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", alignItems: "center", gap: 10 }}>
          <span style={{ fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{CREDITS_HINT}</span>
          <div style={{ flex: 1 }} />
          <button className="btn accent" onClick={insertIntoPaper} disabled={!imageB64 || inserting} style={{ gap: 6 }}>
            {inserting ? <Loader2 size={13} className="animate-spin" /> : <ImageIcon size={14} />}
            Insert into paper
          </button>
        </div>
      </div>
    </div>
  );
}

function Label({ children }: { children: React.ReactNode }) {
  return (
    <div
      style={{
        fontSize: 11,
        color: "var(--ink-3)",
        fontFamily: "var(--font-mono)",
        letterSpacing: ".08em",
        textTransform: "uppercase",
        marginBottom: 8,
      }}
    >
      {children}
    </div>
  );
}
