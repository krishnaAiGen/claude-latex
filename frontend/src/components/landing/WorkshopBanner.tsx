"use client";

// Site-wide announcement bar: a slim strip above the nav whose copy slides
// right → left, linking to the workshop registration page.
//
// Data-driven on purpose. It reads the workshop row through the public API, so
// the live seat count is real and closing the workshop (status != "open") makes
// the banner disappear with a DB update rather than a deploy. Anything that
// fails — unknown code, API down — renders nothing; an announcement bar is
// never worth breaking a page over.

import { useEffect, useState } from "react";
import { X } from "lucide-react";

import { getWorkshop, type WorkshopInfo } from "@/lib/api";

/** Which workshop the banner advertises. One line to change per event. */
export const BANNER_WORKSHOP_CODE = "AWS-2026-01";

const dismissKey = (code: string) => `wb_dismissed:${code}`;

function money(symbol: string, minorUnits: number): string {
  const major = minorUnits / 100;
  return `${symbol}${Number.isInteger(major) ? major : major.toFixed(2)}`;
}

export default function WorkshopBanner({ code = BANNER_WORKSHOP_CODE }: { code?: string }) {
  const [workshop, setWorkshop] = useState<WorkshopInfo | null>(null);
  const [dismissed, setDismissed] = useState(true); // assume hidden until localStorage is read

  useEffect(() => {
    let cancelled = false;
    getWorkshop(code)
      .then((w) => {
        if (cancelled) return;
        setWorkshop(w);
        // Read the dismissal here rather than in the effect body: nothing can
        // render before the fetch resolves anyway, and this keeps the effect
        // free of synchronous setState (no cascading render).
        // Keyed by code, so dismissing this one doesn't silence the next workshop.
        try {
          setDismissed(window.localStorage.getItem(dismissKey(code)) === "1");
        } catch {
          setDismissed(false); // private mode / storage disabled — show it
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [code]);

  if (dismissed || !workshop || workshop.status !== "open") return null;

  const solo = workshop.prices.find((p) => p.seats === 1);
  const cheapest = workshop.prices.reduce(
    (min, p) => (p.unit_amount < min.unit_amount ? p : min),
    workshop.prices[0],
  );
  if (!solo || !cheapest) return null;

  const seatsLeft = workshop.early_seats_remaining;
  const isEarly = solo.tier === "early";
  const when = workshop.starts_at
    ? new Date(workshop.starts_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })
    : null;

  const href = `/workshop/${encodeURIComponent(workshop.code)}?src=banner`;
  const label =
    `${workshop.title} — from ${money(workshop.symbol, cheapest.unit_amount)} per person` +
    (isEarly && seatsLeft > 0 ? `, ${seatsLeft} early seats left` : "") +
    ". Register now.";

  // One <Sequence> per track half; the CSS translates the pair by -50% so the
  // second copy arrives exactly where the first started (seamless loop).
  const sequence = (
    <span className="wb-seq" aria-hidden="true">
      <span className="wb-item">
        <span className="wb-live">
          <span className="wb-dot" />
          Live workshop
        </span>
      </span>
      <span className="wb-item">
        <span className="wb-strong">{workshop.title}</span>
      </span>
      {when && (
        <span className="wb-item">
          <span className="wb-sep">·</span> {when}
        </span>
      )}
      <span className="wb-item">
        <span className="wb-sep">·</span>{" "}
        {isEarly ? (
          <>
            <span className="wb-accent">{money(workshop.symbol, solo.unit_amount)}</span> for the
            first {workshop.early_bird_seat_limit}
          </>
        ) : (
          <>
            From <span className="wb-accent">{money(workshop.symbol, cheapest.unit_amount)}</span> per
            person
          </>
        )}
      </span>
      {isEarly && seatsLeft > 0 && (
        <span className="wb-item">
          <span className="wb-sep">·</span> only {seatsLeft} left
        </span>
      )}
      <span className="wb-item">
        <span className="wb-sep">·</span> <span className="wb-cta">Register now →</span>
      </span>
    </span>
  );

  return (
    <div className="wb-bar" role="region" aria-label="Workshop announcement">
      <a className="wb-link" href={href} aria-label={label}>
        {/* The visible copy is duplicated for the marquee, so it's hidden from
            assistive tech and the link carries one clean label instead. */}
        <span className="wb-track">
          {sequence}
          {sequence}
        </span>
      </a>
      <button
        type="button"
        className="wb-close"
        aria-label="Dismiss workshop announcement"
        onClick={() => {
          setDismissed(true);
          try {
            window.localStorage.setItem(dismissKey(code), "1");
          } catch {
            // Not persisting a dismissal is fine — it just returns next visit.
          }
        }}
      >
        <X size={13} aria-hidden />
      </button>
    </div>
  );
}
