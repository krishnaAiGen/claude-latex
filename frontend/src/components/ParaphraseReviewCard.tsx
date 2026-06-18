"use client";

import { useCallback, useState } from "react";
import { Check, X, Copy, Sparkles, Loader2, AlertCircle } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { editorViewRef } from "@/hooks/useDocument";

/** Floating Accept/Reject card for an on-demand (Mode 1) paraphrase. Mounted once
 *  in the editor layout; renders only while `paraphrase` state is set. */
export default function ParaphraseReviewCard() {
  const paraphrase = useEditorStore((s) => s.paraphrase);
  const setParaphrase = useEditorStore((s) => s.setParaphrase);
  const [copied, setCopied] = useState(false);

  const close = useCallback(() => setParaphrase(null), [setParaphrase]);

  const accept = useCallback(() => {
    if (!paraphrase || paraphrase.status !== "done") return;
    const { range, result } = paraphrase;
    const view = editorViewRef.current;
    // Apply into the source via the editor view → flows through yCollab to peers
    // and triggers recompile, exactly like the chat insert path. Null range =
    // PDF mapping was uncertain → copy-only, no auto-apply.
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

  if (!paraphrase) return null;

  const { status, originalText, result, range, error } = paraphrase;
  const canApply = status === "done" && !!range && !!result;

  return (
    <div
      style={{
        position: "fixed",
        right: 20,
        bottom: 20,
        zIndex: 1000,
        width: 420,
        maxWidth: "calc(100vw - 40px)",
        background: "var(--bg)",
        border: "1px solid var(--rule)",
        borderRadius: 10,
        boxShadow: "0 8px 28px rgba(0,0,0,.22)",
        overflow: "hidden",
      }}
    >
      {/* Header */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 8,
          padding: "9px 12px",
          borderBottom: "1px solid var(--rule)",
          background: "color-mix(in oklab, var(--accent) 8%, var(--bg-2))",
        }}
      >
        <Sparkles size={14} style={{ color: "var(--accent)" }} />
        <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)", flex: 1 }}>
          AI Paraphraser
        </span>
        <button className="btn icon ghost sm" onClick={close} aria-label="Dismiss">
          <X size={14} />
        </button>
      </div>

      {/* Body */}
      <div style={{ padding: 12, maxHeight: "50vh", overflowY: "auto" }}>
        {status === "error" ? (
          <div style={{ display: "flex", gap: 8, alignItems: "flex-start", color: "var(--err)", fontSize: 13 }}>
            <AlertCircle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
            <span>{error || "Paraphrasing failed. Please try again."}</span>
          </div>
        ) : (
          <>
            <div style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--ink-4)", marginBottom: 4 }}>
              Original
            </div>
            <div
              style={{
                fontSize: 12.5,
                color: "var(--ink-3)",
                background: "var(--bg-2)",
                border: "1px solid var(--rule)",
                borderRadius: 6,
                padding: "7px 9px",
                marginBottom: 10,
                whiteSpace: "pre-wrap",
                fontFamily: "var(--font-serif)",
              }}
            >
              {originalText}
            </div>
            <div style={{ fontSize: 10, textTransform: "uppercase", letterSpacing: ".06em", color: "var(--accent)", marginBottom: 4 }}>
              Paraphrased
            </div>
            <div
              style={{
                fontSize: 12.5,
                color: "var(--ink)",
                background: "color-mix(in oklab, var(--accent) 6%, var(--bg))",
                border: "1px solid color-mix(in oklab, var(--accent) 30%, var(--rule))",
                borderRadius: 6,
                padding: "7px 9px",
                whiteSpace: "pre-wrap",
                fontFamily: "var(--font-serif)",
                minHeight: 24,
              }}
            >
              {result || (status === "streaming" ? "" : originalText)}
              {status === "streaming" && (
                <Loader2 size={13} className="animate-spin" style={{ color: "var(--accent)", verticalAlign: "middle", marginLeft: 4 }} />
              )}
            </div>
            {status === "done" && !range && (
              <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 8 }}>
                Couldn’t map this PDF selection to an exact spot in the source — copy the
                result and paste it where you want it.
              </div>
            )}
          </>
        )}
      </div>

      {/* Footer actions */}
      {status !== "error" && (
        <div
          style={{
            display: "flex",
            gap: 6,
            padding: "9px 12px",
            borderTop: "1px solid var(--rule)",
            justifyContent: "flex-end",
          }}
        >
          <button className="btn sm" onClick={copy} disabled={status !== "done"} style={{ gap: 5 }}>
            {copied ? <Check size={12} style={{ color: "var(--ok)" }} /> : <Copy size={12} />}
            {copied ? "Copied" : "Copy"}
          </button>
          <button className="btn sm" onClick={close}>
            Reject
          </button>
          <button className="btn sm accent" onClick={accept} disabled={!canApply} style={{ gap: 5 }}>
            <Check size={12} />
            Accept
          </button>
        </div>
      )}
    </div>
  );
}
