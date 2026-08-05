"use client";

/**
 * Chat tabs for the research header.
 *
 * Lives in the shared 44px header (ResearchModeWrapper) so it is visible in every
 * submode — read, search, visualize — not just the chat pane. That header is tight, so
 * at most `INLINE_MAX` tabs render inline; the rest are reachable through "All chats".
 *
 * The strip is right-aligned in that header and owns its own controls: the tabs, an
 * "All chats" browser (every chat, searchable — not just the ones that didn't fit),
 * and New. It used to sit on the LEFT with New living over in the chat sidebar, which
 * split one concept across two corners of the screen.
 */
import { useEffect, useRef, useState } from "react";
import { ChevronDown, Pencil, Trash2, Library, Loader2, Plus, List, Search, X } from "lucide-react";
import type { ResearchConversationData } from "@/lib/types";

const INLINE_MAX = 4;

interface Props {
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
  conversations, activeId, runningIds, canEdit,
  onSelect, onRename, onDelete, onImport, onNew,
}: Props) {
  const [menuFor, setMenuFor] = useState<string | null>(null);
  // Delete confirms INLINE, inside this menu. A window.confirm() blocks the whole page
  // and renders the panel behind it as its empty state, which read like the chat had
  // already been deleted before you'd answered.
  const [confirmDeleteFor, setConfirmDeleteFor] = useState<string | null>(null);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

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

  // Keep the active chat reachable: if it sits past the inline cut, swap it in.
  let inline = conversations.slice(0, INLINE_MAX);
  const overflow = conversations.slice(INLINE_MAX);
  if (activeId && overflow.some((c) => c.id === activeId)) {
    const active = conversations.find((c) => c.id === activeId)!;
    inline = [...inline.slice(0, INLINE_MAX - 1), active];
  }
  // The browser lists EVERY chat; `inline` only decides what the strip shows.
  const q = query.trim().toLowerCase();
  const filtered = q
    ? conversations.filter((c) => c.title.toLowerCase().includes(q))
    : conversations;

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
                if (!canEdit) return;
                setBrowserOpen(false);
                setConfirmDeleteFor(null);
                setMenuFor(menuFor === c.id ? null : c.id);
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
              <div
                className="card animate-fadeIn"
                style={{
                  position: "absolute", top: "calc(100% + 5px)", left: 0, zIndex: 50,
                  minWidth: confirmDeleteFor === c.id ? 244 : 168, padding: "4px 0",
                }}
              >
                {confirmDeleteFor === c.id ? (
                  <div style={{ padding: "8px 11px", display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink)", lineHeight: 1.5 }}>
                      Delete <strong>{c.title}</strong>?
                    </div>
                    <div style={{ fontFamily: "var(--font-ui)", fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.5 }}>
                      {c.paper_count > 0
                        ? `Papers used only by this chat are removed (${c.paper_count} here). Pinned papers, notes and attached PDFs move to your first chat.`
                        : "This chat has no papers of its own."}
                    </div>
                    <div style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                      <button
                        className="btn ghost sm"
                        onClick={() => setConfirmDeleteFor(null)}
                      >
                        Cancel
                      </button>
                      <button
                        className="btn sm"
                        style={{ background: "var(--err)", color: "#fff", borderColor: "var(--err)" }}
                        onClick={() => { setConfirmDeleteFor(null); setMenuFor(null); onDelete(c.id); }}
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <button style={menuItem} onClick={() => { setMenuFor(null); setDraft(c.title); setEditingId(c.id); }}>
                      <Pencil size={11} /> Rename
                    </button>
                    <button style={menuItem} onClick={() => { setMenuFor(null); onImport(c.id); }}>
                      <Library size={11} /> Bring papers or chat in…
                    </button>
                    <button
                      style={{ ...menuItem, color: "var(--err)" }}
                      onClick={() => setConfirmDeleteFor(c.id)}
                    >
                      <Trash2 size={11} /> Delete chat
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}

      {/* All chats — EVERY chat, searchable. The old control was a "+N" that only
          listed the ones that didn't fit inline, so with four or fewer chats there
          was no way to see the set at all. */}
      <div style={{ position: "relative", flexShrink: 0 }}>
        <button
          style={{ ...tabStyle(false), gap: 4 }}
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
          <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-4)" }}>
            {conversations.length}
          </span>
        </button>
        {browserOpen && (
          <div
            className="card animate-fadeIn"
            style={{
              position: "absolute", top: "calc(100% + 5px)", right: 0, zIndex: 50,
              width: 268, padding: 0, overflow: "hidden",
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
                  // Enter opens the only remaining match — the point of typing.
                  if (e.key === "Enter" && filtered.length > 0) {
                    e.preventDefault();
                    setBrowserOpen(false);
                    onSelect(filtered[0].id);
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
                  style={{ appearance: "none", border: "none", background: "transparent", cursor: "pointer", color: "var(--ink-4)", display: "grid", placeItems: "center", padding: 0 }}
                >
                  <X size={11} />
                </button>
              )}
            </div>
            <div style={{ maxHeight: 300, overflowY: "auto", padding: "4px 0" }}>
              {filtered.length === 0 ? (
                <div style={{ padding: "10px 11px", fontFamily: "var(--font-ui)", fontSize: 11.5, color: "var(--ink-4)" }}>
                  No chat matches “{query}”.
                </div>
              ) : (
                filtered.map((c) => {
                  const active = c.id === activeId;

                  // Renaming in place: the row becomes the input, so the chat you are
                  // renaming stays where it is in the list.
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

                  // Deleting confirms INLINE, same as the tab menu — a window.confirm
                  // blocks the page and renders this panel behind it as its empty state.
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
                      style={{
                        display: "flex", alignItems: "center",
                        background: active ? "var(--bg-3)" : "transparent",
                      }}
                    >
                      <button
                        style={{ ...menuItem, flex: 1, minWidth: 0, fontWeight: active ? 700 : 500 }}
                        title={`${c.title} — ${c.paper_count} paper${c.paper_count === 1 ? "" : "s"}`}
                        onClick={() => { setBrowserOpen(false); onSelect(c.id); }}
                      >
                        {runningIds.includes(c.id) && (
                          <Loader2 size={9} style={{ animation: "spin .8s linear infinite", color: "var(--accent-2)", flexShrink: 0 }} />
                        )}
                        <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>{c.title}</span>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ink-4)" }}>{c.paper_count}</span>
                      </button>
                      {canEdit && (
                        // Revealed on row hover/focus — always-on icons turn a list of
                        // chats into a wall of buttons.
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
        style={{ ...tabStyle(false), gap: 4, color: canEdit ? "var(--ink-2)" : "var(--ink-4)", cursor: canEdit ? "pointer" : "not-allowed" }}
        title={canEdit ? "New chat — starts empty; you choose what to bring over" : "Collections are not available on your plan"}
        onClick={() => { if (canEdit) onNew(); }}
        disabled={!canEdit}
      >
        <Plus size={11} /> New
      </button>

      <style>{`
        @keyframes spin { to { transform: rotate(360deg); } }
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
