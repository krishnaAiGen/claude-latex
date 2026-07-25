"use client";

// Shared building blocks for the chat "Config" popover (reasoning · edit mode ·
// @/​/ inserts). Extracted from ChatInput so both the writing-mode chat and the
// research-mode chat render an identical popover.

export const footerBtnStyle: React.CSSProperties = {
  cursor: "pointer", display: "flex", alignItems: "center", gap: 4, fontSize: 11,
  padding: "3px 8px", borderRadius: 4, border: "1px solid var(--rule)", background: "var(--bg-3)", color: "var(--ink-2)",
};
export const insertBtnStyle: React.CSSProperties = {
  cursor: "pointer", display: "flex", alignItems: "center", gap: 4, fontSize: 11,
  padding: "4px 8px", borderRadius: 4, border: "1px solid var(--rule)", background: "var(--bg-3)", color: "var(--ink-2)",
};

export function ConfigSection({ label, last, children }: { label: string; last?: boolean; children: React.ReactNode }) {
  return (
    <div style={{ padding: "10px 12px", borderBottom: last ? "none" : "1px solid var(--rule)" }}>
      <div style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 7 }}>{label}</div>
      {children}
    </div>
  );
}

// Themed segmented control — the active option gets an accent fill (per the app's
// established selection style), not a bare chip.
export function Segmented({ options, value, onChange }: {
  options: { v: string; label: string; badge?: string; disabled?: boolean }[];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <div style={{ display: "flex", gap: 4, background: "var(--bg-2)", borderRadius: 6, padding: 2 }}>
      {options.map((o) => {
        const active = o.v === value;
        return (
          <button
            key={o.v}
            onClick={() => { if (!o.disabled) onChange(o.v); }}
            disabled={o.disabled}
            title={o.disabled ? "Coming soon" : undefined}
            className={o.disabled ? undefined : "hover:opacity-90"}
            style={{
              flex: 1, cursor: o.disabled ? "not-allowed" : "pointer", fontSize: 11, fontWeight: active ? 600 : 400,
              padding: "4px 6px", borderRadius: 4, border: "none",
              background: active ? "var(--accent)" : "transparent",
              color: active ? "#fff" : "var(--ink-2)",
              opacity: o.disabled ? 0.45 : 1,
              display: "flex", alignItems: "center", justifyContent: "center", gap: 4,
            }}
          >
            {o.label}
            {o.badge && (
              <span style={{ fontSize: 8, textTransform: "uppercase", letterSpacing: ".04em", padding: "1px 3px", borderRadius: 3, background: active ? "rgba(255,255,255,.22)" : "color-mix(in oklab, var(--accent) 16%, transparent)", color: active ? "#fff" : "var(--accent)" }}>{o.badge}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
