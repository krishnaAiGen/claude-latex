"use client";

import { useEffect } from "react";
import { X } from "lucide-react";

const VIDEO_SRC = "https://claude--latex.s3.us-east-1.amazonaws.com/marketing/scholarsk-demo.mp4";
const POSTER_SRC = ""; // swap to a poster URL later if you upload one

// Served only to pages on sagitra.com / localhost:3000: the bucket policy on
// claude--latex/marketing/* checks the Referer, so a direct open returns 403.
export default function DemoVideoModal({
  onClose,
  src = VIDEO_SRC,
}: {
  onClose: () => void;
  src?: string;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    // Signal "modal open" so the first-run tour suppresses its spotlight while
    // this video is on screen (otherwise the spotlight would dim the video too).
    document.body.dataset.modalOpen = "1";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
      delete document.body.dataset.modalOpen;
    };
  }, [onClose]);

  return (
    <div
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="Sagitra product demo video"
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 100,
        background: "rgba(0,0,0,0.85)",
        backdropFilter: "blur(8px)",
        WebkitBackdropFilter: "blur(8px)",
        display: "grid",
        placeItems: "center",
        padding: 24,
        animation: "fadeIn .2s var(--ease)",
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="rise"
        style={{
          position: "relative",
          width: "min(1040px, 100%)",
          aspectRatio: "16 / 9",
          borderRadius: 14,
          background: "#000",
          overflow: "hidden",
          boxShadow: "0 30px 80px rgba(0,0,0,0.5)",
        }}
      >
        <video
          src={src}
          poster={POSTER_SRC || undefined}
          controls
          autoPlay
          muted
          playsInline
          preload="metadata"
          style={{ width: "100%", height: "100%", display: "block" }}
        />
        <button
          type="button"
          onClick={onClose}
          aria-label="Close demo video"
          style={{
            position: "absolute",
            top: 12,
            right: 12,
            width: 36,
            height: 36,
            borderRadius: 999,
            background: "rgba(0,0,0,0.5)",
            border: "1px solid rgba(255,255,255,0.15)",
            color: "#fff",
            display: "grid",
            placeItems: "center",
            cursor: "pointer",
            transition: "background .15s ease",
          }}
          onMouseEnter={(e) => { e.currentTarget.style.background = "rgba(0,0,0,0.75)"; }}
          onMouseLeave={(e) => { e.currentTarget.style.background = "rgba(0,0,0,0.5)"; }}
        >
          <X size={18} />
        </button>
      </div>
    </div>
  );
}
