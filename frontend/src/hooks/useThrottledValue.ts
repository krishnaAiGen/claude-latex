"use client";

import { useState, useRef, useEffect } from "react";

/**
 * Returns `value`, but updated at most once per `ms` (leading + trailing edge).
 *
 * Used to throttle live-markdown re-parsing during streaming. Tokens flow into the
 * store at up to ~60fps (the rAF typewriter pacer), but ReactMarkdown re-parses the
 * ENTIRE growing string on every change — O(n) per parse, so per-token parsing is
 * O(n²) and froze the tab on long answers. Throttling the value the markdown reads
 * to ~10x/sec caps that cost while still showing formatting as it types.
 */
export function useThrottledValue<T>(value: T, ms: number): T {
  const [throttled, setThrottled] = useState(value);
  const lastRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const now = Date.now();
    const elapsed = now - lastRef.current;
    const commit = () => {
      lastRef.current = Date.now();
      setThrottled(value);
    };
    if (elapsed >= ms) {
      commit(); // leading edge — first change applies immediately
    } else {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(commit, ms - elapsed); // trailing edge
    }
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [value, ms]);

  return throttled;
}
