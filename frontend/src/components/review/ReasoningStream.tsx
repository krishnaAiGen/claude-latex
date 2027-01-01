"use client";

import { useRef, useEffect, useState } from "react";

interface Props {
  text: string;
  isRunning: boolean;
  agentColor: string;
}

export default function ReasoningStream({ text, isRunning, agentColor }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);

  // Auto-scroll to bottom while streaming
  useEffect(() => {
    if (isRunning && bottomRef.current) {
      bottomRef.current.scrollIntoView({ block: "end" });
    }
  }, [text, isRunning]);

  if (!text) return null;

  const lines = text.split("\n").filter(l => l.trim());
  const lineCount = lines.length;
  const clipped = !expanded && lineCount > 3;

  return (
    <div
      onClick={() => !isRunning && setExpanded(e => !e)}
      style={{
        marginTop: 8,
        borderRadius: 8,
        border: `1px solid color-mix(in oklab, ${agentColor} 20%, var(--rule))`,
        borderLeft: `3px solid ${agentColor}`,
        background: "color-mix(in oklab, var(--ink) 3%, var(--bg))",
        overflow: "hidden",
        cursor: isRunning ? "default" : "pointer",
        transition: "var(--soft)",
      }}
    >
      {/* Header */}
      <div style={{
        padding: "4px 10px",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        fontSize: 10,
        fontFamily: "var(--font-mono)",
        color: agentColor,
        letterSpacing: ".06em",
        textTransform: "uppercase",
        fontWeight: 700,
      }}>
        <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
          {isRunning && (
            <span style={{
              width: 6, height: 6, borderRadius: "50%",
              background: agentColor,
              animation: "pulse 1.2s ease-in-out infinite",
            }} />
          )}
          reasoning
          {isRunning && (
            <span style={{ fontWeight: 400, opacity: 0.7 }}>streaming…</span>
          )}
        </span>
        {!isRunning && lineCount > 3 && (
          <span style={{ fontWeight: 400, opacity: 0.6, fontSize: 9 }}>
            {expanded ? "click to collapse" : `${lineCount} lines · click to expand`}
          </span>
        )}
      </div>

      {/* Content */}
      <div style={{
        position: "relative",
        maxHeight: expanded ? "none" : 54,
        overflow: "hidden",
      }}>
        {/* Fade gradient when clipped */}
        {clipped && (
          <div style={{
            position: "absolute", top: 0, left: 0, right: 0, height: 20,
            background: "linear-gradient(to bottom, color-mix(in oklab, var(--ink) 3%, var(--bg)), transparent)",
            zIndex: 1, pointerEvents: "none",
          }} />
        )}

        <div style={{
          padding: "2px 10px 6px",
          fontSize: 11,
          fontFamily: "var(--font-mono)",
          color: "var(--ink-3)",
          lineHeight: 1.5,
          whiteSpace: "pre-wrap",
          wordBreak: "break-word",
        }}>
          {text}
          {isRunning && (
            <span style={{
              display: "inline-block",
              width: 6, height: 13,
              background: agentColor,
              marginLeft: 1,
              animation: "blink 0.8s step-end infinite",
              verticalAlign: "text-bottom",
            }} />
          )}
          <div ref={bottomRef} />
        </div>
      </div>
    </div>
  );
}
