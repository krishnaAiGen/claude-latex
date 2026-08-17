"use client";

/**
 * Browser-style chat tabs at the top of the research chat column.
 *
 * Ported from the "Chat Tabs" design: a scrollable tab row on the left and a fixed
 * control cluster on the right (All chats · New), separated by a rule. Tabs belong
 * to the pane they switch, so this sits at the top of the chat column rather than
 * in the global header, where it read as app chrome.
 *
 * OPEN vs CLOSED is a purely local, per-project idea and the reason `openIds`
 * exists. Closing a tab hides it; the chat itself is untouched and still reachable
 * from All chats, which is why `×` asks nothing — it is not destructive. DELETING a
 * chat is destructive and lives only in the All-chats drawer, where the row shows
 * what will be lost and confirms first. Keeping the two apart is what lets `×` be a
 * one-click action.
 *
 * Each tab carries a status dot — green and pulsing while that chat is streaming —
 * so a background chat visibly keeps working after you switch away from it.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Pencil, Trash2, Library, Loader2, Plus, List, Search, X } from "lucide-react";
import type { ResearchConversationData } from "@/lib/types";

/** How many tabs are opened by default on a project you've never arranged. */
const DEFAULT_OPEN = 4;

function storageKey(projectId: string): string {
  return `research_open_tabs_${projectId}`;
}

function readOpen(projectId: string): string[] | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem(storageKey(projectId));
    const parsed = raw ? JSON.parse(raw) : null;
    return Array.isArray(parsed) ? parsed.filter((x) => typeof x === "string") : null;
  } catch {
    return null;
  }
}

function persistOpen(projectId: string, ids: string[]): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(storageKey(projectId), JSON.stringify(ids));
  } catch {
    /* private mode / quota — tabs just won't survive a reload */
  }
}

interface Props {
  projectId: string;
  conversations: ResearchConversationData[];
  activeId: string | null;
  runningIds: string[];
  canEdit: boolean;
  onSelect: (id: string) => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => void;
  onImport: (id: string) => void;
  onNew: () => void;
}

export default function ConversationTabs({
  projectId, conversations, activeId, runningIds, canEdit,
  onSelect, onRename, onDelete, onImport, onNew,
}: Props) {
  const [menuFor, setMenuFor] = useState<string | null>(null);
  // Delete confirms INLINE. A window.confirm() blocks the whole page and renders the
  // panel behind it as its empty state, which read like the chat was already gone.
  const [confirmDeleteFor, setConfirmDeleteFor] = useState<string | null>(null);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  // null until the stored arrangement is read, so the first paint doesn't flash a
  // default set of tabs over the one you actually left open.
  const [openIds, setOpenIds] = useState<string[] | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setOpenIds(readOpen(projectId));
  }, [projectId]);

  const setOpen = useCallback((next: string[]) => {
    setOpenIds(next);
    persistOpen(projectId, next);
  }, [projectId]);

  // Close popovers on any outside click — same pattern as ResearchChat's menus.
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setMenuFor(null);
        setConfirmDeleteFor(null);
        setBrowserOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  useEffect(() => {
    if (editingId) setTimeout(() => inputRef.current?.select(), 30);
  }, [editingId]);

  // The tabs actually rendered: the stored arrangement, minus chats that no longer
  // exist, and never without the active one — switching to a chat from the drawer
  // has to give it a tab to live in.
  const tabs = useMemo(() => {
    const byId = new Map(conversations.map((c) => [c.id, c]));
    const base = openIds ?? conversations.slice(0, DEFAULT_OPEN).map((c) => c.id);
    const ids = base.filter((id) => byId.has(id));
    if (activeId && byId.has(activeId) && !ids.includes(activeId)) ids.push(activeId);
    return ids.map((id) => byId.get(id)!);
  }, [conversations, openIds, activeId]);

  /** Open a chat in a tab (no-op if already open) and switch to it. */
  const openAndSelect = useCallback((id: string) => {
    const current = tabs.map((t) => t.id);
    if (!current.includes(id)) setOpen([...current, id]);
    onSelect(id);
  }, [tabs, setOpen, onSelect]);

  /**
   * Close a tab. Hides it only — the chat is untouched, so nothing is asked.
   * Closing the one you're on falls through to its neighbour, matching a browser.
   */
  const closeTab = useCallback((id: string) => {
    const current = tabs.map((t) => t.id);
    const idx = current.indexOf(id);
    const next = current.filter((x) => x !== id);
    setOpen(next);
    if (id === activeId && next.length > 0) {
      onSelect(next[Math.min(idx, next.length - 1)]);
    }
  }, [tabs, activeId, setOpen, onSelect]);

  // The drawer searches EVERY chat; the strip only decides what has a tab.
  const q = query.trim().toLowerCase();
  const filtered = q
    ? conversations.filter((c) => c.title.toLowerCase().includes(q))
    : conversations;
  const openIdSet = new Set(tabs.map((t) => t.id));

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

  // Browser tab: rounded top corners, seam-joined to the pane below by a negative
  // bottom margin over the strip's border; active marked by an inset accent rule.
  const tabStyle = (active: boolean): React.CSSProperties => ({
    flex: "none", display: "flex", alignItems: "center", gap: 6,
    height: 30, padding: "0 5px 0 9px", maxWidth: 180,
    borderRadius: "9px 9px 0 0", marginBottom: -1, cursor: "pointer",
    fontFamily: "var(--font-ui)", fontSize: 11.5, fontWeight: active ? 700 : 500,
    color: active ? "var(--ink)" : "var(--ink-3)",
    background: active ? "var(--paper)" : "var(--bg-2)",
    border: "1px solid " + (active ? "var(--rule)" : "transparent"),
    borderBottom: "none",
    boxShadow: active ? "inset 0 2px 0 0 var(--accent)" : "none",
  });

  const dotStyle = (running: boolean): React.CSSProperties => ({
    width: 6, height: 6, flex: "none", borderRadius: 99,
    background: running ? "var(--accent-2)" : "var(--ink-4)",
    opacity: running ? 1 : 0.55,
    animation: running ? "pulseDot 1.2s ease-in-out infinite" : "none",
  });

  const ctrlBtn: React.CSSProperties = {
    height: 28, padding: "0 9px", borderRadius: 8, border: "none",
    display: "flex", alignItems: "center", gap: 6,
    fontFamily: "var(--font-ui)", fontSize: 11.5, fontWeight: 500,
    color: "var(--ink-2)", background: "transparent", cursor: "pointer",
  };

  const rowIconBtn: React.CSSProperties = {
    display: "grid", placeItems: "center", width: 22, height: 22, borderRadius: 5,
    border: "none", background: "transparent", color: "var(--ink-3)", cursor: "pointer",
    flexShrink: 0, padding: 0,
  };

  const menuItem: React.CSSProperties = {
    display: "flex", alignItems: "center", gap: 7, width: "100%",
    padding: "7px 11px", background: "transparent", border: "none",
    fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink)",
    cursor: "pointer", textAlign: "left", whiteSpace: "nowrap",
  };

  return (
    <div
      ref={wrapRef}
      style={{
        flex: "none", background: "var(--bg-2)", borderBottom: "1px solid var(--rule)",
        padding: "8px 10px 0", position: "relative",
      }}
    >
      <div style={{ display: "flex", alignItems: "flex-end", gap: 8 }}>
        {/* Tabs scroll horizontally; the control cluster never does. */}
        <div className="conv-tabstrip" style={{ flex: 1, minWidth: 0, overflowX: "auto", display: "flex", gap: 6 }}>
          {tabs.map((c) => {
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
                    flex: "none", width: 150, height: 30, padding: "0 7px",
                    borderRadius: "9px 9px 0 0", marginBottom: -1, fontSize: 11.5,
                    fontFamily: "var(--font-ui)", color: "var(--ink)", background: "var(--paper)",
                    border: "1px solid var(--accent)", borderBottom: "none", outline: "none",
                  }}
                />
              );
            }

            return (
              // A div, not a button: the close control is nested inside the tab (as
              // the design has it), and a button inside a button is invalid.
              <div key={c.id} style={{ position: "relative", flex: "none", display: "flex" }}>
                <div
                  role="button"
                  tabIndex={0}
                  style={tabStyle(active)}
                  title={`${c.title} — ${c.paper_count} paper${c.paper_count === 1 ? "" : "s"}`}
                  onClick={() => {
                    if (!active) { onSelect(c.id); return; }
                    if (!canEdit) return;
                    setBrowserOpen(false);
                    setMenuFor(menuFor === c.id ? null : c.id);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(c.id); }
                  }}
                  onDoubleClick={() => { if (canEdit) { setDraft(c.title); setEditingId(c.id); } }}
                >
                  <span style={dotStyle(running)} />
                  <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {c.title}
                  </span>
                  {active && canEdit && (
                    <ChevronDown size={10} style={{ color: "var(--ink-4)", flex: "none" }} />
                  )}
                  {/* Close — hides the tab, nothing more. The last tab keeps its
                      chat on screen, so there is nothing to fall back to. */}
                  {tabs.length > 1 && (
                    <span
                      role="button"
                      tabIndex={0}
                      className="conv-tab-close"
                      title="Close tab (the chat stays in All chats)"
                      onClick={(e) => { e.stopPropagation(); closeTab(c.id); }}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); closeTab(c.id); }
                      }}
                      style={{
                        width: 16, height: 16, flex: "none", borderRadius: 5,
                        display: "flex", alignItems: "center", justifyContent: "center",
                        fontSize: 12, lineHeight: 1, color: "var(--ink-4)", cursor: "pointer",
                      }}
                    >
                      ×
                    </span>
                  )}
                </div>

                {menuFor === c.id && (
                  <div
                    className="card animate-fadeIn"
                    style={{ position: "absolute", top: "calc(100% + 5px)", left: 0, zIndex: 50, minWidth: 178, padding: "4px 0" }}
                  >
                    <button style={menuItem} onClick={() => { setMenuFor(null); setDraft(c.title); setEditingId(c.id); }}>
                      <Pencil size={11} /> Rename
                    </button>
                    <button style={menuItem} onClick={() => { setMenuFor(null); onImport(c.id); }}>
                      <Library size={11} /> Bring papers or chat in…
                    </button>
                    {/* No Delete here — deleting a chat lives in All chats, where the
                        row can show what is lost before you confirm. */}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Control cluster — pinned right, ruled off from the scrolling tabs. */}
        <div style={{ flex: "none", display: "flex", alignItems: "center", gap: 4, padding: "0 0 6px 6px", borderLeft: "1px solid var(--rule)" }}>
          <div style={{ position: "relative", flexShrink: 0 }}>
            <button
              className="conv-ctrl"
              style={ctrlBtn}
              title="Browse all chats"
              onClick={() => {
                setQuery("");
                setMenuFor(null);
                setConfirmDeleteFor(null);
                setEditingId(null);
                setBrowserOpen((v) => !v);
              }}
            >
              <List size={11} />
              All chats
              <span style={{
                minWidth: 16, height: 16, padding: "0 4px", borderRadius: 99,
                background: "var(--bg-3)", color: "var(--ink-3)",
                fontSize: 10.5, fontWeight: 600,
                display: "flex", alignItems: "center", justifyContent: "center",
              }}>
                {conversations.length}
              </span>
            </button>

            {browserOpen && (
              <div
                className="card animate-fadeIn"
                style={{
                  position: "absolute", top: "calc(100% + 5px)", right: 0, zIndex: 50,
                  width: 288, padding: 0, overflow: "hidden",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 6, padding: "7px 9px", borderBottom: "1px solid var(--rule)" }}>
                  <Search size={11} style={{ color: "var(--ink-4)", flexShrink: 0 }} />
                  <input
                    autoFocus
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") { e.preventDefault(); setBrowserOpen(false); }
                      if (e.key === "Enter" && filtered.length > 0) {
                        e.preventDefault();
                        setBrowserOpen(false);
                        openAndSelect(filtered[0].id);
                      }
                    }}
                    placeholder="Search chats…"
                    style={{
                      flex: 1, minWidth: 0, border: "none", outline: "none", background: "transparent",
                      fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink)",
                    }}
                  />
                  {query && (
                    <button
                      onClick={() => setQuery("")}
                      title="Clear"
                      style={{ ...rowIconBtn, width: 18, height: 18 }}
                    >
                      <X size={11} />
                    </button>
                  )}
                </div>

                <div style={{ maxHeight: 320, overflowY: "auto", padding: "4px 0" }}>
                  {filtered.length === 0 ? (
                    <div style={{ padding: "10px 11px", fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink-4)" }}>
                      No chat matches “{query}”.
                    </div>
                  ) : (
                    filtered.map((c) => {
                      const active = c.id === activeId;

                      if (editingId === c.id) {
                        return (
                          <div key={c.id} style={{ padding: "4px 9px" }}>
                            <input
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
                                width: "100%", padding: "4px 7px", borderRadius: 6, fontSize: 11.5,
                                fontFamily: "var(--font-ui)", color: "var(--ink)", background: "var(--paper)",
                                border: "1px solid var(--accent)", outline: "none",
                              }}
                            />
                          </div>
                        );
                      }

                      if (confirmDeleteFor === c.id) {
                        return (
                          <div key={c.id} style={{ padding: "8px 11px", display: "flex", flexDirection: "column", gap: 8, background: "var(--bg-3)" }}>
                            <div style={{ fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink)", lineHeight: 1.5 }}>
                              Delete <strong>{c.title}</strong>?
                            </div>
                            <div style={{ fontFamily: "var(--font-ui)", fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.5 }}>
                              {c.paper_count > 0
                                ? `Papers used only by this chat are removed (${c.paper_count} here). Pinned papers, notes and attached PDFs move to your first chat.`
                                : "This chat has no papers of its own."}
                            </div>
                            <div style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                              <button className="btn ghost sm" onClick={() => setConfirmDeleteFor(null)}>Cancel</button>
                              <button
                                className="btn sm"
                                style={{ background: "var(--err)", color: "#fff", borderColor: "var(--err)" }}
                                onClick={() => { setConfirmDeleteFor(null); onDelete(c.id); }}
                              >
                                Delete
                              </button>
                            </div>
                          </div>
                        );
                      }

                      return (
                        <div
                          key={c.id}
                          className="conv-row"
                          style={{ display: "flex", alignItems: "center", background: active ? "var(--bg-3)" : "transparent" }}
                        >
                          <button
                            style={{ ...menuItem, flex: 1, minWidth: 0, fontWeight: active ? 700 : 500 }}
                            title={`${c.title} — ${c.paper_count} paper${c.paper_count === 1 ? "" : "s"}`}
                            onClick={() => { setBrowserOpen(false); openAndSelect(c.id); }}
                          >
                            {runningIds.includes(c.id) && (
                              <Loader2 size={9} style={{ animation: "spin .8s linear infinite", color: "var(--accent-2)", flexShrink: 0 }} />
                            )}
                            <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>{c.title}</span>
                            {/* Which chats already have a tab, so reopening one isn't a
                                guess about whether anything will change. */}
                            {openIdSet.has(c.id) && (
                              <span style={{ fontSize: 9.5, color: "var(--ink-4)", flexShrink: 0 }}>open</span>
                            )}
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-4)" }}>{c.paper_count}</span>
                          </button>
                          {canEdit && (
                            <span className="conv-row-actions" style={{ display: "flex", gap: 2, paddingRight: 7, flexShrink: 0 }}>
                              <button
                                style={rowIconBtn}
                                title="Rename chat"
                                onClick={() => { setDraft(c.title); setEditingId(c.id); }}
                              >
                                <Pencil size={11} />
                              </button>
                              <button
                                style={{ ...rowIconBtn, color: "var(--err)" }}
                                title="Delete chat"
                                onClick={() => { setEditingId(null); setConfirmDeleteFor(c.id); }}
                              >
                                <Trash2 size={11} />
                              </button>
                            </span>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            )}
          </div>

          <button
            className="conv-new"
            style={{
              ...ctrlBtn, padding: "0 11px", fontWeight: 600,
              background: canEdit ? "var(--accent)" : "var(--bg-3)",
              color: canEdit ? "#fff" : "var(--ink-4)",
              cursor: canEdit ? "pointer" : "not-allowed",
            }}
            title={canEdit ? "New chat — starts empty; you choose what to bring over" : "Collections are not available on your plan"}
            onClick={() => { if (canEdit) onNew(); }}
            disabled={!canEdit}
          >
            <Plus size={12} /> New
          </button>
        </div>
      </div>

      <style>{`
        @keyframes spin { to { transform: rotate(360deg); } }
        @keyframes pulseDot { 0%,100% { opacity:.35 } 50% { opacity:1 } }
        /* Tabs scroll but never show a bar — the strip is only ~30px tall. */
        .conv-tabstrip::-webkit-scrollbar { height: 0; }
        .conv-ctrl:hover { background: var(--bg-3); color: var(--ink); }
        .conv-new:hover { filter: brightness(.92); }
        .conv-tab-close:hover { background: var(--bg-3); color: var(--ink); }
        /* Row actions stay hidden until the row is hovered or something inside it has
           focus — the focus-within half is what keeps them reachable by keyboard. */
        .conv-row-actions { opacity: 0; transition: opacity .12s var(--ease); }
        .conv-row:hover .conv-row-actions,
        .conv-row:focus-within .conv-row-actions { opacity: 1; }
        .conv-row:hover { background: var(--bg-3) !important; }
        .conv-row-actions button:hover { background: var(--bg-2); color: var(--ink); }
      `}</style>
    </div>
  );
}
