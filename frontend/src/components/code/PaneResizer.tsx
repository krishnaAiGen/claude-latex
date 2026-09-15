"use client";

/**
 * Drag handles between panes, plus the hook that remembers each pane's size.
 *
 * Sizes persist per-key in localStorage, surfaced through
 * useSyncExternalStore: the server snapshot is the default, and the stored
 * value takes over after hydration — so the server markup and first client
 * render always agree, without a setState-in-effect.
 */
import { useCallback, useRef, useState, useSyncExternalStore } from "react";

/** Live sizes; localStorage is only the cross-session mirror of this map. */
const sizes = new Map<string, number>();

export function usePaneSize(
  key: string,
  fallback: number,
  min: number,
  max: number,
): [number, (n: number) => void] {
  const event = `code-pane:${key}`;

  const subscribe = useCallback((onChange: () => void) => {
    window.addEventListener(event, onChange);
    return () => window.removeEventListener(event, onChange);
  }, [event]);

  const read = useCallback(() => {
    const live = sizes.get(key);
    if (live != null) return live;
    try {
      const stored = Number(window.localStorage.getItem(key));
      if (Number.isFinite(stored) && stored >= min && stored <= max) return stored;
    } catch {
      /* storage may be unavailable (private mode) — the default is fine */
    }
    return fallback;
  }, [key, fallback, min, max]);

  const size = useSyncExternalStore(subscribe, read, () => fallback);

  const set = useCallback((n: number) => {
    const clamped = Math.round(Math.min(max, Math.max(min, n)));
    sizes.set(key, clamped);
    try {
      window.localStorage.setItem(key, String(clamped));
    } catch {
      /* not persisting is not worth surfacing */
    }
    window.dispatchEvent(new Event(event));
  }, [key, min, max, event]);

  return [size, set];
}

interface Props {
  /** "col" bars sit between columns and resize widths; "row" bars resize heights. */
  direction: "col" | "row";
  size: number;
  onSize: (n: number) => void;
  /**
   * Set when the pane being resized is on the far side of the bar (a right
   * column or bottom dock), where dragging toward the bar grows it.
   */
  invert?: boolean;
  /** Double-click restores this size. */
  resetTo?: number;
}

export default function PaneResizer({ direction, size, onSize, invert, resetTo }: Props) {
  const [dragging, setDragging] = useState(false);
  const start = useRef({ pos: 0, size: 0 });

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    start.current = { pos: direction === "col" ? e.clientX : e.clientY, size };
    setDragging(true);
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    const pos = direction === "col" ? e.clientX : e.clientY;
    const delta = pos - start.current.pos;
    onSize(start.current.size + (invert ? -delta : delta));
  };

  const stop = () => setDragging(false);

  return (
    <div
      role="separator"
      aria-orientation={direction === "col" ? "vertical" : "horizontal"}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={stop}
      onPointerCancel={stop}
      onDoubleClick={resetTo != null ? () => onSize(resetTo) : undefined}
      className="c-resizer relative z-20 flex-none select-none"
      style={{
        cursor: direction === "col" ? "col-resize" : "row-resize",
        width: direction === "col" ? 5 : undefined,
        height: direction === "row" ? 5 : undefined,
        margin: direction === "col" ? "0 -2px" : "-2px 0",
        touchAction: "none",
      }}
    >
      {/* The visible line is thinner than the hit area. */}
      <div
        className="c-resizer-line absolute transition-colors duration-100"
        style={{
          inset: direction === "col" ? "0 2px" : "2px 0",
          background: dragging ? "var(--c-acc)" : undefined,
        }}
      />
    </div>
  );
}
