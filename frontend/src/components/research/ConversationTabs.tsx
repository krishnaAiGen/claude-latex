"use client";

/**
 * Chat tabs for the research header.
 *
 * Lives in the shared 44px header (ResearchModeWrapper) so it is visible in every
 * submode — read, search, visualize — not just the chat pane. That header is tight, so
 * at most `INLINE_MAX` tabs render inline and the rest collapse into a "+N" popover.
 */
import { useEffect, useRef, useState } from "react";
import { Plus, ChevronDown, Pencil, Trash2, Library, Loader2 } from "lucide-react";
import type { ResearchConversationData } from "@/lib/types";

const INLINE_MAX = 4;

interface Props {
  conversations: ResearchConversationData[];
  activeId: string | null;
  runningIds: string[];
  canEdit: boolean;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => void;
  onImport: (id: string) => void;
}

export default function ConversationTabs({
  conversations, activeId, runningIds, canEdit,
  onSelect, onNew, onRename, onDelete, onImport,
}: Props) {
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [overflowOpen, setOverflowOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Close popovers on any outside click — same pattern as ResearchChat's menus.
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setMenuFor(null);
        setOverflowOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  useEffect(() => {
    if (editingId) setTimeout(() => inputRef.current?.select(), 30);
  }, [editingId]);

  // Keep the active chat reachable: if it sits past the inline cut, swap it in.
  let inline = conversations.slice(0, INLINE_MAX);
  const overflow = conversations.slice(INLINE_MAX);
  if (activeId && overflow.some((c) => c.id === activeId)) {
    const active = conversations.find((c) => c.id === activeId)!;
    inline = [...inline.slice(0, INLINE_MAX - 1), active];
  }
  const hidden = conversations.filter((c) => !inline.some((i) => i.id === c.id));

  const commitRename = async (id: string) => {
    const next = draft.trim();
    setEditingId(null);
    const current = conversations.find((c) => c.id === id)?.title;
    if (!next || next === current) return;
    try {
      await onRename(id, next);
    } catch {
      /* the hook rolls the store back */
    }
  };

  const tabStyle = (active: boolean): React.CSSProperties => ({
    display: "flex", alignItems: "center", gap: 5,
    padding: "3px 8px", borderRadius: 6, maxWidth: 168, flexShrink: 0,
    fontFamily: "var(--font-ui)", fontSize: 11.5, fontWeight: active ? 700 : 500,
    color: active ? "var(--ink)" : "var(--ink-3)",
    background: active ? "var(--paper)" : "transparent",
    boxShadow: active ? "var(--shadow-1)" : "none",
    border: "1px solid " + (active ? "var(--rule)" : "transparent"),
    cursor: "pointer", appearance: "none",
  });

  const menuItem: React.CSSProperties = {
    display: "flex", alignItems: "center", gap: 7, width: "100%",
    padding: "7px 11px", background: "transparent", border: "none",
    fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink)",
    cursor: "pointer", textAlign: "left", whiteSpace: "nowrap",
  };

  return (
    <div ref={wrapRef} style={{ display: "flex", alignItems: "center", gap: 3, minWidth: 0, position: "relative" }}>
      {inline.map((c) => {
        const active = c.id === activeId;
        const running = runningIds.includes(c.id);
        if (editingId === c.id) {
          return (
            <input
              key={c.id}
              ref={inputRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => commitRename(c.id)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); commitRename(c.id); }
                if (e.key === "Escape") { e.preventDefault(); setEditingId(null); }
              }}
              maxLength={80}
              style={{
                width: 150, padding: "3px 7px", borderRadius: 6, fontSize: 11.5,
                fontFamily: "var(--font-ui)", color: "var(--ink)", background: "var(--paper)",
                border: "1px solid var(--accent)", outline: "none",
              }}
            />
          );
        }
        return (
          <div key={c.id} style={{ position: "relative", display: "flex", flexShrink: 0 }}>
            <button
              style={tabStyle(active)}
              title={
                active
                  ? `${c.title} — ${c.paper_count} paper${c.paper_count === 1 ? "" : "s"} · click for options`
                  : `${c.title} — ${c.paper_count} paper${c.paper_count === 1 ? "" : "s"}`
              }
              // Clicking an inactive tab switches to it; clicking the one you're already
              // on opens its menu. The chevron is then just an affordance hint, not the
              // only hit target — which is what made the menu feel hard to reach.
              onClick={() => {
                if (!active) { onSelect(c.id); return; }
                if (canEdit) setMenuFor(menuFor === c.id ? null : c.id);
              }}
              onDoubleClick={() => { if (canEdit) { setDraft(c.title); setEditingId(c.id); } }}
            >
              {running && <Loader2 size={9} style={{ animation: "spin .8s linear infinite", color: "var(--accent-2)", flexShrink: 0 }} />}
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.title}</span>
              {active && canEdit && (
                <ChevronDown size={10} style={{ color: "var(--ink-4)", marginLeft: 1, flexShrink: 0 }} />
              )}
            </button>
            {menuFor === c.id && (
              <div className="card animate-fadeIn" style={{ position: "absolute", top: "calc(100% + 5px)", left: 0, zIndex: 50, minWidth: 168, padding: "4px 0" }}>
                <button style={menuItem} onClick={() => { setMenuFor(null); setDraft(c.title); setEditingId(c.id); }}>
                  <Pencil size={11} /> Rename
                </button>
                <button style={menuItem} onClick={() => { setMenuFor(null); onImport(c.id); }}>
                  <Library size={11} /> Bring papers or chat in…
                </button>
                <button style={{ ...menuItem, color: "var(--err)" }} onClick={() => { setMenuFor(null); onDelete(c.id); }}>
                  <Trash2 size={11} /> Delete chat
                </button>
              </div>
            )}
          </div>
        );
      })}

      {hidden.length > 0 && (
        <div style={{ position: "relative", flexShrink: 0 }}>
          <button
            style={{ ...tabStyle(false), gap: 3 }}
            title={`${hidden.length} more chat${hidden.length === 1 ? "" : "s"}`}
            onClick={() => setOverflowOpen((v) => !v)}
          >
            +{hidden.length} <ChevronDown size={10} />
          </button>
          {overflowOpen && (
            <div className="card animate-fadeIn" style={{ position: "absolute", top: "calc(100% + 5px)", left: 0, zIndex: 50, minWidth: 210, maxHeight: 280, overflowY: "auto", padding: "4px 0" }}>
              {hidden.map((c) => (
                <button
                  key={c.id}
                  style={menuItem}
                  onClick={() => { setOverflowOpen(false); onSelect(c.id); }}
                >
                  {runningIds.includes(c.id) && <Loader2 size={9} style={{ animation: "spin .8s linear infinite", color: "var(--accent-2)" }} />}
                  <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>{c.title}</span>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-4)" }}>{c.paper_count}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      {canEdit && (
        <button
          className="btn ghost icon sm"
          title="New chat — starts with an empty paper collection"
          onClick={onNew}
          style={{ flexShrink: 0 }}
        >
          <Plus size={12} />
        </button>
      )}
      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}
