"use client";

import { useState } from "react";
import { AlertCircle, CheckCircle, Loader2, ChevronUp, ChevronDown, Copy, Check, Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";

export default function StatusBar() {
  const { compilationStatus, compilationErrors, selectionRange } =
    useEditorStore();
  const { canUseAI, aiTooltip } = useEntitlements();
  const [copied, setCopied] = useState(false);

  const hasErrors = compilationErrors.length > 0;

  // The panel is open by default for every fresh set of errors — it used to
  // default closed and never open itself, so a failed compile showed only a
  // 12px "N errors" line at the very bottom of the window, easy to miss.
  // Openness is DERIVED from which error array the user collapsed rather than
  // synced in an effect: the store hands us a new array per compile, so the
  // next failure re-opens on its own.
  const [collapsedFor, setCollapsedFor] = useState<typeof compilationErrors | null>(null);
  const expanded = hasErrors && collapsedFor !== compilationErrors;

  const copyErrors = () => {
    const text = compilationErrors
      .map((e) => `${e.line ? `Line ${e.line}: ` : ""}${e.message}`)
      .join("\n");
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div>
      {/* Expandable error panel */}
      {hasErrors && expanded && (
        <div
          className="border-t px-4 py-2 max-h-40 overflow-y-auto animate-slideDown"
          style={{
            backgroundColor: "var(--bg-2)",
            borderColor: "var(--err)",
          }}
        >
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-xs font-semibold" style={{ color: "var(--err)" }}>
              Compilation Errors
            </span>
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  const errorText = compilationErrors
                    .map((e) => `${e.line ? `Line ${e.line}: ` : ""}${e.message}`)
                    .join("\n");
                  window.dispatchEvent(new CustomEvent("fix-compilation-errors", {
                    detail: { message: `Fix these LaTeX compilation errors in my document:\n\n${errorText}\n\nPlease identify the issues and provide the corrected LaTeX code.` },
                  }));
                }}
                disabled={!canUseAI}
                title={!canUseAI ? aiTooltip : undefined}
                className="flex items-center gap-1 text-xs px-2 py-0.5 rounded disabled:opacity-40 disabled:cursor-not-allowed"
                style={{
                  backgroundColor: "color-mix(in oklab, var(--accent) 15%, var(--bg-3))",
                  color: "var(--accent)",
                }}
              >
                <Sparkles size={10} />
                Fix with AI
              </button>
              <button
                onClick={copyErrors}
                className="flex items-center gap-1 text-xs px-2 py-0.5 rounded"
                style={{
                  backgroundColor: "var(--bg-3)",
                  color: "var(--ink-3)",
                }}
              >
                {copied ? <Check size={10} style={{ color: "var(--ok)" }} /> : <Copy size={10} />}
                {copied ? "Copied" : "Copy All"}
              </button>
            </div>
          </div>
          {compilationErrors.map((err, i) => (
            <div
              key={i}
              className="text-xs font-mono py-0.5 border-b last:border-0"
              style={{
                color: "var(--ink)",
                borderColor: "var(--rule)",
              }}
            >
              {err.line && (
                <span className="font-semibold" style={{ color: "var(--err)" }}>
                  Line {err.line}:{" "}
                </span>
              )}
              {err.message}
            </div>
          ))}
        </div>
      )}

      {/* Status bar */}
      <div
        className="flex items-center justify-between px-4 py-1 text-xs border-t"
        style={{
          backgroundColor: "var(--bg-2)",
          borderColor: "var(--rule)",
          color: "var(--ink-3)",
        }}
      >
        <div className="flex items-center gap-4">
          {/* Compilation status */}
          <div className="flex items-center gap-1.5">
            {compilationStatus === "compiling" && (
              <>
                <Loader2 size={12} className="animate-spin" style={{ color: "var(--accent)" }} />
                <span>Compiling...</span>
              </>
            )}
            {compilationStatus === "success" && (
              <>
                <CheckCircle size={12} style={{ color: "var(--ok)" }} />
                <span>Compiled</span>
              </>
            )}
            {compilationStatus === "error" && (
              <button
                onClick={() => setCollapsedFor(expanded ? compilationErrors : null)}
                className="flex items-center gap-1.5"
                style={{ color: "var(--err)" }}
              >
                <AlertCircle size={12} />
                <span>
                  {compilationErrors.length} error{compilationErrors.length !== 1 ? "s" : ""}
                </span>
                {expanded ? <ChevronDown size={10} /> : <ChevronUp size={10} />}
              </button>
            )}
            {compilationStatus === "idle" && <span>Ready</span>}
          </div>
        </div>

        <div className="flex items-center gap-4">
          {selectionRange && (
            <span>
              Ln {selectionRange.startLine}
              {selectionRange.endLine !== selectionRange.startLine
                ? `-${selectionRange.endLine}`
                : ""}
            </span>
          )}
          <span>LaTeX</span>
        </div>
      </div>
    </div>
  );
}
