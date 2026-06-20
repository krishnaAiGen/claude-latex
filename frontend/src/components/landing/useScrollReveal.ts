"use client";

import { useEffect, type RefObject } from "react";

/**
 * Scroll-triggered reveal for the landing page.
 *
 * Scans the scroll container once on mount for `[data-reveal]` and
 * `[data-reveal-group]` elements and reveals each (adds `is-visible`) as it
 * scrolls into view, via a single shared IntersectionObserver. A `[data-reveal]`
 * block fades up as one; a `[data-reveal-group]` cascades its `[data-reveal-item]`
 * children. The reveal is one-shot — elements stay visible once shown and don't
 * re-hide on scroll up.
 *
 * The container scrolls internally (height:100vh; overflow-y:auto), NOT the
 * window, so the observer must use it as `root` to fire reliably.
 *
 * Progressive enhancement: the hidden initial state in CSS is scoped under
 * `.reveal-enabled`, which is only added here (client-side). Without JS the page
 * renders fully visible — no SEO/accessibility regression.
 */
export function useScrollReveal(rootRef: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    root.classList.add("reveal-enabled");

    const targets = Array.from(
      root.querySelectorAll<HTMLElement>("[data-reveal], [data-reveal-group]")
    );
    if (targets.length === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        }
      },
      { root, rootMargin: "0px 0px -10% 0px", threshold: 0.05 }
    );

    targets.forEach((el) => observer.observe(el));

    return () => observer.disconnect();
  }, [rootRef]);
}
