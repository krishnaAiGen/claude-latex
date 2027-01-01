"use client";

import { useState, useRef, useCallback } from "react";
import { X, Upload, FileText, Loader2, LifeBuoy, CheckCircle2 } from "lucide-react";
import { submitSupportRequest } from "@/lib/api";

interface Props {
  onClose: () => void;
}

// In-app support form: a title, a message, and an optional screenshot or PDF.
// Submits in a single multipart request; the backend stores the row, emails
// the support address, and best-effort attaches the file inline.
export default function SupportModal({ onClose }: Props) {
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [file, setFile] = useState<File | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const canSubmit = title.trim().length > 0 && message.trim().length > 0 && !submitting;

  const handleFile = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    setFile(e.target.files?.[0] ?? null);
  }, []);

  const handleSubmit = useCallback(async () => {
    if (!title.trim() || !message.trim() || submitting) return;
    setSubmitting(true);
    setError(null);

    try {
      await submitSupportRequest(title.trim(), message.trim(), file);
      setSuccess(true);
      setTimeout(onClose, 1500);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to submit support request.");
      setSubmitting(false);
    }
  }, [title, message, file, submitting, onClose]);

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
          width: "min(520px, 100%)",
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
              <LifeBuoy size={18} style={{ color: "var(--accent)" }} /> Contact support
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3 }}>
              Tell us what&rsquo;s wrong — attach a screenshot if it helps
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {/* Body */}
        <div style={{ flex: 1, overflow: "auto", padding: "16px 20px" }}>
          {success ? (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10, padding: "32px 0", textAlign: "center" }}>
              <CheckCircle2 size={36} style={{ color: "var(--accent)" }} />
              <div style={{ fontSize: 15, color: "var(--ink)" }}>Thanks — your request was sent.</div>
              <div style={{ fontSize: 12, color: "var(--ink-3)" }}>We&rsquo;ll get back to you by email.</div>
            </div>
          ) : (
            <>
              {/* Title (required) */}
              <div style={{ marginBottom: 14 }}>
                <label style={labelStyle}>
                  Subject <span style={{ color: "var(--err)" }}>*</span>
                </label>
                <input
                  className="input"
                  autoFocus
                  placeholder="e.g. Compile fails after adding a figure"
                  value={title}
                  maxLength={255}
                  onChange={(e) => { setTitle(e.target.value); if (error) setError(null); }}
                />
              </div>

              {/* Message (required) */}
              <div style={{ marginBottom: 14 }}>
                <label style={labelStyle}>
                  Message <span style={{ color: "var(--err)" }}>*</span>
                </label>
                <textarea
                  className="input"
                  placeholder="Describe the problem or question in as much detail as you can…"
                  value={message}
                  maxLength={10000}
                  onChange={(e) => { setMessage(e.target.value); if (error) setError(null); }}
                  rows={6}
                  style={{ resize: "vertical", minHeight: 120 }}
                />
              </div>

              {/* Attachment */}
              <div style={{ marginBottom: 4 }}>
                <label style={labelStyle}>Attachment</label>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".png,.jpg,.jpeg,.webp,.gif,.pdf"
                  onChange={handleFile}
                  style={{ display: "none" }}
                />
                <button
                  className="btn ghost sm"
                  onClick={() => fileInputRef.current?.click()}
                  style={{ gap: 6, width: "100%", justifyContent: "center", padding: "10px 12px", border: "1px dashed var(--rule)", borderRadius: 10 }}
                >
                  {file ? <FileText size={14} style={{ color: "var(--accent)" }} /> : <Upload size={14} />}
                  <span style={{ fontSize: 13, color: file ? "var(--ink)" : "var(--ink-3)" }}>
                    {file ? file.name : "Attach a screenshot or PDF (optional)"}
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

              {error && (
                <div style={{ marginTop: 14, fontSize: 12, color: "var(--err)" }}>{error}</div>
              )}
            </>
          )}
        </div>

        {/* Footer */}
        {!success && (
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
              {submitting ? <Loader2 size={14} className="animate-spin" /> : <LifeBuoy size={14} />}
              {submitting ? "Sending…" : "Send request"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
