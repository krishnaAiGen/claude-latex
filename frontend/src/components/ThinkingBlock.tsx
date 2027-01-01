"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";

// Coding mode has its own palette; these names only exist inside it.
const LINE = "1px solid var(--c-line-2, var(--rule))";
const DIM = "var(--c-dim, var(--ink-3))";

/** The model's working-out, in a box that never takes over the chat: the last few
 *  lines while it thinks, one line once it's done, and more only when opened. */
export default function ThinkingBlock({ text, live = false, label }: {
  text: string; live?: boolean; label?: string | null;
}) {
  const [open, setOpen] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const shown = open || live;

  // Follow the newest line, unless the box was opened to read.
  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (body && live && !open) body.scrollTop = body.scrollHeight;
  }, [text, live, open]);

  if (!text.trim()) return null;
  return (
    <div style={{ width: "100%", marginBottom: 6, border: LINE, borderRadius: 12, overflow: "hidden", background: "var(--c-elev, var(--bg-2))", color: DIM }}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-1.5 text-xs"
        style={{ color: "inherit", background: "none", border: "none", padding: "7px 11px", cursor: "pointer", textAlign: "left" }}
      >
        <ChevronRight size={12} style={{ flexShrink: 0, transform: open ? "rotate(90deg)" : undefined, transition: "transform .2s var(--ease-out)" }} />
        {live ? "Thinking…" : label || "Thinking"}
      </button>
      <div className={`think-fold ${shown ? "open" : ""}`} inert={!shown}>
        <div>
          <div
            ref={bodyRef}
            className={`whitespace-pre-wrap text-xs ${open ? "overflow-y-auto" : "overflow-hidden"}`}
            style={{ maxHeight: open ? 320 : 88, margin: "0 11px 10px", lineHeight: "18px", overflowWrap: "anywhere", transition: "max-height .22s var(--ease-out)" }}
          >
            {text.trim()}
          </div>
        </div>
      </div>
    </div>
  );
}
