"use client";

import { useState, useCallback } from "react";
import { Check, X, Sparkles, FileText } from "lucide-react";
import * as Y from "yjs";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { compileDocument, getPdfUrl, saveSnapshot } from "@/lib/api";
import { activeCollabProviders, DOC_FILES_KEY } from "@/hooks/useCollab";
import type { FileDiffEntry } from "@/lib/types";

export default function FileEditReviewBanner() {
  const {
    pendingFileEdits,
    acceptFileReview,
    rejectFileReview,
    currentProjectId,
    setCompilationStatus,
    setPdfUrl,
    refreshPdf,
  } = useEditorStore();

  const [activeTab, setActiveTab] = useState(0);

  if (!pendingFileEdits?.length) return null;

  const activeEntry = pendingFileEdits[activeTab] ?? pendingFileEdits[0];

  const handleAccept = async () => {
    // Y.Doc already has the proposed content (backend applied it before sending
    // agent_response). Accept just clears the review state, saves a snapshot,
    // and triggers a compile if main.tex was among the edited files.
    const { messages: currentMsgs, messageServerIds: serverIds, markMessageHasSnapshot } =
      useEditorStore.getState();
    const lastAssistantMsg = [...currentMsgs].reverse().find((m) => m.role === "assistant");
    const serverId = lastAssistantMsg ? serverIds[lastAssistantMsg.id] : undefined;

    const provider = activeCollabProviders.latex;
    const filesMap = provider?.doc.getMap<Y.Text>(DOC_FILES_KEY);

    if (serverId && currentProjectId && filesMap) {
      const mainEntry = pendingFileEdits.find((e) => e.file_path === "main.tex");
      const snapshotContent = mainEntry
        ? String(filesMap.get("main.tex") ?? "")
        : String(filesMap.get(pendingFileEdits[0].file_path) ?? "");
      saveSnapshot(currentProjectId, serverId, snapshotContent)
        .then(() => markMessageHasSnapshot(lastAssistantMsg!.id))
        .catch(console.error);
    }

    acceptFileReview();

    // Compile if main.tex was touched
    const touchedMain = pendingFileEdits.some((e) => e.file_path === "main.tex");
    if (touchedMain && currentProjectId && filesMap) {
      const mainContent = String(filesMap.get("main.tex") ?? "");
      setCompilationStatus("compiling");
      try {
        const result = await compileDocument(currentProjectId, mainContent);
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

  const handleReject = useCallback(() => {
    const provider = activeCollabProviders.latex;
    if (provider) {
      const filesMap = provider.doc.getMap<Y.Text>(DOC_FILES_KEY);
      provider.doc.transact(() => {
        for (const entry of pendingFileEdits) {
          if (entry.is_new) {
            // New file — remove it from the Y.Map entirely
            filesMap.delete(entry.file_path);
          } else {
            const ytext = filesMap.get(entry.file_path);
            if (ytext) {
              ytext.delete(0, ytext.length);
              ytext.insert(0, entry.original);
            }
          }
        }
      });
    }
    rejectFileReview();
  }, [pendingFileEdits, rejectFileReview]);

  const totalChanges = pendingFileEdits.reduce(
    (sum, e) => sum + e.diff.length,
    0,
  );

  return (
    <div
      className="flex flex-col border-b"
      style={{ borderColor: "var(--accent)", borderBottomWidth: "2px", backgroundColor: "var(--bg-3)" }}
    >
      {/* Header row */}
      <div className="flex items-center justify-between px-4 py-2">
        <div className="flex items-center gap-2">
          <Sparkles size={16} style={{ color: "var(--accent)" }} />
          <span className="text-sm font-medium" style={{ color: "var(--ink)" }}>
            AI edited {pendingFileEdits.length} file{pendingFileEdits.length !== 1 ? "s" : ""}
          </span>
          <span
            className="text-xs px-2 py-0.5 rounded"
            style={{ backgroundColor: "var(--accent)", color: "white" }}
          >
            ~{totalChanges} change{totalChanges !== 1 ? "s" : ""}
          </span>
        </div>
        <FileReviewActions onAccept={handleAccept} onReject={handleReject} />
      </div>

      {/* File tabs */}
      <div className="flex gap-1 px-4 pb-1">
        {pendingFileEdits.map((entry, i) => (
          <button
            key={entry.file_path}
            onClick={() => setActiveTab(i)}
            className="flex items-center gap-1 px-2 py-1 rounded text-xs transition-colors"
            style={{
              backgroundColor: i === activeTab ? "var(--accent)" : "var(--bg-2)",
              color: i === activeTab ? "white" : "var(--ink-3)",
            }}
          >
            <FileText size={11} />
            {entry.file_path}
            {entry.is_new && (
              <span className="ml-1 text-xs opacity-75">(new)</span>
            )}
          </button>
        ))}
      </div>

      {/* Diff view */}
      {activeEntry.diff.length > 0 ? (
        <DiffView entry={activeEntry} />
      ) : (
        <p className="px-4 pb-2 text-xs" style={{ color: "var(--ink-3)" }}>
          No line-level changes detected.
        </p>
      )}
    </div>
  );
}

function DiffView({ entry }: { entry: FileDiffEntry }) {
  return (
    <pre
      className="px-4 pb-2 text-xs overflow-auto"
      style={{ maxHeight: 160, fontFamily: "var(--font-mono, monospace)", color: "var(--ink)" }}
    >
      {entry.diff.map((d, i) => (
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

function FileReviewActions({
  onAccept,
  onReject,
}: {
  onAccept: () => void;
  onReject: () => void;
}) {
  const { canEditText, effectiveRole } = useEntitlements();
  const tooltip = canEditText
    ? undefined
    : effectiveRole === "viewer"
    ? "Viewers can't apply AI edits."
    : "Your role doesn't include editing.";
  return (
    <div className="flex items-center gap-2">
      <button
        onClick={onReject}
        disabled={!canEditText}
        title={tooltip}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
        style={{ backgroundColor: "var(--paper)", color: "var(--ink)", border: "1px solid var(--rule)" }}
      >
        <X size={14} />
        Reject All
      </button>
      <button
        onClick={onAccept}
        disabled={!canEditText}
        title={tooltip}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded text-sm font-medium disabled:opacity-40 disabled:cursor-not-allowed"
        style={{ backgroundColor: "var(--ok)", color: "white" }}
      >
        <Check size={14} />
        Accept All
      </button>
    </div>
  );
}
