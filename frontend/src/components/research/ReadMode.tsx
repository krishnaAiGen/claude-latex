"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { Panel, Group, Separator } from "react-resizable-panels";
import { ArrowLeft, Highlighter, ExternalLink, Upload, AlertTriangle, Download, Filter } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { fetchResearchPapers, fetchResearchNotes, saveResearchNotes } from "@/lib/api";
import ResearchChat from "./ResearchChat";
import type { ResearchPaperData } from "@/lib/types";

const HL_COLORS = [
  { id: "hl-y", color: "oklch(92% 0.16 95)", label: "Yellow" },
  { id: "hl-p", color: "oklch(89% 0.10 0)", label: "Pink" },
  { id: "hl-b", color: "oklch(90% 0.07 230)", label: "Blue" },
  { id: "hl-g", color: "oklch(91% 0.10 145)", label: "Green" },
];

interface Props {
  paperId: string | null;
  projectId: string;
  onBack: () => void;
  onSelectPaper: (id: string) => void;
}

export default function ReadMode({ paperId, projectId, onBack, onSelectPaper }: Props) {
  const { researchPapers, setResearchPapers } = useEditorStore();
  const [activeColor, setActiveColor] = useState("hl-y");
  const [notes, setNotes] = useState<{ id: string; color: string; subject: string; text: string; time: string }[]>([]);
  const [noteSubject, setNoteSubject] = useState("");
  const [noteText, setNoteText] = useState("");
  const notesLoadedRef = useRef(false);
  const saveNotesTimerRef = useRef<NodeJS.Timeout>(undefined);

  // Load papers if store is empty (e.g. navigated directly to Read mode)
  useEffect(() => {
    if (researchPapers.length === 0 && projectId) {
      fetchResearchPapers(projectId).then((r) => setResearchPapers(r.papers)).catch(() => {});
    }
  }, [projectId, researchPapers.length, setResearchPapers]);

  // Load persisted notes on mount
  useEffect(() => {
    if (notesLoadedRef.current) return;
    notesLoadedRef.current = true;
    fetchResearchNotes(projectId).then((r) => {
      if (r.notes.length > 0) setNotes(r.notes);
    }).catch(() => {});
  }, [projectId]);

  // Persist notes whenever they change (debounced)
  useEffect(() => {
    if (!notesLoadedRef.current) return;
    if (saveNotesTimerRef.current) clearTimeout(saveNotesTimerRef.current);
    saveNotesTimerRef.current = setTimeout(() => {
      saveResearchNotes(projectId, notes);
    }, 800);
    return () => { if (saveNotesTimerRef.current) clearTimeout(saveNotesTimerRef.current); };
  }, [projectId, notes]);

  const paper = researchPapers.find((p: ResearchPaperData) => p.id === paperId) || researchPapers[0];
  const queue = researchPapers;

  const addNote = useCallback(() => {
    if (!noteText.trim()) return;
    setNotes((ns) => [...ns, {
      id: crypto.randomUUID(),
      color: activeColor,
      subject: noteSubject.trim(),
      text: noteText.trim(),
      time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    }]);
    setNoteSubject("");
    setNoteText("");
  }, [noteText, noteSubject, activeColor]);

  return (
    <div style={{ width: "100%", height: "100%", overflow: "hidden" }}>
      <Group orientation="horizontal">
      <Panel defaultSize={20} minSize={12}>
      {/* Reading queue sidebar */}
      <aside style={{ height: "100%", background: "var(--bg-2)", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <div style={{ padding: "12px 12px 8px", borderBottom: "1px solid var(--rule)" }}>
          <button className="btn ghost sm" onClick={onBack} style={{ padding: "4px 8px" }}>
            <ArrowLeft size={11} /> Research
          </button>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase", marginTop: 8 }}>
            Reading queue
          </div>
        </div>
        <div style={{ flex: 1, overflow: "auto", padding: "4px 6px" }}>
          {queue.length === 0 && (
            <div style={{ padding: "20px 10px", textAlign: "center", color: "var(--ink-4)", fontSize: 11 }}>
              No papers indexed yet. Use Research mode to search and add papers.
            </div>
          )}
          {queue.map((p) => (
            <button
              key={p.id}
              onClick={() => onSelectPaper(p.id)}
              style={{
                appearance: "none", cursor: "pointer", textAlign: "left", width: "100%",
                padding: "7px 9px", borderRadius: 6, marginBottom: 2,
                border: `1px solid ${p.id === paper.id ? "color-mix(in oklab, var(--accent) 35%, var(--rule))" : "transparent"}`,
                background: p.id === paper.id ? "color-mix(in oklab, var(--accent) 8%, var(--paper))" : "transparent",
                display: "flex", flexDirection: "column", gap: 2,
              }}
            >
              <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)", lineHeight: 1.3 }}>
                {p.title.length > 60 ? p.title.slice(0, 60) + "…" : p.title}
              </div>
              <div style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                {p.authors.split(",")[0]} · {p.year}
              </div>
            </button>
          ))}
        </div>
      </aside>
      </Panel>

      <Separator className="w-1 transition-colors hover:bg-[var(--accent-2)]" style={{ backgroundColor: "var(--rule)" }} />

      <Panel defaultSize={40} minSize={20}>
      {/* Paper viewer */}
      <main style={{ height: "100%", overflow: "auto", background: "var(--bg)", display: "flex", justifyContent: "center", padding: "30px 20px 60px" }}>
        {!paper ? (
          /* Empty state — no paper selected */
          <div style={{ width: "min(100%, 720px)", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 16, color: "var(--ink-4)" }}>
            <Upload size={40} style={{ opacity: 0.3 }} />
            <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink-3)" }}>No paper selected</div>
            <div style={{ fontSize: 12, textAlign: "center", lineHeight: 1.5 }}>
              Index papers in Research mode, then come here to read.<br />
              Or upload a PDF directly.
            </div>
            <button className="btn" style={{ gap: 6 }}>
              <Upload size={13} /> Upload PDF
            </button>
          </div>
        ) : (
        <div style={{ width: "min(100%, 720px)" }}>
          {/* Floating toolbar */}
          <div style={{
            position: "sticky", top: 0, zIndex: 5, marginBottom: 18,
            background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 9,
            boxShadow: "0 8px 22px -10px rgba(26,24,20,0.25), 0 1px 0 rgba(255,255,255,0.6) inset",
            padding: "8px 12px", display: "flex", alignItems: "center", gap: 8,
          }}>
            <Highlighter size={13} style={{ color: "var(--ink-3)" }} />
            <span style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", textTransform: "uppercase", letterSpacing: ".06em" }}>
              Highlight color
            </span>
            {HL_COLORS.map((c) => (
              <button
                key={c.id}
                onClick={() => setActiveColor(c.id)}
                title={c.label}
                style={{
                  appearance: "none", border: `2px solid ${activeColor === c.id ? "var(--ink)" : "transparent"}`,
                  width: 22, height: 22, borderRadius: 6, padding: 0, background: c.color, cursor: "pointer",
                }}
              />
            ))}
            <span style={{ flex: 1 }} />
            {!paper.has_pdf && (
              <span style={{ fontSize: 10.5, color: "var(--warn)", fontFamily: "var(--font-mono)", display: "inline-flex", alignItems: "center", gap: 4 }}>
                <AlertTriangle size={11} /> No PDF available
              </span>
            )}
            <button className="btn ghost sm"><Upload size={11} /> Upload PDF</button>
            {paper.link && (
              <a href={paper.link} target="_blank" rel="noopener noreferrer" className="btn ghost sm">
                <ExternalLink size={11} />
              </a>
            )}
          </div>

          {/* Paper body */}
          <article style={{
            background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
            padding: "48px 56px", boxShadow: "var(--shadow-1)",
            fontFamily: "Georgia, serif", color: "var(--ink-2)", lineHeight: 1.65,
          }}>
            <div style={{ fontFamily: "var(--font-ui)", fontSize: 11, color: "var(--ink-3)", fontWeight: 600, letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 10 }}>
              {paper.venue} · {paper.year}
            </div>
            <h1 style={{ fontFamily: "var(--font-serif)", fontSize: 30, lineHeight: 1.15, margin: "0 0 8px", color: "var(--ink)", fontWeight: 500 }}>
              {paper.title}
            </h1>
            <div style={{ fontSize: 14, color: "var(--ink-3)", marginBottom: 24, fontFamily: "var(--font-ui)" }}>
              {paper.authors}
            </div>

            {paper.abstract && (
              <div style={{ padding: "12px 16px", background: "color-mix(in oklab, var(--ink) 4%, transparent)", borderRadius: 8, marginBottom: 22, fontSize: 13.5, lineHeight: 1.6 }}>
                <strong style={{ fontFamily: "var(--font-ui)", fontSize: 11, color: "var(--ink-3)", letterSpacing: ".06em", textTransform: "uppercase", display: "block", marginBottom: 5 }}>
                  Abstract
                </strong>
                {paper.abstract}
              </div>
            )}

            {!paper.abstract && (
              <div style={{ padding: "16px", background: "color-mix(in oklab, var(--warn) 8%, transparent)", borderRadius: 8, marginBottom: 22, fontSize: 13, color: "var(--ink-3)", fontStyle: "italic", textAlign: "center" }}>
                Abstract not available for this paper.
              </div>
            )}

            <div style={{ fontSize: 14, color: "var(--ink-4)", fontStyle: "italic", textAlign: "center", padding: "40px 0" }}>
              Full paper content would render here when PDF is uploaded.
            </div>
          </article>
        </div>
        )}
      </main>
      </Panel>

      <Separator className="w-1 transition-colors hover:bg-[var(--accent-2)]" style={{ backgroundColor: "var(--rule)" }} />

      <Panel defaultSize={20} minSize={12}>
      {/* Notes panel */}
      <aside style={{ height: "100%", background: "var(--bg-2)", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <div style={{ padding: "12px 12px 8px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
            Notes · {notes.length}
          </div>
          <button className="btn icon ghost sm"><Filter size={11} /></button>
        </div>

        {/* Note composer */}
        <div style={{ padding: 10, borderBottom: "1px solid var(--rule)" }}>
          <div style={{ background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 9 }}>
            <input
              value={noteSubject}
              onChange={(e) => setNoteSubject(e.target.value)}
              placeholder="Subject (optional)"
              style={{ width: "100%", padding: "8px 10px 4px", background: "transparent", border: "none", borderBottom: "1px solid var(--rule)", outline: "none", fontFamily: "var(--font-ui)", fontSize: 11.5, fontWeight: 600, color: "var(--ink)" }}
            />
            <textarea
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
              placeholder="Write your note…"
              rows={2}
              style={{ width: "100%", padding: "6px 10px", background: "transparent", border: "none", outline: "none", resize: "none", fontFamily: "var(--font-ui)", fontSize: 12, color: "var(--ink)", minHeight: 44 }}
            />
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "4px 8px 6px" }}>
              <div style={{ display: "flex", gap: 3 }}>
                {HL_COLORS.map((c) => (
                  <button
                    key={c.id}
                    onClick={() => setActiveColor(c.id)}
                    title={c.label}
                    style={{
                      appearance: "none", border: `2px solid ${activeColor === c.id ? "var(--ink)" : "transparent"}`,
                      width: 14, height: 14, borderRadius: 4, padding: 0, background: c.color, cursor: "pointer",
                    }}
                  />
                ))}
              </div>
              <button onClick={addNote} className="btn sm primary" disabled={!noteText.trim()} style={{ padding: "4px 9px" }}>
                Save
              </button>
            </div>
          </div>
        </div>

        {/* Notes list */}
        <div style={{ flex: 1, overflow: "auto", padding: "8px 10px", display: "flex", flexDirection: "column", gap: 6 }}>
          {notes.length === 0 && (
            <div style={{ padding: "20px 12px", textAlign: "center", color: "var(--ink-4)", fontSize: 12 }}>
              No notes yet. Add one above.
            </div>
          )}
          {notes.map((n) => (
            <div key={n.id} style={{ padding: "8px 10px", border: "1px solid var(--rule)", borderRadius: 8, background: "var(--paper)" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 5, marginBottom: 4 }}>
                <span style={{ width: 10, height: 10, borderRadius: 3, background: HL_COLORS.find((c) => c.id === n.color)?.color || "var(--accent)" }} />
                {n.subject ? (
                  <span style={{ fontSize: 11, fontWeight: 600, color: "var(--ink)", flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {n.subject}
                  </span>
                ) : (
                  <span style={{ flex: 1 }} />
                )}
                <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{n.time}</span>
              </div>
              <div style={{ fontSize: 12, color: "var(--ink-2)", lineHeight: 1.45 }}>{n.text}</div>
            </div>
          ))}
        </div>

        <div style={{ padding: "8px 12px", borderTop: "1px solid var(--rule)", fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)", display: "flex", justifyContent: "space-between" }}>
          <span>{notes.length} notes</span>
          <button className="btn ghost sm" style={{ padding: "2px 6px", fontSize: 10 }}><Download size={10} /></button>
        </div>
      </aside>
      </Panel>

      <Separator className="w-1 transition-colors hover:bg-[var(--accent-2)]" style={{ backgroundColor: "var(--rule)" }} />

      <Panel defaultSize={20} minSize={15}>
      {/* Chat panel */}
      <div style={{ height: "100%", overflow: "hidden" }}>
        <ResearchChat projectId={projectId} />
      </div>
      </Panel>
      </Group>
    </div>
  );
}
