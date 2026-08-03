"use client";

import { useEffect, useRef, useState } from "react";
import { Bot, Check, CornerDownRight, MessageSquare, Pencil, Trash2, Wand2 } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { getComments, createComment, resolveComment, deleteComment, editComment } from "@/lib/api";
import type { Comment } from "@/lib/types";

const COLORS = [
  "#7C6CF6", "#2BB673", "#E0833F", "#C94F7C",
  "#3A8FD6", "#B06AB3", "#E0A030", "#4CA8A0",
];

function nameToColor(name: string): string {
  let hash = 0;
  for (let i = 0; i < name.length; i++) {
    hash = ((hash << 5) - hash + name.charCodeAt(i)) | 0;
  }
  return COLORS[Math.abs(hash) % COLORS.length];
}

function timeAgo(isoString: string): string {
  const diff = Date.now() - new Date(isoString).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  return `${Math.floor(hrs / 24)}d`;
}

interface Props {
  projectId: string;
}

export default function CommentsPanel({ projectId }: Props) {
  const { myRole, comments, setComments, addComment: addCommentToStore, user } = useEditorStore();
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<"open" | "all" | "resolved">("open");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const scrollRef = useRef<HTMLDivElement>(null);

  const canComment = myRole === "owner" || myRole === "editor" || myRole === "commenter";

  // Comment-AI is a Pro-only feature per spec ("Plus: threaded comments,
  // no AI fix"). Two independent gates:
  //   1. canUseAI — role + plan + owner-pays check
  //   2. hasFeature("fix_all_comments_ai") — Pro tier required
  // We disable when EITHER is false and pick the more informative tooltip.
  const { canUseAI, aiTooltip, hasFeature } = useEntitlements();
  const commentAIDisabled = !canUseAI || !hasFeature("fix_all_comments_ai");
  const commentAITooltip = !canUseAI
    ? aiTooltip
    : "AI on comments is a Pro feature. Upgrade to Pro to unlock.";

  useEffect(() => {
    getComments(projectId)
      .then((data) => setComments(data.comments))
      .catch(console.error)
      .finally(() => setLoading(false));
  }, [projectId, setComments]);

  const handleResolve = async (id: string, resolved: boolean) => {
    try {
      await resolveComment(projectId, id, resolved);
      setComments(comments.map((c) => (c.id === id ? { ...c, resolved } : c)));
    } catch (e) {
      console.error(e);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await deleteComment(projectId, id);
      setComments(comments.filter((c) => c.id !== id));
    } catch (e) {
      console.error(e);
    }
  };

  const handleAskAI = (c: Comment) => {
    const lineInfo = c.lineNumber != null ? ` on line ${c.lineNumber}` : "";
    window.dispatchEvent(new CustomEvent("comment-ai-action", {
      detail: {
        message: `There is a comment${lineInfo} by ${c.userName}: "${c.content}". Can you explain what this means and how to address it?`,
        commentLine: c.lineNumber ?? undefined,
        commentText: c.content,
      },
    }));
  };

  const handleFixAI = (c: Comment) => {
    const lineInfo = c.lineNumber != null ? ` on line ${c.lineNumber}` : "";
    window.dispatchEvent(new CustomEvent("comment-ai-action", {
      detail: {
        message: `Please apply this requested change to the LaTeX${lineInfo}: "${c.content}"`,
        commentLine: c.lineNumber ?? undefined,
        commentText: c.content,
      },
    }));
  };

  const handleFixAllAI = () => {
    const openComments = comments.filter((c) => !c.resolved);
    if (openComments.length === 0) return;
    const lines = openComments.map((c, i) => {
      const loc = c.lineNumber != null ? ` [line ${c.lineNumber}]` : "";
      return `${i + 1}.${loc} by ${c.userName}: "${c.content}"`;
    });
    const message =
      `Here are all ${openComments.length} open comments on this LaTeX document. ` +
      `Please apply ALL requested changes in a single pass:\n\n` +
      lines.join("\n") +
      `\n\nApply every change to the LaTeX document.`;
    window.dispatchEvent(new CustomEvent("comment-ai-action", { detail: { message } }));
  };

  // Works for a thread root or any reply — the id decides which level to patch.
  const handleEdit = async (id: string, content: string) => {
    const previous = comments;
    // Optimistic: the textarea closes immediately, so a failure needs a rollback.
    setComments(
      comments.map((c) =>
        c.id === id
          ? { ...c, content }
          : { ...c, replies: c.replies.map((r) => (r.id === id ? { ...r, content } : r)) }
      )
    );
    try {
      await editComment(projectId, id, content);
    } catch (e) {
      console.error(e);
      setComments(previous);
    }
  };

  const handleReply = async (parentId: string) => {
    const text = (draft[parentId] || "").trim();
    if (!text) return;
    try {
      const comment = await createComment(projectId, text, undefined, parentId);
      setComments(
        comments.map((c) => (c.id === parentId ? { ...c, replies: [...c.replies, comment] } : c))
      );
      setDraft((d) => ({ ...d, [parentId]: "" }));
    } catch (e) {
      console.error(e);
    }
  };

  const openCount = comments.filter((c) => !c.resolved).length;
  const resolvedCount = comments.filter((c) => c.resolved).length;

  const list = comments.filter((c) =>
    filter === "all" ? true : filter === "resolved" ? c.resolved : !c.resolved
  );

  return (
    <>
      {/* Header */}
      <div style={{ padding: "12px 12px 8px" }}>
        <div
          style={{
            fontSize: 11,
            color: "var(--ink-3)",
            fontFamily: "var(--font-mono)",
            letterSpacing: ".08em",
            textTransform: "uppercase",
          }}
        >
          Comments
        </div>
        <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 2, fontFamily: "var(--font-mono)" }}>
          {openCount} open · {resolvedCount} resolved
        </div>
      </div>

      {/* Fix all button — shown disabled (not hidden) for non-owner/editor roles
          and for non-Pro plans, so users see the upsell. Backend rejects via
          the existing role gate + Pro feature gate independently. */}
      {openCount > 0 && (myRole === "owner" || myRole === "editor") && (
        <div style={{ padding: "0 10px 6px" }}>
          <button
            className="btn sm accent"
            onClick={handleFixAllAI}
            disabled={commentAIDisabled}
            title={commentAIDisabled ? commentAITooltip : undefined}
            style={{ width: "100%", gap: 4, display: "flex", alignItems: "center", justifyContent: "center" }}
          >
            <Wand2 size={12} />
            Fix all {openCount} comment{openCount !== 1 ? "s" : ""} with AI
          </button>
        </div>
      )}

      {/* Filter tabs */}
      <div style={{ padding: "0 10px 10px", display: "flex", gap: 4 }}>
        {(["open", "all", "resolved"] as const).map((v) => (
          <button
            key={v}
            className="btn sm"
            onClick={() => setFilter(v)}
            style={
              filter === v
                ? { background: "var(--ink)", color: "var(--bg)", borderColor: "var(--ink)", flex: 1 }
                : { flex: 1 }
            }
          >
            {v.charAt(0).toUpperCase() + v.slice(1)}
          </button>
        ))}
      </div>

      {/* Comment list */}
      <div
        ref={scrollRef}
        style={{
          flex: 1,
          overflow: "auto",
          padding: "4px 10px 12px",
          borderTop: "1px solid var(--rule)",
        }}
      >
        {loading && (
          <div style={{ padding: "28px 12px", textAlign: "center", color: "var(--ink-4)", fontSize: 12 }}>
            Loading…
          </div>
        )}

        {!loading && list.length === 0 && (
          <div style={{ padding: "28px 12px", textAlign: "center", color: "var(--ink-4)", fontSize: 12 }}>
            <div style={{ opacity: 0.6 }}>
              <MessageSquare size={20} style={{ margin: "0 auto" }} />
            </div>
            <div style={{ marginTop: 6 }}>No {filter} comments</div>
            <div style={{ fontSize: 10.5, marginTop: 3 }}>
              Select text in the editor to start a thread
            </div>
          </div>
        )}

        {list.map((c) => (
          <CommentCard
            key={c.id}
            comment={c}
            canComment={canComment}
            currentUserId={user?.id}
            draft={draft[c.id] || ""}
            onDraftChange={(v) => setDraft((d) => ({ ...d, [c.id]: v }))}
            onResolve={handleResolve}
            onReply={() => handleReply(c.id)}
            onDelete={handleDelete}
            onEdit={handleEdit}
            onAskAI={handleAskAI}
            onFixAI={handleFixAI}
            aiDisabled={commentAIDisabled}
            aiTooltip={commentAITooltip}
          />
        ))}
      </div>
    </>
  );
}

/** Comment text that swaps to a textarea while `editing`. Used for both thread
 *  roots and replies — `fontSize` is the only visual difference between them. */
function CommentBody({
  content,
  editing,
  fontSize,
  onSave,
  onCancel,
}: {
  content: string;
  editing: boolean;
  fontSize: number;
  onSave: (next: string) => void;
  onCancel: () => void;
}) {
  if (!editing) {
    return (
      <div style={{ fontSize, color: "var(--ink-2)", lineHeight: 1.5, whiteSpace: "pre-wrap" }}>
        {content}
      </div>
    );
  }
  // Mounted only while editing, so the draft starts from the current text on
  // every open without an effect to resync it.
  return <CommentEditor initial={content} fontSize={fontSize} onSave={onSave} onCancel={onCancel} />;
}

function CommentEditor({
  initial,
  fontSize,
  onSave,
  onCancel,
}: {
  initial: string;
  fontSize: number;
  onSave: (next: string) => void;
  onCancel: () => void;
}) {
  const [text, setText] = useState(initial);
  const trimmed = text.trim();

  return (
    // The card is click-to-reveal-in-editor; keep those clicks off the form.
    <div onClick={(e) => e.stopPropagation()} style={{ display: "flex", flexDirection: "column", gap: 5 }}>
      <textarea
        className="input"
        value={text}
        autoFocus
        rows={2}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            if (trimmed) onSave(trimmed);
          } else if (e.key === "Escape") {
            onCancel();
          }
        }}
        style={{
          fontSize,
          padding: "6px 8px",
          lineHeight: 1.45,
          fontFamily: "inherit",
          resize: "vertical",
          width: "100%",
        }}
      />
      <div style={{ display: "flex", gap: 5, justifyContent: "flex-end" }}>
        <button className="btn sm" onClick={onCancel}>
          Cancel
        </button>
        <button
          className="btn sm accent"
          disabled={!trimmed || trimmed === initial}
          onClick={() => onSave(trimmed)}
        >
          Save
        </button>
      </div>
    </div>
  );
}

function CommentCard({
  comment,
  canComment,
  currentUserId,
  draft,
  onDraftChange,
  onResolve,
  onReply,
  onDelete,
  onEdit,
  onAskAI,
  onFixAI,
  aiDisabled,
  aiTooltip,
}: {
  comment: Comment;
  canComment: boolean;
  currentUserId?: string;
  draft: string;
  onDraftChange: (v: string) => void;
  onResolve: (id: string, resolved: boolean) => void;
  onReply: () => void;
  onDelete: (id: string) => void;
  onEdit: (id: string, content: string) => void;
  onAskAI: (c: Comment) => void;
  onFixAI: (c: Comment) => void;
  // External role/plan gate for the per-comment AI buttons. When true,
  // both Ask AI and Fix AI are disabled; `aiTooltip` explains why.
  aiDisabled: boolean;
  aiTooltip: string;
}) {
  const color = nameToColor(comment.userName);
  const initials = (comment.userName || "?").slice(0, 2).toUpperCase();
  // Which body is in edit mode — the thread root (comment.id) or one reply id.
  const [editingId, setEditingId] = useState<string | null>(null);
  const isMine = currentUserId === comment.userId;

  return (
    <div
      style={{
        background: "var(--bg)",
        border: `1px solid var(--rule)`,
        borderRadius: 10,
        padding: 10,
        marginTop: 10,
        opacity: comment.resolved ? 0.62 : 1,
        transition: "all .18s var(--ease)",
        cursor: comment.lineNumber != null ? "pointer" : "default",
      }}
      onClick={() => {
        if (comment.lineNumber != null) {
          // Pass the precise anchor so the editor flashes the EXACT commented span,
          // not the whole line. `word` (the original selected text) is a drift-safe
          // fallback; older comments without an anchor fall back to a line highlight.
          window.dispatchEvent(
            new CustomEvent("reveal-comment-line", {
              detail: {
                line: comment.lineNumber,
                col: comment.startCol ?? undefined,
                endLine: comment.endLine ?? undefined,
                endCol: comment.endCol ?? undefined,
                word: comment.selectedText ?? undefined,
              },
            })
          );
        }
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 7 }}>
        <div
          style={{
            width: 22,
            height: 22,
            borderRadius: "50%",
            background: color,
            color: "white",
            fontWeight: 700,
            fontSize: 9,
            display: "grid",
            placeItems: "center",
            flexShrink: 0,
          }}
        >
          {initials}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)" }}>{comment.userName}</div>
          <div style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
            {comment.lineNumber != null && `line ${comment.lineNumber} · `}
            {timeAgo(comment.createdAt)} ago
            {comment.resolved && " · resolved"}
          </div>
        </div>
        {!comment.resolved && (
          <>
            <button
              className="btn icon ghost sm"
              onClick={(e) => { e.stopPropagation(); onAskAI(comment); }}
              disabled={aiDisabled}
              title={aiDisabled ? aiTooltip : "Ask AI about this comment"}
              style={{ color: "var(--accent)" }}
            >
              <Bot size={13} />
            </button>
            <button
              className="btn icon ghost sm"
              onClick={(e) => { e.stopPropagation(); onFixAI(comment); }}
              disabled={aiDisabled}
              title={aiDisabled ? aiTooltip : "Fix with AI"}
              style={{ color: "var(--warn)" }}
            >
              <Wand2 size={13} />
            </button>
          </>
        )}
        {isMine && (
          <>
            <button
              className="btn icon ghost sm"
              onClick={(e) => {
                e.stopPropagation();
                setEditingId(editingId === comment.id ? null : comment.id);
              }}
              title="Edit comment"
            >
              <Pencil size={13} />
            </button>
            <button
              className="btn icon ghost sm"
              onClick={(e) => { e.stopPropagation(); onDelete(comment.id); }}
              title="Delete comment"
              style={{ color: "var(--err)" }}
            >
              <Trash2 size={13} />
            </button>
          </>
        )}
        <button
          className="btn icon ghost sm"
          onClick={(e) => { e.stopPropagation(); onResolve(comment.id, !comment.resolved); }}
          title={comment.resolved ? "Reopen" : "Resolve"}
          style={comment.resolved ? { color: "var(--ok)" } : {}}
        >
          <Check size={13} />
        </button>
      </div>

      {/* Body */}
      <CommentBody
        content={comment.content}
        editing={editingId === comment.id}
        fontSize={12.5}
        onSave={(next) => { onEdit(comment.id, next); setEditingId(null); }}
        onCancel={() => setEditingId(null)}
      />

      {/* Replies */}
      {comment.replies.length > 0 && (
        <div
          style={{
            marginTop: 8,
            paddingLeft: 8,
            borderLeft: "2px solid var(--rule)",
            display: "flex",
            flexDirection: "column",
            gap: 6,
          }}
        >
          {comment.replies.map((r, i) => {
            const rColor = nameToColor(r.userName);
            const rInitials = (r.userName || "?").slice(0, 2).toUpperCase();
            return (
              <div key={r.id || i} style={{ display: "flex", gap: 7 }}>
                <div
                  style={{
                    width: 18,
                    height: 18,
                    borderRadius: "50%",
                    background: rColor,
                    color: "white",
                    fontWeight: 700,
                    fontSize: 8,
                    display: "grid",
                    placeItems: "center",
                    flexShrink: 0,
                  }}
                >
                  {rInitials}
                </div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 10.5, color: "var(--ink-3)", display: "flex", alignItems: "center", gap: 4 }}>
                    <span style={{ fontWeight: 600, color: "var(--ink-2)" }}>{r.userName}</span>
                    {" · "}{timeAgo(r.createdAt)}
                    {currentUserId === r.userId && (
                      <button
                        className="btn icon ghost sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          setEditingId(editingId === r.id ? null : r.id);
                        }}
                        title="Edit reply"
                        style={{ marginLeft: "auto" }}
                      >
                        <Pencil size={11} />
                      </button>
                    )}
                  </div>
                  <CommentBody
                    content={r.content}
                    editing={editingId === r.id}
                    fontSize={12}
                    onSave={(next) => { onEdit(r.id, next); setEditingId(null); }}
                    onCancel={() => setEditingId(null)}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Reply input */}
      {canComment && !comment.resolved && (
        <div style={{ marginTop: 8, display: "flex", gap: 5 }}>
          <input
            className="input"
            placeholder="Reply…"
            value={draft}
            onChange={(e) => onDraftChange(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && onReply()}
            style={{ padding: "5px 8px", fontSize: 11.5 }}
          />
          <button
            className="btn sm accent icon"
            disabled={!draft.trim()}
            onClick={onReply}
          >
            <CornerDownRight size={13} />
          </button>
        </div>
      )}
    </div>
  );
}
