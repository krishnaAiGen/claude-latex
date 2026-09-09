"use client";

import { useCallback, useState } from "react";
import { AlreadyOnWaitlistError, joinWaitlist } from "@/lib/api";

const MONO = "var(--font-loop-mono), 'IBM Plex Mono', monospace";
const SERIF = "var(--font-loop-serif), 'Playfair Display', serif";

const label: React.CSSProperties = {
  display: "block", marginBottom: 5, fontFamily: MONO, fontSize: 10,
  letterSpacing: ".12em", textTransform: "uppercase", color: "#5c6169",
};

const inputStyle: React.CSSProperties = {
  width: "100%", padding: "10px 12px", borderRadius: 9, border: "1px solid rgba(20,23,26,.18)",
  background: "#fff", fontSize: 14, color: "#14171a", fontFamily: "inherit",
};

/**
 * Loop-tier waitlist form. Posts to the public /api/waitlist endpoint (name,
 * email, institution, referrer, position + optional note). Styled to the loop
 * landing's Emerald look rather than the app shell — it only opens from there.
 */
export default function WaitlistModal({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [institution, setInstitution] = useState("");
  const [position, setPosition] = useState("");
  const [referrer, setReferrer] = useState("");
  const [otherInfo, setOtherInfo] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // "joined" = new signup, "already" = 409, both are happy endings.
  const [done, setDone] = useState<"joined" | "already" | null>(null);

  const canSubmit =
    name.trim().length > 0 &&
    /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()) &&
    institution.trim().length > 0 &&
    position.trim().length > 0 &&
    referrer.trim().length > 0 &&
    !submitting;

  const handleSubmit = useCallback(async () => {
    if (submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await joinWaitlist({
        name: name.trim(),
        email: email.trim(),
        institution: institution.trim(),
        position: position.trim(),
        referrer: referrer.trim(),
        other_info: otherInfo.trim() || undefined,
      });
      setDone("joined");
    } catch (e) {
      if (e instanceof AlreadyOnWaitlistError) {
        setDone("already");
      } else {
        setError(e instanceof Error ? e.message : "Failed to join the waitlist.");
        setSubmitting(false);
      }
    }
  }, [name, email, institution, position, referrer, otherInfo, submitting]);

  const field = (
    lbl: string,
    value: string,
    set: (v: string) => void,
    placeholder: string,
    opts: { type?: string; autoFocus?: boolean } = {},
  ) => (
    <div style={{ flex: "1 1 200px" }}>
      <label style={label}>{lbl} <span style={{ color: "#b3423a" }}>*</span></label>
      <input
        className="llw-input"
        style={inputStyle}
        type={opts.type ?? "text"}
        autoFocus={opts.autoFocus}
        placeholder={placeholder}
        value={value}
        maxLength={255}
        onChange={(e) => { set(e.target.value); if (error) setError(null); }}
      />
    </div>
  );

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed", inset: 0, zIndex: 100, display: "grid", placeItems: "center", padding: 20,
        background: "rgba(14,21,18,.55)", backdropFilter: "blur(4px)", WebkitBackdropFilter: "blur(4px)",
      }}
    >
      <style>{`.llw-input:focus{outline:none;border-color:var(--a1);box-shadow:0 0 0 3px color-mix(in srgb, var(--a2) 18%, transparent)}`}</style>
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: "min(560px, 100%)", maxHeight: "88vh", overflowY: "auto",
          background: "#f4f3ef", borderRadius: 16, border: "1px solid rgba(20,23,26,.12)",
          boxShadow: "0 32px 80px -24px rgba(14,21,18,.55)", padding: "26px 26px 24px",
        }}
      >
        {done ? (
          <div style={{ textAlign: "center", padding: "26px 8px" }}>
            <div style={{ fontFamily: MONO, fontSize: 10, letterSpacing: ".14em", textTransform: "uppercase", color: "var(--a1)" }}>
              ✓ {done === "already" ? "already on the list" : "you're on the list"}
            </div>
            <div style={{ marginTop: 12, fontFamily: SERIF, fontSize: 28, lineHeight: 1.15, color: "#14171a" }}>
              {done === "already" ? "We already have you down." : "You're on the loop waitlist."}
            </div>
            <p style={{ margin: "12px auto 0", maxWidth: "42ch", fontSize: 14, lineHeight: 1.6, color: "#3f454c" }}>
              We&rsquo;ll write to {email.trim()} as autonomous passes open up. Until then, the three live
              agents are free to try in the workspace.
            </p>
            <div style={{ marginTop: 20, display: "flex", gap: 10, justifyContent: "center", flexWrap: "wrap" }}>
              <a className="ll-btn-green" href="/scripta" style={{ display: "inline-flex", alignItems: "center", gap: 7, padding: "10px 16px", borderRadius: 9, background: "var(--a1)", color: "#fff", fontSize: 13.5, fontWeight: 600 }}>
                Open the workspace <span style={{ opacity: 0.7 }}>→</span>
              </a>
              <button onClick={onClose} style={{ padding: "10px 16px", borderRadius: 9, border: "1px solid rgba(20,23,26,.2)", background: "transparent", color: "#14171a", fontSize: 13.5, fontWeight: 500, cursor: "pointer", fontFamily: "inherit" }}>
                Close
              </button>
            </div>
          </div>
        ) : (
          <>
            <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
              <div>
                <div style={{ fontFamily: MONO, fontSize: 10, letterSpacing: ".14em", textTransform: "uppercase", color: "#a6701a" }}>Loop tier · in build</div>
                <div style={{ marginTop: 8, fontFamily: SERIF, fontSize: 27, lineHeight: 1.12, color: "#14171a" }}>
                  Join the loop <span style={{ fontStyle: "italic", color: "var(--a1)" }}>waitlist.</span>
                </div>
                <p style={{ margin: "8px 0 0", fontSize: 13.5, lineHeight: 1.55, color: "#3f454c" }}>
                  Autonomous passes open to the waitlist first. Tell us who you are and we&rsquo;ll reach out
                  as seats unlock.
                </p>
              </div>
              <button onClick={onClose} aria-label="Close" style={{ flex: "none", width: 30, height: 30, borderRadius: 8, border: "1px solid rgba(20,23,26,.15)", background: "transparent", color: "#5c6169", fontSize: 15, cursor: "pointer", lineHeight: 1 }}>
                ×
              </button>
            </div>

            <div style={{ marginTop: 20, display: "flex", flexDirection: "column", gap: 14 }}>
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                {field("Name", name, setName, "Your name", { autoFocus: true })}
                {field("Email", email, setEmail, "you@university.edu", { type: "email" })}
              </div>
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                {field("Institution", institution, setInstitution, "University, lab or company")}
                {field("Role", position, setPosition, "PhD student, postdoc, PI…")}
              </div>
              <div>
                <label style={label}>How did you hear about the loop? <span style={{ color: "#b3423a" }}>*</span></label>
                <input
                  className="llw-input"
                  style={inputStyle}
                  placeholder="A colleague, X/Twitter, a workshop…"
                  value={referrer}
                  maxLength={500}
                  onChange={(e) => { setReferrer(e.target.value); if (error) setError(null); }}
                />
              </div>
              <div>
                <label style={label}>What would you run through it? <span style={{ color: "#8b9096", textTransform: "none", letterSpacing: 0 }}>(optional)</span></label>
                <textarea
                  className="llw-input"
                  style={{ ...inputStyle, resize: "vertical", minHeight: 74 }}
                  placeholder="The hypothesis or project you'd hand to the agents first…"
                  value={otherInfo}
                  maxLength={2000}
                  rows={3}
                  onChange={(e) => setOtherInfo(e.target.value)}
                />
              </div>
            </div>

            {error && <div style={{ marginTop: 12, fontSize: 12.5, color: "#b3423a" }}>{error}</div>}

            <div style={{ marginTop: 18, display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 10 }}>
              <button onClick={onClose} disabled={submitting} style={{ padding: "10px 16px", borderRadius: 9, border: "1px solid rgba(20,23,26,.2)", background: "transparent", color: "#14171a", fontSize: 13.5, fontWeight: 500, cursor: "pointer", fontFamily: "inherit" }}>
                Cancel
              </button>
              <button
                className="ll-btn-green"
                onClick={handleSubmit}
                disabled={!canSubmit}
                style={{
                  padding: "10px 18px", borderRadius: 9, border: "none", background: "var(--a1)", color: "#fff",
                  fontSize: 13.5, fontWeight: 600, fontFamily: "inherit",
                  opacity: canSubmit ? 1 : 0.5, cursor: canSubmit ? "pointer" : "not-allowed",
                }}
              >
                {submitting ? "Joining…" : "Join the waitlist"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
