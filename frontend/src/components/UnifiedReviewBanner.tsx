"use client";

import { useRef, useState } from "react";
import { Check, X, Sparkles, FileText, Zap, Image as ImageIcon } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { sendEditDecision } from "@/hooks/useWebSocket";
import { decideChatSSE } from "@/hooks/useChatStream";
import { CHAT_SSE } from "@/lib/features";
import type { UnifiedReview } from "@/lib/types";

/**
 * Inline review for the unified (Claude-Code-style) editor agent. One proposal
 * at a time: the agent paused on a mutating tool and the run is suspended
 * server-side until the user decides. Unlike the legacy banners, the BACKEND
 * applies the edit on Accept and broadcasts the Y.Doc update — so this component
 * never touches Y.Text; it only renders the diff and sends an edit_decision.
 */
export default function UnifiedReviewBanner() {
  const { unifiedReview, autoAcceptEdits, setAutoAcceptEdits } = useEditorStore();

  if (!unifiedReview) return null;

  // A figure is approved by LOOKING at it, not by reading a diff. Keyed on the
  // preview rather than the tool name: create_diagram sends a rendered PNG of
  // TikZ it has already compiled, and a name check would have shown the user
  // \draw commands instead of the picture those commands make.
  const isFigure = !!unifiedReview.previewImage;
  // A diagram previews like a figure but the artifact is SOURCE, so the wording
  // differs: what gets saved is .tex you can edit, not a picture.
  const isDiagram = unifiedReview.tool === "create_diagram";

  return (
    <div
      className="flex flex-col border-b"
      style={{ borderColor: "var(--accent)", borderBottomWidth: "2px", backgroundColor: "var(--bg-3)" }}
    >
      {/* Wraps: in a narrow editor column a single row pushed Accept out of view. */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
        <div className="flex flex-wrap items-center gap-2">
          {isFigure ? (
            <ImageIcon size={16} style={{ color: "var(--accent)" }} />
          ) : (
            <Sparkles size={16} style={{ color: "var(--accent)" }} />
          )}
          <span className="text-sm font-medium" style={{ color: "var(--ink)" }}>
            {isDiagram
              ? "AI drew a diagram (TikZ — it compiles)"
              : isFigure
                ? "AI generated an image"
                : `AI proposes ${unifiedReview.isNew ? "a new file" : "an edit"}`}
          </span>
          <span
            className="flex items-center gap-1 text-xs px-2 py-0.5 rounded"
            style={{ backgroundColor: "var(--bg-2)", color: "var(--ink-3)" }}
          >
            <FileText size={11} />
            {unifiedReview.filePath}
            {unifiedReview.isNew && !isFigure && <span className="ml-1 opacity-75">(new)</span>}
          </span>
          {unifiedReview.failedHunks ? (
            <span className="text-xs px-2 py-0.5 rounded" style={{ backgroundColor: "color-mix(in oklab, #f59e0b 20%, transparent)", color: "#b45309" }}>
              {unifiedReview.failedHunks} hunk(s) won&apos;t anchor
            </span>
          ) : null}
        </div>
        <ReviewActions review={unifiedReview} autoAccept={autoAcceptEdits} onToggleAuto={setAutoAcceptEdits} />
      </div>

      {isFigure ? (
        <FigurePreview review={unifiedReview} />
      ) : unifiedReview.diff.length > 0 ? (
        <DiffView review={unifiedReview} />
      ) : (
        <p className="px-4 pb-2 text-xs" style={{ color: "var(--ink-3)" }}>
          No line-level changes detected.
        </p>
      )}
    </div>
  );
}

/**
 * The approval surface for generate_figure. The image is already rendered (and
 * already billed — it has to exist before it can be judged), so Reject means
 * "don't save this file", not "don't spend the credits". The note says so, since
 * a silent charge on a rejected image would read as a bug.
 */
function FigurePreview({ review }: { review: UnifiedReview }) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 pb-3">
      {/* eslint-disable-next-line @next/next/no-img-element -- a data: URL, not a
          remote asset; next/image would need a loader and buys nothing here. */}
      <img
        src={review.previewImage || ""}
        alt={review.caption || "Generated figure"}
        className="rounded"
        style={{ maxHeight: 260, maxWidth: "100%", objectFit: "contain", backgroundColor: "var(--bg-2)" }}
      />
      {review.caption ? (
        <p className="text-xs text-center" style={{ color: "var(--ink-2)" }}>
          {review.caption}
        </p>
      ) : null}
      <p className="text-xs text-center" style={{ color: "var(--ink-3)" }}>
        {review.tool === "create_diagram" ? (
          <>
            Accept to save the TikZ source to {review.filePath} — editable LaTeX, not
            an image. It was compiled before this preview, so it builds.
          </>
        ) : (
          <>
            Accept to save it to {review.filePath}. The image is already generated, so
            rejecting it discards the file, not the cost.
          </>
        )}
      </p>
    </div>
  );
}

function DiffView({ review }: { review: UnifiedReview }) {
  return (
    <pre
      className="px-4 pb-2 text-xs overflow-auto"
      style={{ maxHeight: 200, fontFamily: "var(--font-mono, monospace)", color: "var(--ink)" }}
    >
      {review.diff.map((d, i) => (
        <div
          key={i}
          style={{
            backgroundColor: d.type === "insert" ? "color-mix(in oklab, #22c55e 15%, transparent)" : "color-mix(in oklab, #ef4444 15%, transparent)",
            color: d.type === "insert" ? "#16a34a" : "#dc2626",
            padding: "0 4px",
            whiteSpace: "pre-wrap",
            wordBreak: "break-all",
          }}
        >
          <span style={{ opacity: 0.5, userSelect: "none", marginRight: 8 }}>
            {String(d.line).padStart(4)}
          </span>
          {d.type === "insert" ? "+ " : "- "}
          {d.content}
        </div>
      ))}
    </pre>
  );
}

function ReviewActions({
  review,
  autoAccept,
  onToggleAuto,
}: {
  review: UnifiedReview;
  autoAccept: boolean;
  onToggleAuto: (on: boolean) => void;
}) {
  const { canEditText, effectiveRole } = useEntitlements();
  const setUnifiedReview = useEditorStore((s) => s.setUnifiedReview);
  const setAgentProcessing = useEditorStore((s) => s.setAgentProcessing);
  // Guard keyed by edit_id: send EXACTLY ONE decision per card. This is what stops
  // the flood — a double-click, a re-render, or a reconnect's get_chat_status
  // re-surfacing the card can no longer fire a second decision for the same edit.
  const decidedFor = useRef<string | null>(null);
  // True when the last click couldn't be sent (socket reconnecting/offline). The
  // decision is queued and auto-flushes on reconnect; we keep the card up and show a
  // hint so the user isn't left with a hung spinner and can also retry manually.
  const [retrying, setRetrying] = useState(false);
  const tooltip = canEditText
    ? undefined
    : effectiveRole === "viewer"
    ? "Viewers can't apply AI edits."
    : "Your role doesn't include editing.";

  const decide = (decision: "accept" | "reject" | "accept_all") => {
    if (decidedFor.current === review.editId) return;  // already decided this card
    if (CHAT_SSE) {
      // Hybrid path: decision is an HTTP POST. decideChatSSE clears the card and
      // shows the spinner; the open SSE stream delivers the resumed run's events.
      // A POST can't be silently dropped like a WS frame, so no retry state needed.
      decidedFor.current = review.editId;
      const pid = useEditorStore.getState().currentProjectId;
      if (pid) decideChatSSE(pid, review.editId, decision);
      return;
    }
    const result = sendEditDecision(review.editId, decision);
    if (result === "not_sent") {
      // Frame dropped — socket wasn't OPEN. Do NOT clear the card or set the decided
      // guard: the queued decision flushes on reconnect, and the user can retry. This
      // is the fix for "Accept silently does nothing during a reconnect gap".
      setRetrying(true);
      return;
    }
    decidedFor.current = review.editId;
    // Sent (or already decided) — clear optimistically so the card can't be re-clicked
    // / re-surfaced; the next edit (if any) arrives as a fresh edit_review, and
    // edit_applied confirms.
    setUnifiedReview(null);
    // The run resumes server-side now — show the processing indicator + tool
    // timeline again (the backend doesn't re-send agent_thinking on resume).
    // The next edit_review or agent_response will flip it back off.
    setAgentProcessing(true);
  };
  const reject = () => decide("reject");
  const accept = () => decide(autoAccept ? "accept_all" : "accept");

  return (
    <div className="flex items-center gap-2">
      {retrying && (
        <span className="text-xs" style={{ color: "var(--warn, #b45309)" }}>
          Reconnecting — will apply automatically, or tap again
        </span>
      )}
      <button
        onClick={() => onToggleAuto(!autoAccept)}
        title="Auto-accept the rest of this run's edits without prompting"
        className="flex items-center gap-1 px-2 py-1.5 rounded text-xs transition-colors"
        style={{
          backgroundColor: autoAccept ? "var(--accent)" : "var(--bg-2)",
          color: autoAccept ? "white" : "var(--ink-3)",
        }}
      >
        <Zap size={12} />
        Auto
      </button>
      <button
        onClick={reject}
        disabled={!canEditText}
        title={tooltip}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
        style={{ backgroundColor: "var(--paper)", color: "var(--ink)", border: "1px solid var(--rule)" }}
      >
        <X size={14} />
        Reject
      </button>
      <button
        onClick={accept}
        disabled={!canEditText}
        title={tooltip}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium disabled:opacity-40 disabled:cursor-not-allowed"
        style={{ backgroundColor: "var(--ok)", color: "white" }}
      >
        <Check size={14} />
        Accept
      </button>
    </div>
  );
}
