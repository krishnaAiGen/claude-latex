"use client";

import { Asterisk } from "lucide-react";

export interface TimelineEntry {
  label: string;
  message: string;
  color: string;
  isSubItem?: boolean;
}

interface Props {
  entries: TimelineEntry[];
  isRunning?: boolean;
}

/* Calm "alive" indicator — keeps moving even when no new events arrive, so the
   stream never looks dead during long gaps between review steps. A small
   twinkling asterisk + a halo dot that breathes outward and inward + the
   "Scholaring…" label with a soft shimmer sweep (no flicker). */
export function ScholarStatus({ inline = false }: { inline?: boolean }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 7, padding: inline ? 0 : "4px 0" }}>
      <span
        className="scholar-pulse-dot"
        style={{
          width: 7, height: 7, borderRadius: "50%", flexShrink: 0,
          background: "var(--accent)", color: "var(--accent)", display: "inline-block",
        }}
      />
      <Asterisk
        size={13}
        strokeWidth={2.5}
        className="scholar-twinkle"
        style={{ color: "var(--accent)", flexShrink: 0 }}
      />
      <span
        className="scholar-shimmer"
        style={{ fontSize: 12, fontFamily: "var(--font-mono)", letterSpacing: ".04em" }}
      >
        Scholaring…
      </span>
    </div>
  );
}

export default function ToolTimeline({ entries, isRunning }: Props) {
  if (entries.length === 0 && isRunning) {
    return (
      <div style={{ padding: 12 }}>
        <ScholarStatus inline />
      </div>
    );
  }

  if (entries.length === 0) return null;

  return (
    <div style={{ position: "relative", paddingLeft: 24 }}>
      {/* Vertical timeline line — centered with the 10px dots (dot center at x=5, line at left:4 width:2 → center at x=5) */}
      <div style={{
        position: "absolute", left: 4, top: 8, bottom: 8, width: 2,
        background: "var(--rule)", borderRadius: 1,
      }} />

      {entries.map((e, i) => {
        const isFirst = i === 0;
        const isSubItem = e.isSubItem;
        const isCurrent = isRunning && i === entries.length - 1 && !isSubItem;

        return (
          <div
            key={i}
            className="fadein"
            style={{
              position: "relative",
              paddingBottom: i < entries.length - 1 ? 4 : 0,
              paddingTop: 4,
              marginLeft: isSubItem ? 16 : 0,
            }}
          >
            {/* Timeline dot */}
            <div
              className={isCurrent ? "timeline-current-dot" : ""}
              style={{
                position: "absolute",
                left: isSubItem ? -40 : -24,
                top: 8,
                width: isSubItem ? 6 : 10,
                height: isSubItem ? 6 : 10,
                borderRadius: "50%",
                background: isFirst ? e.color : isSubItem ? "var(--bg-2)" : e.color,
                border: isSubItem ? `2px solid ${e.color}` : isFirst ? `2px solid ${e.color}` : "none",
                boxShadow: isFirst && !isCurrent ? `0 0 0 3px color-mix(in oklab, ${e.color} 15%, transparent)` : undefined,
                color: e.color, // drives currentColor in the pulse keyframe
                zIndex: 1,
              }} />

            {/* Content */}
            <div style={{
              display: "flex", alignItems: "flex-start", gap: 8,
              padding: isSubItem ? "2px 0" : "4px 0",
            }}>
              {!isSubItem && (
                <span style={{
                  fontSize: 9, fontWeight: 700, letterSpacing: ".05em", textTransform: "uppercase",
                  color: e.color, fontFamily: "var(--font-mono)",
                  padding: "1px 5px", background: `color-mix(in oklab, ${e.color} 8%, transparent)`,
                  borderRadius: 3, flexShrink: 0, marginTop: 1,
                }}>
                  {e.label}
                </span>
              )}
              <span style={{
                fontSize: isSubItem ? 11.5 : 12.5,
                color: isSubItem ? "var(--ink-3)" : "var(--ink-2)",
                lineHeight: 1.4,
                fontFamily: isSubItem ? "var(--font-mono)" : "inherit",
              }}>
                {isSubItem ? e.message.trim() : e.message}
              </span>
            </div>
          </div>
        );
      })}

      {/* Live "Scholaring…" step pinned to the bottom of the timeline while the
          background task runs — its halo dot sits on the timeline line so the
          stream keeps breathing even during long idle gaps between events. */}
      {isRunning && (
        <div className="fadein" style={{ position: "relative", paddingTop: 6 }}>
          <span
            className="scholar-pulse-dot"
            style={{
              position: "absolute", left: -24, top: 11,
              width: 10, height: 10, borderRadius: "50%",
              background: "var(--accent)", color: "var(--accent)", zIndex: 1,
            }}
          />
          <div style={{ display: "flex", alignItems: "center", gap: 7, padding: "4px 0" }}>
            <Asterisk
              size={13}
              strokeWidth={2.5}
              className="scholar-twinkle"
              style={{ color: "var(--accent)", flexShrink: 0 }}
            />
            <span
              className="scholar-shimmer"
              style={{ fontSize: 12, fontFamily: "var(--font-mono)", letterSpacing: ".04em" }}
            >
              Scholaring…
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
