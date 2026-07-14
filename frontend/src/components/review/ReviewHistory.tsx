"use client";

import { useState } from "react";
import { Plus, Clock, CheckCircle, AlertCircle, Loader2, FileText } from "lucide-react";
import { getReview } from "@/lib/api";
import { useProjectReviews } from "@/lib/hooks/useApi";
import { useEditorStore } from "@/store/editorStore";
import type { ReviewSummary, ReviewConfig } from "@/lib/types";

const VERDICT_COLORS: Record<string, string> = {
  strong_accept: "var(--ok)",
  accept: "var(--ok)",
  minor_revision: "var(--accent-2)",
  borderline: "var(--warn)",
  major_revision: "var(--warn)",
  weak_reject: "var(--err)",
  strong_reject: "var(--err)",
};

const VERDICT_LABELS: Record<string, string> = {
  strong_accept: "Strong Accept",
  accept: "Accept",
  minor_revision: "Minor Revision",
  borderline: "Borderline",
  major_revision: "Major Revision",
  weak_reject: "Weak Reject",
  strong_reject: "Strong Reject",
};

const MODE_LABELS: Record<string, string> = {
  speed: "Speed",
  depth: "In-depth",
  novelty: "Novelty-only",
  rebuttal: "Rebuttal prep",
};

function timeAgo(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

interface Props {
  projectId: string;
}

export default function ReviewHistory({ projectId }: Props) {
  const { setReviewPhase, setReviewResults, clearReviewOutput, reviewProjectId } = useEditorStore();
  const effectiveProjectId = reviewProjectId || projectId;

  const { data: reviews = [], isLoading: loading } = useProjectReviews(effectiveProjectId) as { data: ReviewSummary[]; isLoading: boolean };
  const [loadingReviewId, setLoadingReviewId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const handleLoadReview = async (review: ReviewSummary) => {
    if (review.status === "error") {
      setNotice("This review failed to complete — no results are available.");
      return;
    }
    if (loadingReviewId) return; // ignore rapid double-clicks / clicks mid-load
    setLoadingReviewId(review.id);
    setNotice(null);
    const store = useEditorStore.getState();
    try {
      const result = await getReview(review.project_id, review.id);

      store.setReviewId(review.id);
      store.setReviewProjectId(review.project_id);
      store.setReviewConfig({
        venue: review.venue,
        topic: review.topic,
        mode: review.mode as ReviewConfig["mode"],
      });

      if (result.status === "done" && result.meta) {
        // Only a completed review with a meta-recommendation has a viewable
        // output. Replace whatever review was loaded before.
        setReviewResults(
          result.findings,
          result.strengths || [],
          result.dimension_scores,
          result.meta,
          result.benchmarks,
        );
      } else {
        // pending/running/incomplete: no viewable output. Clear any previously
        // opened review so it can't linger, and tell the user plainly instead
        // of dropping them onto an infinite "loading" pipeline screen.
        clearReviewOutput();
        setNotice(
          result.status === "running" || result.status === "pending"
            ? `This review is still processing (${result.progress_pct ?? 0}%). Check back once it finishes.`
            : "This review didn't complete — no results are available.",
        );
      }
    } catch (err) {
      console.error("Failed to load review:", err);
      clearReviewOutput();
      setNotice("Couldn't load this review. Please try again.");
    } finally {
      setLoadingReviewId(null);
    }
  };

  const handleNewReview = () => {
    setReviewPhase("setup");
  };

  if (loading) {
    return (
      <div style={{ flex: 1, display: "grid", placeItems: "center" }}>
        <Loader2 size={24} style={{ animation: "spin 1s linear infinite", color: "var(--ink-3)" }} />
      </div>
    );
  }

  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", minHeight: 0 }}>
      {/* Header */}
      <div style={{
        padding: "14px 20px", borderBottom: "1px solid var(--rule)", background: "var(--bg-2)",
        display: "flex", alignItems: "center", justifyContent: "space-between",
      }}>
        <div>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".08em", textTransform: "uppercase" }}>
            review history
          </div>
          <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink)", marginTop: 1 }}>
            {reviews.length} review{reviews.length !== 1 ? "s" : ""} for this project
          </div>
        </div>
        <button
          className="btn sm"
          onClick={handleNewReview}
          style={{ background: "var(--accent-3)", color: "white", borderColor: "var(--accent-3)", gap: 5 }}
        >
          <Plus size={13} /> New review
        </button>
      </div>

      {/* Review list */}
      <div style={{ flex: 1, overflow: "auto", padding: "16px 20px" }}>
        <div style={{ display: "flex", flexDirection: "column", gap: 10, maxWidth: 700, margin: "0 auto" }}>
          {notice && (
            <div style={{
              display: "flex", alignItems: "center", gap: 8,
              padding: "10px 14px", borderRadius: 8,
              background: "color-mix(in oklab, var(--warn) 8%, var(--bg-2))",
              border: "1px solid color-mix(in oklab, var(--warn) 30%, var(--rule))",
              fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.5,
            }}>
              <AlertCircle size={14} style={{ color: "var(--warn)", flexShrink: 0 }} />
              <span style={{ flex: 1 }}>{notice}</span>
              <button
                onClick={() => setNotice(null)}
                style={{ background: "none", border: "none", cursor: "pointer", color: "var(--ink-3)", fontSize: 12, flexShrink: 0 }}
              >
                Dismiss
              </button>
            </div>
          )}
          {reviews.map(r => {
            const isDone = r.status === "done";
            const isRunning = r.status === "running" || r.status === "pending";
            const isError = r.status === "error";
            const isLoading = loadingReviewId === r.id;
            const verdictColor = VERDICT_COLORS[r.meta_verdict || ""] || "var(--ink-3)";

            return (
              <div
                key={r.id}
                onClick={() => handleLoadReview(r)}
                className="card"
                style={{
                  padding: 16,
                  cursor: isError ? "default" : "pointer",
                  opacity: isError ? 0.6 : 1,
                  borderColor: isLoading ? "var(--accent-3)" : "var(--rule)",
                  transition: "all .15s",
                }}
                onMouseEnter={e => { if (!isError) e.currentTarget.style.borderColor = "var(--accent-3)"; }}
                onMouseLeave={e => { if (!isError && !isLoading) e.currentTarget.style.borderColor = "var(--rule)"; }}
              >
                <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
                  {/* Left: venue + meta info */}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <span style={{
                        fontSize: 10, fontWeight: 700, letterSpacing: ".06em", textTransform: "uppercase",
                        padding: "2px 8px", borderRadius: 4,
                        background: "color-mix(in oklab, var(--accent-3) 12%, transparent)",
                        color: "var(--accent-3)",
                      }}>
                        {r.venue}
                      </span>
                      <span style={{
                        fontSize: 10, fontWeight: 600, padding: "2px 6px", borderRadius: 3,
                        background: "var(--bg-2)", color: "var(--ink-3)",
                      }}>
                        {MODE_LABELS[r.mode] || r.mode}
                      </span>
                      {isDone && r.meta_verdict && (
                        <span style={{
                          fontSize: 10, fontWeight: 700, letterSpacing: ".04em", textTransform: "uppercase",
                          color: verdictColor,
                        }}>
                          {VERDICT_LABELS[r.meta_verdict] || r.meta_verdict}
                        </span>
                      )}
                    </div>

                    <div style={{ fontSize: 13, color: "var(--ink-2)", marginTop: 6, lineHeight: 1.4 }}>
                      {r.topic}
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 6, fontSize: 11, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
                      <span style={{ display: "flex", alignItems: "center", gap: 3 }}>
                        <Clock size={10} /> {timeAgo(r.created_at)}
                      </span>
                      {isDone && (
                        <span style={{ display: "flex", alignItems: "center", gap: 3 }}>
                          <FileText size={10} /> {r.finding_count} findings
                        </span>
                      )}
                      {isRunning && (
                        <span style={{ display: "flex", alignItems: "center", gap: 3, color: "var(--warn)" }}>
                          <AlertCircle size={10} /> Not completed ({r.progress_pct}%)
                        </span>
                      )}
                      {isError && (
                        <span style={{ display: "flex", alignItems: "center", gap: 3, color: "var(--err)" }}>
                          <AlertCircle size={10} /> Failed
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Right: score + status */}
                  <div style={{ textAlign: "right", flexShrink: 0 }}>
                    {isDone && r.meta_overall != null ? (
                      <div>
                        <div style={{ fontFamily: "var(--font-serif)", fontSize: 28, lineHeight: 1, color: verdictColor }}>
                          {r.meta_overall.toFixed(1)}
                        </div>
                        <div style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>/5</div>
                      </div>
                    ) : isDone ? (
                      <CheckCircle size={20} style={{ color: "var(--ok)" }} />
                    ) : isRunning ? (
                      <div style={{ fontSize: 10, color: "var(--warn)", fontFamily: "var(--font-mono)", textAlign: "center" }}>
                        Not<br />completed
                      </div>
                    ) : isError ? (
                      <div style={{ fontSize: 10, color: "var(--err)", fontFamily: "var(--font-mono)", textAlign: "center" }}>
                        Failed
                      </div>
                    ) : null}

                    {isLoading && (
                      <div style={{ fontSize: 10, color: "var(--accent-3)", marginTop: 4, fontFamily: "var(--font-mono)" }}>
                        loading…
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })}

          {reviews.length === 0 && (
            <div style={{ textAlign: "center", padding: "40px 20px", color: "var(--ink-3)" }}>
              <div style={{ fontSize: 14, marginBottom: 8 }}>No reviews yet for this project</div>
              <button
                className="btn"
                onClick={handleNewReview}
                style={{ background: "var(--accent-3)", color: "white", borderColor: "var(--accent-3)", gap: 5 }}
              >
                <Plus size={13} /> Start first review
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
