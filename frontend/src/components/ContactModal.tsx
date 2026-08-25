"use client";

import { useState, useCallback } from "react";
import { X, Mail, Loader2, Send, CheckCircle2 } from "lucide-react";
import { submitContactRequest } from "@/lib/api";

export const CONTACT_EMAIL = "krishna@sagitra.com";

interface Props {
  onClose: () => void;
}

// Public contact form for logged-out visitors (login page nav + footer).
// The in-app SupportModal is the authenticated twin of this — it can attach a
// file and infers the sender from the session; here the sender types their own
// email, and the mailto link is offered as the no-form path.
export default function ContactModal({ onClose }: Props) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);

  const canSubmit =
    name.trim().length > 0 &&
    /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()) &&
    title.trim().length > 0 &&
    message.trim().length > 0 &&
    !submitting;

  const handleSubmit = useCallback(async () => {
    if (submitting) return;
    setSubmitting(true);
    setError(null);

    try {
      await submitContactRequest(name.trim(), email.trim(), title.trim(), message.trim());
      setSuccess(true);
      setTimeout(onClose, 1800);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to send your message.");
      setSubmitting(false);
    }
  }, [name, email, title, message, submitting, onClose]);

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
              <Mail size={18} style={{ color: "var(--accent)" }} /> Contact us
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3 }}>
              Questions, demos, or anything else — we read every message.
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {/* Body */}
        <div style={{ flex: 1, overflow: "auto", padding: "16px 20px" }}>
          {success ? (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10, padding: "32px 0", textAlign: "center" }}>
              <CheckCircle2 size={36} style={{ color: "var(--accent)" }} />
              <div style={{ fontSize: 15, color: "var(--ink)" }}>Thanks — your message was sent.</div>
              <div style={{ fontSize: 12, color: "var(--ink-3)" }}>We&rsquo;ll reply to {email.trim()}.</div>
            </div>
          ) : (
            <>
              {/* Email-instead banner — the form is one option, not the only one. */}
              <div
                style={{
                  display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap",
                  padding: "10px 12px", marginBottom: 16, borderRadius: 8,
                  background: "var(--bg-2)", border: "1px solid var(--rule)",
                  fontSize: 13, color: "var(--ink-3)",
                }}
              >
                <Mail size={14} style={{ color: "var(--accent)", flexShrink: 0 }} />
                <span>Prefer email? Write to</span>
                <a
                  href={`mailto:${CONTACT_EMAIL}`}
                  style={{ color: "var(--accent)", textDecoration: "none", fontWeight: 600 }}
                >
                  {CONTACT_EMAIL}
                </a>
              </div>

              <div style={{ display: "flex", gap: 12, marginBottom: 14, flexWrap: "wrap" }}>
                <div style={{ flex: "1 1 180px" }}>
                  <label style={labelStyle}>
                    Name <span style={{ color: "var(--err)" }}>*</span>
                  </label>
                  <input
                    className="input"
                    autoFocus
                    placeholder="Your name"
                    value={name}
                    maxLength={255}
                    onChange={(e) => { setName(e.target.value); if (error) setError(null); }}
                  />
                </div>
                <div style={{ flex: "1 1 180px" }}>
                  <label style={labelStyle}>
                    Email <span style={{ color: "var(--err)" }}>*</span>
                  </label>
                  <input
                    className="input"
                    type="email"
                    placeholder="you@university.edu"
                    value={email}
                    maxLength={320}
                    onChange={(e) => { setEmail(e.target.value); if (error) setError(null); }}
                  />
                </div>
              </div>

              <div style={{ marginBottom: 14 }}>
                <label style={labelStyle}>
                  Subject <span style={{ color: "var(--err)" }}>*</span>
                </label>
                <input
                  className="input"
                  placeholder="e.g. Demo for my lab"
                  value={title}
                  maxLength={255}
                  onChange={(e) => { setTitle(e.target.value); if (error) setError(null); }}
                />
              </div>

              <div style={{ marginBottom: 4 }}>
                <label style={labelStyle}>
                  Message <span style={{ color: "var(--err)" }}>*</span>
                </label>
                <textarea
                  className="input"
                  placeholder="Tell us what you’re working on, or what you’d like to know…"
                  value={message}
                  maxLength={10000}
                  onChange={(e) => { setMessage(e.target.value); if (error) setError(null); }}
                  rows={6}
                  style={{ resize: "vertical", minHeight: 120 }}
                />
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
              {submitting ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
              {submitting ? "Sending…" : "Send message"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
