"use client";

import { useState } from "react";
import { ThumbsUp, ThumbsDown, Check } from "lucide-react";
import { submitMessageFeedback, type FeedbackPayload } from "@/lib/api";

interface Props {
  messageId: string;
  mode: FeedbackPayload["mode"];
  model?: string | null;
  conversationSnapshot: FeedbackPayload["conversation_snapshot"];
  projectId?: string | null;
}

type Rating = "up" | "down" | null;

export default function FeedbackButtons({
  messageId,
  mode,
  model,
  conversationSnapshot,
  projectId,
}: Props) {
  const [rating, setRating] = useState<Rating>(null);
  const [showCommentBox, setShowCommentBox] = useState(false);
  const [comment, setComment] = useState("");
  const [commentSubmitted, setCommentSubmitted] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const send = async (next: Exclude<Rating, null>, withComment?: string) => {
    setSubmitting(true);
    const prev = rating;
    setRating(next);
    try {
      await submitMessageFeedback({
        message_id: messageId,
        mode,
        model: model ?? null,
        rating: next,
        comment: withComment?.trim() ? withComment.trim() : null,
        conversation_snapshot: conversationSnapshot,
        project_id: projectId ?? null,
      });
    } catch {
      setRating(prev);
    } finally {
      setSubmitting(false);
    }
  };

  const onThumbsUp = () => {
    if (submitting) return;
    setShowCommentBox(false);
    void send("up");
  };

  const onThumbsDown = () => {
    if (submitting) return;
    void send("down");
    setShowCommentBox(true);
  };

  const onSubmitComment = async () => {
    if (!comment.trim()) {
      setShowCommentBox(false);
      return;
    }
    await send("down", comment);
    setCommentSubmitted(true);
    setShowCommentBox(false);
  };

  return (
    <div style={{ marginTop: 4, display: "flex", flexDirection: "column", gap: 6, width: "100%" }}>
      <div style={{ display: "flex", gap: 4 }}>
        <button
          onClick={onThumbsUp}
          disabled={submitting}
          title="Helpful"
          aria-label="Mark as helpful"
          style={btn(rating === "up", "var(--accent)")}
        >
          <ThumbsUp size={12} />
        </button>
        <button
          onClick={onThumbsDown}
          disabled={submitting}
          title="Not helpful"
          aria-label="Mark as not helpful"
          style={btn(rating === "down", "var(--err)")}
        >
          <ThumbsDown size={12} />
        </button>
        {commentSubmitted && (
          <span style={{ fontSize: 11, color: "var(--ink-4)", display: "inline-flex", alignItems: "center", gap: 3 }}>
            <Check size={11} /> Thanks for the feedback
          </span>
        )}
      </div>

      {showCommentBox && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6, maxWidth: 420 }}>
          <textarea
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="What went wrong? (optional)"
            rows={3}
            style={{
              fontSize: 12,
              padding: "6px 8px",
              border: "1px solid var(--rule)",
              borderRadius: 6,
              background: "var(--paper)",
              color: "var(--ink)",
              resize: "vertical",
              fontFamily: "inherit",
              outline: "none",
            }}
          />
          <div style={{ display: "flex", gap: 6 }}>
            <button
              onClick={onSubmitComment}
              disabled={submitting}
              style={{
                appearance: "none",
                border: "1px solid var(--rule)",
                borderRadius: 6,
                background: "var(--ink)",
                color: "var(--bg)",
                cursor: submitting ? "default" : "pointer",
                padding: "4px 10px",
                fontSize: 11,
                fontWeight: 600,
              }}
            >
              Send
            </button>
            <button
              onClick={() => setShowCommentBox(false)}
              disabled={submitting}
              style={{
                appearance: "none",
                border: "1px solid var(--rule)",
                borderRadius: 6,
                background: "transparent",
                color: "var(--ink-3)",
                cursor: "pointer",
                padding: "4px 10px",
                fontSize: 11,
              }}
            >
              Skip
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function btn(active: boolean, activeColor: string): React.CSSProperties {
  return {
    appearance: "none",
    border: "1px solid var(--rule)",
    borderRadius: 6,
    background: "var(--paper)",
    cursor: "pointer",
    padding: "3px 6px",
    display: "inline-flex",
    alignItems: "center",
    color: active ? activeColor : "var(--ink-4)",
    transition: "color .15s",
  };
}
