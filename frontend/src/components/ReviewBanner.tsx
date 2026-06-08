"use client";

import { Check, X, Sparkles } from "lucide-react";
import * as Y from "yjs";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { compileDocument, getPdfUrl, saveSnapshot } from "@/lib/api";
import { activeCollabProviders, DOC_FILES_KEY } from "@/hooks/useCollab";

export default function ReviewBanner() {
  const {
    reviewMode,
    pendingLatex,
    originalLatex,
    acceptReview,
    rejectReview,
    currentProjectId,
    activeFilePath,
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
    const provider = activeCollabProviders.latex;
    if (provider && pendingLatex !== null) {
      const filesMap = provider.doc.getMap<Y.Text>(DOC_FILES_KEY);
      const ytext = filesMap.get(activeFilePath);
      if (ytext) {
        provider.doc.transact(() => {
          ytext.delete(0, ytext.length);
          ytext.insert(0, pendingLatex);
        });
      }
    }

    // Save snapshot against the last assistant message at click-time.
    // Read fresh store state via getState() to avoid stale closure on messageServerIds.
    // Skipped for a Rewind accept: there's no new AI turn here, and re-saving would
    // overwrite the rewound-from message's snapshot with the rewound content.
    const { messages: currentMsgs, messageServerIds: serverIds, markMessageHasSnapshot, reviewIsRewind } = useEditorStore.getState();
    const lastAssistantMsg = [...currentMsgs].reverse().find((m) => m.role === "assistant");
    const serverId = lastAssistantMsg ? serverIds[lastAssistantMsg.id] : undefined;
    if (!reviewIsRewind && serverId && currentProjectId && pendingLatex) {
      saveSnapshot(currentProjectId, serverId, pendingLatex)
        .then(() => markMessageHasSnapshot(lastAssistantMsg!.id))
        .catch(console.error);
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

      <ReviewBannerActions onAccept={handleAccept} onReject={rejectReview} />
    </div>
  );
}

// Accept/reject buttons gated by canEditText. Viewers/commenters shouldn't
// be able to apply or discard AI suggestions to the canonical doc — only
// editors and owners. Defense-in-depth: they also can't trigger AI to
// produce `pendingLatex` in the first place, so this banner is unlikely
// to even render for them, but locking the buttons keeps the contract
// tight if a pendingLatex ever lands in their store via some other path.
function ReviewBannerActions({ onAccept, onReject }: { onAccept: () => void; onReject: () => void }) {
  const { canEditText, effectiveRole } = useEntitlements();
  const tooltip = canEditText
    ? undefined
    : effectiveRole === "viewer"
    ? "Viewers can't apply AI edits. Ask the project owner for editor access."
    : "Your role on this project doesn't include editing.";
  return (
    <div className="flex items-center gap-2">
      <button
        onClick={onReject}
        disabled={!canEditText}
        title={tooltip}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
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
        onClick={onAccept}
        disabled={!canEditText}
        title={tooltip}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium disabled:opacity-40 disabled:cursor-not-allowed"
        style={{
          backgroundColor: "var(--ok)",
          color: "white",
        }}
      >
        <Check size={14} />
        Accept All
      </button>
    </div>
  );
}
