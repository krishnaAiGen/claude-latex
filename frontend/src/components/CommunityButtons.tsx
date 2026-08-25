"use client";

// The WhatsApp + Discord join buttons, and the modal that wraps them.
//
// Two exports because the same links are needed in two shapes: inline on a page
// that already has room for them (the workshop confirmation screen), and inside
// a dialog when they're reached from a header button or the first-run prompt.

import { MessageCircle, Users, X } from "lucide-react";

import { COMMUNITY_LINKS } from "@/lib/community";

const ICONS = {
  whatsapp: MessageCircle,
  discord: Users,
} as const;

/** The two join buttons on their own — drop into any page section. */
export function CommunityButtons({ compact = false }: { compact?: boolean }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {COMMUNITY_LINKS.map((link) => {
        const Icon = ICONS[link.id];
        return (
          <a
            key={link.id}
            href={link.href}
            // New tab: these are external apps, and losing an in-progress page
            // (a half-filled registration form) to a group invite is a bad trade.
            target="_blank"
            rel="noopener noreferrer"
            className="community-btn"
          >
            <span className="community-btn-icon"><Icon size={16} aria-hidden /></span>
            <span style={{ minWidth: 0 }}>
              <span className="community-btn-label">{link.label}</span>
              {!compact && <span className="community-btn-blurb">{link.blurb}</span>}
            </span>
            <span className="community-btn-arrow" aria-hidden>→</span>
          </a>
        );
      })}
    </div>
  );
}

/** Dialog version — used by the dashboard header button, the landing hero CTA,
 *  and the one-time prompt shown to a newly registered user. */
export default function CommunityModal({
  onClose,
  title = "Join the community",
  subtitle = "Get updates, ask questions, and meet other researchers using Sagitra.",
}: {
  onClose: () => void;
  title?: string;
  subtitle?: string;
}) {
  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed",
        inset: 0,
        background: "color-mix(in oklab, var(--ink) 45%, transparent)",
        backdropFilter: "blur(4px)",
        zIndex: 100,
        display: "grid",
        placeItems: "center",
        padding: 20,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        style={{
          width: "min(440px, 100%)",
          animation: "rise .28s var(--spring)",
          padding: 0,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            padding: "18px 20px 14px",
            borderBottom: "1px solid var(--rule)",
            display: "flex",
            alignItems: "flex-start",
            justifyContent: "space-between",
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, letterSpacing: "-0.01em", display: "flex", alignItems: "center", gap: 8 }}>
              <Users size={18} style={{ color: "var(--accent)" }} /> {title}
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3 }}>{subtitle}</div>
          </div>
          <button className="btn icon ghost" onClick={onClose} aria-label="Close"><X size={15} /></button>
        </div>

        <div style={{ padding: "16px 20px 20px" }}>
          <CommunityButtons />
          <button
            className="btn ghost sm"
            onClick={onClose}
            style={{ marginTop: 14, width: "100%", fontSize: 12, color: "var(--ink-3)" }}
          >
            Maybe later
          </button>
        </div>
      </div>
    </div>
  );
}
