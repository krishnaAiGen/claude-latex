"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { ChevronDown } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { fetchUsage } from "@/lib/api";

export default function TokenUsageDropdown() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const { usage, setUsage, token } = useEditorStore();

  // Fetch on mount + after agent responses
  const load = useCallback(() => {
    if (!token) return;
    fetchUsage().then(setUsage).catch(() => {});
  }, [token, setUsage]);

  useEffect(() => { load(); }, [load]);

  // Refresh when chat agent finishes (with delay so backend records tokens)
  const isProcessing = useEditorStore((s) => s.isAgentProcessing);
  const prevProcessing = useRef(isProcessing);
  useEffect(() => {
    if (prevProcessing.current && !isProcessing) {
      load();
      const timer = setTimeout(load, 2000);
      return () => clearTimeout(timer);
    }
    prevProcessing.current = isProcessing;
  }, [isProcessing, load]);

  // Refresh when review finishes, cancels, or returns to setup
  const reviewPhase = useEditorStore((s) => s.reviewPhase);
  const prevReviewPhase = useRef(reviewPhase);
  useEffect(() => {
    if (prevReviewPhase.current === "running" && reviewPhase !== "running") {
      load();
      const timer = setTimeout(load, 3000);
      return () => clearTimeout(timer);
    }
    prevReviewPhase.current = reviewPhase;
  }, [reviewPhase, load]);

  // Outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  if (!usage) return null;

  const isUnlimited = usage.is_unlimited;
  const noCoupon = !usage.has_credits;
  const totalUsed = usage.credits_used;
  const limit = usage.credits_limit;
  const pctUsed = limit > 0 ? Math.min((totalUsed / limit) * 100, 100) : 0;
  const pctRemaining = isUnlimited ? 100 : Math.max(100 - pctUsed, 0);

  // Category percentages (of total used)
  const catTotal = usage.by_category.writing + usage.by_category.research + usage.by_category.review;
  const writingPct = catTotal > 0 ? Math.round((usage.by_category.writing / catTotal) * 100) : 0;
  const researchPct = catTotal > 0 ? Math.round((usage.by_category.research / catTotal) * 100) : 0;
  const reviewPct = catTotal > 0 ? 100 - writingPct - researchPct : 0;

  // Bar segment widths (of total bar = pctUsed portion)
  const writingBar = (writingPct / 100) * pctUsed;
  const researchBar = (researchPct / 100) * pctUsed;
  const reviewBar = (reviewPct / 100) * pctUsed;

  // Circle color based on state
  const circleColor = noCoupon
    ? "var(--err)"
    : isUnlimited
      ? "var(--accent)"
      : pctRemaining > 50 ? "var(--ok)" : pctRemaining > 20 ? "var(--warn)" : "var(--err)";

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen(!open)}
        className="btn sm"
        style={{ gap: 5 }}
      >
        <span
          style={{
            width: 9,
            height: 9,
            borderRadius: "50%",
            border: `2px solid ${circleColor}`,
            flexShrink: 0,
          }}
        />
        <span>
          {noCoupon ? "No credits" : isUnlimited ? "\u221E" : `${Math.round(pctRemaining)}%`}
        </span>
        <span style={{ color: "var(--ink-3)", fontSize: 11 }}>
          {noCoupon ? "" : "tokens"}
        </span>
        <ChevronDown size={12} style={{ color: "var(--ink-3)" }} />
      </button>

      {open && (
        <div
          className="card absolute right-0 top-full mt-1 z-50 menu-pop from-right"
          style={{ width: 260, padding: 0 }}
        >
          {/* Header */}
          <div
            className="flex items-center justify-between px-3 py-2"
            style={{ borderBottom: "1px solid var(--rule)" }}
          >
            <span
              style={{
                fontSize: 10,
                fontWeight: 700,
                letterSpacing: ".06em",
                textTransform: "uppercase",
                fontFamily: "var(--font-mono)",
                color: "var(--ink-2)",
              }}
            >
              Token Usage
            </span>
            <span style={{ fontSize: 11, color: "var(--ink-3)" }}>
              {isUnlimited ? "Unlimited" : usage.plan === "pro" ? "Pro" : "Free"}
              {!noCoupon && !isUnlimited && ` \u00B7 ${Math.round(pctRemaining)}%`}
            </span>
          </div>

          <div style={{ padding: "12px 14px 14px" }}>
            {/* Multi-segment progress bar */}
            <div
              style={{
                height: 8,
                borderRadius: 6,
                background: "var(--bg-3)",
                overflow: "hidden",
                display: "flex",
              }}
            >
              {writingBar > 0 && (
                <div style={{ width: `${writingBar}%`, background: "var(--ok)", transition: "width .3s" }} />
              )}
              {researchBar > 0 && (
                <div style={{ width: `${researchBar}%`, background: "var(--warn)", transition: "width .3s" }} />
              )}
              {reviewBar > 0 && (
                <div style={{ width: `${reviewBar}%`, background: "var(--err)", transition: "width .3s" }} />
              )}
            </div>

            {/* Category breakdown */}
            <div className="flex items-center justify-between" style={{ marginTop: 10, gap: 8 }}>
              {([
                { label: "Writing", pct: writingPct, color: "var(--ok)" },
                { label: "Research", pct: researchPct, color: "var(--warn)" },
                { label: "Review", pct: reviewPct, color: "var(--err)" },
              ] as const).map((cat) => (
                <div key={cat.label} style={{ textAlign: "center", flex: 1 }}>
                  <div className="flex items-center justify-center gap-1" style={{ marginBottom: 2 }}>
                    <span
                      style={{
                        width: 6,
                        height: 6,
                        borderRadius: "50%",
                        background: cat.color,
                        flexShrink: 0,
                      }}
                    />
                    <span
                      style={{
                        fontSize: 9,
                        fontWeight: 600,
                        textTransform: "uppercase",
                        letterSpacing: ".04em",
                        color: "var(--ink-3)",
                        fontFamily: "var(--font-mono)",
                      }}
                    >
                      {cat.label}
                    </span>
                  </div>
                  <span style={{ fontSize: 13, fontWeight: 700, color: "var(--ink)" }}>
                    {cat.pct}%
                  </span>
                </div>
              ))}
            </div>

            {/* Credits count */}
            {!isUnlimited && (
              <div
                className="flex items-center justify-between"
                style={{ marginTop: 12, fontSize: 11, color: "var(--ink-3)" }}
              >
                <span>{noCoupon ? "No coupon redeemed" : "Credits used"}</span>
                <span style={{ fontFamily: "var(--font-mono)" }}>
                  {Math.min(Math.round(totalUsed), limit)}/{limit}
                </span>
              </div>
            )}

            {/* Enter coupon CTA */}
            {(noCoupon || pctRemaining <= 0) && !isUnlimited && (
              <button
                className="w-full"
                onClick={() => { setOpen(false); router.push("/settings"); }}
                style={{
                  marginTop: 12,
                  padding: "8px 0",
                  borderRadius: 8,
                  border: "none",
                  background: "var(--accent)",
                  color: "white",
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 4,
                }}
              >
                {noCoupon ? "Enter Coupon Code" : "Add More Credits"}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
