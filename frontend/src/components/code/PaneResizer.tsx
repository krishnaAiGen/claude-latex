"use client";

/**
 * Resizable panes: the boxes, and the handles between them.
 *
 * Each box reads its own size, so dragging re-renders that box and nothing
 * else. Holding the sizes in the workspace re-rendered the editor, tree and
 * whole conversation on every pointer move.
 *
 * Sizes persist in localStorage, surfaced through useSyncExternalStore: the
 * server snapshot is the default and the stored value takes over after
 * hydration, so the two renders always agree.
 */
import { type ReactNode, useRef, useState, useSyncExternalStore } from "react";

const PANES = {
  explorer: { key: "code.pane.explorer", size: 240, min: 170, max: 440 },
  agent: { key: "code.pane.agent", size: 431, min: 300, max: 680 },
  bottom: { key: "code.pane.bottom", size: 240, min: 110, max: 520 },
} as const;
export type PaneName = keyof typeof PANES;

/** Live sizes; localStorage only carries them to the next visit. */
const sizes = new Map<PaneName, number>();
const listeners = new Set<() => void>();
const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };

function readSize(name: PaneName): number {
  const { key, size, min, max } = PANES[name];
  let value = sizes.get(name);
  if (value === undefined) {
    value = size;
    try {
      const stored = Number(window.localStorage.getItem(key));
      if (stored >= min && stored <= max) value = stored;
    } catch {
      /* storage may be unavailable (private mode): the default is fine */
    }
    sizes.set(name, value);
  }
  return value;
}

function setSize(name: PaneName, next: number) {
  const { min, max } = PANES[name];
  sizes.set(name, Math.round(Math.min(max, Math.max(min, next))));
  listeners.forEach((fn) => fn());
}

function saveSize(name: PaneName) {
  try {
    window.localStorage.setItem(PANES[name].key, String(readSize(name)));
  } catch {
    /* not persisting is not worth surfacing */
  }
}

/** A box as wide (or, for the bottom dock, as tall) as its pane. */
export function Pane({
  name, collapsed, className = "", children,
}: { name: PaneName; collapsed?: number; className?: string; children: ReactNode }) {
  const size = useSyncExternalStore(subscribe, () => readSize(name), () => PANES[name].size);
  const value = collapsed ?? size;
  return (
    <div
      className={`flex-none ${className}`}
      style={name === "bottom" ? { height: value } : { width: value }}
    >
      {children}
    </div>
  );
}

interface Props {
  pane: PaneName;
  /** Set when the pane is after the handle (the agent, the bottom dock), where
      dragging towards the handle grows it. */
  invert?: boolean;
}

export default function PaneResizer({ pane, invert }: Props) {
  const column = pane !== "bottom";
  const [dragging, setDragging] = useState(false);
  const start = useRef({ pos: 0, size: 0 });

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    start.current = { pos: column ? e.clientX : e.clientY, size: readSize(pane) };
    setDragging(true);
  };

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    const delta = (column ? e.clientX : e.clientY) - start.current.pos;
    setSize(pane, start.current.size + (invert ? -delta : delta));
  };

  const stop = () => { setDragging(false); saveSize(pane); };

  return (
    <div
      role="separator"
      aria-orientation={column ? "vertical" : "horizontal"}
      title="Drag to resize, double-click to reset"
      data-dragging={dragging}
      data-row={!column}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={stop}
      onPointerCancel={stop}
      onDoubleClick={() => { setSize(pane, PANES[pane].size); saveSize(pane); }}
      className="c-resizer relative z-20 flex-none select-none"
      style={{
        cursor: column ? "col-resize" : "row-resize",
        width: column ? 8 : undefined,
        height: column ? undefined : 8,
        touchAction: "none",
      }}
    >
      {/* The visible line is thinner than the area that can be grabbed. */}
      <div
        className="c-resizer-line absolute"
        style={column ? { inset: "12px 3px" } : undefined}
      />
    </div>
  );
}
