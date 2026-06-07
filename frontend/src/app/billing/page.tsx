"use client";

/**
 * Billing page. Shows the Free tier alongside the two paid plans (Plus / Pro),
 * current credit balance, and a coupon-redemption form. Only the paid cards
 * have an active checkout button; the Free card is informational (disabled).
 *
 * Force-redirect contract: pages that require a paid plan (or at least the
 * 1000 signup-bonus credits) push direct-signup free users here with
 * `?force=true`. While `force=true`, the "back" path is hidden so users can't
 * skip past the plan picker without redeeming a coupon or choosing a plan.
 *
 * Renders without depending on a project context (no useEntitlements needed
 * for the cards themselves — they're informational, not gated).
 */
import { useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, Sparkles, Loader2, ArrowLeft, ArrowRight } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { redeemCoupon, fetchMe } from "@/lib/api";
import { startCheckout } from "@/lib/razorpay";

interface PlanCard {
  id: "free" | "plus" | "pro";
  name: string;
  tagline: string;
  monthlyUsd: number;
  annualUsdPerMo: number;
  annualTotal: number;
  credits: number;
  highlights: string[];
}

const PLANS: PlanCard[] = [
  {
    id: "free",
    name: "Free",
    tagline: "Try it out — no card needed",
    monthlyUsd: 0,
    annualUsdPerMo: 0,
    annualTotal: 0,
    credits: 500,
    highlights: [
      "500 starter AI credits",
      "DeepSeek V4 Flash only",
      "Writing & Research modes",
      "Personal projects · 1 seat",
    ],
  },
  {
    id: "plus",
    name: "Plus",
    tagline: "For solo and small-team work",
    monthlyUsd: 12,
    annualUsdPerMo: 10,
    annualTotal: 120,
    credits: 6000,
    highlights: [
      "6,000 AI credits / month",
      "All model families — Claude, Gemini, DeepSeek, Kimi",
      "All three modes — full access",
      "Speed & Deep Review — up to 5 / month per project",
      "AI chat · AI-assisted comment fixes",
      "Parse handwritten notes / equations to LaTeX",
      "Research filters — Q1 / A* / SJR / publisher",
      "Version history · Drafts · Export review as PDF",
      "Up to 10 projects · 3 seats per project",
    ],
  },
  {
    id: "pro",
    name: "Pro",
    tagline: "For active researchers and teams",
    monthlyUsd: 25,
    annualUsdPerMo: 21,
    annualTotal: 250,
    credits: 13000,
    highlights: [
      "13,000 AI credits / month",
      "All model families — Claude, Gemini, DeepSeek, Kimi",
      "All three modes — full access",
      "Speed & Deep Review — unlimited",
      "AI chat · AI-assisted comment fixes",
      "Parse handwritten notes / equations to LaTeX",
      "Research filters — Q1 / A* / SJR / publisher",
      "Version history · Drafts · Export review as PDF",
      "Unlimited projects · 6 seats per project",
    ],
  },
];

export default function BillingPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const forced = searchParams.get("force") === "true";
  const user = useEditorStore((s) => s.user);
  const setAuth = useEditorStore((s) => s.setAuth);

  // Annual toggle. Default to monthly since most users compare on monthly first.
  const [annual, setAnnual] = useState(false);

  // Coupon form state. Mirrors the redeem flow used in /settings today.
  const [code, setCode] = useState("");
  const [redeeming, setRedeeming] = useState(false);
  const [redeemResult, setRedeemResult] = useState<string | null>(null);
  const [redeemError, setRedeemError] = useState<string | null>(null);

  // Razorpay checkout state
  const [checkoutPlan, setCheckoutPlan] = useState<"plus" | "pro" | null>(null);
  const [payResult, setPayResult] = useState<string | null>(null);
  const [payError, setPayError] = useState<string | null>(null);

  const handleRedeem = async () => {
    if (!code.trim()) return;
    setRedeeming(true);
    setRedeemError(null);
    setRedeemResult(null);
    try {
      const r = await redeemCoupon(code.trim());
      setRedeemResult(
        r.is_unlimited
          ? "Unlimited credits unlocked ✓"
          : `+${r.credits_added.toLocaleString()} credits added — new balance ${r.new_balance.toLocaleString()}.`,
      );
      setCode("");
      // Refresh /auth/me so the editorStore picks up updated balance + plan.
      const me = await fetchMe();
      const token = useEditorStore.getState().token;
      if (token && me?.user) setAuth(me.user, token);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Failed to redeem";
      setRedeemError(msg);
    } finally {
      setRedeeming(false);
    }
  };

  const handlePickPlan = async (planId: "plus" | "pro") => {
    const plan = PLANS.find((p) => p.id === planId);
    if (!plan) return;

    const billingCycle = annual ? "annual" : "monthly";

    setPayError(null);
    setPayResult(null);
    setCheckoutPlan(planId);
    try {
      // Amount is decided server-side from plan_id + billing_cycle — the
      // backend rejects unknown combinations. Frontend doesn't quote prices.
      const result = await startCheckout({
        plan_id: planId,
        billing_cycle: billingCycle,
        name: "ScholarSK",
        description: `${plan.name} plan (${billingCycle})`,
        prefill: user
          ? { name: user.name ?? undefined, email: user.email ?? undefined }
          : undefined,
        themeColor: "#4f46e5",
      });
      setPayResult(
        `${result.plan.toUpperCase()} activated · +${result.credits_granted.toLocaleString()} credits`,
      );
      // Refresh /auth/me so the editor store picks up the new plan + balance
      // granted server-side. The user can see the updated state immediately
      // without a hard reload.
      try {
        const me = await fetchMe();
        const token = useEditorStore.getState().token;
        if (token && me?.user) setAuth(me.user, token);
      } catch {
        // Non-fatal — the payment is already applied server-side.
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Checkout failed";
      // Don't show a scary error if the user just closed the modal.
      if (msg !== "Payment cancelled") setPayError(msg);
    } finally {
      setCheckoutPlan(null);
    }
  };

  return (
    <div
      style={{
        // Body is `overflow-hidden` globally (the editor relies on that), so a
        // tall page like this must own its own vertical scroll — otherwise the
        // lower content (the coupon form) is clipped and becomes unreachable.
        // Same pattern as /settings.
        height: "100vh",
        overflowY: "auto",
        background: "var(--bg)",
        padding: "40px 24px",
      }}
    >
      <div style={{ maxWidth: 1100, margin: "0 auto" }}>
        {/* Back link only when this page wasn't force-loaded. Forced mode
            keeps the user here until they pick a plan or redeem a coupon. */}
        {!forced && (
          <button
            onClick={() => router.back()}
            className="btn ghost sm"
            style={{ marginBottom: 24, gap: 6 }}
          >
            <ArrowLeft size={14} /> Back
          </button>
        )}

        <div style={{ textAlign: "center", marginBottom: 36 }}>
          <h1
            style={{
              fontSize: 32,
              fontFamily: "var(--font-serif)",
              fontWeight: 600,
              color: "var(--ink)",
              marginBottom: 8,
            }}
          >
            {forced ? "Pick a plan to get started" : "Pricing"}
          </h1>
          <p style={{ fontSize: 14, color: "var(--ink-3)" }}>
            {forced
              ? "You can start with a paid plan or redeem a coupon below."
              : "Choose monthly or annual — cancel anytime."}
          </p>

          {/* Current balance — only show when we know the user (forced flow
              still has a user, but a fresh signup may have 0 if they just
              switched accounts). */}
          {user && (
            <div
              className="chip"
              style={{
                marginTop: 16,
                display: "inline-flex",
                gap: 6,
                fontSize: 12,
              }}
            >
              <Sparkles size={12} style={{ color: "var(--accent)" }} />
              Current plan:{" "}
              <strong style={{ textTransform: "capitalize" }}>{user.plan ?? "free"}</strong>
              {" · "}
              {(user.credits_limit ?? 0).toLocaleString()} credits available
            </div>
          )}
        </div>

        {/* Monthly / annual toggle */}
        <div
          style={{
            display: "flex",
            justifyContent: "center",
            marginBottom: 24,
            gap: 0,
          }}
        >
          <div
            style={{
              display: "flex",
              padding: 3,
              borderRadius: 8,
              border: "1px solid var(--rule)",
              background: "var(--bg-2)",
              gap: 2,
            }}
          >
            <button
              onClick={() => setAnnual(false)}
              className="btn sm"
              style={{
                background: !annual ? "var(--accent)" : "transparent",
                color: !annual ? "white" : "var(--ink-2)",
                borderColor: "transparent",
              }}
            >
              Monthly
            </button>
            <button
              onClick={() => setAnnual(true)}
              className="btn sm"
              style={{
                background: annual ? "var(--accent)" : "transparent",
                color: annual ? "white" : "var(--ink-2)",
                borderColor: "transparent",
                gap: 4,
              }}
            >
              Annual
              <span
                style={{
                  fontSize: 10,
                  padding: "1px 5px",
                  borderRadius: 4,
                  background: annual ? "rgba(255,255,255,0.18)" : "var(--ok)",
                  color: annual ? "white" : "white",
                }}
              >
                Save ~17%
              </span>
            </button>
          </div>
        </div>

        {/* Plan cards */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "1fr 1fr 1fr",
            gap: 20,
            marginBottom: 32,
          }}
        >
          {PLANS.map((p) => {
            const price = annual ? p.annualUsdPerMo : p.monthlyUsd;
            const isCurrent = user?.plan === p.id;
            const isPro = p.id === "pro";
            const isFree = p.id === "free";
            return (
              <div
                key={p.id}
                className="card"
                style={{
                  padding: 28,
                  border: isPro ? "2px solid var(--accent)" : "1px solid var(--rule)",
                  position: "relative",
                }}
              >
                {isPro && (
                  <div
                    style={{
                      position: "absolute",
                      top: -10,
                      right: 20,
                      background: "var(--accent)",
                      color: "white",
                      fontSize: 10,
                      fontWeight: 600,
                      padding: "3px 10px",
                      borderRadius: 4,
                      letterSpacing: 0.5,
                    }}
                  >
                    MOST POPULAR
                  </div>
                )}
                <h2
                  style={{
                    fontSize: 22,
                    fontWeight: 600,
                    fontFamily: "var(--font-serif)",
                    color: "var(--ink)",
                    marginBottom: 4,
                  }}
                >
                  {p.name}
                </h2>
                <p style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 18 }}>
                  {p.tagline}
                </p>
                <div style={{ marginBottom: 18 }}>
                  <span style={{ fontSize: 36, fontWeight: 700, color: "var(--ink)" }}>
                    ${price}
                  </span>
                  <span style={{ fontSize: 14, color: "var(--ink-3)", marginLeft: 4 }}>
                    / month
                  </span>
                  {annual && !isFree && (
                    <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 4 }}>
                      ${p.annualTotal} billed yearly
                    </div>
                  )}
                </div>
                <button
                  onClick={() => { if (p.id !== "free") handlePickPlan(p.id); }}
                  disabled={isFree || isCurrent || checkoutPlan !== null}
                  className="btn accent"
                  style={{
                    width: "100%",
                    marginBottom: 20,
                    background: isCurrent || isFree ? "var(--bg-3)" : isPro ? "var(--accent)" : undefined,
                    color: isCurrent || isFree ? "var(--ink-3)" : isPro ? "white" : undefined,
                  }}
                >
                  {isCurrent
                    ? "Current plan"
                    : isFree
                      ? "Free forever"
                      : checkoutPlan === p.id
                        ? <Loader2 size={13} className="animate-spin" />
                        : `Choose ${p.name}`}
                </button>
                <ul
                  style={{
                    listStyle: "none",
                    padding: 0,
                    margin: 0,
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  {p.highlights.map((h) => (
                    <li
                      key={h}
                      style={{
                        display: "flex",
                        alignItems: "flex-start",
                        gap: 8,
                        fontSize: 13,
                        color: "var(--ink-2)",
                      }}
                    >
                      <Check
                        size={14}
                        style={{ color: "var(--ok)", flexShrink: 0, marginTop: 2 }}
                      />
                      <span>{h}</span>
                    </li>
                  ))}
                </ul>

                {/* Detailed feature comparison — surfaced under the Free card so
                    users weighing the free tier can see exactly what unlocks at
                    Plus / Pro. Routes to the informational /pricing matrix. */}
                {isFree && (
                  <button
                    onClick={() => router.push("/pricing")}
                    className="btn ghost sm"
                    style={{
                      marginTop: 16,
                      gap: 4,
                      fontSize: 12,
                      color: "var(--accent)",
                      padding: 0,
                    }}
                  >
                    See detailed pricing <ArrowRight size={13} />
                  </button>
                )}
              </div>
            );
          })}
        </div>

        {/* Razorpay result/error banner */}
        {(payResult || payError) && (
          <div
            style={{
              maxWidth: 540,
              margin: "0 auto 20px",
              padding: "10px 14px",
              borderRadius: 6,
              border: "1px solid var(--rule)",
              fontSize: 12,
              fontFamily: "var(--font-mono)",
              color: payError ? "var(--err)" : "var(--ok)",
              background: "var(--bg-2)",
            }}
          >
            {payError ? `⚠ ${payError}` : `✓ ${payResult}`}
          </div>
        )}

        {/* Coupon redemption */}
        <div
          className="card"
          style={{
            padding: 20,
            maxWidth: 540,
            margin: "0 auto",
          }}
        >
          <h3
            style={{
              fontSize: 14,
              fontWeight: 600,
              color: "var(--ink)",
              marginBottom: 4,
            }}
          >
            Have a coupon code?
          </h3>
          <p style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 14 }}>
            Redeem credits or unlock unlimited usage without a card.
          </p>
          <div style={{ display: "flex", gap: 8 }}>
            <input
              className="input flex-1"
              placeholder="Enter coupon code"
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              disabled={redeeming}
              style={{ fontFamily: "var(--font-mono)", fontSize: 12 }}
            />
            <button
              onClick={handleRedeem}
              disabled={redeeming || !code.trim()}
              className="btn accent"
            >
              {redeeming ? <Loader2 size={13} className="animate-spin" /> : "Redeem"}
            </button>
          </div>
          {redeemResult && (
            <div
              style={{
                marginTop: 10,
                fontSize: 12,
                color: "var(--ok)",
                fontFamily: "var(--font-mono)",
              }}
            >
              ✓ {redeemResult}
            </div>
          )}
          {redeemError && (
            <div
              style={{
                marginTop: 10,
                fontSize: 12,
                color: "var(--err)",
                fontFamily: "var(--font-mono)",
              }}
            >
              ⚠ {redeemError}
            </div>
          )}
        </div>

        {/* Footnote */}
        <p
          style={{
            textAlign: "center",
            marginTop: 24,
            fontSize: 11,
            color: "var(--ink-4)",
          }}
        >
          Need a team plan? Contact us at{" "}
          <a href="mailto:krishna@thesailab.com" style={{ color: "var(--accent)" }}>
            krishna@thesailab.com
          </a>
          .
        </p>
      </div>
    </div>
  );
}
