"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { submitOnboarding, skipOnboarding, fetchUsage } from "@/lib/api";

const ROLES = [
  { value: "researcher", label: "Researcher" },
  { value: "phd_student", label: "PhD Student" },
  { value: "postdoc", label: "Postdoc" },
  { value: "professor", label: "Professor" },
  { value: "software_engineer", label: "Software Engineer" },
  { value: "data_scientist", label: "Data Scientist" },
  { value: "other", label: "Other" },
];

export default function OnboardingPage() {
  const router = useRouter();
  const { user, token, setAuth } = useEditorStore();
  const [role, setRole] = useState("");
  const [organization, setOrganization] = useState("");
  const [institution, setInstitution] = useState("");
  const [loading, setLoading] = useState(false);

  if (!token) {
    router.push("/login");
    return null;
  }

  const handleSubmit = async () => {
    setLoading(true);
    try {
      const result = await submitOnboarding({
        role: role || undefined,
        organization: organization || undefined,
        institution: institution || undefined,
      });
      // Update local user with onboarding_completed
      if (result.user && user) {
        setAuth({ ...user, ...result.user }, token);
      }
      // Check if user has credits, redirect accordingly
      try {
        const usage = await fetchUsage();
        router.push(usage.has_credits || usage.is_unlimited ? "/dashboard" : "/settings");
      } catch {
        router.push("/settings");
      }
    } catch {
      // Still redirect on error
      router.push("/settings");
    } finally {
      setLoading(false);
    }
  };

  const handleSkip = async () => {
    try {
      await skipOnboarding();
      if (user) setAuth({ ...user, onboarding_completed: true }, token);
    } catch { /* ignore */ }
    router.push("/settings");
  };

  return (
    <div
      style={{
        minHeight: "100vh",
        background: "var(--bg)",
        color: "var(--ink)",
        display: "grid",
        placeItems: "center",
        padding: 24,
        fontFamily: "var(--font-ui)",
      }}
    >
      <div className="card" style={{ maxWidth: 460, width: "100%", padding: 32 }}>
        {/* Header */}
        <div style={{ textAlign: "center", marginBottom: 28 }}>
          <div style={{ fontSize: 32, marginBottom: 8 }}>Welcome to ScholarSK</div>
          <h1 style={{ fontFamily: "var(--font-serif)", fontSize: 24, fontWeight: 600, margin: "0 0 6px", color: "var(--ink)" }}>
            Tell us about yourself
          </h1>
          <p style={{ fontSize: 13, color: "var(--ink-3)", margin: 0 }}>
            This helps us understand our community and improve the product.
          </p>
        </div>

        {/* Role */}
        <label style={{ display: "block", marginBottom: 16 }}>
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6, fontWeight: 600 }}>Your Role</div>
          <select
            className="input"
            value={role}
            onChange={(e) => setRole(e.target.value)}
            style={{ width: "100%", fontSize: 13 }}
          >
            <option value="">Select your role...</option>
            {ROLES.map((r) => (
              <option key={r.value} value={r.value}>{r.label}</option>
            ))}
          </select>
        </label>

        {/* Organization */}
        <label style={{ display: "block", marginBottom: 16 }}>
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6, fontWeight: 600 }}>Organization</div>
          <input
            className="input"
            type="text"
            value={organization}
            onChange={(e) => setOrganization(e.target.value)}
            placeholder="e.g., Google Research, OpenAI"
            style={{ width: "100%" }}
          />
        </label>

        {/* Institution */}
        <label style={{ display: "block", marginBottom: 24 }}>
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6, fontWeight: 600 }}>Academic Institution</div>
          <input
            className="input"
            type="text"
            value={institution}
            onChange={(e) => setInstitution(e.target.value)}
            placeholder="e.g., MIT, Stanford University"
            style={{ width: "100%" }}
          />
        </label>

        {/* Continue */}
        <button
          onClick={handleSubmit}
          disabled={loading}
          className="btn primary"
          style={{ width: "100%", justifyContent: "center", padding: 12, fontSize: 14 }}
        >
          {loading ? "Saving..." : "Continue"}
        </button>

        {/* Skip */}
        <button
          onClick={handleSkip}
          style={{
            display: "block",
            margin: "14px auto 0",
            background: "none",
            border: "none",
            color: "var(--ink-4)",
            fontSize: 12,
            cursor: "pointer",
            textDecoration: "underline",
          }}
        >
          Skip for now
        </button>
      </div>
    </div>
  );
}
