"use client";

import { useState, useEffect } from "react";
import { GitBranch, GitPullRequest, Upload, Sparkles, Loader2 } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { saveDraft, getDraft, generateDiffSummary, getVersionHistory, readFile } from "@/lib/api";
import type { DocumentVersion } from "@/lib/types";
import VersionDetailModal from "./VersionDetailModal";

interface Props {
  projectId: string;
}

export default function SourceControlPanel({ projectId }: Props) {
  const {
    latexContent,
    myRole, mainContent, mainContentLoaded,
    setLatexContent, setSavedContent, setMainAhead,
    setShowPushModal,
  } = useEditorStore();

  const needsPush = mainContentLoaded && latexContent !== mainContent;

  const [commitMsg, setCommitMsg] = useState("");
  const [genLoading, setGenLoading] = useState(false);
  const [versions, setVersions] = useState<DocumentVersion[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [selectedVersion, setSelectedVersion] = useState<DocumentVersion | null>(null);

  useEffect(() => {
    setHistoryLoading(true);
    getVersionHistory(projectId)
      .then((data) => setVersions(data.versions))
      .catch(console.error)
      .finally(() => setHistoryLoading(false));
  }, [projectId]);

  const canPush = myRole === "owner" || myRole === "editor";

  const changes = needsPush
    ? [{ file: "main.tex", status: "M" as const }]
    : [];

  const handleGenerate = async () => {
    if (genLoading || !needsPush) return;
    setGenLoading(true);
    try {
      const result = await generateDiffSummary(projectId, mainContent, latexContent);
      setCommitMsg(result.summary);
    } catch {
      // silently fail — user can type manually
    } finally {
      setGenLoading(false);
    }
  };


  return (
    <>
      {/* Header */}
      <div style={{ padding: "12px 12px 8px" }}>
        <div
          style={{
            fontSize: 11,
            color: "var(--ink-3)",
            fontFamily: "var(--font-mono)",
            letterSpacing: ".08em",
            textTransform: "uppercase",
          }}
        >
          Source Control
        </div>
        <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 2, fontFamily: "var(--font-mono)" }}>
          origin/main
        </div>
      </div>

      <div
        style={{
          flex: 1,
          overflow: "auto",
          padding: "8px 10px 12px",
          borderTop: "1px solid var(--rule)",
          display: "flex",
          flexDirection: "column",
          gap: 10,
        }}
      >
        {/* Branch status */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            padding: "6px 8px",
            background: "var(--bg)",
            border: "1px solid var(--rule)",
            borderRadius: 8,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <GitBranch size={13} style={{ color: "var(--ink-3)" }} />
            <span style={{ fontSize: 12, color: "var(--ink-2)", fontFamily: "var(--font-mono)" }}>main</span>
          </div>
          {needsPush && (
            <span style={{ fontSize: 10, color: "var(--accent)", fontFamily: "var(--font-mono)" }}>
              ↑ ahead
            </span>
          )}
          {!needsPush && (
            <span style={{ fontSize: 10, color: "var(--ok)", fontFamily: "var(--font-mono)" }}>
              up to date
            </span>
          )}
        </div>

        {/* Push button */}
        <div style={{ display: "flex", gap: 6 }}>
          <button
            className="btn accent sm"
            style={{ flex: 1, justifyContent: "center" }}
            onClick={() => setShowPushModal(true)}
            disabled={!needsPush || !canPush}
          >
            <Upload size={12} />
            Push
          </button>
        </div>

        {/* Commit message */}
        {canPush && (
          <div>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: 5,
              }}
            >
              <span
                style={{
                  fontSize: 10.5,
                  color: "var(--ink-3)",
                  fontFamily: "var(--font-mono)",
                  textTransform: "uppercase",
                  letterSpacing: ".06em",
                }}
              >
                Message
              </span>
              <button
                className="btn ghost sm"
                style={{ padding: "2px 7px", fontSize: 10.5, gap: 4 }}
                onClick={handleGenerate}
                disabled={genLoading || !needsPush}
                title="Generate AI summary"
              >
                {genLoading ? <Loader2 size={10} className="animate-spin" /> : <Sparkles size={10} />}
                AI
              </button>
            </div>
            <textarea
              className="textarea"
              rows={3}
              placeholder="Describe your changes…"
              value={commitMsg}
              onChange={(e) => setCommitMsg(e.target.value)}
              style={{ fontSize: 12, padding: "7px 9px", resize: "none" }}
            />
          </div>
        )}

        {/* Changed files */}
        {changes.length > 0 && (
          <div>
            <div
              style={{
                fontSize: 10.5,
                color: "var(--ink-3)",
                fontFamily: "var(--font-mono)",
                textTransform: "uppercase",
                letterSpacing: ".06em",
                marginBottom: 4,
              }}
            >
              Changes ({changes.length})
            </div>
            {changes.map((c) => (
              <div key={c.file} className="tree-row" style={{ cursor: "default" }}>
                <span
                  style={{
                    width: 14,
                    height: 14,
                    borderRadius: 3,
                    display: "grid",
                    placeItems: "center",
                    fontSize: 9,
                    fontWeight: 700,
                    fontFamily: "var(--font-mono)",
                    flexShrink: 0,
                    background: "color-mix(in oklab, var(--warn) 22%, var(--bg))",
                    color: "var(--warn)",
                  }}
                >
                  {c.status}
                </span>
                <span
                  style={{
                    flex: 1,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                    fontSize: 12,
                    color: "var(--ink-2)",
                  }}
                >
                  {c.file}
                </span>
              </div>
            ))}
          </div>
        )}

        {!needsPush && (
          <div
            style={{
              textAlign: "center",
              padding: "24px 0",
              color: "var(--ink-4)",
              fontSize: 12,
            }}
          >
            No changes
          </div>
        )}

        {/* Version history */}
        <div>
          <div
            style={{
              fontSize: 10.5,
              color: "var(--ink-3)",
              fontFamily: "var(--font-mono)",
              textTransform: "uppercase",
              letterSpacing: ".06em",
              marginBottom: 6,
              borderTop: "1px solid var(--rule)",
              paddingTop: 10,
            }}
          >
            History ({versions.length})
          </div>
          {historyLoading && (
            <div style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: 16 }}>
              <Loader2 size={16} className="animate-spin" style={{ color: "var(--accent)" }} />
            </div>
          )}
          {!historyLoading && versions.length === 0 && (
            <div style={{ fontSize: 11, color: "var(--ink-4)", padding: "8px 0" }}>
              No versions pushed yet.
            </div>
          )}
          {!historyLoading && versions.length > 0 && (
            <div style={{ position: "relative", marginLeft: 7 }}>
              {/* Continuous green line behind all dots */}
              {versions.length > 1 && (
                <div style={{
                  position: "absolute",
                  left: 4,
                  top: 9,
                  bottom: 17,
                  width: 2,
                  background: "var(--ok)",
                  borderRadius: 1,
                }} />
              )}
              {versions.map((v, idx) => {
                const name = v.pushed_by?.name || "Unknown";
                const ago = timeAgo(v.created_at);
                const isRestore = v.ai_summary?.toLowerCase().startsWith("restored");
                const dotColor = isRestore ? "var(--err)" : "var(--accent)";
                return (
                  <div
                    key={v.id}
                    onClick={() => setSelectedVersion(v)}
                    className="tree-row"
                    style={{ cursor: "pointer", padding: "4px 0", borderRadius: 6, display: "flex", gap: 10, position: "relative" }}
                  >
                    {/* Dot on the line */}
                    <div style={{
                      width: 10, height: 10, borderRadius: "50%",
                      background: dotColor,
                      boxShadow: `0 0 0 3px color-mix(in oklab, ${dotColor} 20%, transparent)`,
                      flexShrink: 0, zIndex: 1,
                      marginTop: 4,
                    }} />
                    {/* Content */}
                    <div style={{ flex: 1, minWidth: 0, paddingBottom: 8 }}>
                      <div style={{ fontSize: 11.5, color: "var(--ink-2)", lineHeight: 1.35 }}>
                        <span style={{ fontWeight: 600, fontFamily: "var(--font-mono)", color: dotColor }}>v{v.version_number}</span>
                        {" · "}
                        <span>{name}</span>
                      </div>
                      {v.ai_summary && (
                        <div
                          style={{
                            fontSize: 10.5,
                            color: "var(--ink-4)",
                            marginTop: 1,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {v.ai_summary}
                        </div>
                      )}
                      <div style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginTop: 2, display: "flex", gap: 6 }}>
                        <span>{ago} ago</span>
                        {v.diff_stats && (
                          <>
                            <span style={{ color: "var(--ok)" }}>+{v.diff_stats.lines_added}</span>
                            <span style={{ color: "var(--err)" }}>−{v.diff_stats.lines_removed}</span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Version detail modal */}
      {selectedVersion && (
        <VersionDetailModal
          projectId={projectId}
          version={selectedVersion}
          onClose={() => setSelectedVersion(null)}
          onRestored={() => {
            setSelectedVersion(null);
            setMainAhead(false);
            // Refresh version history
            getVersionHistory(projectId)
              .then((data) => setVersions(data.versions))
              .catch(console.error);
            // Reload restored content into the editor
            readFile(projectId, "main.tex")
              .then((content) => {
                const store = useEditorStore.getState();
                store.setLatexContent(content);
                store.setSavedContent(content);
              })
              .catch(console.error);
          }}
          canRestore={myRole === "owner"}
        />
      )}
    </>
  );
}

function timeAgo(isoString: string): string {
  const diff = Date.now() - new Date(isoString).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  return `${Math.floor(hrs / 24)}d`;
}
