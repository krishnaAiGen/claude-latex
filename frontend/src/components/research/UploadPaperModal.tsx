"use client";

import { useState, useRef, useCallback } from "react";
import { X, Upload, FileText, Loader2, BookPlus } from "lucide-react";
import { addPaper, uploadPaperPdf, MAX_PDF_UPLOAD_BYTES } from "@/lib/api";
import { useEntitlements } from "@/hooks/useEntitlements";
import type { AddPaperInput } from "@/lib/api";

interface Props {
  projectId: string;
  onClose: () => void;
  onAdded: () => void;
}

// Manual paper upload. Required field is the paper "topic" (stored as the
// paper title — the dedup key). Everything else is optional. An attached PDF is
// uploaded after the paper is created; embedding/indexing stays lazy (runs on
// the first /ask), consistent with AI-added papers.
export default function UploadPaperModal({ projectId, onClose, onAdded }: Props) {
  const [topic, setTopic] = useState("");
  const [abstract, setAbstract] = useState("");
  const [authors, setAuthors] = useState("");
  const [venue, setVenue] = useState("");
  const [year, setYear] = useState("");
  const [doi, setDoi] = useState("");
  const [link, setLink] = useState("");
  const [citations, setCitations] = useState("");
  const [file, setFile] = useState<File | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { canFetchPdfs } = useEntitlements();  // PDF attach shown to owner/editor; per-plan total cap enforced server-side

  const canSubmit = topic.trim().length > 0 && !submitting;

  const handleFile = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0] ?? null;
    if (f && f.size > MAX_PDF_UPLOAD_BYTES) {
      setError("PDF is too large (max 50 MB).");
      setFile(null);
      return;
    }
    setFile(f);
  }, []);

  const handleSubmit = useCallback(async () => {
    const title = topic.trim();
    if (!title || submitting) return;
    setSubmitting(true);
    setError(null);
    setWarning(null);

    const parsedYear = parseInt(year, 10);
    const parsedCitations = parseInt(citations, 10);
    const input: AddPaperInput = {
      title,
      authors: authors.trim() || undefined,
      year: !isNaN(parsedYear) ? parsedYear : null,
      venue: venue.trim() || null,
      abstract: abstract.trim() || null,
      abstract_source: abstract.trim() ? "full" : "none",
      link: link.trim() || null,
      doi: doi.trim() || null,
      citations: !isNaN(parsedCitations) ? parsedCitations : 0,
    };

    try {
      const r = await addPaper(projectId, input);
      if (r.status === "duplicate") {
        setError("Paper already in collection — try a different topic.");
        setSubmitting(false);
        return;
      }

      // Paper created. Upload the PDF if one was attached. A PDF failure is
      // non-blocking: the paper already exists in the collection.
      if (file) {
        try {
          await uploadPaperPdf(projectId, r.paper_id, file);
        } catch {
          // Surface a non-fatal note, but still finish: the paper is added.
          setWarning("Paper added, but the PDF upload failed. You can attach it later from the paper.");
        }
      }

      onAdded();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to add paper.");
      setSubmitting(false);
    }
  }, [topic, abstract, authors, venue, year, doi, link, citations, file, submitting, projectId, onAdded, onClose]);

  const labelStyle: React.CSSProperties = {
    fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)",
    letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 5, display: "block",
  };

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed",
        inset: 0,
        background: "color-mix(in oklab, var(--ink) 45%, transparent)",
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
          width: "min(560px, 100%)",
          maxHeight: "88vh",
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
            padding: "18px 20px 14px",
            borderBottom: "1px solid var(--rule)",
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, letterSpacing: "-0.01em", display: "flex", alignItems: "center", gap: 8 }}>
              <BookPlus size={18} style={{ color: "var(--accent)" }} /> Add a paper
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3 }}>
              Manually add a paper to this collection · only the topic is required
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {/* Body */}
        <div style={{ flex: 1, overflow: "auto", padding: "16px 20px" }}>
          {/* Topic (required) */}
          <div style={{ marginBottom: 14 }}>
            <label style={labelStyle}>
              Paper topic <span style={{ color: "var(--err)" }}>*</span>
            </label>
            <input
              className="input"
              autoFocus
              placeholder="e.g. Federated learning for mental health"
              value={topic}
              onChange={(e) => { setTopic(e.target.value); if (error) setError(null); }}
            />
          </div>

          {/* Abstract */}
          <div style={{ marginBottom: 14 }}>
            <label style={labelStyle}>Abstract</label>
            <textarea
              className="input"
              placeholder="Paste the paper abstract (optional)"
              value={abstract}
              onChange={(e) => setAbstract(e.target.value)}
              rows={4}
              style={{ resize: "vertical", minHeight: 80 }}
            />
          </div>

          {/* PDF — attach shown to owner/editor; the per-plan total cap is enforced
              server-side (a 403 surfaces if the owner is at their cap). */}
          {canFetchPdfs && (
          <div style={{ marginBottom: 14 }}>
            <label style={labelStyle}>PDF</label>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,application/pdf"
              onChange={handleFile}
              style={{ display: "none" }}
            />
            <button
              className="btn ghost sm"
              onClick={() => fileInputRef.current?.click()}
              style={{ gap: 6, width: "100%", justifyContent: "center", padding: "10px 12px", border: "1px dashed var(--rule)", borderRadius: 8 }}
            >
              {file ? <FileText size={14} style={{ color: "var(--accent)" }} /> : <Upload size={14} />}
              <span style={{ fontSize: 13, color: file ? "var(--ink)" : "var(--ink-3)" }}>
                {file ? file.name : "Choose a PDF (optional)"}
              </span>
            </button>
            {file && (
              <button
                className="btn ghost sm"
                onClick={() => { setFile(null); if (fileInputRef.current) fileInputRef.current.value = ""; }}
                style={{ marginTop: 6, fontSize: 11, color: "var(--ink-3)", gap: 4 }}
              >
                <X size={11} /> Remove file
              </button>
            )}
          </div>
          )}

          {/* Authors + Venue */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 14 }}>
            <div>
              <label style={labelStyle}>Authors</label>
              <input className="input" placeholder="Doe, J., Smith, A." value={authors} onChange={(e) => setAuthors(e.target.value)} />
            </div>
            <div>
              <label style={labelStyle}>Venue</label>
              <input className="input" placeholder="NeurIPS, JMLR…" value={venue} onChange={(e) => setVenue(e.target.value)} />
            </div>
          </div>

          {/* Year + Citations */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 14 }}>
            <div>
              <label style={labelStyle}>Year</label>
              <input className="input" type="number" placeholder="2024" value={year} onChange={(e) => setYear(e.target.value)} />
            </div>
            <div>
              <label style={labelStyle}>Citations</label>
              <input className="input" type="number" placeholder="0" value={citations} onChange={(e) => setCitations(e.target.value)} />
            </div>
          </div>

          {/* DOI + Link */}
          <div style={{ marginBottom: 4 }}>
            <label style={labelStyle}>DOI</label>
            <input className="input" placeholder="10.1145/…" value={doi} onChange={(e) => setDoi(e.target.value)} style={{ marginBottom: 14 }} />
            <label style={labelStyle}>Link</label>
            <input className="input" placeholder="https://arxiv.org/abs/…" value={link} onChange={(e) => setLink(e.target.value)} />
          </div>

          {error && (
            <div style={{ marginTop: 14, fontSize: 12, color: "var(--err)" }}>{error}</div>
          )}
          {warning && (
            <div style={{ marginTop: 14, fontSize: 12, color: "var(--warn)" }}>{warning}</div>
          )}
        </div>

        {/* Footer */}
        <div
          style={{
            padding: "14px 20px",
            borderTop: "1px solid var(--rule)",
            background: "var(--bg-2)",
            display: "flex",
            alignItems: "center",
            justifyContent: "flex-end",
            gap: 8,
          }}
        >
          <button className="btn ghost" onClick={onClose} disabled={submitting}>Cancel</button>
          <button
            className="btn"
            onClick={handleSubmit}
            disabled={!canSubmit}
            style={{
              background: "var(--accent)", borderColor: "var(--accent)", color: "white",
              gap: 6, opacity: canSubmit ? 1 : 0.5, cursor: canSubmit ? "pointer" : "not-allowed",
            }}
          >
            {submitting ? <Loader2 size={14} className="animate-spin" /> : <BookPlus size={14} />}
            {submitting ? "Adding…" : "Add to collection"}
          </button>
        </div>
      </div>
    </div>
  );
}
