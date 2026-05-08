"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { GoogleLogin } from "@react-oauth/google";
import { loginApi, googleAuthApi, signupApi, verifyOtpApi, resendOtpApi } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";

type Mode = "signin" | "signup";
type AuthStep = "credentials" | "org" | "otp";

/** Validate that the string looks like a real email address. */
function isValidEmail(email: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email.trim());
}

function Avatar({ name, email, size = 32 }: { name: string; email: string; size?: number }) {
  const initials = (name || email).split(/[\s.@]+/).filter(Boolean).slice(0, 2).map((s) => s[0]?.toUpperCase()).join("");
  let h = 0;
  for (const c of email) h = (h * 31 + c.charCodeAt(0)) % 360;
  const bg = `oklch(70% 0.13 ${h})`;
  const bg2 = `oklch(58% 0.16 ${(h + 40) % 360})`;
  return (
    <div style={{ width: size, height: size, borderRadius: "50%", background: `linear-gradient(135deg, ${bg}, ${bg2})`, color: "#fff", display: "grid", placeItems: "center", fontFamily: "var(--font-ui)", fontWeight: 700, fontSize: size * 0.38, letterSpacing: ".02em", flexShrink: 0 }}>
      {initials || "?"}
    </div>
  );
}

/** Six individual digit boxes for OTP entry. */
function OtpInput({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const refs = useRef<(HTMLInputElement | null)[]>([]);

  const focus = (i: number) => refs.current[i]?.focus();

  const handleKey = (i: number, e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Backspace") {
      e.preventDefault();
      const next = value.split("");
      if (next[i]) { next[i] = ""; onChange(next.join("")); }
      else if (i > 0) { next[i - 1] = ""; onChange(next.join("")); focus(i - 1); }
    } else if (e.key === "ArrowLeft" && i > 0) { focus(i - 1); }
    else if (e.key === "ArrowRight" && i < 5) { focus(i + 1); }
  };

  const handleChange = (i: number, e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = e.target.value.replace(/\D/g, "");
    if (!raw) return;
    const next = value.split("").concat(Array(6).fill("")).slice(0, 6);
    // Handle paste of multiple digits
    const digits = raw.slice(0, 6 - i);
    for (let j = 0; j < digits.length; j++) next[i + j] = digits[j];
    onChange(next.join("").slice(0, 6));
    const jumpTo = Math.min(i + digits.length, 5);
    setTimeout(() => focus(jumpTo), 0);
  };

  const handlePaste = (e: React.ClipboardEvent) => {
    e.preventDefault();
    const digits = e.clipboardData.getData("text").replace(/\D/g, "").slice(0, 6);
    const next = digits.padEnd(6, "").split("").slice(0, 6);
    onChange(next.join(""));
    setTimeout(() => focus(Math.min(digits.length, 5)), 0);
  };

  return (
    <div style={{ display: "flex", gap: 8, justifyContent: "center" }}>
      {Array.from({ length: 6 }).map((_, i) => (
        <input
          key={i}
          ref={(el) => { refs.current[i] = el; }}
          type="text"
          inputMode="numeric"
          maxLength={1}
          value={value[i] || ""}
          onChange={(e) => handleChange(i, e)}
          onKeyDown={(e) => handleKey(i, e)}
          onPaste={handlePaste}
          onFocus={(e) => e.target.select()}
          style={{
            width: 44, height: 52, textAlign: "center", fontSize: 22, fontWeight: 700,
            fontFamily: "var(--font-mono)", borderRadius: 8, border: "2px solid",
            borderColor: value[i] ? "var(--accent)" : "var(--rule)",
            background: "var(--paper)", color: "var(--ink)", outline: "none",
            transition: "border-color .12s",
          }}
        />
      ))}
    </div>
  );
}

/** Resend button with a 60-second cooldown countdown. */
function ResendButton({ email, onResent }: { email: string; onResent: (msg: string) => void }) {
  const [countdown, setCountdown] = useState(60);
  const [resending, setResending] = useState(false);

  useEffect(() => {
    if (countdown <= 0) return;
    const t = setTimeout(() => setCountdown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [countdown]);

  const handleResend = async () => {
    setResending(true);
    try {
      await resendOtpApi(email);
      setCountdown(60);
      onResent("New code sent — check your inbox");
    } catch (e: unknown) {
      onResent(e instanceof Error ? e.message : "Failed to resend");
    } finally {
      setResending(false);
    }
  };

  if (countdown > 0) {
    return (
      <span style={{ fontSize: 12, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
        Resend in {countdown}s
      </span>
    );
  }

  return (
    <button
      type="button"
      onClick={handleResend}
      disabled={resending}
      style={{ background: "none", border: "none", cursor: "pointer", fontSize: 12, color: "var(--accent)", padding: 0, fontFamily: "var(--font-ui)" }}
    >
      {resending ? "Sending…" : "Resend code"}
    </button>
  );
}

export default function HeroAuthCard() {
  const router = useRouter();
  const user = useEditorStore((s) => s.user);
  const setAuth = useEditorStore((s) => s.setAuth);

  const [mode, setMode] = useState<Mode>("signin");
  const [authStep, setAuthStep] = useState<AuthStep>("credentials");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [org, setOrg] = useState("");
  const [orgRole, setOrgRole] = useState("");
  const [otp, setOtp] = useState("");
  const [loading, setLoading] = useState(false);
  const [googleLoading, setGoogleLoading] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");

  useEffect(() => {
    if (mode === "signin") { setAuthStep("credentials"); setErr(""); setInfo(""); }
  }, [mode]);

  const redirectAfterAuth = useCallback((authUser?: { onboarding_completed?: boolean }) => {
    if (authUser && !authUser.onboarding_completed) router.push("/onboarding");
    else router.push("/dashboard");
  }, [router]);

  const submit = useCallback(async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(""); setInfo("");

    // ── Sign-in ──────────────────────────────────────────────────────────────
    if (mode === "signin") {
      if (!email || !password) { setErr("Fill in all fields"); return; }
      if (!isValidEmail(email)) { setErr("Enter a valid email address"); return; }
      setLoading(true);
      try {
        const data = await loginApi(email, password);
        setAuth(data.user, data.token);
        redirectAfterAuth(data.user);
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : "Sign in failed");
      } finally { setLoading(false); }
      return;
    }

    // ── Sign-up step 1 → 2 ───────────────────────────────────────────────────
    if (authStep === "credentials") {
      if (!email || !password || !name) { setErr("Fill in all fields"); return; }
      if (!isValidEmail(email)) { setErr("Enter a valid email address — e.g. you@university.edu"); return; }
      if (password.length < 8) { setErr("Password must be at least 8 characters"); return; }
      setAuthStep("org");
      return;
    }

    // ── Sign-up step 2 → call API → OTP step ────────────────────────────────
    if (authStep === "org") {
      if (!org.trim()) { setErr("Tell us your organization to continue"); return; }
      setLoading(true);
      try {
        await signupApi({ email, password, name, organization: org, role: orgRole || undefined });
        setOtp("");
        setAuthStep("otp");
        setInfo(`We sent a 6-digit code to ${email}`);
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : "Sign up failed");
      } finally { setLoading(false); }
      return;
    }

    // ── OTP verification ─────────────────────────────────────────────────────
    if (authStep === "otp") {
      if (otp.length < 6) { setErr("Enter the 6-digit code from your email"); return; }
      setLoading(true);
      try {
        const data = await verifyOtpApi(email, otp);
        setAuth(data.user, data.token);
        redirectAfterAuth(data.user);
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : "Verification failed");
      } finally { setLoading(false); }
    }
  }, [mode, authStep, email, password, name, org, orgRole, otp, setAuth, redirectAfterAuth]);

  if (user) {
    return (
      <div className="card rise" style={{ width: "min(420px, 100%)", padding: 28, position: "relative" }}>
        <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 30, lineHeight: 1.1, margin: "0 0 6px", letterSpacing: "-0.01em", color: "var(--ink)" }}>
          Welcome back, <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>{user.name?.split(" ")[0] || "you"}</em>.
        </h2>
        <p style={{ color: "var(--ink-3)", fontSize: 13, margin: "0 0 20px" }}>Pick up where you left off.</p>
        <button className="btn primary" onClick={() => router.push("/dashboard")} style={{ width: "100%", justifyContent: "center", padding: "12px" }}>
          Open dashboard →
        </button>
      </div>
    );
  }

  // Step indicator labels — 3 steps for signup
  const stepDone = (s: AuthStep) => {
    const order: AuthStep[] = ["credentials", "org", "otp"];
    return order.indexOf(authStep) > order.indexOf(s);
  };

  return (
    <form onSubmit={submit} className="card rise" style={{ width: "min(420px, 100%)", padding: 28, position: "relative" }}>
      {/* Tabs */}
      <div style={{ display: "flex", gap: 6, padding: 4, background: "var(--bg-2)", borderRadius: 10, marginBottom: 22 }}>
        {(([["signin", "Sign in"], ["signup", "Create account"]] as const)).map(([k, l]) => (
          <button key={k} type="button" onClick={() => { setMode(k); setAuthStep("credentials"); setErr(""); setInfo(""); }}
            style={{ flex: 1, padding: "8px 10px", borderRadius: 8, border: "none", cursor: "pointer", background: mode === k ? "var(--paper)" : "transparent", color: mode === k ? "var(--ink)" : "var(--ink-3)", boxShadow: mode === k ? "var(--shadow-1)" : "none", fontWeight: 600, fontSize: 13, transition: "all .18s var(--ease)", fontFamily: "var(--font-ui)" }}>
            {l}
          </button>
        ))}
      </div>

      {/* Signup step indicator */}
      {mode === "signup" && (
        <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 14, fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-4)", letterSpacing: ".06em", textTransform: "uppercase" }}>
          <span style={{ color: authStep === "credentials" ? "var(--accent)" : "var(--ok)", fontWeight: 700 }}>
            {stepDone("credentials") ? "✓" : "01"} Account
          </span>
          <span style={{ flex: 1, height: 1, background: stepDone("credentials") ? "var(--ok)" : "var(--rule)" }} />
          <span style={{ color: authStep === "org" ? "var(--accent)" : stepDone("org") ? "var(--ok)" : "var(--ink-4)", fontWeight: authStep === "org" || stepDone("org") ? 700 : 400 }}>
            {stepDone("org") ? "✓" : "02"} Organization
          </span>
          <span style={{ flex: 1, height: 1, background: stepDone("org") ? "var(--ok)" : "var(--rule)" }} />
          <span style={{ color: authStep === "otp" ? "var(--accent)" : "var(--ink-4)", fontWeight: authStep === "otp" ? 700 : 400 }}>
            03 Verify
          </span>
        </div>
      )}

      {/* Heading */}
      <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 30, lineHeight: 1.1, margin: "0 0 4px", letterSpacing: "-0.01em", color: "var(--ink)" }}>
        {mode === "signin" ? "Welcome back."
          : authStep === "credentials" ? "Start a draft."
          : authStep === "org" ? "Where do you write?"
          : "Check your inbox."}
      </h2>
      <p style={{ color: "var(--ink-3)", fontSize: 13, marginTop: 0, marginBottom: 20 }}>
        {mode === "signin" ? "Pick up a paper where you left off."
          : authStep === "credentials" ? "1000 credits free, every month. No card required."
          : authStep === "org" ? "Tell us your institution so we can route you to the right venue templates."
          : info || `We emailed a 6-digit code to ${email}.`}
      </p>

      {/* Step 1: credentials */}
      {(mode === "signin" || authStep === "credentials") && (
        <>
          {mode === "signup" && (
            <label className="fadein" style={{ display: "block", marginBottom: 12 }}>
              <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6 }}>Name</div>
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Ada Lovelace" />
            </label>
          )}
          <label style={{ display: "block", marginBottom: 12 }}>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6 }}>Email</div>
            <input
              className="input"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="ada@analytic-engine.org"
              onBlur={() => {
                if (email && !isValidEmail(email)) setErr("Enter a valid email address");
                else setErr("");
              }}
            />
          </label>
          <label style={{ display: "block", marginBottom: 6 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "var(--ink-3)", marginBottom: 6 }}>
              <span>Password</span>
              {mode === "signin" && <a href="#" onClick={(e) => e.preventDefault()} style={{ color: "var(--accent)", textDecoration: "none" }}>Forgot?</a>}
            </div>
            <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" />
          </label>
        </>
      )}

      {/* Step 2: org */}
      {mode === "signup" && authStep === "org" && (
        <div className="fadein">
          <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 12px", borderRadius: 8, background: "color-mix(in oklab, var(--ok) 8%, transparent)", border: "1px solid color-mix(in oklab, var(--ok) 25%, var(--rule))", marginBottom: 14 }}>
            <Avatar email={email} name={name} size={32} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, color: "var(--ink)", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{name || "New researcher"}</div>
              <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{email}</div>
            </div>
            <button type="button" onClick={() => setAuthStep("credentials")} style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink-3)", fontSize: 11, fontFamily: "var(--font-mono)", textTransform: "uppercase", letterSpacing: ".06em" }}>edit</button>
          </div>
          <label style={{ display: "block", marginBottom: 12 }}>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6 }}>Organization or University <span style={{ color: "var(--err)" }}>*</span></div>
            <input className="input" value={org} onChange={(e) => setOrg(e.target.value)} placeholder="e.g. Stanford University, DeepMind, MIT CSAIL" />
          </label>
          <label style={{ display: "block", marginBottom: 12 }}>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6 }}>Your role</div>
            <select className="input" value={orgRole} onChange={(e) => setOrgRole(e.target.value)} style={{ appearance: "none" }}>
              <option value="">Select your role…</option>
              <option value="phd">PhD Student</option>
              <option value="postdoc">Postdoc</option>
              <option value="faculty">Faculty / PI</option>
              <option value="research-scientist">Research Scientist</option>
              <option value="masters">Master&apos;s Student</option>
              <option value="undergrad">Undergraduate</option>
              <option value="industry">Industry Researcher</option>
              <option value="other">Other</option>
            </select>
          </label>
        </div>
      )}

      {/* Step 3: OTP */}
      {mode === "signup" && authStep === "otp" && (
        <div className="fadein">
          <OtpInput value={otp} onChange={setOtp} />
          <div style={{ display: "flex", justifyContent: "center", alignItems: "center", gap: 8, marginTop: 16 }}>
            <span style={{ fontSize: 12, color: "var(--ink-4)" }}>Didn&rsquo;t get it?</span>
            <ResendButton email={email} onResent={(msg) => { setInfo(msg); setErr(""); }} />
          </div>
        </div>
      )}

      {err && <div style={{ fontSize: 12, color: "var(--err)", marginTop: 10 }}>{err}</div>}
      {!err && info && authStep !== "otp" && <div style={{ fontSize: 12, color: "var(--ok)", marginTop: 10 }}>{info}</div>}

      <button type="submit" className="btn primary" disabled={loading} style={{ width: "100%", justifyContent: "center", padding: "12px", marginTop: 16 }}>
        {loading
          ? <><span className="td" /><span className="td" /><span className="td" /></>
          : mode === "signin" ? <>Sign in →</>
          : authStep === "credentials" ? <>Continue →</>
          : authStep === "org" ? <>Send verification code →</>
          : <>Verify & enter →</>}
      </button>

      {(mode === "signin" || authStep === "credentials") && (
        <>
          <div style={{ display: "flex", alignItems: "center", gap: 10, margin: "20px 0", color: "var(--ink-4)", fontSize: 11, fontFamily: "var(--font-mono)" }}>
            <div style={{ flex: 1, height: 1, background: "var(--rule)" }} />
            OR CONTINUE WITH
            <div style={{ flex: 1, height: 1, background: "var(--rule)" }} />
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <div style={{ position: "relative" }}>
              <button type="button" disabled={googleLoading} className="btn" style={{ justifyContent: "center", width: "100%", gap: 8 }}>
                {googleLoading ? <><span className="td" /><span className="td" /><span className="td" /></> : <>
                  <svg width="16" height="16" viewBox="0 0 48 48" aria-hidden>
                    <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
                    <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
                    <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
                    <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
                  </svg>
                  Google
                </>}
              </button>
              <div style={{ position: "absolute", inset: 0, opacity: 0, overflow: "hidden", pointerEvents: googleLoading ? "none" : "auto" }}>
                <GoogleLogin onSuccess={async (resp) => {
                  if (!resp.credential) return;
                  setGoogleLoading(true); setErr("");
                  try {
                    const data = await googleAuthApi(resp.credential);
                    setAuth(data.user, data.token);
                    redirectAfterAuth(data.user);
                  } catch (e: unknown) {
                    setErr(e instanceof Error ? e.message : "Google sign-in failed");
                  } finally { setGoogleLoading(false); }
                }} onError={() => { setErr("Google sign-in failed"); setGoogleLoading(false); }} useOneTap={false} width="220" />
              </div>
            </div>
            <button type="button" className="btn" style={{ justifyContent: "center", gap: 8 }}>
              <svg width="16" height="16" viewBox="0 0 256 256" aria-hidden>
                <circle cx="128" cy="128" r="128" fill="#A6CE39" />
                <g fill="#fff">
                  <path d="M86.3 186.2H70.9V79.1h15.4v107.1zM108.9 79.1h41.6c39.6 0 57 28.3 57 53.6 0 27.5-21.5 53.6-56.8 53.6h-41.8V79.1zm15.4 93.3h24.5c34.9 0 42.9-26.5 42.9-39.7 0-21.5-13.7-39.7-43.7-39.7h-23.7v79.4z" />
                  <circle cx="78.6" cy="56.8" r="10.1" />
                </g>
              </svg>
              ORCID
            </button>
          </div>
        </>
      )}

      <p style={{ color: "var(--ink-4)", fontSize: 11, marginTop: 18, textAlign: "center" }}>
        By continuing you agree to our <a style={{ color: "var(--ink-2)" }} href="#" onClick={(e) => e.preventDefault()}>terms</a> and <a style={{ color: "var(--ink-2)" }} href="#" onClick={(e) => e.preventDefault()}>privacy</a>.
      </p>
    </form>
  );
}
