"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { submitOnboarding, fetchUsage } from "@/lib/api";

const ROLES = [
  { value: "phd", label: "PhD Student" },
  { value: "postdoc", label: "Postdoc" },
  { value: "faculty", label: "Faculty / PI" },
  { value: "research-scientist", label: "Research Scientist" },
  { value: "masters", label: "Master's Student" },
  { value: "undergrad", label: "Undergraduate" },
  { value: "industry", label: "Industry Researcher" },
  { value: "other", label: "Other" },
];

export default function OnboardingPage() {
  const router = useRouter();
  const { user, token, setAuth } = useEditorStore();
  const [role, setRole] = useState("");
  const [organization, setOrganization] = useState("");
  const [institution, setInstitution] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");

  if (!token) {
    router.push("/login");
    return null;
  }

  const canSubmit = role.length > 0 && organization.trim().length > 0;

  const handleSubmit = async () => {
    if (!canSubmit) {
      setErr(!role ? "Please select your role" : "Please enter your organization");
      return;
    }
    setErr("");
    setLoading(true);
    try {
      const result = await submitOnboarding({
        role,
        organization: organization.trim(),
        institution: institution.trim() || undefined,
      });
      if (result.user && user) {
        setAuth({ ...user, ...result.user }, token);
      }
      try {
        const usage = await fetchUsage();
        router.push(usage.has_credits || usage.is_unlimited ? "/dashboard" : "/settings");
      } catch {
        router.push("/settings");
      }
    } catch {
      setErr("Couldn't save your details. Please try again.");
    } finally {
      setLoading(false);
    }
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
        <div style={{ textAlign: "center", marginBottom: 28 }}>
          <div style={{ fontSize: 32, marginBottom: 8 }}>Welcome to ScholarSK</div>
          <h1 style={{ fontFamily: "var(--font-serif)", fontSize: 24, fontWeight: 600, margin: "0 0 6px", color: "var(--ink)" }}>
            Tell us about yourself
          </h1>
          <p style={{ fontSize: 13, color: "var(--ink-3)", margin: 0 }}>
            This helps us understand our community and improve the product.
          </p>
        </div>

        <label style={{ display: "block", marginBottom: 16 }}>
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6, fontWeight: 600 }}>
            Your Role <span style={{ color: "var(--err)" }}>*</span>
          </div>
          <select
            className="input"
            value={role}
            onChange={(e) => setRole(e.target.value)}
            style={{ width: "100%", fontSize: 13 }}
          >
            <option value="" disabled>Select your role…</option>
            {ROLES.map((r) => (
              <option key={r.value} value={r.value}>{r.label}</option>
            ))}
          </select>
        </label>

        <label style={{ display: "block", marginBottom: 16 }}>
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6, fontWeight: 600 }}>
            Organization <span style={{ color: "var(--err)" }}>*</span>
          </div>
          <input
            className="input"
            type="text"
            value={organization}
            onChange={(e) => setOrganization(e.target.value)}
            placeholder="e.g., Google Research, OpenAI, Stanford"
            style={{ width: "100%" }}
          />
        </label>

        <label style={{ display: "block", marginBottom: 24 }}>
          <div style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 6, fontWeight: 600 }}>Academic Institution</div>
          <input
            className="input"
            type="text"
            value={institution}
            onChange={(e) => setInstitution(e.target.value)}
            placeholder="Optional — e.g., MIT, Stanford University"
            style={{ width: "100%" }}
          />
        </label>

        {err && <div style={{ fontSize: 12, color: "var(--err)", marginBottom: 12 }}>{err}</div>}

        <button
          onClick={handleSubmit}
          disabled={loading || !canSubmit}
          className="btn primary"
          style={{ width: "100%", justifyContent: "center", padding: 12, fontSize: 14 }}
        >
          {loading ? "Saving..." : "Continue"}
        </button>
      </div>
    </div>
  );
}
