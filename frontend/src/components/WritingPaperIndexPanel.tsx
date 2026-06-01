"use client";

import { useState, useEffect, useCallback, useMemo } from "react";
import { BookMarked, Search, RefreshCw } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { fetchAllResearchPapers, deleteResearchPaper, updatePaper } from "@/lib/api";
import PaperRow from "@/components/research/PaperRow";
import type { ResearchPaperData } from "@/lib/types";

interface Props {
  projectId: string;
}

export default function WritingPaperIndexPanel({ projectId }: Props) {
  const [papers, setPapers] = useState<ResearchPaperData[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const isAgentProcessing = useEditorStore((s) => s.isAgentProcessing);

  const load = useCallback(() => {
    if (!projectId) return;
    setLoading(true);
    fetchAllResearchPapers(projectId)
      .then((r) => setPapers(r.papers))
      .catch(console.error)
      .finally(() => setLoading(false));
  }, [projectId]);

  useEffect(() => { load(); }, [load]);

  // Reload when agent finishes — new papers may have been indexed.
  useEffect(() => {
    if (!isAgentProcessing) {
      const t = setTimeout(load, 800);
      return () => clearTimeout(t);
    }
  }, [isAgentProcessing, load]);

  const handleDelete = useCallback(async (paperId: string) => {
    await deleteResearchPaper(projectId, paperId).catch(console.error);
    setPapers((prev) => prev.filter((p) => p.id !== paperId));
  }, [projectId]);

  const handlePin = useCallback(async (paper: ResearchPaperData) => {
    const next = !paper.pinned;
    await updatePaper(projectId, paper.id, { pinned: next }).catch(console.error);
    setPapers((prev) => prev.map((p) => p.id === paper.id ? { ...p, pinned: next } : p));
  }, [projectId]);

  const visible = useMemo(() => {
    if (!query.trim()) return papers;
    const q = query.toLowerCase();
    return papers.filter(
      (p) =>
        p.title.toLowerCase().includes(q) ||
        (p.abstract || "").toLowerCase().includes(q) ||
        (p.authors || "").toLowerCase().includes(q),
    );
  }, [papers, query]);

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      {/* Header */}
      <div
        style={{
          padding: "8px 10px 6px",
          borderBottom: "1px solid var(--rule)",
          flexShrink: 0,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <BookMarked size={13} style={{ color: "var(--accent)" }} />
            <span style={{ fontSize: 11, fontWeight: 600, color: "var(--ink)", textTransform: "uppercase", letterSpacing: ".06em" }}>
              Paper Index
            </span>
          </div>
          <button
            onClick={load}
            title="Refresh"
            style={{ background: "none", border: "none", cursor: "pointer", padding: 2, color: "var(--ink-3)", display: "flex" }}
          >
            <RefreshCw size={12} className={loading ? "animate-spin" : ""} />
          </button>
        </div>
        <div style={{ fontSize: 10.5, color: "var(--ink-3)", marginBottom: 7 }}>
          {papers.length} paper{papers.length !== 1 ? "s" : ""} indexed · via @scholar
        </div>
        {/* Search */}
        <div style={{ position: "relative" }}>
          <Search size={11} style={{ position: "absolute", left: 7, top: "50%", transform: "translateY(-50%)", color: "var(--ink-4)", pointerEvents: "none" }} />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter papers…"
            style={{
              width: "100%",
              paddingLeft: 24,
              paddingRight: 8,
              paddingTop: 5,
              paddingBottom: 5,
              fontSize: 11.5,
              borderRadius: 6,
              border: "1px solid var(--rule)",
              background: "var(--paper)",
              color: "var(--ink)",
              outline: "none",
              boxSizing: "border-box",
            }}
          />
        </div>
      </div>

      {/* Paper list */}
      <div style={{ flex: 1, overflowY: "auto", padding: "6px 6px 12px" }}>
        {papers.length === 0 && !loading && (
          <div style={{ padding: "24px 12px", textAlign: "center" }}>
            <BookMarked size={28} style={{ color: "var(--ink-4)", margin: "0 auto 8px" }} />
            <p style={{ fontSize: 12, color: "var(--ink-3)", lineHeight: 1.5 }}>
              No papers indexed yet.
            </p>
            <p style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 4 }}>
              Use <code style={{ fontSize: 10, background: "var(--bg-3)", padding: "1px 4px", borderRadius: 3 }}>@scholar</code> in chat to find and index papers automatically.
            </p>
          </div>
        )}

        {visible.map((paper) => (
          <PaperRow
            key={paper.id}
            paper={paper}
            selected={selectedId === paper.id}
            onSelect={() => setSelectedId((prev) => (prev === paper.id ? null : paper.id))}
            onPin={() => handlePin(paper)}
            onDelete={() => handleDelete(paper.id)}
            canMutate={true}
          />
        ))}

        {visible.length === 0 && papers.length > 0 && (
          <p style={{ fontSize: 11.5, color: "var(--ink-3)", textAlign: "center", paddingTop: 20 }}>
            No papers match &ldquo;{query}&rdquo;
          </p>
        )}
      </div>
    </div>
  );
}
