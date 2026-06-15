"use client";

import { useEffect, useState } from "react";
import { BookMarked, X, Check } from "lucide-react";
import { fetchResearchProjects, type ResearchProjectSummary } from "@/lib/api";

interface Props {
  // Called with the chosen collection refs (one per selected research project).
  onConfirm: (refs: { project_id: string }[]) => void;
  onClose: () => void;
}

/** Picks one or more paper collections (research-mode projects) to scope a new
 *  chat to. The agent then operates closed-corpus over those collections. */
export default function CollectionPickerModal({ onConfirm, onClose }: Props) {
  const [projects, setProjects] = useState<ResearchProjectSummary[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    fetchResearchProjects()
      .then(({ projects }) => { if (!cancelled) setProjects(projects); })
      .catch(() => { if (!cancelled) setProjects([]); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);

  const toggle = (id: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed", inset: 0, zIndex: 1000,
        background: "color-mix(in oklab, var(--ink) 40%, transparent)",
        display: "grid", placeItems: "center",
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: 420, maxHeight: "70vh", display: "flex", flexDirection: "column",
          background: "var(--bg-1)", border: "1px solid var(--rule)", borderRadius: 12,
          boxShadow: "0 12px 40px rgba(0,0,0,.25)", overflow: "hidden",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "14px 16px", borderBottom: "1px solid var(--rule)" }}>
          <BookMarked size={16} />
          <span style={{ fontWeight: 600, fontSize: 14 }}>New chat with collection</span>
          <button onClick={onClose} style={{ marginLeft: "auto", border: "none", background: "transparent", cursor: "pointer", color: "var(--ink-3)" }}>
            <X size={16} />
          </button>
        </div>

        <div style={{ overflowY: "auto", padding: 8, flex: 1 }}>
          {loading ? (
            <div style={{ padding: 16, color: "var(--ink-3)", fontSize: 13 }}>Loading collections…</div>
          ) : projects.length === 0 ? (
            <div style={{ padding: 16, color: "var(--ink-3)", fontSize: 13 }}>
              No paper collections yet. Create a research project to build one.
            </div>
          ) : (
            projects.map((p) => {
              const on = selected.has(p.id);
              return (
                <button
                  key={p.id}
                  onClick={() => toggle(p.id)}
                  style={{
                    width: "100%", display: "flex", alignItems: "center", gap: 10,
                    padding: "10px 10px", borderRadius: 8, border: "none", cursor: "pointer",
                    background: on ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
                    color: "var(--ink)", textAlign: "left",
                  }}
                >
                  <span
                    style={{
                      width: 18, height: 18, borderRadius: 5, flexShrink: 0,
                      border: `1.5px solid ${on ? "var(--accent)" : "var(--ink-3)"}`,
                      background: on ? "var(--accent)" : "transparent",
                      display: "grid", placeItems: "center",
                    }}
                  >
                    {on && <Check size={12} color="white" />}
                  </span>
                  <span style={{ flex: 1, fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.name}</span>
                  <span style={{ fontSize: 11, color: "var(--ink-3)" }}>{p.paper_count} papers</span>
                </button>
              );
            })
          )}
        </div>

        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", padding: "12px 16px", borderTop: "1px solid var(--rule)" }}>
          <button
            onClick={onClose}
            style={{ padding: "7px 14px", borderRadius: 8, border: "1px solid var(--rule)", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)" }}
          >
            Cancel
          </button>
          <button
            disabled={selected.size === 0}
            onClick={() => onConfirm([...selected].map((id) => ({ project_id: id })))}
            style={{
              padding: "7px 14px", borderRadius: 8, border: "none", cursor: selected.size ? "pointer" : "not-allowed",
              background: selected.size ? "var(--accent)" : "var(--bg-2)", color: selected.size ? "white" : "var(--ink-3)", fontSize: 13, fontWeight: 600,
            }}
          >
            Start chat
          </button>
        </div>
      </div>
    </div>
  );
}
