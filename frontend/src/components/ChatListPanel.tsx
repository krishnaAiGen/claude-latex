"use client";

import { useRef, useState } from "react";
import { Plus, MessageSquare, Trash2, Pencil, BookMarked, GitFork } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { newWritingChat, deleteWritingChat, renameWritingChat } from "@/lib/chatActions";
import CollectionPickerModal from "@/components/CollectionPickerModal";
import AnchoredMenu from "@/components/AnchoredMenu";

/** Left-sidebar panel listing the project's writing-mode chats. Switch, create
 *  (blank / with collection), rename, and delete conversations. */
export default function ChatListPanel({ projectId }: { projectId: string }) {
  const chats = useEditorStore((s) => s.writingChats);
  const activeId = useEditorStore((s) => s.activeWritingChatId);
  const setActive = useEditorStore((s) => s.setActiveWritingChatId);

  const [menuOpen, setMenuOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const plusRef = useRef<HTMLButtonElement>(null);

  const startRename = (id: string, title: string) => { setEditingId(id); setDraft(title); };
  const commitRename = async (id: string) => {
    if (draft.trim()) await renameWritingChat(projectId, id, draft);
    setEditingId(null);
  };

  return (
    <div style={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", background: "var(--bg-2)" }}>
      <div style={{ display: "flex", alignItems: "center", padding: "10px 12px", borderBottom: "1px solid var(--rule)" }}>
        <span style={{ fontSize: 12, fontWeight: 700, letterSpacing: ".04em", textTransform: "uppercase", color: "var(--ink-3)" }}>Chats</span>
        <button
          ref={plusRef}
          title="New chat"
          onClick={() => setMenuOpen((o) => !o)}
          style={{ marginLeft: "auto", display: "grid", placeItems: "center", width: 26, height: 26, borderRadius: 6, border: "none", background: "transparent", cursor: "pointer", color: "var(--ink-2)" }}
        >
          <Plus size={16} />
        </button>
        <AnchoredMenu anchorRef={plusRef} open={menuOpen} onClose={() => setMenuOpen(false)} align="right" width={210}>
          <button onClick={async () => { setMenuOpen(false); await newWritingChat(projectId, { title: "New chat" }); }} style={menuItemStyle}>
            <MessageSquare size={14} /> Blank chat
          </button>
          <button onClick={() => { setMenuOpen(false); setPickerOpen(true); }} style={menuItemStyle}>
            <BookMarked size={14} /> Chat with collection…
          </button>
        </AnchoredMenu>
      </div>

      <div style={{ flex: 1, overflowY: "auto", padding: 6 }}>
        {chats.length === 0 && (
          <div style={{ padding: 14, fontSize: 13, color: "var(--ink-3)" }}>No chats yet.</div>
        )}
        {chats.map((c) => {
          const active = c.id === activeId;
          return (
            <div
              key={c.id}
              onClick={() => !editingId && setActive(c.id)}
              style={{
                display: "flex", alignItems: "center", gap: 8, padding: "8px 10px", borderRadius: 8, cursor: "pointer",
                background: active ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
                color: active ? "var(--accent)" : "var(--ink)", marginBottom: 2,
              }}
              onMouseEnter={(e) => { if (!active) (e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 6%, transparent)"); }}
              onMouseLeave={(e) => { if (!active) (e.currentTarget.style.background = "transparent"); }}
            >
              {c.forkedFromChatId ? <GitFork size={14} style={{ flexShrink: 0, opacity: 0.7 }} /> : <MessageSquare size={14} style={{ flexShrink: 0, opacity: 0.7 }} />}
              {editingId === c.id ? (
                <input
                  autoFocus
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onBlur={() => commitRename(c.id)}
                  onKeyDown={(e) => { if (e.key === "Enter") commitRename(c.id); if (e.key === "Escape") setEditingId(null); }}
                  onClick={(e) => e.stopPropagation()}
                  style={{ flex: 1, fontSize: 13, background: "var(--bg-1)", border: "1px solid var(--accent)", borderRadius: 5, padding: "2px 6px", color: "var(--ink)" }}
                />
              ) : (
                <span style={{ flex: 1, fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.title}</span>
              )}
              {c.collectionRefs && c.collectionRefs.length > 0 && (
                <BookMarked size={12} style={{ flexShrink: 0, opacity: 0.6 }} aria-label="collection-scoped" />
              )}
              {editingId !== c.id && (
                <>
                  <button title="Rename" onClick={(e) => { e.stopPropagation(); startRename(c.id, c.title); }} style={rowBtnStyle}>
                    <Pencil size={13} />
                  </button>
                  <button
                    title="Delete chat"
                    onClick={(e) => { e.stopPropagation(); if (confirm(`Delete "${c.title}"? This permanently removes its messages.`)) deleteWritingChat(projectId, c.id); }}
                    style={rowBtnStyle}
                  >
                    <Trash2 size={13} />
                  </button>
                </>
              )}
            </div>
          );
        })}
      </div>

      {pickerOpen && (
        <CollectionPickerModal
          onClose={() => setPickerOpen(false)}
          onConfirm={async (refs) => {
            setPickerOpen(false);
            await newWritingChat(projectId, { title: "Collection chat", collectionRefs: refs });
          }}
        />
      )}
    </div>
  );
}

const menuItemStyle: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 10, width: "100%", padding: "10px 12px",
  border: "none", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)", textAlign: "left",
};

const rowBtnStyle: React.CSSProperties = {
  display: "grid", placeItems: "center", width: 22, height: 22, borderRadius: 5,
  border: "none", background: "transparent", cursor: "pointer", color: "var(--ink-3)", flexShrink: 0,
};
