"use client";

import { useState } from "react";
import { ChevronRight } from "lucide-react";

/** The model's working-out: closed until someone wants it. */
export default function ThinkingBlock({ text, live = false }: { text: string; live?: boolean }) {
  const [open, setOpen] = useState(false);
  if (!text.trim()) return null;
  return (
    <div style={{ width: "100%", marginBottom: 6 }}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="inline-flex items-center gap-1 text-xs"
        style={{ color: "var(--ink-3)", background: "none", border: "none", padding: 0, cursor: "pointer" }}
      >
        <ChevronRight size={12} style={{ transform: open ? "rotate(90deg)" : undefined, transition: "transform .15s" }} />
        {live ? "Thinking…" : "Thinking"}
      </button>
      {open && (
        <div
          className="mt-1 whitespace-pre-wrap overflow-y-auto text-xs"
          style={{
            maxHeight: 320, padding: "8px 10px", borderRadius: 8, lineHeight: 1.5, wordBreak: "break-word",
            color: "var(--ink-3)", background: "var(--bg-3)", border: "1px solid var(--rule)",
          }}
        >
          {text}
        </div>
      )}
    </div>
  );
}
