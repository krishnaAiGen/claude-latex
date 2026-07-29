"use client";

/**
 * "Bring papers into this chat" picker.
 *
 * A new chat starts with an empty collection on purpose. This is how you seed it:
 * either from the whole project library, or from one specific other chat.
 *
 * Used from two places — the New-chat flow and an existing chat's ⋯ menu — so both
 * paths share one code path and one wording.
 */
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { X, Library, MessageSquare, Loader2, Check } from "lucide-react";
import { fetchResearchPapers, importIntoResearchConversation } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import type { ResearchConversationData } from "@/lib/types";

interface Props {
  projectId: string;
  // The chat receiving the papers.
  targetConversationId: string;
  conversations: ResearchConversationData[];
  onClose: () => void;
  onImported?: (linked: number) => void;
}

type Choice = { kind: "project" } | { kind: "conversation"; id: string };

export default function ConversationImportModal({
  projectId,
  targetConversationId,
  conversations,
  onClose,
  onImported,
}: Props) {
  const [projectTotal, setProjectTotal] = useState<number | null>(null);
  const [choice, setChoice] = useState<Choice | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const bumpResearchPapersVersion = useEditorStore((s) => s.bumpResearchPapersVersion);

  // Project-wide count: no conversation_id, so this is every paper in the project.
  // limit=1 because we only need `total`.
  useEffect(() => {
    let cancelled = false;
    fetchResearchPapers(projectId, undefined, { limit: 1, offset: 0 })
      .then((r) => { if (!cancelled) setProjectTotal(r.total); })
      .catch(() => { if (!cancelled) setProjectTotal(null); });
    return () => { cancelled = true; };
  }, [projectId]);

  const others = conversations.filter((c) => c.id !== targetConversationId);

  const submit = async () => {
    if (!choice || busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await importIntoResearchConversation(
        projectId,
        targetConversationId,
        choice.kind === "project" ? "project" : "conversation",
        choice.kind === "conversation" ? choice.id : undefined,
      );
      bumpResearchPapersVersion();
      onImported?.(res.linked);
      setDone(
        res.linked === 0
          ? res.skipped > 0
            ? "Those papers are already in this chat."
            : "Nothing to import."
          : `Added ${res.linked} paper${res.linked === 1 ? "" : "s"}.`,
      );
      setTimeout(onClose, 1100);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed");
    } finally {
      setBusy(false);
    }
  };

  const rowStyle = (selected: boolean): React.CSSProperties => ({
    display: "flex", alignItems: "center", gap: 9, width: "100%",
    padding: "9px 11px", borderRadius: 8, textAlign: "left", cursor: "pointer",
    fontFamily: "var(--font-ui)", fontSize: 12.5, color: "var(--ink)",
    background: selected ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
    border: `1px solid ${selected ? "color-mix(in oklab, var(--accent) 40%, var(--rule))" : "var(--rule)"}`,
    appearance: "none",
  });

  return createPortal(
    <>
      <div onMouseDown={onClose} style={{ position: "fixed", inset: 0, background: "rgba(26,24,20,0.28)", zIndex: 99998 }} />
      <div
        style={{
          position: "fixed", top: "50%", left: "50%", transform: "translate(-50%,-50%)",
          width: "min(440px, calc(100vw - 32px))", maxHeight: "min(78vh, 620px)",
          display: "flex", flexDirection: "column", zIndex: 99999,
          background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
          boxShadow: "0 16px 40px -12px rgba(26,24,20,0.34)",
        }}
      >
        <div style={{ padding: "11px 13px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ flex: 1, fontSize: 12.5, fontWeight: 700, fontFamily: "var(--font-ui)", color: "var(--ink)" }}>
            Bring papers into this chat
          </span>
          <button onClick={onClose} className="btn ghost sm icon"><X size={12} /></button>
        </div>

        <div style={{ padding: "10px 13px", overflowY: "auto", display: "flex", flexDirection: "column", gap: 7 }}>
          <button style={rowStyle(choice?.kind === "project")} onClick={() => setChoice({ kind: "project" })}>
            <Library size={13} style={{ color: "var(--accent)", flexShrink: 0 }} />
            <span style={{ flex: 1 }}>Entire project library</span>
            <span style={{ fontFamily: "var(--font-mono)", fontSize: 10.5, color: "var(--ink-4)" }}>
              {projectTotal == null ? "…" : `${projectTotal} papers`}
            </span>
          </button>

          {others.length > 0 && (
            <div style={{ fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", padding: "5px 2px 1px" }}>
              or from another chat
            </div>
          )}
          {others.map((c) => (
            <button
              key={c.id}
              style={rowStyle(choice?.kind === "conversation" && choice.id === c.id)}
              onClick={() => setChoice({ kind: "conversation", id: c.id })}
            >
              <MessageSquare size={13} style={{ color: "var(--ink-3)", flexShrink: 0 }} />
              <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {c.title}
              </span>
              <span style={{ fontFamily: "var(--font-mono)", fontSize: 10.5, color: "var(--ink-4)", flexShrink: 0 }}>
                {c.paper_count} papers
              </span>
            </button>
          ))}

          <div style={{ fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.5, padding: "3px 2px 0" }}>
            Papers are shared, not copied — PDFs, notes and pins stay attached to the same
            paper in every chat. Writing-mode <code>/research</code> mentions always use the
            whole project library.
          </div>
        </div>

        <div style={{ padding: "9px 13px", borderTop: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ flex: 1, fontSize: 11, color: error ? "var(--err)" : "var(--ok)", fontFamily: "var(--font-ui)" }}>
            {error || done || ""}
          </span>
          <button className="btn ghost sm" onClick={onClose}>Cancel</button>
          <button className="btn sm" onClick={submit} disabled={!choice || busy}
            style={{ opacity: !choice || busy ? 0.55 : 1, display: "flex", alignItems: "center", gap: 5 }}>
            {busy ? <Loader2 size={12} style={{ animation: "spin .8s linear infinite" }} />
                  : done ? <Check size={12} /> : null}
            Import
          </button>
        </div>
      </div>
    </>,
    document.body,
  );
}
