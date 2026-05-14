"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowRight, X } from "lucide-react";
import { markTourSeen } from "@/lib/api";
import { useEditorStore } from "@/store/editorStore";
import { TOUR_STEPS, type TourStep } from "./tourSteps";

const LS_KEY = "tour_seen_v1";

// Inline **bold** without pulling in markdown. Kept tiny on purpose: the body
// strings are authored by us, not user-supplied, so a regex split is enough.
function renderBody(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return (
        <strong key={i} style={{ color: "var(--accent)", fontWeight: 600 }}>
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <span key={i}>{part}</span>;
  });
}

interface Rect { top: number; left: number; width: number; height: number }

function getAnchorRect(anchor: string | null): Rect | null {
  if (!anchor || typeof document === "undefined") return null;
  const el = document.querySelector<HTMLElement>(`[data-tour-id="${anchor}"]`);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { top: r.top, left: r.left, width: r.width, height: r.height };
}

interface TourProps {
  onClose?: () => void;
}

export default function Tour({ onClose }: TourProps) {
  const setAuth = useEditorStore((s) => s.setAuth);
  const [idx, setIdx] = useState(0);
  const [rect, setRect] = useState<Rect | null>(null);
  const [mounted, setMounted] = useState(false);
  // Hide the overlay entirely when another modal is open (the demo video uses
  // body.dataset.modalOpen). Without this, our spotlight darkens the modal.
  const [suppressed, setSuppressed] = useState(false);
  const bubbleRef = useRef<HTMLDivElement>(null);

  const step: TourStep = TOUR_STEPS[idx];
  const isLast = idx === TOUR_STEPS.length - 1;

  const dismiss = useCallback(async () => {
    try {
      localStorage.setItem(LS_KEY, "1");
    } catch {
      // SSR or storage-blocked browsers — soldier on.
    }
    onClose?.();
    try {
      const data = await markTourSeen();
      const { user, token } = useEditorStore.getState();
      if (data?.user && user && token) {
        setAuth({ ...user, ...data.user }, token);
      }
    } catch {
      // Already dismissed locally; server eventual consistency is fine.
    }
  }, [onClose, setAuth]);

  const advance = useCallback(() => {
    setIdx((i) => Math.min(i + 1, TOUR_STEPS.length - 1));
  }, []);
  const back = useCallback(() => {
    setIdx((i) => Math.max(i - 1, 0));
  }, []);

  // Initial mount + portal target. Wait one tick so dashboard DOM (and its
  // data-tour-id anchors) are present before we measure.
  useEffect(() => {
    const t = setTimeout(() => setMounted(true), 50);
    return () => clearTimeout(t);
  }, []);

  // Re-measure anchor on step change, resize, and scroll. The dashboard tab bar
  // is sticky, so the bounding rect can change as the user scrolls; keeping the
  // spotlight aligned matters.
  useEffect(() => {
    if (!mounted) return;
    const measure = () => setRect(getAnchorRect(step.anchor));
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    const ro = new ResizeObserver(measure);
    if (step.anchor) {
      const el = document.querySelector<HTMLElement>(`[data-tour-id="${step.anchor}"]`);
      if (el) ro.observe(el);
    }
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
      ro.disconnect();
    };
  }, [mounted, step.anchor, idx]);

  // Watch body.dataset.modalOpen. We don't poll — we install a MutationObserver
  // on body attributes and flip suppressed accordingly. Cheap and reactive.
  useEffect(() => {
    if (typeof document === "undefined") return;
    const update = () => setSuppressed(document.body.dataset.modalOpen === "1");
    update();
    const obs = new MutationObserver(update);
    obs.observe(document.body, { attributes: true, attributeFilter: ["data-modal-open"] });
    return () => obs.disconnect();
  }, []);

  // Keyboard. Esc dismisses, Enter/→ advance, ← back. Listen on window so the
  // bubble doesn't need focus.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (suppressed) return;
      if (e.key === "Escape") { e.preventDefault(); dismiss(); }
      else if (e.key === "Enter" || e.key === "ArrowRight") {
        e.preventDefault();
        if (isLast) dismiss(); else advance();
      } else if (e.key === "ArrowLeft") { e.preventDefault(); back(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [advance, back, dismiss, isLast, suppressed]);

  // Move focus into the bubble for screen readers. Skip on the welcome screen
  // since there's no anchor to highlight first.
  useEffect(() => {
    if (mounted && !suppressed) bubbleRef.current?.focus();
  }, [idx, mounted, suppressed]);

  const bubblePos = useMemo(() => {
    // No anchor → centered welcome card.
    if (!step.anchor || !rect) {
      return {
        top: "50%",
        left: "50%",
        transform: "translate(-50%, -50%)",
      } as React.CSSProperties;
    }
    const placement = step.placement ?? "bottom";
    const gap = 12;
    const bubbleW = 360;
    if (placement === "bottom") {
      const top = rect.top + rect.height + gap;
      const left = Math.max(
        12,
        Math.min(window.innerWidth - bubbleW - 12, rect.left + rect.width / 2 - bubbleW / 2),
      );
      return { top, left } as React.CSSProperties;
    }
    // Other placements aren't used by the current steps; fall back to bottom.
    return {
      top: rect.top + rect.height + gap,
      left: Math.max(12, rect.left),
    } as React.CSSProperties;
  }, [step.anchor, step.placement, rect]);

  if (!mounted || typeof document === "undefined") return null;
  if (suppressed) return null;

  // Spotlight cutout: a fixed-position div sized to the anchor rect, with a huge
  // outset box-shadow that paints the dim everywhere except inside the rect.
  // No anchor → render a single full-screen dim layer.
  const spotlight = step.anchor && rect ? (
    <div
      aria-hidden
      style={{
        position: "fixed",
        top: rect.top - 6,
        left: rect.left - 6,
        width: rect.width + 12,
        height: rect.height + 12,
        borderRadius: 10,
        boxShadow: "0 0 0 9999px rgba(0,0,0,.55)",
        pointerEvents: "none",
        transition: "top .18s, left .18s, width .18s, height .18s",
        zIndex: 9998,
      }}
    />
  ) : (
    <div
      aria-hidden
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,.55)",
        pointerEvents: "none",
        zIndex: 9998,
      }}
    />
  );

  const bubble = (
    <div
      ref={bubbleRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby="tour-title"
      tabIndex={-1}
      style={{
        position: "fixed",
        ...bubblePos,
        width: "min(360px, calc(100vw - 24px))",
        background: "var(--paper)",
        border: "1px solid var(--rule)",
        borderRadius: 12,
        boxShadow: "0 18px 48px rgba(0,0,0,.22)",
        padding: 18,
        zIndex: 9999,
        outline: "none",
      }}
    >
      <button
        type="button"
        onClick={dismiss}
        aria-label="Skip tour"
        style={{
          position: "absolute", top: 8, right: 8,
          background: "transparent", border: "none", cursor: "pointer",
          color: "var(--ink-3)", padding: 4, display: "grid", placeItems: "center",
        }}
      >
        <X size={14} />
      </button>
      <div style={{
        fontSize: 10.5,
        color: "var(--ink-4)",
        fontFamily: "var(--font-mono)",
        letterSpacing: ".08em",
        textTransform: "uppercase",
        marginBottom: 4,
      }}>
        Step {idx + 1} of {TOUR_STEPS.length}
      </div>
      <h3
        id="tour-title"
        style={{
          fontFamily: "var(--font-serif)",
          fontSize: 19,
          fontWeight: 600,
          margin: "0 0 8px",
          color: "var(--ink)",
          letterSpacing: "-0.01em",
        }}
      >
        {step.title}
      </h3>
      <p style={{ fontSize: 13, color: "var(--ink-2)", lineHeight: 1.5, margin: "0 0 14px" }}>
        {renderBody(step.body)}
      </p>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
        <button
          type="button"
          onClick={dismiss}
          style={{
            background: "transparent",
            border: "none",
            cursor: "pointer",
            color: "var(--ink-3)",
            fontSize: 12,
            fontFamily: "var(--font-mono)",
            textTransform: "uppercase",
            letterSpacing: ".06em",
            padding: "6px 4px",
          }}
        >
          Skip
        </button>
        <div style={{ display: "flex", gap: 8 }}>
          {idx > 0 && (
            <button
              type="button"
              onClick={back}
              className="btn ghost sm"
              style={{ fontSize: 12 }}
            >
              Back
            </button>
          )}
          <button
            type="button"
            onClick={() => (isLast ? dismiss() : advance())}
            className="btn accent sm"
            style={{ fontSize: 12, gap: 6 }}
          >
            {isLast ? "Got it" : <>Next <ArrowRight size={12} /></>}
          </button>
        </div>
      </div>
    </div>
  );

  return createPortal(
    <>
      {spotlight}
      {bubble}
    </>,
    document.body,
  );
}
