"use client";

import { useEffect, useRef } from "react";

export default function KatexLine({
  expr,
  prose,
}: {
  expr: string;
  prose?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (prose || !ref.current) return;
    const render = async () => {
      try {
        const katex = (await import("katex")).default;
        if (ref.current) {
          katex.render(expr, ref.current, { throwOnError: false, displayMode: true });
        }
      } catch {
        if (ref.current) ref.current.textContent = expr;
      }
    };
    render();
  }, [expr, prose]);

  if (prose) {
    return (
      <div
        style={{
          fontFamily: "var(--font-serif)",
          fontSize: 18,
          lineHeight: 1.45,
          color: "var(--ink)",
        }}
      >
        {expr}
      </div>
    );
  }

  return <div ref={ref} style={{ fontSize: 18 }} />;
}
