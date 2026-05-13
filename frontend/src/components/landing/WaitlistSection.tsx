"use client";

import { useCallback, useEffect, useState } from "react";
import { X } from "lucide-react";
import { waitlistApi } from "@/lib/api";

const CONTACT_EMAIL = "research.ykrishna@gmail.com";

function isValidEmail(email: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email.trim());
}

const fieldLabelStyle: React.CSSProperties = {
  fontSize: 11,
  fontFamily: "var(--font-mono)",
  letterSpacing: ".08em",
  textTransform: "uppercase",
  color: "var(--ink-3)",
  marginBottom: 7,
};

const fieldInputStyle: React.CSSProperties = {
  width: "100%",
  height: 44,
  padding: "0 14px",
  background: "var(--paper)",
  border: "1px solid var(--rule)",
  borderRadius: 10,
  color: "var(--ink)",
  font: "400 14px/1 var(--font-ui)",
  outline: "none",
  transition: "border-color .15s, box-shadow .15s",
};

const textareaStyle: React.CSSProperties = {
  ...fieldInputStyle,
  height: 92,
  padding: "12px 14px",
  resize: "vertical",
  font: "400 14px/1.5 var(--font-ui)",
};

type Status = "idle" | "submitting" | "success" | "duplicate" | "error";

function WaitlistModal({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [institution, setInstitution] = useState("");
  const [referrer, setReferrer] = useState("");
  const [position, setPosition] = useState("");
  const [otherInfo, setOtherInfo] = useState("");
  const [status, setStatus] = useState<Status>("idle");
  const [errMsg, setErrMsg] = useState("");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [onClose]);

  const requiredFilled =
    name.trim().length > 0 &&
    email.trim().length > 0 &&
    institution.trim().length > 0 &&
    referrer.trim().length > 0 &&
    position.trim().length > 0;

  const submit = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      setErrMsg("");
      if (!requiredFilled) {
        setErrMsg("Please fill in all required fields");
        return;
      }
      if (!isValidEmail(email)) {
        setErrMsg("Enter a valid email address");
        return;
      }
      setStatus("submitting");
      try {
        await waitlistApi({
          name: name.trim(),
          email: email.trim(),
          institution: institution.trim(),
          referrer: referrer.trim(),
          position: position.trim(),
          other_info: otherInfo.trim() || undefined,
        });
        setStatus("success");
      } catch (err: unknown) {
        const e = err as Error & { status?: number };
        if (e.status === 409) {
          setStatus("duplicate");
        } else {
          setStatus("error");
          setErrMsg(e.message || "Submission failed — please try again");
        }
      }
    },
    [name, email, institution, referrer, position, otherInfo, requiredFilled]
  );

  const isDone = status === "success" || status === "duplicate";

  return (
    <div
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Join the ScholarSK waitlist"
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 100,
        background: "rgba(0,0,0,0.7)",
        backdropFilter: "blur(8px)",
        WebkitBackdropFilter: "blur(8px)",
        display: "grid",
        placeItems: "center",
        padding: 24,
        overflowY: "auto",
        animation: "fadeIn .2s var(--ease)",
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="rise"
        style={{
          position: "relative",
          width: "min(520px, 100%)",
          maxHeight: "calc(100vh - 48px)",
          overflowY: "auto",
          padding: "32px 32px 28px",
          background: "var(--paper)",
          border: "1px solid var(--rule)",
          borderRadius: 18,
          boxShadow: "0 30px 80px rgba(0,0,0,0.35)",
        }}
      >
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          style={{
            position: "absolute",
            top: 14,
            right: 14,
            width: 32,
            height: 32,
            borderRadius: 999,
            background: "transparent",
            border: "1px solid var(--rule)",
            color: "var(--ink-3)",
            display: "grid",
            placeItems: "center",
            cursor: "pointer",
            transition: "background .15s ease, color .15s ease",
          }}
          onMouseEnter={(e) => {
            e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 6%, transparent)";
            e.currentTarget.style.color = "var(--ink)";
          }}
          onMouseLeave={(e) => {
            e.currentTarget.style.background = "transparent";
            e.currentTarget.style.color = "var(--ink-3)";
          }}
        >
          <X size={16} />
        </button>

        {isDone ? (
          <div style={{ textAlign: "center", padding: "12px 4px 4px" }}>
            <h2
              style={{
                fontFamily: "var(--font-serif)",
                fontSize: 26,
                lineHeight: 1.15,
                margin: "0 0 12px",
                letterSpacing: "-0.01em",
                color: "var(--ink)",
                fontWeight: 500,
              }}
            >
              {status === "success" ? (
                <>
                  You&rsquo;re on the{" "}
                  <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>list</em>.
                </>
              ) : (
                <>
                  You&rsquo;re already <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>in</em>.
                </>
              )}
            </h2>
            <p style={{ color: "var(--ink-3)", fontSize: 14, lineHeight: 1.55, margin: "0 0 22px" }}>
              {status === "success"
                ? "We&rsquo;ll email you when access opens. In the meantime, if you need it sooner, just reply to that email or message us at the address below."
                : "We already have your details — we&rsquo;ll be in touch when access opens."}
            </p>
            <p style={{ color: "var(--ink-3)", fontSize: 13, lineHeight: 1.55, margin: "0 0 22px" }}>
              Need access now? Email{" "}
              <a href={`mailto:${CONTACT_EMAIL}`} style={{ color: "var(--accent)", textDecoration: "none", fontWeight: 600 }}>
                {CONTACT_EMAIL}
              </a>{" "}
              with your name, email, institution, position, and what you&rsquo;d use ScholarSK for.
            </p>
            <button
              type="button"
              onClick={onClose}
              className="btn primary"
              style={{
                width: "100%",
                justifyContent: "center",
                height: 46,
                fontSize: 14,
                borderRadius: 10,
              }}
            >
              Back to landing →
            </button>
          </div>
        ) : (
          <form onSubmit={submit}>
            <h2
              style={{
                fontFamily: "var(--font-serif)",
                fontSize: 26,
                lineHeight: 1.15,
                margin: "0 0 6px",
                letterSpacing: "-0.01em",
                color: "var(--ink)",
                fontWeight: 500,
              }}
            >
              Join the <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>waitlist</em>.
            </h2>
            <p style={{ color: "var(--ink-3)", fontSize: 13, lineHeight: 1.55, margin: "0 0 22px" }}>
              We open access in waves. Tell us a bit about yourself and we&rsquo;ll email you when it&rsquo;s your turn.
            </p>

            <label style={{ display: "block", marginBottom: 14 }}>
              <div style={fieldLabelStyle}>
                Name <span style={{ color: "var(--err)" }}>*</span>
              </div>
              <input
                style={fieldInputStyle}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ada Lovelace"
                autoFocus
              />
            </label>

            <label style={{ display: "block", marginBottom: 14 }}>
              <div style={fieldLabelStyle}>
                Email <span style={{ color: "var(--err)" }}>*</span>
              </div>
              <input
                style={fieldInputStyle}
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="ada@analytic-engine.org"
                onBlur={() => {
                  if (email && !isValidEmail(email)) setErrMsg("Enter a valid email address");
                  else setErrMsg("");
                }}
              />
            </label>

            <label style={{ display: "block", marginBottom: 14 }}>
              <div style={fieldLabelStyle}>
                Institution <span style={{ color: "var(--err)" }}>*</span>
              </div>
              <input
                style={fieldInputStyle}
                value={institution}
                onChange={(e) => setInstitution(e.target.value)}
                placeholder="e.g. Stanford University, MIT CSAIL, DeepMind"
              />
            </label>

            <label style={{ display: "block", marginBottom: 14 }}>
              <div style={fieldLabelStyle}>
                Who told you about ScholarSK <span style={{ color: "var(--err)" }}>*</span>
              </div>
              <input
                style={fieldInputStyle}
                value={referrer}
                onChange={(e) => setReferrer(e.target.value)}
                placeholder='e.g. "Prof. Smith", "Twitter", "lab Slack"'
              />
            </label>

            <label style={{ display: "block", marginBottom: 14 }}>
              <div style={fieldLabelStyle}>
                Position <span style={{ color: "var(--err)" }}>*</span>
              </div>
              <select
                style={fieldInputStyle}
                value={position}
                onChange={(e) => setPosition(e.target.value)}
              >
                <option value="" disabled>Select your position…</option>
                <option value="Undergraduate student">Undergraduate student</option>
                <option value="Master&apos;s student">Master&rsquo;s student</option>
                <option value="PhD student">PhD student</option>
                <option value="Postdoc">Postdoc</option>
                <option value="Faculty / Professor">Faculty / Professor</option>
                <option value="Research scientist (industry)">Research scientist (industry)</option>
                <option value="Engineer (industry)">Engineer (industry)</option>
                <option value="Independent researcher">Independent researcher</option>
                <option value="Other">Other</option>
              </select>
            </label>

            <label style={{ display: "block", marginBottom: 16 }}>
              <div style={fieldLabelStyle}>What would you use ScholarSK for?</div>
              <textarea
                style={textareaStyle}
                value={otherInfo}
                onChange={(e) => setOtherInfo(e.target.value)}
                placeholder="Optional — a sentence or two about your research helps us prioritize."
              />
            </label>

            {errMsg && (
              <div style={{ fontSize: 12, color: "var(--err)", marginBottom: 12 }}>{errMsg}</div>
            )}

            <button
              type="submit"
              className="btn primary"
              disabled={!requiredFilled || status === "submitting"}
              style={{
                width: "100%",
                justifyContent: "center",
                height: 48,
                fontSize: 14,
                borderRadius: 10,
              }}
            >
              {status === "submitting" ? (
                <>
                  <span className="td" />
                  <span className="td" />
                  <span className="td" />
                </>
              ) : (
                <>Join the waitlist →</>
              )}
            </button>

            <p style={{ color: "var(--ink-4)", fontSize: 11, marginTop: 16, textAlign: "center", lineHeight: 1.5 }}>
              We won&rsquo;t share your details. Fields marked <span style={{ color: "var(--err)" }}>*</span> are required.
            </p>
          </form>
        )}
      </div>
    </div>
  );
}

export default function WaitlistSection() {
  const [open, setOpen] = useState(false);

  return (
    <section
      className="login-hero-scope"
      style={{
        padding: "64px 64px 72px",
        background: "var(--bg-cream)",
        borderTop: "1px solid var(--rule)",
        borderBottom: "1px solid var(--rule)",
      }}
    >
      <div
        style={{
          maxWidth: 720,
          margin: "0 auto",
          textAlign: "center",
        }}
      >
        <h2
          style={{
            fontFamily: "var(--font-serif)",
            fontSize: "clamp(28px, 3.6vw, 40px)",
            lineHeight: 1.1,
            letterSpacing: "-0.02em",
            margin: "0 0 12px",
            color: "var(--ink)",
            fontWeight: 500,
          }}
        >
          Join the <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>waitlist</em>.
        </h2>
        <p
          style={{
            color: "var(--ink-3)",
            fontSize: 16,
            lineHeight: 1.55,
            margin: "0 auto 28px",
            maxWidth: 520,
          }}
        >
          We open access in waves. Drop your details and we&rsquo;ll email you the moment it&rsquo;s your turn.
        </p>

        <button
          type="button"
          onClick={() => setOpen(true)}
          className="lhs-btn-dark"
          style={{ display: "inline-flex", alignItems: "center", gap: 6 }}
        >
          Join the waitlist <span className="arr">→</span>
        </button>

        <p
          style={{
            color: "var(--ink-3)",
            fontSize: 13,
            lineHeight: 1.6,
            margin: "26px auto 0",
            maxWidth: 560,
          }}
        >
          Need access now? Email{" "}
          <a
            href={`mailto:${CONTACT_EMAIL}`}
            style={{ color: "var(--accent)", textDecoration: "none", fontWeight: 600 }}
          >
            {CONTACT_EMAIL}
          </a>{" "}
          with your name, email, institution, position, and what you&rsquo;d use ScholarSK for — and we&rsquo;ll grant access manually.
        </p>
      </div>

      {open && <WaitlistModal onClose={() => setOpen(false)} />}
    </section>
  );
}
