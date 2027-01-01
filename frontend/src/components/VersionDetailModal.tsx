"use client";

import { useState, useEffect } from "react";
import { X, RotateCcw, Loader2, FileDown } from "lucide-react";
import { getVersion, restoreVersion, compileVersionPdf } from "@/lib/api";
import { computeDiff, type DiffLine } from "@/lib/diff";
import type { DocumentVersion } from "@/lib/types";

interface Props {
  projectId: string;
  version: DocumentVersion;
  onClose: () => void;
  onRestored: () => void;
  canRestore: boolean;
}

export default function VersionDetailModal({ projectId, version, onClose, onRestored, canRestore }: Props) {
  const [diffResult, setDiffResult] = useState<DiffLine[]>([]);
  const [loading, setLoading] = useState(true);
  const [restoring, setRestoring] = useState(false);
  const [versionContent, setVersionContent] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadErr, setDownloadErr] = useState("");

  useEffect(() => {
    getVersion(projectId, version.id)
      .then((data) => {
        setVersionContent(data.content);
        const diff = computeDiff(data.previous_content, data.content);
        setDiffResult(diff);
      })
      .catch(console.error)
      .finally(() => setLoading(false));
  }, [projectId, version.id]);

  const handleDownloadPdf = async () => {
    if (!versionContent) return;
    setDownloading(true);
    setDownloadErr("");
    try {
      const blob = await compileVersionPdf(projectId, versionContent);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `v${version.version_number}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: unknown) {
      setDownloadErr(e instanceof Error ? e.message : "Compile failed — check the LaTeX source");
    } finally {
      setDownloading(false);
    }
  };

  const handleRestore = async () => {
    setRestoring(true);
    try {
      await restoreVersion(projectId, version.id);
      onRestored();
      onClose();
    } catch (e) {
      console.error(e);
      setRestoring(false);
    }
  };

  // Use stored diff_stats (computed at push time) — fallback to local computation
  const addCount = version.diff_stats?.lines_added ?? diffResult.filter((l) => l.type === "add").length;
  const delCount = version.diff_stats?.lines_removed ?? diffResult.filter((l) => l.type === "remove").length;
  const pusherName = version.pushed_by?.name || "Unknown";
  const date = new Date(version.created_at).toLocaleString();

  const renderLineContent = (line: DiffLine) => {
    if (!line.segments) return line.content || "\u00a0";
    return line.segments.map((seg, i) => (
      <span
        key={i}
        style={seg.highlighted ? {
          background: line.type === "add"
            ? "color-mix(in oklab, var(--ok) 45%, transparent)"
            : "color-mix(in oklab, var(--err) 40%, transparent)",
          borderRadius: 2,
          fontWeight: 600,
        } : undefined}
      >
        {seg.text}
      </span>
    ));
  };

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed",
        inset: 0,
        background: "color-mix(in oklab, var(--ink) 50%, transparent)",
        backdropFilter: "blur(4px)",
        zIndex: 100,
        display: "grid",
        placeItems: "center",
        padding: 20,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        style={{
          width: "min(1040px, 100%)",
          height: "min(720px, 90vh)",
          display: "flex",
          flexDirection: "column",
          animation: "rise .28s var(--spring)",
          padding: 0,
          overflow: "hidden",
        }}
      >
        {/* Header */}
        <div
          style={{
            padding: "14px 18px",
            borderBottom: "1px solid var(--rule)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div
              style={{
                width: 30,
                height: 30,
                borderRadius: 10,
                background: "var(--accent)",
                display: "grid",
                placeItems: "center",
                color: "white",
                fontWeight: 700,
                fontSize: 13,
                fontFamily: "var(--font-mono)",
                flexShrink: 0,
              }}
            >
              v{version.version_number}
            </div>
            <div>
              <div style={{ fontFamily: "var(--font-serif)", fontSize: 18, letterSpacing: "-0.01em" }}>
                Version {version.version_number}
              </div>
              <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                {pusherName} · {date} · {addCount} additions, {delCount} deletions
              </div>
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {/* Two-column body */}
        <div style={{ display: "grid", gridTemplateColumns: "240px 1fr", flex: 1, minHeight: 0 }}>
          {/* Left: info */}
          <div
            style={{
              borderRight: "1px solid var(--rule)",
              background: "var(--bg-2)",
              overflow: "auto",
              display: "flex",
              flexDirection: "column",
            }}
          >
            <div
              style={{
                padding: "12px 12px 6px",
                fontSize: 10.5,
                fontFamily: "var(--font-mono)",
                letterSpacing: ".08em",
                textTransform: "uppercase",
                color: "var(--ink-3)",
              }}
            >
              Files · 1
            </div>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                padding: "8px 12px",
                fontSize: 12,
                background: "color-mix(in oklab, var(--accent) 12%, transparent)",
                borderLeft: "2px solid var(--accent)",
                color: "var(--ink)",
              }}
            >
              <span
                style={{
                  width: 14,
                  height: 14,
                  borderRadius: 5,
                  display: "grid",
                  placeItems: "center",
                  fontSize: 9,
                  fontWeight: 700,
                  fontFamily: "var(--font-mono)",
                  background: "color-mix(in oklab, var(--warn) 22%, var(--bg))",
                  color: "var(--warn)",
                }}
              >
                M
              </span>
              <span style={{ flex: 1 }}>main.tex</span>
              <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--ok)" }}>+{addCount}</span>
              <span style={{ fontFamily: "var(--font-mono)", fontSize: 10, color: "var(--err)" }}>−{delCount}</span>
            </div>

            {/* AI summary */}
            {version.ai_summary && (
              <>
                <div
                  style={{
                    padding: "12px 12px 4px",
                    fontSize: 10.5,
                    fontFamily: "var(--font-mono)",
                    letterSpacing: ".08em",
                    textTransform: "uppercase",
                    color: "var(--ink-3)",
                    borderTop: "1px solid var(--rule)",
                    marginTop: 8,
                  }}
                >
                  Commit message
                </div>
                <div style={{ padding: "6px 12px 12px", fontSize: 12, color: "var(--ink-2)", lineHeight: 1.5, fontStyle: "italic" }}>
                  {version.ai_summary}
                </div>
              </>
            )}

            {/* Diff stats */}
            {version.diff_stats && (
              <>
                <div
                  style={{
                    padding: "12px 12px 4px",
                    fontSize: 10.5,
                    fontFamily: "var(--font-mono)",
                    letterSpacing: ".08em",
                    textTransform: "uppercase",
                    color: "var(--ink-3)",
                    borderTop: "1px solid var(--rule)",
                  }}
                >
                  Stats
                </div>
                <div style={{ padding: "6px 12px 12px", fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)" }}>
                  <span style={{ color: "var(--ok)" }}>+{version.diff_stats.lines_added}</span>
                  {" / "}
                  <span style={{ color: "var(--err)" }}>−{version.diff_stats.lines_removed}</span>
                </div>
              </>
            )}
          </div>

          {/* Right: diff view */}
          <div style={{ overflow: "auto", background: "var(--bg)" }}>
            <div
              style={{
                padding: "10px 14px",
                borderBottom: "1px solid var(--rule)",
                background: "var(--bg-2)",
                fontFamily: "var(--font-mono)",
                fontSize: 12,
                color: "var(--ink-2)",
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
              }}
            >
              <span>main.tex</span>
              <span style={{ fontSize: 11, color: "var(--ink-3)" }}>
                <span style={{ color: "var(--ok)" }}>+{addCount}</span>
                {"  "}
                <span style={{ color: "var(--err)" }}>−{delCount}</span>
              </span>
            </div>
            <div style={{ padding: "4px 0" }}>
              {loading ? (
                <div style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: 40 }}>
                  <Loader2 size={20} className="animate-spin" style={{ color: "var(--accent)" }} />
                </div>
              ) : diffResult.length === 0 ? (
                <div style={{ padding: "20px 14px", fontFamily: "var(--font-mono)", fontSize: 12, color: "var(--ink-4)" }}>
                  No changes
                </div>
              ) : (
                diffResult.map((line, j) => (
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
                        color:
                          line.type === "add"
                            ? "var(--ok)"
                            : line.type === "remove"
                            ? "var(--err)"
                            : "var(--ink-4)",
                        userSelect: "none",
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
                      {renderLineContent(line)}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>

        {/* Footer */}
        <div
          style={{
            padding: "12px 18px",
            borderTop: "1px solid var(--rule)",
            background: "var(--bg-2)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 10,
          }}
        >
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
            v{version.version_number} · {pusherName}
            {downloadErr && (
              <span style={{ color: "var(--err)", marginLeft: 10 }}>{downloadErr}</span>
            )}
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              className="btn"
              onClick={handleDownloadPdf}
              disabled={downloading || !versionContent}
            >
              {downloading
                ? <><Loader2 size={13} className="animate-spin" /> Compiling…</>
                : <><FileDown size={13} /> Download PDF</>}
            </button>
            <button className="btn" onClick={onClose}>Close</button>
            {canRestore && (
              <button
                className="btn accent"
                onClick={handleRestore}
                disabled={restoring}
              >
                {restoring ? (
                  <><Loader2 size={13} className="animate-spin" /> Restoring…</>
                ) : (
                  <><RotateCcw size={13} /> Restore to v{version.version_number}</>
                )}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
