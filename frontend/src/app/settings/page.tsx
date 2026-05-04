"use client";

import { useState, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, Ticket, Zap, User } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { fetchUsage, redeemCoupon } from "@/lib/api";
import type { UsageSummary } from "@/lib/types";

export default function SettingsPage() {
  const router = useRouter();
  const { user, token } = useEditorStore();
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [couponCode, setCouponCode] = useState("");
  const [redeeming, setRedeeming] = useState(false);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);

  const loadUsage = useCallback(() => {
    if (!token) return;
    fetchUsage().then(setUsage).catch(() => {});
  }, [token]);

  useEffect(() => {
    if (!token) {
      router.push("/login");
      return;
    }
    loadUsage();
  }, [token, router, loadUsage]);

  const handleRedeem = async () => {
    if (!couponCode.trim()) return;
    setRedeeming(true);
    setMessage(null);
    try {
      const result = await redeemCoupon(couponCode.trim());
      setMessage({ text: result.message, ok: true });
      setCouponCode("");
      loadUsage();
      // Update global store and redirect to dashboard
      useEditorStore.getState().setUsage(await fetchUsage());
      setTimeout(() => router.push("/dashboard"), 1500);
    } catch (err) {
      setMessage({ text: (err as Error).message, ok: false });
    } finally {
      setRedeeming(false);
    }
  };

  const remaining = usage ? Math.max(usage.credits_limit - usage.credits_used, 0) : 0;
  const pctUsed = usage && usage.credits_limit > 0
    ? Math.min((usage.credits_used / usage.credits_limit) * 100, 100)
    : 0;

  const catTotal = usage
    ? usage.by_category.writing + usage.by_category.research + usage.by_category.review
    : 0;

  return (
    <div
      style={{
        minHeight: "100vh",
        background: "var(--bg)",
        color: "var(--ink)",
        fontFamily: "var(--font-ui)",
      }}
    >
      {/* Header */}
      <div
        style={{
          padding: "16px 24px",
          borderBottom: "1px solid var(--rule)",
          display: "flex",
          alignItems: "center",
          gap: 12,
          background: "var(--bg-2)",
        }}
      >
        <button
          onClick={() => router.push("/dashboard")}
          className="btn sm"
          style={{ gap: 4 }}
        >
          <ArrowLeft size={14} />
          Dashboard
        </button>
        <h1 style={{ fontSize: 16, fontWeight: 600, margin: 0 }}>Account Settings</h1>
      </div>

      <div style={{ maxWidth: 560, margin: "0 auto", padding: "32px 20px" }}>
        {/* Profile Section */}
        <section style={{ marginBottom: 32 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 16 }}>
            <User size={16} style={{ color: "var(--accent)" }} />
            <h2 style={{ fontSize: 14, fontWeight: 700, textTransform: "uppercase", letterSpacing: ".05em", fontFamily: "var(--font-mono)", color: "var(--ink-2)", margin: 0 }}>
              Profile
            </h2>
          </div>
          <div className="card" style={{ padding: "16px 20px" }}>
            <div style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 4 }}>Email</div>
            <div style={{ fontSize: 14, fontWeight: 500 }}>{user?.email || "—"}</div>
            {user?.name && (
              <>
                <div style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 4, marginTop: 12 }}>Name</div>
                <div style={{ fontSize: 14, fontWeight: 500 }}>{user.name}</div>
              </>
            )}
          </div>
        </section>

        {/* Credits & Coupon Section */}
        <section style={{ marginBottom: 32 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 16 }}>
            <Zap size={16} style={{ color: "var(--accent)" }} />
            <h2 style={{ fontSize: 14, fontWeight: 700, textTransform: "uppercase", letterSpacing: ".05em", fontFamily: "var(--font-mono)", color: "var(--ink-2)", margin: 0 }}>
              Credits
            </h2>
          </div>

          <div className="card" style={{ padding: "20px" }}>
            {usage?.is_unlimited ? (
              <div style={{ textAlign: "center", padding: "12px 0" }}>
                <div style={{ fontSize: 24, fontWeight: 700, color: "var(--accent)" }}>Unlimited</div>
                <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 4 }}>Developer access — no credit limits</div>
              </div>
            ) : usage && usage.has_credits ? (
              <>
                {/* Balance */}
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 12 }}>
                  <div>
                    <span style={{ fontSize: 28, fontWeight: 700 }}>{Math.round(remaining)}</span>
                    <span style={{ fontSize: 13, color: "var(--ink-3)", marginLeft: 4 }}>/ {usage.credits_limit} credits</span>
                  </div>
                  <span style={{ fontSize: 12, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                    {Math.round(100 - pctUsed)}% remaining
                  </span>
                </div>

                {/* Usage bar */}
                <div style={{ height: 8, borderRadius: 4, background: "var(--bg-3)", overflow: "hidden", display: "flex", marginBottom: 16 }}>
                  {catTotal > 0 && (
                    <>
                      <div style={{ width: `${(usage.by_category.writing / usage.credits_limit) * 100}%`, background: "var(--ok)" }} />
                      <div style={{ width: `${(usage.by_category.research / usage.credits_limit) * 100}%`, background: "var(--warn)" }} />
                      <div style={{ width: `${(usage.by_category.review / usage.credits_limit) * 100}%`, background: "var(--err)" }} />
                    </>
                  )}
                </div>

                {/* Category breakdown */}
                <div style={{ display: "flex", gap: 16, fontSize: 12, color: "var(--ink-3)" }}>
                  {[
                    { label: "Writing", val: usage.by_category.writing, color: "var(--ok)" },
                    { label: "Research", val: usage.by_category.research, color: "var(--warn)" },
                    { label: "Review", val: usage.by_category.review, color: "var(--err)" },
                  ].map((c) => (
                    <div key={c.label} style={{ display: "flex", alignItems: "center", gap: 4 }}>
                      <span style={{ width: 6, height: 6, borderRadius: "50%", background: c.color }} />
                      <span>{c.label}: {Math.round(c.val)}</span>
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <div style={{ textAlign: "center", padding: "16px 0" }}>
                <div style={{ fontSize: 15, fontWeight: 600, color: "var(--ink-2)" }}>No credits yet</div>
                <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 4 }}>Enter a coupon code below to get started</div>
              </div>
            )}
          </div>
        </section>

        {/* Coupon Redemption */}
        <section style={{ marginBottom: 32 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 16 }}>
            <Ticket size={16} style={{ color: "var(--accent)" }} />
            <h2 style={{ fontSize: 14, fontWeight: 700, textTransform: "uppercase", letterSpacing: ".05em", fontFamily: "var(--font-mono)", color: "var(--ink-2)", margin: 0 }}>
              Redeem Coupon
            </h2>
          </div>

          <div className="card" style={{ padding: "20px" }}>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                type="text"
                value={couponCode}
                onChange={(e) => setCouponCode(e.target.value.toUpperCase())}
                onKeyDown={(e) => e.key === "Enter" && handleRedeem()}
                placeholder="Enter coupon code"
                className="textarea"
                style={{
                  flex: 1,
                  fontSize: 14,
                  padding: "8px 12px",
                  fontFamily: "var(--font-mono)",
                  letterSpacing: ".1em",
                  textTransform: "uppercase",
                }}
              />
              <button
                onClick={handleRedeem}
                disabled={redeeming || !couponCode.trim()}
                className="btn accent sm"
                style={{ whiteSpace: "nowrap" }}
              >
                {redeeming ? "Redeeming..." : "Redeem"}
              </button>
            </div>

            {message && (
              <div
                style={{
                  marginTop: 10,
                  padding: "8px 12px",
                  borderRadius: 6,
                  fontSize: 12,
                  fontWeight: 500,
                  background: message.ok ? "color-mix(in oklab, var(--ok) 12%, transparent)" : "color-mix(in oklab, var(--err) 12%, transparent)",
                  color: message.ok ? "var(--ok)" : "var(--err)",
                }}
              >
                {message.text}
              </div>
            )}
          </div>
        </section>

        {/* Plan Section */}
        <section>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 16 }}>
            <Zap size={16} style={{ color: "var(--accent)" }} />
            <h2 style={{ fontSize: 14, fontWeight: 700, textTransform: "uppercase", letterSpacing: ".05em", fontFamily: "var(--font-mono)", color: "var(--ink-2)", margin: 0 }}>
              Plan
            </h2>
          </div>
          <div className="card" style={{ padding: "20px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div>
              <div style={{ fontSize: 15, fontWeight: 600 }}>
                {usage?.plan === "unlimited" ? "Developer" : usage?.plan === "pro" ? "Pro" : "Free"}
              </div>
              <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 2 }}>
                {usage?.plan === "unlimited" ? "Unlimited access" : "Coupon-based credits"}
              </div>
            </div>
            {usage?.plan === "free" && (
              <button
                className="btn accent sm"
                style={{ opacity: 0.6, cursor: "not-allowed" }}
                disabled
              >
                Upgrade to Pro — Coming Soon
              </button>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
