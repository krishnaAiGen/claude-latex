"use client";

import { useState } from "react";
import { ChevronDown, Plus, MessageSquare, Check } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { createReviewSession } from "@/lib/api";

/** Title + dropdown switcher + "new chat" for a review's chat sessions. Every
 *  session is review-aware (the agent loads the review's findings regardless).
 *  No collection picker in review (per product decision). */
export default function ReviewChatSwitcher() {
  const sessions = useEditorStore((s) => s.reviewChatSessions);
  const activeId = useEditorStore((s) => s.activeReviewSessionId);
  const setActive = useEditorStore((s) => s.setActiveReviewSessionId);
  const addSession = useEditorStore((s) => s.addReviewChatSession);
  const reviewId = useEditorStore((s) => s.reviewId);
  const projectId = useEditorStore((s) => s.currentProjectId);
  const [open, setOpen] = useState(false);

  const active = sessions.find((s) => s.id === activeId);

  const newChat = async () => {
    if (!projectId || !reviewId) return;
    const s = await createReviewSession(projectId, reviewId, "New chat");
    addSession(s);
    setActive(s.id);
  };

  return (
    <>
      <div style={{ position: "relative", minWidth: 0 }}>
        <button
          onClick={() => setOpen((o) => !o)}
          style={{ display: "flex", alignItems: "center", gap: 4, maxWidth: 200, border: "none", background: "transparent", cursor: "pointer", color: "var(--ink)", fontSize: 13, fontWeight: 600, padding: 0 }}
        >
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{active?.title ?? "Review assistant"}</span>
          <ChevronDown size={13} style={{ flexShrink: 0, opacity: 0.7 }} />
        </button>
        <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginTop: 1 }}>knows your review + benchmarks</div>
        {open && (
          <>
            <div onClick={() => setOpen(false)} style={{ position: "fixed", inset: 0, zIndex: 50 }} />
            <div style={{ position: "absolute", left: 0, top: 24, zIndex: 51, minWidth: 220, maxHeight: 300, overflowY: "auto", background: "var(--bg-1)", border: "1px solid var(--rule)", borderRadius: 10, boxShadow: "0 8px 28px rgba(0,0,0,.22)" }}>
              {sessions.length === 0 && <div style={{ padding: 12, fontSize: 12, color: "var(--ink-3)" }}>No chats yet.</div>}
              {sessions.map((s) => (
                <button
                  key={s.id}
                  onClick={() => { setActive(s.id); setOpen(false); }}
                  style={{ display: "flex", alignItems: "center", gap: 8, width: "100%", padding: "9px 12px", border: "none", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)", textAlign: "left" }}
                >
                  <MessageSquare size={13} style={{ opacity: 0.6, flexShrink: 0 }} />
                  <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{s.title}</span>
                  {s.id === activeId && <Check size={13} style={{ color: "var(--accent-3)" }} />}
                </button>
              ))}
            </div>
          </>
        )}
      </div>
      <button className="btn ghost icon sm" title="New chat" onClick={newChat}><Plus size={14} /></button>
    </>
  );
}
