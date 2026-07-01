"use client";

import { useState, useRef, useCallback } from "react";
import { X, Upload, FileText, Loader2, Link2, FilePlus } from "lucide-react";
import { uploadPaperPdf, fetchPaperPdfFromUrl, MAX_PDF_UPLOAD_BYTES } from "@/lib/api";

interface Props {
  projectId: string;
  paperId: string;
  paperTitle?: string;
  onClose: () => void;
  onDone: () => void;
}

// Manual PDF fallback for a paper with no auto-resolvable PDF (OpenAlex/arXiv miss).
// Attach a local file OR fetch from any URL — whichever the user has. The file goes
// through uploadPaperPdf; the URL through the SSRF-guarded fetch-url endpoint.
export default function AttachPdfModal({ projectId, paperId, paperTitle, onClose, onDone }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFile = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0] ?? null;
    setError(null);
    if (f && f.size > MAX_PDF_UPLOAD_BYTES) {
      setError("PDF is too large (max 50 MB).");
      setFile(null);
      return;
    }
    setFile(f);
  }, []);

  const canSubmit = (!!file || url.trim().length > 0) && !submitting;

  const handleSubmit = useCallback(async () => {
    if (!canSubmit) return;
    setSubmitting(true);
    setError(null);
    try {
      if (file) {
        await uploadPaperPdf(projectId, paperId, file);
      } else {
        await fetchPaperPdfFromUrl(projectId, paperId, url.trim());
      }
      onDone();
      onClose();
    } catch (e) {
      // Backend returns a readable detail ("Failed to fetch a PDF from that URL.",
      // "That URL isn't allowed.", "That file isn't a PDF.").
      setError(e instanceof Error ? e.message : "Failed to fetch.");
      setSubmitting(false);
    }
  }, [canSubmit, file, url, projectId, paperId, onDone, onClose]);

  const labelStyle: React.CSSProperties = {
    fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)",
    letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 5, display: "block",
  };

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed", inset: 0,
        background: "color-mix(in oklab, var(--ink) 45%, transparent)",
        backdropFilter: "blur(4px)", zIndex: 100, display: "grid", placeItems: "center", padding: 20,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        style={{ width: "min(520px, 100%)", display: "flex", flexDirection: "column", animation: "rise .28s var(--spring)", padding: 0, overflow: "hidden" }}
      >
        {/* Header */}
        <div style={{ padding: "18px 20px 14px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, letterSpacing: "-0.01em", display: "flex", alignItems: "center", gap: 8 }}>
              <FilePlus size={18} style={{ color: "var(--accent)" }} /> Attach a PDF
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {paperTitle ? paperTitle : "Upload a file or fetch from a URL"}
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {/* Body */}
        <div style={{ padding: "16px 20px" }}>
          {/* File */}
          <label style={labelStyle}>Upload a PDF</label>
          <input ref={fileInputRef} type="file" accept="application/pdf,.pdf" onChange={handleFile} style={{ display: "none" }} />
          <button
            className="btn"
            onClick={() => fileInputRef.current?.click()}
            style={{ width: "100%", justifyContent: "flex-start", gap: 8, marginBottom: 14 }}
          >
            {file ? <FileText size={14} /> : <Upload size={14} />}
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {file ? file.name : "Choose a PDF file…"}
            </span>
          </button>

          {/* Divider */}
          <div style={{ display: "flex", alignItems: "center", gap: 10, margin: "6px 0 14px", color: "var(--ink-4)", fontSize: 11 }}>
            <div style={{ flex: 1, height: 1, background: "var(--rule)" }} /> OR <div style={{ flex: 1, height: 1, background: "var(--rule)" }} />
          </div>

          {/* URL */}
          <label style={labelStyle}>Fetch from a URL</label>
          <div style={{ position: "relative" }}>
            <Link2 size={14} style={{ position: "absolute", left: 10, top: "50%", transform: "translateY(-50%)", color: "var(--ink-4)" }} />
            <input
              className="input"
              placeholder="https://…/paper.pdf"
              value={url}
              onChange={(e) => { setUrl(e.target.value); setError(null); }}
              onKeyDown={(e) => { if (e.key === "Enter") handleSubmit(); }}
              disabled={!!file}
              style={{ width: "100%", boxSizing: "border-box", paddingLeft: 32, opacity: file ? 0.5 : 1 }}
            />
          </div>
          {file && (
            <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 5 }}>
              Clear the file to fetch from a URL instead.
            </div>
          )}

          {error && (
            <div style={{ marginTop: 12, fontSize: 12.5, color: "var(--err)" }}>{error}</div>
          )}
        </div>

        {/* Footer */}
        <div style={{ padding: "12px 20px", borderTop: "1px solid var(--rule)", display: "flex", justifyContent: "flex-end", gap: 8 }}>
          <button className="btn ghost" onClick={onClose} disabled={submitting}>Cancel</button>
          <button className="btn" onClick={handleSubmit} disabled={!canSubmit}>
            {submitting ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />}
            {submitting ? "Fetching…" : file ? "Upload" : "Fetch"}
          </button>
        </div>
      </div>
    </div>
  );
}
