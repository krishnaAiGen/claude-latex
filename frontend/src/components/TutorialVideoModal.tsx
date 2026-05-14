"use client";

import { useEffect } from "react";
import { X } from "lucide-react";

// ScholarSK product tutorial — full walkthrough (~35 min) hosted on YouTube.
// Kept as a constant rather than a prop because there's only one canonical tutorial.
const TUTORIAL_YOUTUBE_ID = "dO3pGXBfNn4";

export default function TutorialVideoModal({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    // Tell the first-run tour to hide its spotlight while this modal is open
    // — same convention as DemoVideoModal.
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
      aria-label="ScholarSK tutorial video"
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
        <iframe
          src={`https://www.youtube.com/embed/${TUTORIAL_YOUTUBE_ID}?rel=0&autoplay=1`}
          title="ScholarSK tutorial"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
          allowFullScreen
          style={{ width: "100%", height: "100%", border: 0, display: "block" }}
        />
        <button
          type="button"
          onClick={onClose}
          aria-label="Close tutorial video"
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
