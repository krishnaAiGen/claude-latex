"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { createPortal } from "react-dom";
import { Sparkles, X, Send, Loader2 } from "lucide-react";
import { askPaperQuestion } from "@/lib/api";
import type { AnswerSource } from "@/lib/types";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";

interface Props {
  projectId: string;
  paperId: string;
  selectedText: string;
  page: number;
  abstract?: string;
  // Viewport coords (the cursor / selection) to float the panel near. When
  // provided the panel is a fixed popover there instead of pinned to the top of
  // the reading column.
  anchor?: { x: number; y: number };
  onClose: () => void;
}

const PANEL_W = 440;

export default function AskWithAIPanel({ projectId, paperId, selectedText, page, abstract, anchor, onClose }: Props) {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [indexing, setIndexing] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const { addResearchChatMessage, appendResearchStreaming, clearResearchStreaming, setResearchProcessing, addResearchToolStep, clearResearchToolSteps, selectedModel, setPendingResponseStartedAt } = useEditorStore();
  // AI ask-about-paper requires the same biller as research chat. Viewers
  // are role-blocked; free / out-of-credit users see the upgrade tooltip.
  const { canUseAI, aiTooltip } = useEntitlements();

  useEffect(() => {
    setTimeout(() => inputRef.current?.focus(), 60);
  }, []);

  const submit = useCallback(async () => {
    if (!question.trim() || busy) return;

    const q = question.trim();
    setQuestion("");
    setBusy(true);

    // Add user message to the existing research chat
    addResearchChatMessage({
      id: crypto.randomUUID(),
      role: "user",
      content: `[p.${page}: "${selectedText.length > 120 ? selectedText.slice(0, 120) + "…" : selectedText}"]\n\n${q}`,
      timestamp: new Date(),
    });

    clearResearchStreaming();
    clearResearchToolSteps();
    setResearchProcessing(true);
    const startedAt = Date.now();
    setPendingResponseStartedAt(startedAt);
    onClose();

    let fullAnswer = "";
    // Passage anchors for the answer's [Sn] markers. Arrives once, after the text
    // stream — resolving them needs the finished answer — so markers are plain text
    // while streaming and become clickable when the message is finalized below.
    let sources: AnswerSource[] | undefined;
    try {
      for await (const event of askPaperQuestion(projectId, paperId, q, selectedText, page, abstract, selectedModel)) {
        if (event.type === "sources") {
          sources = event.sources;
        } else if (event.type === "step") {
          addResearchToolStep({
            label: event.step ?? "Step",
            message: event.message ?? "",
            color: event.color ?? "var(--accent-2)",
          });
        } else if (event.type === "indexing") {
          setIndexing(true);
        } else if (event.type === "text") {
          setIndexing(false);
          fullAnswer += event.text ?? "";
          appendResearchStreaming(event.text ?? "");
        } else if (event.type === "error") {
          fullAnswer = event.text ?? "Something went wrong.";
          break;
        } else if (event.type === "done") {
          break;
        }
      }
    } catch {
      fullAnswer = "Failed to reach the server. Please try again.";
    }

    clearResearchStreaming();
    clearResearchToolSteps();
    setResearchProcessing(false);
    setPendingResponseStartedAt(null);
    addResearchChatMessage({
      id: crypto.randomUUID(),
      role: "assistant",
      content: fullAnswer || "No response received.",
      timestamp: new Date(),
      durationMs: Date.now() - startedAt,
      sources,
      sourcePaperId: sources?.length ? paperId : undefined,
    });

    setBusy(false);
    setIndexing(false);
  }, [question, busy, projectId, paperId, selectedText, page, abstract, selectedModel, addResearchChatMessage, appendResearchStreaming, clearResearchStreaming, setResearchProcessing, setPendingResponseStartedAt, addResearchToolStep, clearResearchToolSteps, onClose]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
    if (e.key === "Escape") onClose();
  }, [submit, onClose]);

  // Floating-popover placement at the cursor (clamped to the viewport) when an
  // anchor is given; otherwise the original top-pinned card.
  const anchored = !!anchor && typeof window !== "undefined";
  const left = anchor ? Math.max(8, Math.min(anchor.x, (typeof window !== "undefined" ? window.innerWidth : 1200) - PANEL_W - 8)) : 0;
  const top = anchor ? Math.max(8, Math.min(anchor.y + 8, (typeof window !== "undefined" ? window.innerHeight : 800) - 240)) : 0;

  const card = (
    <div style={anchored ? {
      position: "fixed", left, top, width: PANEL_W, maxWidth: "calc(100vw - 16px)", zIndex: 99999,
      background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
      boxShadow: "0 12px 32px -8px rgba(26,24,20,0.28), 0 1px 0 rgba(255,255,255,0.5) inset",
    } : {
      position: "absolute", top: 80, left: "50%", transform: "translateX(-50%)",
      width: "min(480px, 90%)", zIndex: 200,
      background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
      boxShadow: "0 12px 32px -8px rgba(26,24,20,0.28), 0 1px 0 rgba(255,255,255,0.5) inset",
    }}>
      {/* Header */}
      <div style={{ padding: "10px 12px 8px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 7 }}>
        <Sparkles size={13} style={{ color: "oklch(65% 0.18 280)", flexShrink: 0 }} />
        <span style={{ fontSize: 11.5, fontWeight: 700, color: "var(--ink)", fontFamily: "var(--font-ui)", flex: 1 }}>Ask with AI</span>
        <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>answer → chat panel</span>
        <button onClick={onClose} className="btn ghost sm icon"><X size={12} /></button>
      </div>

      {/* Quote */}
      <div style={{ padding: "7px 12px", borderBottom: "1px solid var(--rule)" }}>
        <div style={{
          fontSize: 11, color: "var(--ink-3)", fontStyle: "italic", lineHeight: 1.45,
          borderLeft: "2px solid oklch(65% 0.18 280)", paddingLeft: 7,
        }}>
          <span style={{ fontStyle: "normal", fontFamily: "var(--font-mono)", fontSize: 10, color: "oklch(65% 0.18 280)", fontWeight: 600 }}>{page === 0 ? "Abstract" : `p.${page}`} · </span>
          "{selectedText.length > 160 ? selectedText.slice(0, 160) + "…" : selectedText}"
        </div>
      </div>

      {/* Input */}
      <div style={{ padding: "8px 10px", display: "flex", alignItems: "flex-end", gap: 6 }}>
        <textarea
          ref={inputRef}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={canUseAI ? "Ask a question about this passage… (Enter to send)" : aiTooltip}
          disabled={!canUseAI}
          title={!canUseAI ? aiTooltip : undefined}
          rows={2}
          style={{
            flex: 1, background: "transparent", border: "none", outline: "none",
            resize: "none", fontFamily: "var(--font-ui)", fontSize: 12.5,
            color: "var(--ink)", lineHeight: 1.5, minHeight: 38,
          }}
        />
        <button
          onClick={submit}
          disabled={!question.trim() || busy || !canUseAI}
          title={!canUseAI ? aiTooltip : undefined}
          style={{
            appearance: "none", border: "none", borderRadius: 8, padding: "6px 8px",
            background: question.trim() && !busy && canUseAI ? "oklch(65% 0.18 280)" : "var(--rule)",
            color: question.trim() && !busy && canUseAI ? "#fff" : "var(--ink-4)",
            cursor: question.trim() && !busy && canUseAI ? "pointer" : "default",
            display: "flex", alignItems: "center", flexShrink: 0, transition: "background .15s",
          }}
        >
          {busy
            ? <Loader2 size={13} style={{ animation: "spin .8s linear infinite" }} />
            : <Send size={13} />}
          <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
        </button>
      </div>

      {indexing && (
        <div style={{ padding: "0 12px 8px", fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", display: "flex", alignItems: "center", gap: 5 }}>
          <Loader2 size={11} style={{ animation: "spin .8s linear infinite" }} /> Indexing paper sections for the first time…
        </div>
      )}
    </div>
  );

  // Anchored popover: portal to body (escapes the reading column's overflow) with
  // a click-away backdrop. Otherwise render in place (top-pinned).
  if (anchored) {
    return createPortal(
      <>
        <div onMouseDown={onClose} style={{ position: "fixed", inset: 0, zIndex: 99998 }} />
        {card}
      </>,
      document.body,
    );
  }
  return card;
}
