"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { X, ZoomIn, ZoomOut, Maximize2 } from "lucide-react";

const MIN_ZOOM = 0.5;
const MAX_ZOOM = 6;
const STEP = 0.25;

/**
 * Full-screen viewer for a generated figure: zoom and pan.
 *
 * Inline the figure is capped to the chat column, which is fine for reading the
 * answer but too small to inspect a diagram's labels — image models render at
 * 1024×1024 and the text in an architecture diagram is genuinely small. So the
 * inline copy is a thumbnail and this is where you actually look at it.
 *
 * Takes the already-resolved blob URL rather than a path: the caller fetched it
 * through the module cache in ResearchChat, and re-fetching here would both
 * duplicate that logic and pay for the same immutable PNG twice.
 *
 * Follows the conventions of the other modals (TutorialVideoModal et al): Escape
 * to close, body scroll locked, `data-modal-open` so the first-run tour hides its
 * spotlight.
 */
export default function FigureLightbox({
  url,
  caption,
  onClose,
}: {
  url: string;
  caption?: string;
  onClose: () => void;
}) {
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const dragRef = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);
  // Mirrored in state because render reads it (cursor + transition), and reading a
  // ref during render is not safe under concurrent rendering.
  const [dragging, setDragging] = useState(false);

  const reset = useCallback(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  }, []);

  // Zooming toward 1 recentres: panning only means anything while magnified, and
  // leaving a stale offset behind makes the fitted view look mysteriously cropped.
  const applyZoom = useCallback((next: number) => {
    const z = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(next * 100) / 100));
    setZoom(z);
    if (z <= 1) setPan({ x: 0, y: 0 });
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "+" || e.key === "=") applyZoom(zoom + STEP);
      else if (e.key === "-") applyZoom(zoom - STEP);
      else if (e.key === "0") reset();
    };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    document.body.dataset.modalOpen = "1";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      delete document.body.dataset.modalOpen;
    };
  }, [onClose, applyZoom, reset, zoom]);

  const onWheel = useCallback(
    (e: React.WheelEvent) => {
      // Trackpad pinch arrives as a ctrl-wheel event; plain scroll should not
      // hijack into zoom, so only the deliberate gesture counts.
      if (!e.ctrlKey && !e.metaKey) return;
      applyZoom(zoom - e.deltaY * 0.01);
    },
    [applyZoom, zoom],
  );

  const onPointerDown = useCallback(
    (e: React.PointerEvent) => {
      if (zoom <= 1) return; // nothing to pan while fitted
      dragRef.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
      setDragging(true);
      (e.target as Element).setPointerCapture?.(e.pointerId);
    },
    [zoom, pan],
  );

  const onPointerMove = useCallback((e: React.PointerEvent) => {
    const d = dragRef.current;
    if (!d) return;
    setPan({ x: d.panX + (e.clientX - d.x), y: d.panY + (e.clientY - d.y) });
  }, []);

  const endDrag = useCallback(() => {
    dragRef.current = null;
    setDragging(false);
  }, []);

  const btn: React.CSSProperties = {
    display: "grid",
    placeItems: "center",
    width: 32,
    height: 32,
    borderRadius: 8,
    border: "1px solid var(--rule)",
    background: "var(--bg-2)",
    color: "var(--ink)",
    cursor: "pointer",
  };

  return (
    <div
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={caption || "Figure"}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 120,
        background: "rgba(0,0,0,0.85)",
        backdropFilter: "blur(8px)",
        WebkitBackdropFilter: "blur(8px)",
        display: "flex",
        flexDirection: "column",
        animation: "fadeIn .2s var(--ease)",
      }}
    >
      {/* Toolbar — stopPropagation so using the controls doesn't dismiss. */}
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          display: "flex",
          alignItems: "center",
          gap: 8,
          padding: "10px 14px",
          flexShrink: 0,
        }}
      >
        <button onClick={() => applyZoom(zoom - STEP)} style={btn} title="Zoom out (−)" aria-label="Zoom out">
          <ZoomOut size={15} />
        </button>
        <span
          style={{ minWidth: 52, textAlign: "center", fontSize: 12, color: "#fff", fontFamily: "var(--font-mono)" }}
        >
          {Math.round(zoom * 100)}%
        </span>
        <button onClick={() => applyZoom(zoom + STEP)} style={btn} title="Zoom in (+)" aria-label="Zoom in">
          <ZoomIn size={15} />
        </button>
        <button onClick={reset} style={btn} title="Fit to screen (0)" aria-label="Fit to screen">
          <Maximize2 size={15} />
        </button>
        <div style={{ flex: 1 }} />
        <button onClick={onClose} style={btn} title="Close (Esc)" aria-label="Close">
          <X size={15} />
        </button>
      </div>

      <div
        onClick={(e) => e.stopPropagation()}
        onWheel={onWheel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        style={{
          flex: 1,
          minHeight: 0,
          display: "grid",
          placeItems: "center",
          overflow: "hidden",
          cursor: zoom > 1 ? (dragging ? "grabbing" : "grab") : "default",
        }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- blob: URL from an
            authenticated fetch; next/image can't carry the auth header. */}
        <img
          src={url}
          alt={caption || "Figure"}
          draggable={false}
          style={{
            maxWidth: "100%",
            maxHeight: "100%",
            objectFit: "contain",
            transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
            // Only zoom steps animate; dragging must track the cursor exactly.
            transition: dragging ? "none" : "transform .12s var(--ease)",
            userSelect: "none",
          }}
        />
      </div>

      {caption ? (
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            flexShrink: 0,
            padding: "10px 16px 16px",
            textAlign: "center",
            fontSize: 12,
            color: "rgba(255,255,255,0.75)",
          }}
        >
          {caption}
        </div>
      ) : null}
    </div>
  );
}
