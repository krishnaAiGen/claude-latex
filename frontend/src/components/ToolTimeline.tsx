"use client";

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

export default function ToolTimeline({ entries, isRunning }: Props) {
  if (entries.length === 0 && isRunning) {
    return (
      <div style={{ color: "var(--ink-3)", fontSize: 12, padding: 12, display: "flex", alignItems: "center", gap: 8 }}>
        <span style={{ display: "inline-flex", gap: 3 }}>
          {[0, 1, 2].map(i => (
            <span key={i} className="thinking-dot" style={{ background: "var(--accent-3)", width: 5, height: 5, borderRadius: "50%", animationDelay: `${i * 0.15}s` }} />
          ))}
        </span>
        <span>Initializing tools…</span>
      </div>
    );
  }

  if (entries.length === 0) return null;

  return (
    <div style={{ position: "relative", paddingLeft: 24 }}>
      {/* Vertical timeline line */}
      <div style={{
        position: "absolute", left: 7, top: 8, bottom: 8, width: 2,
        background: "var(--rule)", borderRadius: 1,
      }} />

      {entries.map((e, i) => {
        const isFirst = i === 0;
        const isSubItem = e.isSubItem;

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
            <div style={{
              position: "absolute",
              left: isSubItem ? -40 : -24,
              top: 8,
              width: isSubItem ? 6 : 10,
              height: isSubItem ? 6 : 10,
              borderRadius: "50%",
              background: isFirst ? e.color : isSubItem ? "var(--bg-2)" : e.color,
              border: isSubItem ? `2px solid ${e.color}` : isFirst ? `2px solid ${e.color}` : "none",
              boxShadow: isFirst ? `0 0 0 3px color-mix(in oklab, ${e.color} 15%, transparent)` : "none",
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

      {/* Animated thinking dots at the end when running */}
      {isRunning && (
        <div className="fadein" style={{ position: "relative", paddingTop: 4, paddingBottom: 4 }}>
          <div style={{
            position: "absolute", left: -24, top: 10,
            display: "flex", gap: 2,
          }}>
            {[0, 1, 2].map(i => (
              <span key={i} className="thinking-dot" style={{
                background: "var(--accent)", width: 3, height: 3, borderRadius: "50%",
                animationDelay: `${i * 0.15}s`,
              }} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
