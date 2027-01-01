"use client";

import { useState, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, Ticket, Zap, User, Star } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { fetchUsage, fetchMe, redeemCoupon, getMyReview, submitUserReview, submitOnboarding } from "@/lib/api";
import type { UsageSummary } from "@/lib/types";
import { LOCAL_MODE } from "@/lib/env";
import LocalSettings from "@/components/local/LocalSettings";

// Mirror the role values collected at signup (HeroAuthCard) so existing data displays correctly.
const ROLE_OPTIONS: { value: string; label: string }[] = [
  { value: "phd", label: "PhD Student" },
  { value: "postdoc", label: "Postdoc" },
  { value: "faculty", label: "Faculty / PI" },
  { value: "research-scientist", label: "Research Scientist" },
  { value: "masters", label: "Master's Student" },
  { value: "undergrad", label: "Undergraduate" },
  { value: "industry", label: "Industry Researcher" },
  { value: "other", label: "Other" },
];

export default function SettingsPage() {
  return LOCAL_MODE ? <LocalSettings /> : <AccountSettings />;
}

function AccountSettings() {
  const router = useRouter();
  const { user, token } = useEditorStore();
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [couponCode, setCouponCode] = useState("");
  const [redeeming, setRedeeming] = useState(false);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);

  // Review state
  const [reviewRating, setReviewRating] = useState(0);
  const [reviewText, setReviewText] = useState("");
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [reviewMessage, setReviewMessage] = useState<{ text: string; ok: boolean } | null>(null);
  const [existingReview, setExistingReview] = useState<{ rating: number; text: string | null } | null>(null);
  const [editingReview, setEditingReview] = useState(false);

  // Editable profile fields (organization + role, collected at signup)
  const [organization, setOrganization] = useState("");
  const [role, setRole] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileMessage, setProfileMessage] = useState<{ text: string; ok: boolean } | null>(null);

  // Seed/re-seed editable fields whenever the stored user changes.
  useEffect(() => {
    setOrganization(user?.organization || "");
    setRole(user?.role || "");
  }, [user]);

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
    // Load existing review
    getMyReview().then((r) => {
      if (r.review) {
        setExistingReview(r.review);
        setReviewRating(r.review.rating);
        setReviewText(r.review.text || "");
      }
    }).catch(() => {});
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
      // Refresh /auth/me too: a plan-granting coupon changes user.plan, and every
      // feature gate reads `user.plan` (useEntitlements), NOT the usage summary.
      // Without this the credits land but Plus/Pro features stay locked for the
      // rest of the session, since router.push doesn't refetch /auth/me.
      const me = await fetchMe();
      const currentToken = useEditorStore.getState().token;
      if (currentToken && me?.user) useEditorStore.getState().setAuth(me.user, currentToken);
      setTimeout(() => router.push("/dashboard"), 1500);
    } catch (err) {
      setMessage({ text: (err as Error).message, ok: false });
    } finally {
      setRedeeming(false);
    }
  };

  const handleSaveProfile = async () => {
    if (!organization.trim() || !role) return;
    setSavingProfile(true);
    setProfileMessage(null);
    try {
      const res = await submitOnboarding({
        role,
        organization: organization.trim(),
        institution: user?.institution ?? undefined,
      });
      // Persist the updated user (full dict incl. org/role) back to the store.
      useEditorStore.getState().setAuth(res.user, token!);
      setProfileMessage({ text: "Profile updated", ok: true });
    } catch (err) {
      setProfileMessage({ text: (err as Error).message, ok: false });
    } finally {
      setSavingProfile(false);
    }
  };

  const handleReviewSubmit = async () => {
    if (reviewRating === 0) return;
    setReviewSubmitting(true);
    setReviewMessage(null);
    try {
      await submitUserReview(reviewRating, reviewText || undefined);
      setReviewMessage({ text: "Thank you for your review!", ok: true });
      setExistingReview({ rating: reviewRating, text: reviewText || null });
      setEditingReview(false);
      // Update user flag in store
      const store = useEditorStore.getState();
      if (store.user) store.setAuth({ ...store.user, has_reviewed: true }, store.token!);
    } catch (err) {
      setReviewMessage({ text: (err as Error).message, ok: false });
    } finally {
      setReviewSubmitting(false);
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
        // Body is `overflow-hidden` globally (editor relies on that for its
        // pane layout), so the settings page owns its own scroll container.
        height: "100vh",
        overflowY: "auto",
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

            {/* Editable: organization + role (collected at signup) */}
            <label style={{ display: "block", marginTop: 16 }}>
              <div style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 6 }}>Organization or University</div>
              <input
                type="text"
                value={organization}
                onChange={(e) => setOrganization(e.target.value)}
                placeholder="e.g. Stanford University, DeepMind, MIT CSAIL"
                className="textarea"
                style={{ width: "100%", fontSize: 14, padding: "8px 12px" }}
              />
            </label>

            <label style={{ display: "block", marginTop: 12 }}>
              <div style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 6 }}>Role</div>
              <select
                value={role}
                onChange={(e) => setRole(e.target.value)}
                className="textarea"
                style={{ width: "100%", fontSize: 14, padding: "8px 12px", appearance: "none", cursor: "pointer" }}
              >
                <option value="" disabled>Select your role…</option>
                {ROLE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </label>

            <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 14 }}>
              <button
                onClick={handleSaveProfile}
                disabled={savingProfile || !organization.trim() || !role}
                className="btn accent sm"
              >
                {savingProfile ? "Saving..." : "Save"}
              </button>
              {profileMessage && (
                <span
                  style={{
                    fontSize: 12,
                    fontWeight: 500,
                    color: profileMessage.ok ? "var(--ok)" : "var(--err)",
                  }}
                >
                  {profileMessage.text}
                </span>
              )}
            </div>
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
            ) : usage && (usage.has_credits || usage.credits_used > 0) ? (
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
          <div className="card" style={{ padding: "20px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div>
                <div style={{ fontSize: 15, fontWeight: 600 }}>
                  {usage?.plan === "unlimited"
                    ? "Developer"
                    : usage?.plan === "pro"
                    ? "Pro"
                    : usage?.plan === "plus"
                    ? "Plus"
                    : "Free"}
                </div>
                <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 2 }}>
                  {usage?.plan === "unlimited"
                    ? "Unlimited access"
                    : usage?.plan === "pro"
                    ? "Pro plan"
                    : usage?.plan === "plus"
                    ? "Plus plan"
                    : "Coupon-based credits"}
                </div>
              </div>
              {/* Everyone but unlimited can buy: comped/coupon plus-pro users have
                  no live subscription and may want to start paying (the billing
                  page gates per-tier on the live subscription, not the label). */}
              {usage?.plan !== "unlimited" && (
                <button
                  className="btn accent sm"
                  onClick={() => router.push("/billing")}
                >
                  {usage?.plan === "free" ? "Upgrade to Pro" : "Manage plan"}
                </button>
              )}
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 14, paddingTop: 14, borderTop: "1px solid var(--rule)", lineHeight: 1.5 }}>
              Trouble making a payment? Email{" "}
              <a href="mailto:research.ykrishna@gmail.com" style={{ color: "var(--accent)" }}>
                research.ykrishna@gmail.com
              </a>{" "}
              and we&apos;ll send you a custom invoice with a payment link.
            </div>
          </div>
        </section>
        {/* Review Section */}
        <section id="review" style={{ marginBottom: 32 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 16 }}>
            <Star size={16} style={{ color: "var(--warn)" }} />
            <h2 style={{ fontSize: 14, fontWeight: 700, textTransform: "uppercase", letterSpacing: ".05em", fontFamily: "var(--font-mono)", color: "var(--ink-2)", margin: 0 }}>
              Rate Sagitra
            </h2>
          </div>

          <div className="card" style={{ padding: "20px" }}>
            {existingReview && !editingReview ? (
              <>
                <div style={{ display: "flex", alignItems: "center", gap: 4, marginBottom: 8 }}>
                  {[1, 2, 3, 4, 5].map((s) => (
                    <Star
                      key={s}
                      size={20}
                      fill={s <= existingReview.rating ? "var(--warn)" : "none"}
                      style={{ color: "var(--warn)" }}
                    />
                  ))}
                </div>
                {existingReview.text && (
                  <p style={{ fontSize: 13, color: "var(--ink-2)", margin: "0 0 10px", fontStyle: "italic" }}>
                    &ldquo;{existingReview.text}&rdquo;
                  </p>
                )}
                <button
                  onClick={() => setEditingReview(true)}
                  style={{ background: "none", border: "none", color: "var(--accent)", fontSize: 12, cursor: "pointer", padding: 0, textDecoration: "underline" }}
                >
                  Edit review
                </button>
              </>
            ) : (
              <>
                <div style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 10 }}>
                  How would you rate your experience?
                </div>

                {/* Star picker */}
                <div style={{ display: "flex", gap: 4, marginBottom: 12 }}>
                  {[1, 2, 3, 4, 5].map((s) => (
                    <button
                      key={s}
                      onClick={() => setReviewRating(s)}
                      style={{ background: "none", border: "none", cursor: "pointer", padding: 2 }}
                    >
                      <Star
                        size={24}
                        fill={s <= reviewRating ? "var(--warn)" : "none"}
                        style={{ color: "var(--warn)", transition: "all .15s" }}
                      />
                    </button>
                  ))}
                </div>

                {/* Text */}
                <textarea
                  className="textarea"
                  value={reviewText}
                  onChange={(e) => setReviewText(e.target.value)}
                  placeholder="Tell us what you think (optional)"
                  rows={3}
                  style={{ width: "100%", fontSize: 13, marginBottom: 10 }}
                />

                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <button
                    onClick={handleReviewSubmit}
                    disabled={reviewRating === 0 || reviewSubmitting}
                    className="btn accent sm"
                  >
                    {reviewSubmitting ? "Submitting..." : existingReview ? "Update Review" : "Submit Review"}
                  </button>
                  {editingReview && (
                    <button
                      onClick={() => setEditingReview(false)}
                      style={{ background: "none", border: "none", color: "var(--ink-4)", fontSize: 12, cursor: "pointer" }}
                    >
                      Cancel
                    </button>
                  )}
                </div>

                {reviewMessage && (
                  <div
                    style={{
                      marginTop: 10, padding: "8px 12px", borderRadius: 6, fontSize: 12, fontWeight: 500,
                      background: reviewMessage.ok ? "color-mix(in oklab, var(--ok) 12%, transparent)" : "color-mix(in oklab, var(--err) 12%, transparent)",
                      color: reviewMessage.ok ? "var(--ok)" : "var(--err)",
                    }}
                  >
                    {reviewMessage.text}
                  </div>
                )}
              </>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
