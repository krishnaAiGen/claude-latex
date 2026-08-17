"use client";

/**
 * The New-chat dialog, and the "bring things in" dialog for an existing chat.
 *
 * Two INDEPENDENT things can be brought across, and ticking both brings both:
 *   • Papers  — from the whole project library, or from one other chat. Papers are
 *               LINKED, not copied: one row, shared PDF/notes/pin across chats.
 *   • Messages — a copy of another chat's transcript, so the new chat opens mid
 *               discussion. A snapshot; the two chats diverge from here.
 *
 * In `create` mode the chat is created only when you confirm, so cancelling leaves
 * nothing behind. Confirming with nothing ticked is the "start clean" path.
 */
import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { X, Library, MessageSquare, FileText, Loader2 } from "lucide-react";
import { fetchResearchPapers, type ConversationSeed } from "@/lib/api";
import type { ResearchConversationData } from "@/lib/types";

interface Props {
  projectId: string;
  mode: "create" | "import";
  // `import` mode only: the chat receiving the content.
  targetConversationId?: string;
  conversations: ResearchConversationData[];
  busy?: boolean;
  error?: string | null;
  onCancel: () => void;
  onConfirm: (seed: ConversationSeed) => void;
}

const PAPERS_LIBRARY = "__library__";

export default function ConversationSeedModal({
  projectId, mode, targetConversationId, conversations, busy, error, onCancel, onConfirm,
}: Props) {
  const [wantPapers, setWantPapers] = useState(false);
  const [papersFrom, setPapersFrom] = useState<string>(PAPERS_LIBRARY);
  const [wantMessages, setWantMessages] = useState(false);
  const [messagesFrom, setMessagesFrom] = useState<string>("");
  const [projectTotal, setProjectTotal] = useState<number | null>(null);

  // Chats we can copy FROM (never the one we're importing into).
  const sources = useMemo(
    () => conversations.filter((c) => c.id !== targetConversationId),
    [conversations, targetConversationId],
  );

  // Project-wide total: no conversation_id, limit=1 — we only want `total`.
  useEffect(() => {
    let cancelled = false;
    fetchResearchPapers(projectId, undefined, { limit: 1, offset: 0 })
      .then((r) => { if (!cancelled) setProjectTotal(r.total); })
      .catch(() => { if (!cancelled) setProjectTotal(null); });
    return () => { cancelled = true; };
  }, [projectId]);

  // Default the message source to the most recent chat that actually has messages.
  useEffect(() => {
    if (messagesFrom) return;
    const withMessages = sources.find((c) => c.user_message_count > 0) || sources[0];
    if (withMessages) setMessagesFrom(withMessages.id);
  }, [sources, messagesFrom]);

  const submit = () => {
    if (busy) return;
    const seed: ConversationSeed = {};
    if (wantPapers) {
      if (papersFrom === PAPERS_LIBRARY) {
        seed.papers_source = "project";
      } else {
        seed.papers_source = "conversation";
        seed.papers_conversation_id = papersFrom;
      }
    }
    if (wantMessages && messagesFrom) seed.messages_from = messagesFrom;
    onConfirm(seed);
  };

  const nothingPicked = !wantPapers && !wantMessages;
  const confirmLabel = mode === "create"
    ? (nothingPicked ? "Start clean" : "Create chat")
    : "Bring in";

  const card: React.CSSProperties = {
    display: "flex", flexDirection: "column", gap: 8, padding: "10px 11px",
    borderRadius: 9, border: "1px solid var(--rule)", background: "var(--bg-2)",
  };
  const selectStyle: React.CSSProperties = {
    width: "100%", padding: "5px 7px", borderRadius: 6, fontSize: 11.5,
    fontFamily: "var(--font-ui)", color: "var(--ink)", background: "var(--paper)",
    border: "1px solid var(--rule)", outline: "none",
  };
  const labelRow: React.CSSProperties = {
    display: "flex", alignItems: "center", gap: 8, cursor: "pointer",
    fontFamily: "var(--font-ui)", fontSize: 12.5, fontWeight: 600, color: "var(--ink)",
  };

  return createPortal(
    <>
      <div onMouseDown={onCancel} style={{ position: "fixed", inset: 0, background: "rgba(26,24,20,0.28)", zIndex: 99998 }} />
      <div
        role="dialog"
        aria-label={mode === "create" ? "New chat" : "Bring into this chat"}
        style={{
          position: "fixed", top: "50%", left: "50%", transform: "translate(-50%,-50%)",
          width: "min(430px, calc(100vw - 32px))", maxHeight: "min(80vh, 640px)",
          display: "flex", flexDirection: "column", zIndex: 99999,
          background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
          boxShadow: "0 16px 40px -12px rgba(26,24,20,0.34)",
        }}
      >
        <div style={{ padding: "11px 13px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ flex: 1, fontSize: 12.5, fontWeight: 700, fontFamily: "var(--font-ui)", color: "var(--ink)" }}>
            {mode === "create" ? "New chat" : "Bring into this chat"}
          </span>
          <button onClick={onCancel} className="btn ghost sm icon" aria-label="Close"><X size={12} /></button>
        </div>

        <div style={{ padding: "11px 13px", overflowY: "auto", display: "flex", flexDirection: "column", gap: 9 }}>
          {mode === "create" && (
            <div style={{ fontSize: 11.5, color: "var(--ink-3)", fontFamily: "var(--font-ui)", lineHeight: 1.5 }}>
              A new chat starts empty. Tick anything you want carried over — or just start clean.
            </div>
          )}

          {/* ── Papers ── */}
          <div style={card}>
            <label style={labelRow}>
              <input type="checkbox" checked={wantPapers} onChange={(e) => setWantPapers(e.target.checked)} />
              <FileText size={13} style={{ color: "var(--accent)" }} />
              <span style={{ flex: 1 }}>Papers</span>
            </label>
            {wantPapers && (
              <select value={papersFrom} onChange={(e) => setPapersFrom(e.target.value)} style={selectStyle}>
                <option value={PAPERS_LIBRARY}>
                  Entire project library{projectTotal != null ? ` — ${projectTotal} papers` : ""}
                </option>
                {sources.map((c) => (
                  <option key={c.id} value={c.id}>{c.title} — {c.paper_count} papers</option>
                ))}
              </select>
            )}
            {wantPapers && (
              <div style={{ fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.45 }}>
                Shared, not duplicated — PDFs, notes and pins stay attached to the same paper everywhere.
              </div>
            )}
          </div>

          {/* ── Conversation ── */}
          <div style={{ ...card, opacity: sources.length ? 1 : 0.55 }}>
            <label style={{ ...labelRow, cursor: sources.length ? "pointer" : "default" }}>
              <input
                type="checkbox"
                checked={wantMessages}
                disabled={!sources.length}
                onChange={(e) => setWantMessages(e.target.checked)}
              />
              <MessageSquare size={13} style={{ color: "var(--accent-2)" }} />
              <span style={{ flex: 1 }}>Conversation</span>
            </label>
            {!sources.length ? (
              <div style={{ fontSize: 10.5, color: "var(--ink-4)" }}>No other chat to copy from yet.</div>
            ) : wantMessages && (
              <>
                <select value={messagesFrom} onChange={(e) => setMessagesFrom(e.target.value)} style={selectStyle}>
                  {sources.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.title} — {c.user_message_count} message{c.user_message_count === 1 ? "" : "s"}
                    </option>
                  ))}
                </select>
                <div style={{ fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.45 }}>
                  Copies the transcript so this chat opens mid-discussion. A snapshot — the two
                  chats diverge from here.
                </div>
              </>
            )}
          </div>

          {mode === "create" && !nothingPicked && (
            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-ui)" }}>
              <Library size={11} />
              Bringing {[wantPapers && "papers", wantMessages && "conversation"].filter(Boolean).join(" + ")}.
            </div>
          )}
        </div>

        <div style={{ padding: "9px 13px", borderTop: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ flex: 1, fontSize: 11, color: "var(--err)", fontFamily: "var(--font-ui)" }}>{error || ""}</span>
          <button className="btn ghost sm" onClick={onCancel} disabled={busy}>Cancel</button>
          <button
            className="btn sm"
            onClick={submit}
            disabled={busy || (mode === "import" && nothingPicked)}
            style={{
              opacity: busy || (mode === "import" && nothingPicked) ? 0.55 : 1,
              display: "flex", alignItems: "center", gap: 5,
            }}
          >
            {busy && <Loader2 size={12} style={{ animation: "spin .8s linear infinite" }} />}
            {confirmLabel}
          </button>
        </div>
        <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
      </div>
    </>,
    document.body,
  );
}
