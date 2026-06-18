"use client";

import { useCallback, useMemo, useState } from "react";
import { Check, X, Copy, Sparkles, Loader2, AlertCircle } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { editorViewRef } from "@/hooks/useDocument";
import { computeDiff, type DiffLine } from "@/lib/diff";

/**
 * Inline Accept/Reject review for an on-demand (Mode 1) paraphrase. Mounted in the
 * editor's banner region next to UnifiedReviewBanner so the paraphrase review lives in
 * the SAME place and renders the SAME diff format as agent edits — "linear everywhere".
 *
 * Unlike agent edits (applied server-side via edit_decision), a Mode 1 paraphrase has no
 * suspended agent run: Accept applies the change client-side through the CodeMirror view,
 * which flows through yCollab to peers and triggers a recompile, just like the chat insert.
 */
export default function ParaphraseReviewBanner() {
  const paraphrase = useEditorStore((s) => s.paraphrase);
  const setParaphrase = useEditorStore((s) => s.setParaphrase);
  const [copied, setCopied] = useState(false);

  const close = useCallback(() => setParaphrase(null), [setParaphrase]);

  const accept = useCallback(() => {
    if (!paraphrase || paraphrase.status !== "done") return;
    const { range, result } = paraphrase;
    const view = editorViewRef.current;
    // Null range = the PDF→source mapping was uncertain → copy-only, no auto-apply.
    if (view && range && result) {
      view.dispatch({ changes: { from: range.from, to: range.to, insert: result } });
      view.focus();
    }
    close();
  }, [paraphrase, close]);

  const copy = useCallback(() => {
    if (!paraphrase) return;
    navigator.clipboard.writeText(paraphrase.result || "");
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }, [paraphrase]);

  // The "udiff format we already have": word-level line diff of original → result.
  // Only meaningful once the stream settles; during streaming we show plain text.
  const diff = useMemo<DiffLine[]>(
    () =>
      paraphrase && paraphrase.status === "done" && paraphrase.result
        ? computeDiff(paraphrase.originalText, paraphrase.result)
        : [],
    [paraphrase],
  );

  if (!paraphrase) return null;

  const { status, originalText, result, range, error } = paraphrase;
  const canApply = status === "done" && !!range && !!result;

  return (
    <div
      className="flex flex-col border-b"
      style={{ borderColor: "var(--accent)", borderBottomWidth: "2px", backgroundColor: "var(--bg-3)" }}
    >
      {/* Header — mirrors UnifiedReviewBanner */}
      <div className="flex items-center justify-between px-4 py-2">
        <div className="flex items-center gap-2">
          <Sparkles size={16} style={{ color: "var(--accent)" }} />
          <span className="text-sm font-medium" style={{ color: "var(--ink)" }}>
            AI proposes a paraphrase
          </span>
          {status === "streaming" && (
            <Loader2 size={13} className="animate-spin" style={{ color: "var(--accent)" }} />
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={copy}
            disabled={status !== "done"}
            title="Copy the paraphrased text"
            className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
            style={{ backgroundColor: "var(--paper)", color: "var(--ink)", border: "1px solid var(--rule)" }}
          >
            {copied ? <Check size={14} style={{ color: "var(--ok)" }} /> : <Copy size={14} />}
            {copied ? "Copied" : "Copy"}
          </button>
          <button
            onClick={close}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium transition-colors"
            style={{ backgroundColor: "var(--paper)", color: "var(--ink)", border: "1px solid var(--rule)" }}
          >
            <X size={14} />
            Reject
          </button>
          <button
            onClick={accept}
            disabled={!canApply}
            title={status === "done" && !range ? "Couldn't map this selection to the source — use Copy instead" : undefined}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium disabled:opacity-40 disabled:cursor-not-allowed"
            style={{ backgroundColor: "var(--ok)", color: "white" }}
          >
            <Check size={14} />
            Accept
          </button>
        </div>
      </div>

      {/* Body */}
      {status === "error" ? (
        <div
          className="flex items-start gap-2 px-4 pb-2 text-xs"
          style={{ color: "var(--err)" }}
        >
          <AlertCircle size={14} style={{ flexShrink: 0, marginTop: 1 }} />
          <span>{error || "Paraphrasing failed. Please try again."}</span>
        </div>
      ) : status === "streaming" ? (
        <pre
          className="px-4 pb-2 text-xs overflow-auto"
          style={{ maxHeight: 200, whiteSpace: "pre-wrap", wordBreak: "break-word", color: "var(--ink)", fontFamily: "var(--font-serif)" }}
        >
          {result || "Paraphrasing…"}
        </pre>
      ) : (
        <>
          <div className="overflow-auto" style={{ maxHeight: 200, padding: "0 4px 6px" }}>
            {diff.map((line, j) => (
              <div
                key={j}
                style={{
                  display: "grid",
                  gridTemplateColumns: "28px 1fr",
                  fontFamily: "var(--font-mono)",
                  fontSize: 12,
                  lineHeight: 1.55,
                  background:
                    line.type === "add"
                      ? "color-mix(in oklab, var(--ok) 10%, transparent)"
                      : line.type === "remove"
                      ? "color-mix(in oklab, var(--err) 9%, transparent)"
                      : "transparent",
                }}
              >
                <div
                  style={{
                    textAlign: "center",
                    userSelect: "none",
                    color:
                      line.type === "add"
                        ? "var(--ok)"
                        : line.type === "remove"
                        ? "var(--err)"
                        : "var(--ink-4)",
                  }}
                >
                  {line.type === "add" ? "+" : line.type === "remove" ? "−" : " "}
                </div>
                <div
                  style={{
                    paddingRight: 14,
                    wordBreak: "break-word",
                    whiteSpace: "pre-wrap",
                    color:
                      line.type === "add"
                        ? "var(--ink)"
                        : line.type === "remove"
                        ? "var(--ink-3)"
                        : "var(--ink-2)",
                  }}
                >
                  {line.segments
                    ? line.segments.map((seg, i) => (
                        <span
                          key={i}
                          style={
                            seg.highlighted
                              ? {
                                  background:
                                    line.type === "add"
                                      ? "color-mix(in oklab, var(--ok) 45%, transparent)"
                                      : "color-mix(in oklab, var(--err) 40%, transparent)",
                                  borderRadius: 2,
                                  fontWeight: 600,
                                }
                              : undefined
                          }
                        >
                          {seg.text}
                        </span>
                      ))
                    : line.content || " "}
                </div>
              </div>
            ))}
          </div>
          {status === "done" && !range && (
            <p className="px-4 pb-2 text-xs" style={{ color: "var(--ink-4)" }}>
              Couldn&apos;t map this PDF selection to an exact spot in the source — use Copy
              and paste the result where you want it.
            </p>
          )}
        </>
      )}
    </div>
  );
}
