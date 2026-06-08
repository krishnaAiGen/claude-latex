"use client";

import { RefreshCw, X } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { getPdfUrl } from "@/lib/api";

/**
 * Small inline chip in the toolbar (next to the connection indicator).
 * Shown when a collaborator compiles. Clicking "Refresh" re-fetches the
 * PDF that's already on S3 from the peer's compile — no new pdflatex
 * run. Click × to dismiss without refreshing.
 */
export default function PeerCompileHint() {
  const peerCompileHint = useEditorStore((s) => s.peerCompileHint);
  const setPeerCompileHint = useEditorStore((s) => s.setPeerCompileHint);
  const currentProjectId = useEditorStore((s) => s.currentProjectId);
  const activeFilePath = useEditorStore((s) => s.activeFilePath);
  const setPdfUrl = useEditorStore((s) => s.setPdfUrl);
  const refreshPdf = useEditorStore((s) => s.refreshPdf);

  if (!peerCompileHint) return null;

  const onRefresh = () => {
    if (currentProjectId) {
      // Just re-fetch the PDF the peer already built. No `compile_request`
      // over WS — that would burn CPU for nothing. Scope to the file the user
      // is currently viewing (activeFilePath) so refreshing doesn't revert a
      // non-main preview back to main.pdf.
      setPdfUrl(getPdfUrl(currentProjectId, activeFilePath));
      refreshPdf();
    }
    setPeerCompileHint(null);
  };

  const onDismiss = () => setPeerCompileHint(null);

  return (
    <div
      className="chip"
      style={{
        gap: 6,
        paddingRight: 4,
        borderColor: "color-mix(in oklab, var(--accent) 35%, var(--rule))",
      }}
      title={`${peerCompileHint.name} just compiled — click Refresh to load their PDF`}
    >
      <span
        style={{
          width: 6,
          height: 6,
          borderRadius: "50%",
          background: "var(--accent)",
          boxShadow: "0 0 0 2px color-mix(in oklab, var(--accent) 25%, transparent)",
          flexShrink: 0,
        }}
      />
      <span style={{ whiteSpace: "nowrap" }}>
        <span style={{ fontWeight: 600 }}>{peerCompileHint.name}</span>
        {" compiled"}
      </span>
      <button
        onClick={onRefresh}
        className="btn sm"
        style={{ gap: 4, padding: "2px 8px", fontSize: 11 }}
      >
        <RefreshCw size={11} />
        Refresh
      </button>
      <button
        onClick={onDismiss}
        className="btn icon ghost"
        style={{ padding: 2, color: "var(--ink-3)" }}
        title="Dismiss"
      >
        <X size={11} />
      </button>
    </div>
  );
}
