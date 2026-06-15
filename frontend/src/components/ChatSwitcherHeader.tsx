"use client";

import { useRef, useState } from "react";
import { ChevronDown, Plus, MessageSquare, BookMarked, Check } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { newWritingChat } from "@/lib/chatActions";
import CollectionPickerModal from "@/components/CollectionPickerModal";
import AnchoredMenu from "@/components/AnchoredMenu";

/** Compact chat title + dropdown switcher + "new chat" menu, shown in the
 *  writing-mode ChatPanel header. The left ChatListPanel manages the full list;
 *  this is the quick in-panel switcher. */
export default function ChatSwitcherHeader({ projectId }: { projectId: string }) {
  const chats = useEditorStore((s) => s.writingChats);
  const activeId = useEditorStore((s) => s.activeWritingChatId);
  const setActive = useEditorStore((s) => s.setActiveWritingChatId);

  const [switcherOpen, setSwitcherOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const titleRef = useRef<HTMLButtonElement>(null);
  const plusRef = useRef<HTMLButtonElement>(null);

  const active = chats.find((c) => c.id === activeId);

  return (
    <>
      <div style={{ display: "flex", alignItems: "center", minWidth: 0 }}>
        <button
          ref={titleRef}
          onClick={() => { setSwitcherOpen((o) => !o); setMenuOpen(false); }}
          style={{
            display: "flex", alignItems: "center", gap: 4, maxWidth: 220, border: "none",
            background: "transparent", cursor: "pointer", color: "var(--ink-2)", fontSize: 12, padding: "2px 4px", borderRadius: 6,
          }}
        >
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{active?.title ?? "Latex AI Assistant"}</span>
          <ChevronDown size={13} style={{ flexShrink: 0 }} />
        </button>
      </div>
      <AnchoredMenu anchorRef={titleRef} open={switcherOpen} onClose={() => setSwitcherOpen(false)} align="left" width={240}>
        {chats.length === 0 && <div style={{ padding: 12, fontSize: 12, color: "var(--ink-3)" }}>No chats yet.</div>}
        {chats.map((c) => (
          <button
            key={c.id}
            onClick={() => { setActive(c.id); setSwitcherOpen(false); }}
            style={{ display: "flex", alignItems: "center", gap: 8, width: "100%", padding: "9px 12px", border: "none", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)", textAlign: "left" }}
          >
            <MessageSquare size={13} style={{ opacity: 0.6, flexShrink: 0 }} />
            <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.title}</span>
            {c.collectionRefs && c.collectionRefs.length > 0 && <BookMarked size={12} style={{ opacity: 0.6 }} />}
            {c.id === activeId && <Check size={13} style={{ color: "var(--accent)" }} />}
          </button>
        ))}
      </AnchoredMenu>

      <button
        ref={plusRef}
        title="New chat"
        onClick={() => { setMenuOpen((o) => !o); setSwitcherOpen(false); }}
        style={{ marginLeft: "auto", display: "grid", placeItems: "center", width: 24, height: 24, borderRadius: 6, border: "none", background: "transparent", cursor: "pointer", color: "var(--ink-2)" }}
      >
        <Plus size={15} />
      </button>
      <AnchoredMenu anchorRef={plusRef} open={menuOpen} onClose={() => setMenuOpen(false)} align="right" width={210}>
        <button onClick={async () => { setMenuOpen(false); await newWritingChat(projectId, { title: "New chat" }); }} style={menuItemStyle}>
          <MessageSquare size={14} /> Blank chat
        </button>
        <button onClick={() => { setMenuOpen(false); setPickerOpen(true); }} style={menuItemStyle}>
          <BookMarked size={14} /> Chat with collection…
        </button>
      </AnchoredMenu>

      {pickerOpen && (
        <CollectionPickerModal
          onClose={() => setPickerOpen(false)}
          onConfirm={async (refs) => { setPickerOpen(false); await newWritingChat(projectId, { title: "Collection chat", collectionRefs: refs }); }}
        />
      )}
    </>
  );
}

const menuItemStyle: React.CSSProperties = {
  display: "flex", alignItems: "center", gap: 10, width: "100%", padding: "10px 12px",
  border: "none", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)", textAlign: "left",
};
