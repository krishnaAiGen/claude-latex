"use client";

import { useLayoutEffect, useState, type RefObject, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** A click-away dropdown rendered into document.body via a portal, positioned
 *  just below an anchor element. Using a portal + fixed positioning means it is
 *  never clipped by the `overflow: hidden` resizable panels the chat lives in
 *  (the bug where the "new chat" menu didn't appear). */
export default function AnchoredMenu({
  anchorRef,
  open,
  onClose,
  align = "left",
  width = 220,
  children,
}: {
  anchorRef: RefObject<HTMLElement | null>;
  open: boolean;
  onClose: () => void;
  align?: "left" | "right";
  width?: number;
  children: ReactNode;
}) {
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);

  useLayoutEffect(() => {
    if (!open) return;
    const el = anchorRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const left = align === "right" ? Math.max(8, r.right - width) : Math.min(r.left, window.innerWidth - width - 8);
    setPos({ top: r.bottom + 4, left });
  }, [open, anchorRef, align, width]);

  if (!open || !pos || typeof document === "undefined") return null;

  return createPortal(
    <>
      <div
        onClick={onClose}
        onContextMenu={(e) => { e.preventDefault(); onClose(); }}
        style={{ position: "fixed", inset: 0, zIndex: 4000 }}
      />
      <div
        style={{
          position: "fixed", top: pos.top, left: pos.left, width, zIndex: 4001,
          background: "var(--bg-1)", border: "1px solid var(--rule)", borderRadius: 10,
          boxShadow: "0 8px 28px rgba(0,0,0,.28)", overflow: "hidden", maxHeight: 360, overflowY: "auto",
        }}
      >
        {children}
      </div>
    </>,
    document.body,
  );
}
