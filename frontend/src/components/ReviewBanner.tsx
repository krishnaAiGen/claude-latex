"use client";

import { Check, X, Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { compileDocument, getPdfUrl } from "@/lib/api";
import { activeCollabProvider, DOC_ROOT_KEY } from "@/hooks/useCollab";

export default function ReviewBanner() {
  const {
    reviewMode,
    pendingLatex,
    originalLatex,
    acceptReview,
    rejectReview,
    currentProjectId,
    setCompilationStatus,
    setPdfUrl,
    refreshPdf,
  } = useEditorStore();

  if (!reviewMode || !pendingLatex || !originalLatex) return null;

  // Count changed lines (rough estimate)
  const oldLines = originalLatex.split("\n");
  const newLines = pendingLatex.split("\n");
  const changedCount = Math.abs(newLines.length - oldLines.length) +
    oldLines.filter((l, i) => newLines[i] !== undefined && newLines[i] !== l).length;

  const handleAccept = async () => {
    // When a collab session is active, the editor is bound to the Y.Doc via
    // yCollab — `store.latexContent` is only used for the non-collab path.
    // Pushing the accepted text into the Y.Text generates a single Yjs delta
    // that the provider broadcasts to the server (and from there to every
    // other collaborator), so all editors converge on the new content and
    // the server's `materialize_text()` (used by future compiles) is correct.
    const provider = activeCollabProvider.current;
    if (provider && pendingLatex !== null) {
      const ytext = provider.doc.getText(DOC_ROOT_KEY);
      provider.doc.transact(() => {
        ytext.delete(0, ytext.length);
        ytext.insert(0, pendingLatex);
      });
    }
    acceptReview();
    // Trigger compile after accepting
    if (currentProjectId && pendingLatex) {
      setCompilationStatus("compiling");
      try {
        const result = await compileDocument(currentProjectId, pendingLatex);
        if (result.success) {
          setCompilationStatus("success");
          setPdfUrl(getPdfUrl(currentProjectId));
          refreshPdf();
        } else {
          setCompilationStatus("error");
        }
      } catch {
        setCompilationStatus("error");
      }
    }
  };

  return (
    <div
      className="flex items-center justify-between px-4 py-2 border-b animate-fadeIn"
      style={{
        backgroundColor: "var(--bg-3)",
        borderColor: "var(--accent)",
        borderBottomWidth: "2px",
      }}
    >
      <div className="flex items-center gap-2">
        <Sparkles size={16} style={{ color: "var(--accent)" }} />
        <span className="text-sm font-medium" style={{ color: "var(--ink)" }}>
          AI suggested changes
        </span>
        <span
          className="text-xs px-2 py-0.5 rounded"
          style={{
            backgroundColor: "var(--accent)",
            color: "white",
          }}
        >
          ~{changedCount} line{changedCount !== 1 ? "s" : ""}
        </span>
        <span className="text-xs" style={{ color: "var(--ink-3)" }}>
          Review below • You can edit before accepting
        </span>
      </div>

      <div className="flex items-center gap-2">
        <button
          onClick={rejectReview}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium transition-colors"
          style={{
            backgroundColor: "var(--paper)",
            color: "var(--ink)",
            border: "1px solid var(--rule)",
          }}
        >
          <X size={14} />
          Reject All
        </button>
        <button
          onClick={handleAccept}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium"
          style={{
            backgroundColor: "var(--ok)",
            color: "white",
          }}
        >
          <Check size={14} />
          Accept All
        </button>
      </div>
    </div>
  );
}
