"use client";

/**
 * Live-vs-building status tag. The landing page ships a workspace that exists
 * today alongside an autonomous loop that does not, so every section header and
 * feature card carries one of these to keep the split unambiguous.
 */
export default function StatusPill({
  state,
  style,
}: {
  state: "live" | "build";
  style?: React.CSSProperties;
}) {
  return (
    <span className={`status-pill ${state}`} style={style}>
      <span className="sp-dot" />
      {state === "live" ? "Live" : "In build"}
    </span>
  );
}
