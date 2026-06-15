"use client";

import { useState } from "react";
import { ChevronDown, Plus, MessageSquare, Check, Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { createChat } from "@/lib/api";

/** Title + dropdown switcher + "new chat" for research-mode conversations.
 *  Research chats are communal (shared by the project's editors). */
export default function ResearchChatSwitcher({ projectId }: { projectId: string }) {
  const chats = useEditorStore((s) => s.researchChats);
  const activeId = useEditorStore((s) => s.activeResearchChatId);
  const setActive = useEditorStore((s) => s.setActiveResearchChatId);
  const addChat = useEditorStore((s) => s.addResearchChat);
  const [open, setOpen] = useState(false);

  const active = chats.find((c) => c.id === activeId);

  const newChat = async () => {
    const c = await createChat(projectId, { mode: "research", title: "New chat" });
    addChat(c);
    setActive(c.id);
  };

  return (
    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
      <div style={{ position: "relative", display: "flex", alignItems: "center", minWidth: 0 }}>
        <Sparkles size={13} style={{ color: "var(--accent)", flexShrink: 0 }} />
        <button
          onClick={() => setOpen((o) => !o)}
          style={{ display: "flex", alignItems: "center", gap: 4, marginLeft: 6, maxWidth: 200, border: "none", background: "transparent", cursor: "pointer", color: "var(--ink)", fontSize: 13, fontWeight: 600, padding: 0 }}
        >
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{active?.title ?? "Research assistant"}</span>
          <ChevronDown size={13} style={{ flexShrink: 0, opacity: 0.7 }} />
        </button>
        {open && (
          <>
            <div onClick={() => setOpen(false)} style={{ position: "fixed", inset: 0, zIndex: 50 }} />
            <div style={{ position: "absolute", left: 0, top: 24, zIndex: 51, minWidth: 220, maxHeight: 300, overflowY: "auto", background: "var(--bg-1)", border: "1px solid var(--rule)", borderRadius: 10, boxShadow: "0 8px 28px rgba(0,0,0,.22)" }}>
              {chats.length === 0 && <div style={{ padding: 12, fontSize: 12, color: "var(--ink-3)" }}>No chats yet.</div>}
              {chats.map((c) => (
                <button
                  key={c.id}
                  onClick={() => { setActive(c.id); setOpen(false); }}
                  style={{ display: "flex", alignItems: "center", gap: 8, width: "100%", padding: "9px 12px", border: "none", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)", textAlign: "left" }}
                >
                  <MessageSquare size={13} style={{ opacity: 0.6, flexShrink: 0 }} />
                  <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.title}</span>
                  {c.id === activeId && <Check size={13} style={{ color: "var(--accent)" }} />}
                </button>
              ))}
            </div>
          </>
        )}
      </div>
      <button className="btn ghost icon sm" title="New chat" onClick={newChat}><Plus size={12} /></button>
    </div>
  );
}
