"use client";

/**
 * Billing page. Shows the Free tier alongside the two paid plans (Plus / Pro),
 * current credit balance, and a coupon-redemption form. Only the paid cards
 * have an active checkout button; the Free card is informational (disabled).
 *
 * Force-redirect contract: pages that require a paid plan (or at least the
 * 250 signup-bonus credits) push direct-signup free users here with
 * `?force=true`. While `force=true`, the "back" path is hidden so users can't
 * skip past the plan picker without redeeming a coupon or choosing a plan.
 *
 * Renders without depending on a project context (no useEntitlements needed
 * for the cards themselves — they're informational, not gated).
 */
import { useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, Sparkles, Loader2, ArrowLeft, ArrowRight } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { redeemCoupon, fetchMe, cancelSubscription, getPricing, validateDiscount, type PricingResponse, type ValidateDiscountResponse } from "@/lib/api";
import { startCheckout, startSubscriptionCheckout } from "@/lib/razorpay";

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
    credits: 250,
    highlights: [
      "250 one-time credits (25-50 conversations)",
      "DeepSeek V4 Flash only",
      "All three modes — Research, Writing, Review",
      "AI while credits last — 1 Speed Review/mo (Deep is paid)",
      "Editor, compile + PDF, comments — always free",
      "4 projects · 1 collaborator",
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

  // Server-decided pricing in the currency this user will be charged (GeoIP:
  // ₹ for India, $ otherwise). Display follows checkout. Falls back to the USD
  // constants below while loading or if the request fails.
  const [pricing, setPricing] = useState<PricingResponse | null>(null);
  useEffect(() => {
    getPricing().then(setPricing).catch(() => { });
  }, []);
  const symbol = pricing?.symbol ?? "$";
  // Plan amounts in the active currency, falling back to the hardcoded USD plan.
  const planAmounts = (id: "free" | "plus" | "pro") => {
    if (pricing) {
      const m = pricing.plans.find((x) => x.id === id && x.billing_cycle === "monthly");
      const a = pricing.plans.find((x) => x.id === id && x.billing_cycle === "annual");
      if (m && a) return { monthly: m.amount, annualTotal: a.amount, annualPerMo: Math.round(a.amount / 12) };
    }
    const p = PLANS.find((x) => x.id === id)!;
    return { monthly: p.monthlyUsd, annualTotal: p.annualTotal, annualPerMo: p.annualUsdPerMo };
  };

  // Coupon form state. Mirrors the redeem flow used in /settings today.
  const [code, setCode] = useState("");
  const [redeeming, setRedeeming] = useState(false);
  const [redeemResult, setRedeemResult] = useState<string | null>(null);
  const [redeemError, setRedeemError] = useState<string | null>(null);

  // Razorpay checkout state
  const [checkoutPlan, setCheckoutPlan] = useState<"plus" | "pro" | null>(null);
  const [payResult, setPayResult] = useState<string | null>(null);
  const [payError, setPayError] = useState<string | null>(null);

  // Influencer discount code (e.g. POORVA20). Separate from the comp-coupon
  // form above: this discounts the first month of a paid subscription rather
  // than granting free credits. `discountInfo.valid` gates the "applied" badge;
  // the code is always passed to checkout and re-validated server-side.
  const [discountCode, setDiscountCode] = useState("");
  const [discountInfo, setDiscountInfo] = useState<ValidateDiscountResponse | null>(null);
  const [discountChecking, setDiscountChecking] = useState(false);
  // Payment method for the discounted checkout. Razorpay subscription offers are
  // method-specific, so the customer picks Card/UPI and we attach + lock to it.
  // UPI is India-only; default UPI (dominant recurring method there).
  const [payMethod, setPayMethod] = useState<"card" | "upi">("upi");
  // UPI only applies to INR; USD is card-only.
  const showUpiOption = discountInfo?.currency === "INR";
  const effectiveMethod: "card" | "upi" = showUpiOption ? payMethod : "card";

  // Human-readable reason for an ineligible code.
  const DISCOUNT_REASONS: Record<string, string> = {
    invalid_code: "That code isn't valid.",
    plan_not_eligible: "This code applies to Plus and Pro only.",
    cycle_not_eligible: "This code applies to monthly plans only.",
    no_offer_configured: "Discounts aren't available right now.",
    code_exhausted: "This code has reached its usage limit.",
    already_used: "You've already used an influencer discount.",
    not_new_subscriber: "Discounts are for your first subscription only.",
  };

  const handleApplyDiscount = async () => {
    const c = discountCode.trim();
    if (!c) return;
    setDiscountChecking(true);
    setDiscountInfo(null);
    try {
      // Validate against the currently-selected cycle (percent is plan-agnostic,
      // so "plus" stands in for the eligibility check).
      const info = await validateDiscount({
        code: c,
        plan_id: "plus",
        billing_cycle: annual ? "annual" : "monthly",
      });
      setDiscountInfo(info);
    } catch {
      setDiscountInfo({ valid: false, reason: "invalid_code", percent_off: null, currency: null, original_amount: null, discounted_amount: null });
    } finally {
      setDiscountChecking(false);
    }
  };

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

  // Credit-pack top-ups + subscription management.
  const [buyingPack, setBuyingPack] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const refreshMe = async () => {
    try {
      const me = await fetchMe();
      const token = useEditorStore.getState().token;
      if (token && me?.user) setAuth(me.user, token);
    } catch {
      /* non-fatal — server state is already updated */
    }
  };

  const handleBuyPack = async (packId: string) => {
    setPayError(null);
    setPayResult(null);
    setBuyingPack(packId);
    try {
      const result = await startCheckout({
        plan_id: packId,            // a pack id; backend prices it server-side
        billing_cycle: "monthly",   // ignored for packs
        name: "Sagitra",
        description: "Credit pack",
        prefill: user ? { name: user.name ?? undefined, email: user.email ?? undefined } : undefined,
        themeColor: "#4f46e5",
      });
      setPayResult(`+${result.credits_granted.toLocaleString()} credits added`);
      await refreshMe();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Checkout failed";
      if (msg !== "Payment cancelled") setPayError(msg);
    } finally {
      setBuyingPack(null);
    }
  };

  const handleCancelSubscription = async () => {
    if (!confirm("Cancel your subscription? You keep access until the end of the current billing period.")) return;
    setCancelling(true);
    setPayError(null);
    try {
      const r = await cancelSubscription();
      setPayResult(
        r.active_until
          ? `Subscription ends ${new Date(r.active_until).toLocaleDateString()}.`
          : "Subscription cancellation scheduled.",
      );
      await refreshMe();
    } catch (e) {
      setPayError(e instanceof Error ? e.message : "Could not cancel subscription");
    } finally {
      setCancelling(false);
    }
  };

  // Credit-pack SKUs for the UI. Credits + USD fallback prices mirror backend
  // CREDIT_PACKS; the displayed price/per is taken from `pricing` (the active
  // currency) when loaded — the server is authoritative.
  const PACK_FALLBACK_USD: Record<string, number> = {
    pack_1k: 2, pack_3k: 6, pack_5k: 9, pack_15k: 25,
  };
  const packPrice = (id: string) =>
    pricing?.packs.find((x) => x.id === id)?.amount ?? PACK_FALLBACK_USD[id];
  // Per-1k-credits unit price label, e.g. "$1.80 / 1k" or "₹79.90 / 1k".
  const packPer = (id: string, credits: number) =>
    `${symbol}${((packPrice(id) / credits) * 1000).toFixed(2)} / 1k`;
  const CREDIT_PACKS = [
    { id: "pack_1k", credits: 1000 },
    { id: "pack_3k", credits: 3000 },
    { id: "pack_5k", credits: 5000, popular: true },
    { id: "pack_15k", credits: 15000, best: true },
  ];

  const handlePickPlan = async (planId: "plus" | "pro") => {
    const plan = PLANS.find((p) => p.id === planId);
    if (!plan) return;

    const billingCycle = annual ? "annual" : "monthly";

    setPayError(null);
    setPayResult(null);
    setCheckoutPlan(planId);
    try {
      // Recurring subscription: amount + plan are decided server-side; the
      // backend rejects unknown combos. This sets up an autopay mandate that
      // auto-charges each cycle and resets the monthly allowance.
      const result = await startSubscriptionCheckout({
        plan_id: planId as "plus" | "pro",
        billing_cycle: billingCycle,
        // Always pass the entered code; the server validates it and silently
        // ignores an invalid/ineligible one (full price), never erroring.
        discount_code: discountCode.trim() || undefined,
        // Only relevant when a discount is applied — selects + locks the offer's
        // payment method so the method-specific Razorpay offer actually applies.
        payment_method: discountInfo?.valid ? effectiveMethod : undefined,
        name: "Sagitra",
        description: `${plan.name} plan (${billingCycle}, auto-renews)`,
        prefill: user
          ? { name: user.name ?? undefined, email: user.email ?? undefined }
          : undefined,
        themeColor: "#4f46e5",
      });
      setPayResult(`${result.plan.toUpperCase()} active · auto-renews ${billingCycle}`);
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
              {(user.credits_remaining ?? user.credits_limit ?? 0).toLocaleString()} credits available
              {user.billing_period_end && (user.plan === "plus" || user.plan === "pro") && (
                <span style={{ color: "var(--ink-3)" }}>
                  {user.subscription ? " · renews " : " · valid until "}
                  {new Date(user.billing_period_end).toLocaleDateString()}
                </span>
              )}
            </div>
          )}

          {/* Manage subscription (paid, recurring). Only when a live Razorpay
              subscription exists — coupon/comped plans have nothing to cancel. */}
          {user?.subscription && (
            <div style={{ marginTop: 10 }}>
              <button
                onClick={handleCancelSubscription}
                disabled={cancelling}
                className="btn ghost sm"
                style={{ fontSize: 12 }}
              >
                {cancelling ? "Cancelling…" : "Cancel subscription"}
              </button>
            </div>
          )}

          {/* Credit packs — one-time top-ups (land in the persistent bonus
              bucket, survive monthly resets). For subscribers who run dry
              mid-cycle, or anyone wanting extra credits. */}
          <div style={{ marginTop: 24 }}>
            <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", marginBottom: 12 }}>
              <div style={{ fontSize: 14, fontWeight: 600, color: "var(--ink)" }}>Buy extra credits</div>
              <div style={{ fontSize: 11, color: "var(--ink-3)" }}>One-time · never expire · not reset at renewal</div>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(132px, 1fr))",
                gap: 10,
              }}
            >
              {CREDIT_PACKS.map((pack) => {
                const isLoading = buyingPack === pack.id;
                const highlight = pack.popular || pack.best;
                return (
                  <button
                    key={pack.id}
                    onClick={() => handleBuyPack(pack.id)}
                    disabled={buyingPack !== null}
                    style={{
                      position: "relative",
                      display: "flex",
                      flexDirection: "column",
                      alignItems: "flex-start",
                      gap: 2,
                      padding: "14px 14px 12px",
                      borderRadius: 12,
                      border: `1px solid ${highlight ? "color-mix(in oklab, var(--accent) 45%, var(--rule))" : "var(--rule)"}`,
                      background: highlight
                        ? "color-mix(in oklab, var(--accent) 6%, var(--paper))"
                        : "var(--paper)",
                      cursor: buyingPack !== null ? "default" : "pointer",
                      opacity: buyingPack !== null && !isLoading ? 0.5 : 1,
                      textAlign: "left",
                      transition: "border-color .12s, transform .12s",
                    }}
                    onMouseEnter={(e) => { if (buyingPack === null) e.currentTarget.style.transform = "translateY(-2px)"; }}
                    onMouseLeave={(e) => { e.currentTarget.style.transform = "none"; }}
                  >
                    {(pack.popular || pack.best) && (
                      <span
                        style={{
                          position: "absolute",
                          top: -8,
                          right: 10,
                          fontSize: 9,
                          fontWeight: 700,
                          letterSpacing: ".06em",
                          textTransform: "uppercase",
                          color: "white",
                          background: "var(--accent)",
                          borderRadius: 99,
                          padding: "2px 7px",
                        }}
                      >
                        {pack.best ? "Best value" : "Popular"}
                      </span>
                    )}
                    <div style={{ fontSize: 20, fontWeight: 700, color: "var(--ink)", fontFamily: "var(--font-serif)" }}>
                      {pack.credits.toLocaleString()}
                    </div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)" }}>credits</div>
                    <div style={{ display: "flex", alignItems: "baseline", gap: 6, marginTop: 8 }}>
                      <span style={{ fontSize: 16, fontWeight: 700, color: "var(--accent)" }}>
                        {isLoading ? "Opening…" : `${symbol}${packPrice(pack.id).toLocaleString()}`}
                      </span>
                      {!isLoading && (
                        <span style={{ fontSize: 10, color: "var(--ink-4)" }}>{packPer(pack.id, pack.credits)}</span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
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

        {/* Influencer / discount code — 20% off the first month of a new
            monthly Plus/Pro subscription. Distinct from the comp-coupon form
            lower down (that grants free credits). Always re-validated on the
            server; this is just optimistic UI feedback. */}
        <div style={{ display: "flex", flexDirection: "column", alignItems: "center", marginBottom: 24, gap: 8 }}>
          <div style={{ display: "flex", gap: 8 }}>
            <input
              value={discountCode}
              onChange={(e) => { setDiscountCode(e.target.value.toUpperCase()); setDiscountInfo(null); }}
              onKeyDown={(e) => { if (e.key === "Enter") handleApplyDiscount(); }}
              placeholder="Coupon Code"
              style={{
                padding: "8px 12px",
                borderRadius: 8,
                border: "1px solid var(--rule)",
                background: "var(--paper)",
                color: "var(--ink)",
                fontSize: 13,
                width: 240,
                textTransform: "uppercase",
              }}
            />
            <button
              onClick={handleApplyDiscount}
              disabled={discountChecking || !discountCode.trim()}
              className="btn ghost sm"
            >
              {discountChecking ? "Checking…" : "Apply"}
            </button>
          </div>
          {discountInfo && (
            discountInfo.valid ? (
              <div style={{ fontSize: 12, color: "var(--ok)", display: "flex", alignItems: "center", gap: 4 }}>
                <Check size={13} /> {discountInfo.percent_off}% off your first month — applied at checkout. Renews at full price after.
              </div>
            ) : (
              <div style={{ fontSize: 12, color: "var(--err)" }}>
                ⚠ {DISCOUNT_REASONS[discountInfo.reason ?? ""] ?? "That code can't be applied."}
              </div>
            )
          )}
          {/* Razorpay subscription offers are method-specific, so when the
              discount is valid the customer must pick the method to use — the
              checkout is then locked to it so the offer applies. UPI is INR-only. */}
          {discountInfo?.valid && showUpiOption && (
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "var(--ink-3)" }}>
              <span>Pay with:</span>
              <div style={{ display: "flex", border: "1px solid var(--rule)", borderRadius: 8, overflow: "hidden" }}>
                {(["upi", "card"] as const).map((m) => (
                  <button
                    key={m}
                    onClick={() => setPayMethod(m)}
                    className="btn sm"
                    style={{
                      background: payMethod === m ? "var(--accent)" : "transparent",
                      color: payMethod === m ? "white" : "var(--ink-2)",
                      borderColor: "transparent",
                      borderRadius: 0,
                    }}
                  >
                    {m === "upi" ? "UPI" : "Card"}
                  </button>
                ))}
              </div>
              <span style={{ color: "var(--ink-4)" }}>(discount applies to the method you choose)</span>
            </div>
          )}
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
            const amounts = planAmounts(p.id);
            const price = annual ? amounts.annualPerMo : amounts.monthly;
            // Disable checkout only for the tier a LIVE Razorpay subscription is
            // already paying for. A plan granted via coupon/comp has no live
            // subscription, so those users can subscribe to any tier — including
            // the one they're currently comped on. Unlimited comps have nothing
            // to gain from a subscription, so all checkout is disabled for them.
            const isCurrent = user?.subscription?.plan_id === p.id;
            const isUnlimited = user?.plan === "unlimited";
            const isPro = p.id === "pro";
            const isFree = p.id === "free";
            // First-month influencer discount for this card (monthly Plus/Pro + valid code).
            const cardPct = discountInfo?.valid && !annual && (p.id === "plus" || p.id === "pro")
              ? (discountInfo.percent_off ?? 0) : 0;
            const firstMonthPrice = cardPct ? Math.round(price * (1 - cardPct / 100)) : price;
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
                  {/* When an influencer code is applied (monthly Plus/Pro), the big
                      number becomes the discounted first-month price; the full
                      recurring price drops to a secondary line. */}
                  <span style={{ fontSize: 36, fontWeight: 700, color: cardPct ? "var(--ok)" : "var(--ink)" }}>
                    {symbol}{firstMonthPrice.toLocaleString()}
                  </span>
                  {cardPct ? (
                    <>
                      <span style={{ fontSize: 16, color: "var(--ink-3)", textDecoration: "line-through", marginLeft: 8 }}>
                        {symbol}{price.toLocaleString()}
                      </span>
                      <span style={{ fontSize: 14, color: "var(--ink-3)", marginLeft: 4 }}>
                        / first month
                      </span>
                    </>
                  ) : (
                    <span style={{ fontSize: 14, color: "var(--ink-3)", marginLeft: 4 }}>
                      / month
                    </span>
                  )}
                  {annual && !isFree && (
                    <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 4 }}>
                      {symbol}{amounts.annualTotal.toLocaleString()} billed yearly
                    </div>
                  )}
                  {cardPct ? (
                    <div style={{ fontSize: 13, color: "var(--ink-3)", marginTop: 6 }}>
                      {symbol}{price.toLocaleString()}/mo from the second month · {cardPct}% off applied
                    </div>
                  ) : null}
                </div>
                <button
                  onClick={() => { if (p.id !== "free") handlePickPlan(p.id); }}
                  disabled={isFree || isCurrent || isUnlimited || checkoutPlan !== null}
                  className="btn accent"
                  style={{
                    width: "100%",
                    marginBottom: 20,
                    background: isCurrent || isFree || isUnlimited ? "var(--bg-3)" : isPro ? "var(--accent)" : undefined,
                    color: isCurrent || isFree || isUnlimited ? "var(--ink-3)" : isPro ? "white" : undefined,
                  }}
                >
                  {isCurrent
                    ? "Current plan"
                    : isUnlimited
                      ? "Included in unlimited"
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
