"use client";

import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { GoogleLogin } from "@react-oauth/google";
import { loginApi, googleAuthApi, signupApi, verifyOtpApi, resendOtpApi, submitOnboarding, forgotPasswordApi, verifyResetOtpApi, resetPasswordApi } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";

type Mode = "signin" | "signup";
type AuthStep = "credentials" | "org" | "otp" | "reset_email" | "reset_otp" | "reset_password";

// User shape the auth APIs return — we only consume a subset, but typing this here
// lets `redirectAfterAuth` decide whether to show the inline completion step.
type AuthUser = {
  onboarding_completed?: boolean;
  role?: string | null;
  organization?: string | null;
  institution?: string | null;
  how_heard?: string | null;
  referral_detail?: string | null;
};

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
    <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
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
            width: 46, height: 54, textAlign: "center", fontSize: 22, fontWeight: 600,
            fontFamily: "var(--font-mono)", borderRadius: 10, border: "1.5px solid",
            borderColor: value[i] ? "var(--accent)" : "var(--rule)",
            background: "var(--paper)", color: "var(--ink)", outline: "none",
            transition: "border-color .12s, box-shadow .12s",
            boxShadow: value[i] ? "0 0 0 3px color-mix(in oklab, var(--accent) 18%, transparent)" : "none",
          }}
        />
      ))}
    </div>
  );
}

function ResendButton({ email, onResent, onResend }: { email: string; onResent: (msg: string) => void; onResend?: (email: string) => Promise<unknown> }) {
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
      await (onResend ?? resendOtpApi)(email);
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
  height: 46,
  padding: "0 14px",
  background: "var(--paper)",
  border: "1px solid var(--rule)",
  borderRadius: 10,
  color: "var(--ink)",
  font: "400 14px/1 var(--font-ui)",
  outline: "none",
  transition: "border-color .15s, box-shadow .15s",
};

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
  const [institution, setInstitution] = useState("");
  const [howHeard, setHowHeard] = useState("");
  const [referralDetail, setReferralDetail] = useState("");
  const [otp, setOtp] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [googleLoading, setGoogleLoading] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  // When true, the "org" step is reused to complete an already-authenticated user's
  // profile (Google OAuth path, or any legacy account with onboarding_completed=false).
  // Submit hits /auth/onboarding instead of /auth/signup.
  const [completeProfile, setCompleteProfile] = useState(false);

  useEffect(() => {
    if (mode === "signin") { setAuthStep("credentials"); setErr(""); setInfo(""); }
  }, [mode]);

  const enterCompleteProfileMode = useCallback((authUser: AuthUser) => {
    setOrg(authUser.organization || "");
    setOrgRole(authUser.role || "");
    setInstitution(authUser.institution || "");
    setHowHeard(authUser.how_heard || "");
    setReferralDetail(authUser.referral_detail || "");
    setMode("signup");
    setAuthStep("org");
    setCompleteProfile(true);
    setErr("");
    setInfo("");
  }, []);

  // If the user arrived via an invite link, the token was stashed in
  // sessionStorage by /invite. Route them back there so the invitation is
  // accepted and they land directly on the project; otherwise the dashboard.
  const goAfterAuth = useCallback(() => {
    const pending = typeof window !== "undefined" ? sessionStorage.getItem("pending_invite") : null;
    router.push(pending ? `/invite?token=${encodeURIComponent(pending)}` : "/dashboard");
  }, [router]);

  const redirectAfterAuth = useCallback((authUser?: AuthUser) => {
    if (authUser && !authUser.onboarding_completed) {
      enterCompleteProfileMode(authUser);
      return;
    }
    goAfterAuth();
  }, [goAfterAuth, enterCompleteProfileMode]);

  const submit = useCallback(async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(""); setInfo("");

    // The reset flow runs while mode stays "signin", so handle its steps before
    // the sign-in branch below would otherwise intercept the submit.
    const inResetFlow = authStep === "reset_email" || authStep === "reset_otp" || authStep === "reset_password";

    if (mode === "signin" && !inResetFlow) {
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

    if (authStep === "reset_email") {
      if (!email) { setErr("Enter your email"); return; }
      if (!isValidEmail(email)) { setErr("Enter a valid email address"); return; }
      setLoading(true);
      try {
        await forgotPasswordApi(email);
        setOtp("");
        setAuthStep("reset_otp");
        setInfo(`If an account exists, we sent a 6-digit code to ${email}`);
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : "Failed to send reset code");
      } finally { setLoading(false); }
      return;
    }

    if (authStep === "reset_otp") {
      if (otp.length < 6) { setErr("Enter the 6-digit code from your email"); return; }
      setLoading(true);
      try {
        await verifyResetOtpApi(email, otp);
        setNewPassword("");
        setConfirmPassword("");
        setAuthStep("reset_password");
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : "Verification failed");
      } finally { setLoading(false); }
      return;
    }

    if (authStep === "reset_password") {
      if (newPassword.length < 8) { setErr("Password must be at least 8 characters"); return; }
      if (newPassword !== confirmPassword) { setErr("Passwords don't match"); return; }
      setLoading(true);
      try {
        const data = await resetPasswordApi(email, otp, newPassword);
        setAuth(data.user, data.token);
        redirectAfterAuth(data.user);
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : "Password reset failed");
      } finally { setLoading(false); }
      return;
    }

    if (authStep === "credentials") {
      if (!email || !password || !name) { setErr("Fill in all fields"); return; }
      if (!isValidEmail(email)) { setErr("Enter a valid email address — e.g. you@university.edu"); return; }
      if (password.length < 8) { setErr("Password must be at least 8 characters"); return; }
      setAuthStep("org");
      return;
    }

    if (authStep === "org") {
      if (!org.trim()) { setErr("Tell us your organization to continue"); return; }
      if (!orgRole) { setErr("Select your role to continue"); return; }
      if (!howHeard) { setErr("Let us know how you heard about us"); return; }
      setLoading(true);
      try {
        if (completeProfile) {
          // Already-authenticated user (Google OAuth, or legacy signin with no
          // role/org). Finish their profile via /auth/onboarding and head to dashboard.
          const result = await submitOnboarding({
            role: orgRole,
            organization: org.trim(),
            institution: institution.trim() || undefined,
            how_heard: howHeard,
            referral_detail: referralDetail.trim() || undefined,
          });
          const stored = useEditorStore.getState();
          if (result?.user && stored.user && stored.token) {
            setAuth({ ...stored.user, ...result.user }, stored.token);
          }
          setCompleteProfile(false);
          goAfterAuth();
        } else {
          await signupApi({
            email,
            password,
            name,
            organization: org.trim(),
            role: orgRole,
            institution: institution.trim() || undefined,
            how_heard: howHeard,
            referral_detail: referralDetail.trim() || undefined,
          });
          setOtp("");
          setAuthStep("otp");
          setInfo(`We sent a 6-digit code to ${email}`);
        }
      } catch (e: unknown) {
        setErr(e instanceof Error ? e.message : completeProfile ? "Couldn't save your details" : "Sign up failed");
      } finally { setLoading(false); }
      return;
    }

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
  }, [mode, authStep, email, password, name, org, orgRole, institution, howHeard, referralDetail, otp, newPassword, confirmPassword, completeProfile, setAuth, redirectAfterAuth, goAfterAuth, router]);

  // Skip the "Welcome back" short-circuit when we're mid-completion: a Google OAuth
  // user is technically logged in (setAuth already fired) but still owes us their org
  // profile. The form below renders the completion step in that case.
  if (user && !completeProfile) {
    return (
      <div
        className="rise"
        style={{
          width: "min(440px, 100%)",
          padding: 30,
          background: "var(--paper)",
          border: "1px solid var(--rule)",
          borderRadius: 18,
          boxShadow: "var(--shadow-2)",
          position: "relative",
        }}
      >
        <h2 style={{ fontFamily: "var(--font-serif)", fontSize: 28, lineHeight: 1.1, margin: "0 0 8px", letterSpacing: "-0.01em", color: "var(--ink)", fontWeight: 500 }}>
          Welcome back, <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>{user.name?.split(" ")[0] || "you"}</em>.
        </h2>
        <p style={{ color: "var(--ink-3)", fontSize: 14, margin: "0 0 22px", lineHeight: 1.5 }}>Pick up where you left off.</p>
        <button
          className="btn primary"
          onClick={() => router.push("/dashboard")}
          style={{ width: "100%", justifyContent: "center", height: 48, fontSize: 14 }}
        >
          Open dashboard →
        </button>
      </div>
    );
  }

  const steps: AuthStep[] = ["credentials", "org", "otp"];
  const currentStepIndex = steps.indexOf(authStep);
  const inReset = authStep === "reset_email" || authStep === "reset_otp" || authStep === "reset_password";

  // Leave the reset flow and return to the sign-in form.
  const backToSignIn = () => {
    setAuthStep("credentials");
    setMode("signin");
    setOtp(""); setNewPassword(""); setConfirmPassword("");
    setErr(""); setInfo("");
  };

  return (
    <form
      onSubmit={submit}
      className="rise"
      style={{
        width: "min(440px, 100%)",
        padding: 30,
        background: "var(--paper)",
        border: "1px solid var(--rule)",
        borderRadius: 18,
        boxShadow: "var(--shadow-2)",
        position: "relative",
      }}
    >
      {/* Signup step indicator — numbered labels with connectors */}
      {mode === "signup" && !completeProfile && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            marginBottom: 22,
            fontSize: 11,
            fontFamily: "var(--font-mono)",
            letterSpacing: ".06em",
            textTransform: "uppercase",
          }}
        >
          {([
            { key: "credentials", num: "01", label: "Account" },
            { key: "org", num: "02", label: "Organization" },
            { key: "otp", num: "03", label: "Verify" },
          ] as const).map((s, i) => {
            const done = i < currentStepIndex;
            const active = i === currentStepIndex;
            const color = active ? "var(--accent)" : done ? "var(--ok)" : "var(--ink-4)";
            return (
              <Fragment key={s.key}>
                <span
                  style={{
                    color,
                    fontWeight: active || done ? 700 : 500,
                    whiteSpace: "nowrap",
                  }}
                >
                  {done ? "✓" : s.num} {s.label}
                </span>
                {i < 2 && (
                  <span
                    style={{
                      flex: 1,
                      height: 1,
                      background: done ? "var(--ok)" : "var(--rule)",
                      transition: "background .25s var(--ease)",
                    }}
                  />
                )}
              </Fragment>
            );
          })}
        </div>
      )}

      {/* Segmented control — Sign in / Create account. Hidden during inline profile
          completion since the choice doesn't apply (the user is already authed),
          and during the password-reset flow which is its own self-contained path. */}
      {!completeProfile && !inReset && (
      <div
        role="tablist"
        style={{
          display: "flex",
          gap: 4,
          padding: 4,
          background: "color-mix(in oklab, var(--ink) 5%, transparent)",
          borderRadius: 12,
          marginBottom: 24,
        }}
      >
        {(([["signin", "Sign in"], ["signup", "Create account"]] as const)).map(([k, l]) => {
          const active = mode === k;
          return (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => { setMode(k); setAuthStep("credentials"); setErr(""); setInfo(""); }}
              style={{
                flex: 1,
                padding: "10px 12px",
                borderRadius: 9,
                border: "none",
                cursor: "pointer",
                background: active ? "var(--paper)" : "transparent",
                color: active ? "var(--ink)" : "var(--ink-3)",
                boxShadow: active ? "var(--shadow-1)" : "none",
                fontWeight: active ? 600 : 500,
                fontSize: 13,
                transition: "all .18s var(--ease)",
                fontFamily: "var(--font-ui)",
              }}
            >
              {l}
            </button>
          );
        })}
      </div>
      )}

      {/* Heading */}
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
        {completeProfile ? <>One more thing.</>
          : authStep === "reset_email" ? <>Reset your <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>password</em>.</>
            : authStep === "reset_otp" ? "Check your inbox."
              : authStep === "reset_password" ? "Set a new password."
                : mode === "signin" ? <>Sign in to your <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>workspace</em>.</>
                  : authStep === "credentials" ? <>Start a <em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>draft</em>.</>
                    : authStep === "org" ? "Where do you write?"
                      : "Check your inbox."}
      </h2>
      <p style={{ color: "var(--ink-3)", fontSize: 13, lineHeight: 1.5, margin: "0 0 22px" }}>
        {completeProfile ? "Tell us where you work so we can route you to the right venue templates."
          : authStep === "reset_email" ? "Enter your email and we'll send you a 6-digit code to reset your password."
            : authStep === "reset_otp" ? (info || `We emailed a 6-digit code to ${email}.`)
              : authStep === "reset_password" ? "Choose a new password for your account."
                : mode === "signin" ? "Pick up a paper where you left off."
                  : authStep === "credentials" ? "250 one-time credits on signup, no card required. All three modes, AI access while credits last. Upgrade to Plus for 6,000/month or Pro for 13,000/month when you need more."
                    : authStep === "org" ? "Tell us your institution so we can route you to the right venue templates."
                      : info || `We emailed a 6-digit code to ${email}.`}
      </p>

      {/* Step 1: credentials */}
      {(mode === "signin" || authStep === "credentials") && !inReset && (
        <>
          {mode === "signup" && (
            <label className="fadein" style={{ display: "block", marginBottom: 14 }}>
              <div style={fieldLabelStyle}>Name</div>
              <input
                style={fieldInputStyle}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Ada Lovelace"
              />
            </label>
          )}
          <label style={{ display: "block", marginBottom: 14 }}>
            <div style={fieldLabelStyle}>Email</div>
            <input
              style={fieldInputStyle}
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
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 7 }}>
              <span style={fieldLabelStyle}>Password</span>
              {mode === "signin" && (
                <a
                  href="#"
                  onClick={(e) => { e.preventDefault(); setErr(""); setInfo(""); setOtp(""); setAuthStep("reset_email"); }}
                  style={{ color: "var(--accent)", textDecoration: "none", fontSize: 11, fontFamily: "var(--font-mono)", textTransform: "uppercase", letterSpacing: ".06em" }}
                >
                  Forgot?
                </a>
              )}
            </div>
            <input
              style={fieldInputStyle}
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
            />
          </label>
        </>
      )}

      {/* Step 2: org */}
      {mode === "signup" && authStep === "org" && (
        <div className="fadein">
          <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 12px", borderRadius: 10, background: "color-mix(in oklab, var(--ok) 8%, transparent)", border: "1px solid color-mix(in oklab, var(--ok) 25%, var(--rule))", marginBottom: 16 }}>
            <Avatar email={email} name={name} size={32} />
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 13, color: "var(--ink)", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{name || "New researcher"}</div>
              <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{email}</div>
            </div>
            {!completeProfile && (
              <button
                type="button"
                onClick={() => setAuthStep("credentials")}
                style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink-3)", fontSize: 11, fontFamily: "var(--font-mono)", textTransform: "uppercase", letterSpacing: ".06em" }}
              >
                edit
              </button>
            )}
          </div>
          <label style={{ display: "block", marginBottom: 14 }}>
            <div style={fieldLabelStyle}>Organization or University <span style={{ color: "var(--err)" }}>*</span></div>
            <input
              style={fieldInputStyle}
              value={org}
              onChange={(e) => setOrg(e.target.value)}
              placeholder="e.g. Stanford University, DeepMind, MIT CSAIL"
            />
          </label>
          <label style={{ display: "block", marginBottom: 14 }}>
            <div style={fieldLabelStyle}>
              Your role <span style={{ color: "var(--err)" }}>*</span>
            </div>
            <select
              style={{ ...fieldInputStyle, appearance: "none", cursor: "pointer" }}
              value={orgRole}
              onChange={(e) => setOrgRole(e.target.value)}
            >
              <option value="" disabled>Select your role…</option>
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
          <label style={{ display: "block", marginBottom: 14 }}>
            <div style={fieldLabelStyle}>Academic institution (optional)</div>
            <input
              style={fieldInputStyle}
              value={institution}
              onChange={(e) => setInstitution(e.target.value)}
              placeholder="e.g. MIT, Stanford University"
            />
          </label>
          <label style={{ display: "block", marginBottom: howHeard === "instagram" ? 14 : 0 }}>
            <div style={fieldLabelStyle}>
              How did you hear about us? <span style={{ color: "var(--err)" }}>*</span>
            </div>
            <select
              style={{ ...fieldInputStyle, appearance: "none", cursor: "pointer" }}
              value={howHeard}
              onChange={(e) => { setHowHeard(e.target.value); if (e.target.value !== "instagram") setReferralDetail(""); }}
            >
              <option value="" disabled>Select an option…</option>
              <option value="linkedin">LinkedIn</option>
              <option value="twitter">Twitter / X</option>
              <option value="instagram">Instagram</option>
              <option value="friends">Friends</option>
              <option value="google">Google</option>
              <option value="other">Other</option>
            </select>
          </label>
          {howHeard === "instagram" && (
            <label className="fadein" style={{ display: "block", marginBottom: 0 }}>
              <div style={fieldLabelStyle}>Influencer name (optional)</div>
              <input
                style={fieldInputStyle}
                value={referralDetail}
                onChange={(e) => setReferralDetail(e.target.value)}
                placeholder="e.g. @username or full name"
              />
            </label>
          )}
        </div>
      )}

      {/* Step 3: OTP */}
      {mode === "signup" && authStep === "otp" && (
        <div className="fadein">
          <OtpInput value={otp} onChange={setOtp} />
          <div style={{ display: "flex", justifyContent: "center", alignItems: "center", gap: 8, marginTop: 18 }}>
            <span style={{ fontSize: 12, color: "var(--ink-4)" }}>Didn&rsquo;t get it?</span>
            <ResendButton email={email} onResent={(msg) => { setInfo(msg); setErr(""); }} />
          </div>
        </div>
      )}

      {/* Reset step 1: email */}
      {authStep === "reset_email" && (
        <label className="fadein" style={{ display: "block", marginBottom: 6 }}>
          <div style={fieldLabelStyle}>Email</div>
          <input
            style={fieldInputStyle}
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="ada@analytic-engine.org"
            autoFocus
          />
        </label>
      )}

      {/* Reset step 2: OTP */}
      {authStep === "reset_otp" && (
        <div className="fadein">
          <OtpInput value={otp} onChange={setOtp} />
          <div style={{ display: "flex", justifyContent: "center", alignItems: "center", gap: 8, marginTop: 18 }}>
            <span style={{ fontSize: 12, color: "var(--ink-4)" }}>Didn&rsquo;t get it?</span>
            <ResendButton email={email} onResend={forgotPasswordApi} onResent={(msg) => { setInfo(msg); setErr(""); }} />
          </div>
        </div>
      )}

      {/* Reset step 3: new password */}
      {authStep === "reset_password" && (
        <div className="fadein">
          <label style={{ display: "block", marginBottom: 14 }}>
            <div style={fieldLabelStyle}>New password</div>
            <input
              style={fieldInputStyle}
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="At least 8 characters"
              autoFocus
            />
          </label>
          <label style={{ display: "block", marginBottom: 6 }}>
            <div style={fieldLabelStyle}>Confirm new password</div>
            <input
              style={fieldInputStyle}
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="••••••••"
            />
          </label>
        </div>
      )}

      {err && <div style={{ fontSize: 12, color: "var(--err)", marginTop: 10 }}>{err}</div>}
      {!err && info && authStep !== "otp" && authStep !== "reset_otp" && <div style={{ fontSize: 12, color: "var(--ok)", marginTop: 10 }}>{info}</div>}

      <button
        type="submit"
        className="btn primary"
        disabled={loading}
        style={{ width: "100%", justifyContent: "center", height: 48, fontSize: 14, marginTop: 18, borderRadius: 10 }}
      >
        {loading
          ? <><span className="td" /><span className="td" /><span className="td" /></>
          : completeProfile ? <>Finish setup →</>
            : authStep === "reset_email" ? <>Send reset code →</>
              : authStep === "reset_otp" ? <>Verify code →</>
                : authStep === "reset_password" ? <>Update password →</>
                  : mode === "signin" ? <>Sign in →</>
                    : authStep === "credentials" ? <>Continue →</>
                      : authStep === "org" ? <>Send verification code →</>
                        : <>Verify & enter →</>}
      </button>

      {/* Back to sign in — visible throughout the password-reset flow */}
      {inReset && (
        <div style={{ textAlign: "center", marginTop: 16 }}>
          <button
            type="button"
            onClick={backToSignIn}
            style={{ background: "none", border: "none", cursor: "pointer", fontSize: 12, color: "var(--ink-3)", padding: 0, fontFamily: "var(--font-ui)" }}
          >
            ← Back to sign in
          </button>
        </div>
      )}

      {/* OAuth — shown only on credentials step */}
      {(mode === "signin" || authStep === "credentials") && !inReset && (
        <>
          <div style={{ display: "flex", alignItems: "center", gap: 12, margin: "22px 0 16px", color: "var(--ink-4)", fontSize: 10, fontFamily: "var(--font-mono)", letterSpacing: ".12em" }}>
            <div style={{ flex: 1, height: 1, background: "var(--rule)" }} />
            OR CONTINUE WITH
            <div style={{ flex: 1, height: 1, background: "var(--rule)" }} />
          </div>

          {/* Google — full width, primary visual weight */}
          <div style={{ position: "relative", marginBottom: 10 }}>
            <button
              type="button"
              disabled={googleLoading}
              className="btn"
              style={{ justifyContent: "center", width: "100%", height: 46, gap: 10, fontSize: 14, borderRadius: 10, fontWeight: 500 }}
            >
              {googleLoading ? <><span className="td" /><span className="td" /><span className="td" /></> : <>
                <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
                  <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
                  <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
                  <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
                  <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
                </svg>
                Continue with Google
              </>}
            </button>
            <div style={{ position: "absolute", inset: 0, opacity: 0, overflow: "hidden", pointerEvents: googleLoading ? "none" : "auto" }}>
              <GoogleLogin
                onSuccess={async (resp) => {
                  if (!resp.credential) return;
                  setGoogleLoading(true); setErr("");
                  try {
                    const data = await googleAuthApi(resp.credential);
                    setAuth(data.user, data.token);
                    redirectAfterAuth(data.user);
                  } catch (e: unknown) {
                    setErr(e instanceof Error ? e.message : "Google sign-in failed");
                  } finally { setGoogleLoading(false); }
                }}
                onError={() => { setErr("Google sign-in failed"); setGoogleLoading(false); }}
                useOneTap={false}
                width="380"
              />
            </div>
          </div>

          {/* ORCID — secondary, muted */}
          <button
            type="button"
            className="btn ghost"
            style={{ justifyContent: "center", width: "100%", height: 42, gap: 8, fontSize: 13, borderRadius: 10, color: "var(--ink-3)" }}
          >
            <svg width="14" height="14" viewBox="0 0 256 256" aria-hidden>
              <circle cx="128" cy="128" r="128" fill="#A6CE39" />
              <g fill="#fff">
                <path d="M86.3 186.2H70.9V79.1h15.4v107.1zM108.9 79.1h41.6c39.6 0 57 28.3 57 53.6 0 27.5-21.5 53.6-56.8 53.6h-41.8V79.1zm15.4 93.3h24.5c34.9 0 42.9-26.5 42.9-39.7 0-21.5-13.7-39.7-43.7-39.7h-23.7v79.4z" />
                <circle cx="78.6" cy="56.8" r="10.1" />
              </g>
            </svg>
            Continue with ORCID
          </button>
        </>
      )}

      <p style={{ color: "var(--ink-4)", fontSize: 11, marginTop: 20, textAlign: "center", lineHeight: 1.5 }}>
        By continuing you agree to our{" "}
        <a style={{ color: "var(--ink-2)" }} href="#" onClick={(e) => e.preventDefault()}>terms</a> and{" "}
        <a style={{ color: "var(--ink-2)" }} href="#" onClick={(e) => e.preventDefault()}>privacy</a>.
      </p>
    </form>
  );
}
