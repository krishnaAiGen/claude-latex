"use client";

import { useState, useRef, useMemo, useCallback, useEffect, memo, type ComponentProps } from "react";
import { Send, Plus, Clock, Square, Copy, FileCode, Sparkles, Paperclip, FileText, Image as ImageIcon, Loader2, X } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { useEditorStore } from "@/store/editorStore";
import { useReviewChat } from "@/hooks/useReviewChat";
import { REVIEW_AGENTS, PAPER_SECTIONS } from "@/lib/reviewConstants";
import { preprocessLatex } from "@/lib/preprocessLatex";
import { useThrottledValue } from "@/hooks/useThrottledValue";
import FeedbackButtons from "@/components/FeedbackButtons";
import VoiceInputButton from "@/components/chat/VoiceInputButton";
import { uploadChatAttachment, MAX_CHAT_ATTACHMENTS } from "@/lib/api";
import type { ChatAttachment } from "@/lib/types";

interface ChatMsg {
  id: number;
  /** Stable UUID from the store, preserved through the display-mapping. Undefined for the welcome message. */
  messageId?: string;
  who: "me" | "ai";
  body: string;
  contextChips?: { label: string; sub: string }[];
  actions?: { label: string; primary?: boolean }[];
}

interface MentionState {
  kind: "F" | "B" | "S";
  query: string;
  pos: number;
}

// Parse @F1, @B12, @section mentions into styled chips
function MentionChip({ id, label, color }: { id: string; label: string; color: string }) {
  return (
    <span
      title={label}
      style={{
        display: "inline-flex", alignItems: "baseline", padding: "1px 6px", margin: "0 1px",
        fontFamily: "var(--font-mono)", fontSize: 11.5, fontWeight: 600,
        background: `color-mix(in oklab, ${color} 12%, transparent)`,
        color, borderRadius: 6, verticalAlign: "baseline",
        border: `1px solid color-mix(in oklab, ${color} 25%, transparent)`,
        whiteSpace: "nowrap", cursor: "pointer",
      }}
    >
      @{id}
    </span>
  );
}

/** Custom code block renderer with Copy + Insert buttons for LaTeX */
function CodeBlock({ className, children }: { className?: string; children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const code = String(children).replace(/\n$/, "");
  const lang = className?.replace("language-", "") || "";
  const isLatex = lang === "latex" || lang === "tex";

  const handleCopy = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const [showInsertMsg, setShowInsertMsg] = useState(false);
  const handleInsert = () => {
    setShowInsertMsg(true);
    setTimeout(() => setShowInsertMsg(false), 3000);
  };

  return (
    <div style={{ position: "relative", margin: "0.6em 0" }}>
      <div style={{
        display: "flex", alignItems: "center", justifyContent: "space-between",
        padding: "4px 10px", fontSize: 10, fontFamily: "var(--font-mono)",
        color: "var(--ink-4)", background: "color-mix(in oklab, var(--ink) 8%, var(--bg-2))",
        borderRadius: "10px 10px 0 0", border: "1px solid var(--rule)", borderBottom: "none",
        letterSpacing: ".04em", textTransform: "uppercase",
      }}>
        <span>{lang || "code"}</span>
        <div style={{ display: "flex", gap: 4 }}>
          <button onClick={handleCopy} className="btn ghost sm" style={{ padding: "2px 6px", fontSize: 10, gap: 3 }}>
            <Copy size={10} /> {copied ? "Copied!" : "Copy"}
          </button>
          {isLatex && (
            <button onClick={handleInsert} className="btn ghost sm" style={{ padding: "2px 6px", fontSize: 10, gap: 3, color: "var(--accent-3)" }}>
              <FileCode size={10} /> Insert into editor
            </button>
          )}
        </div>
      </div>
      <pre style={{
        margin: 0, padding: "10px 12px",
        borderRadius: "0 0 10px 10px",
        background: "color-mix(in oklab, var(--ink) 5%, var(--bg-2))",
        border: "1px solid var(--rule)", borderTop: "none",
        overflowX: "auto",
      }}>
        <code style={{ fontSize: 12, lineHeight: 1.5, fontFamily: "var(--font-mono)", color: "var(--ink-2)" }}>
          {code}
        </code>
      </pre>
      {showInsertMsg && (
        <div className="fadein" style={{ padding: "4px 10px", fontSize: 11, color: "var(--accent-2)", fontFamily: "var(--font-mono)", background: "color-mix(in oklab, var(--accent-2) 6%, transparent)", borderRadius: "0 0 10px 10px" }}>
          Coming soon — for now, use the Copy button and paste into your editor.
        </div>
      )}
    </div>
  );
}

const mdComponents = {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  code({ className, children, ...props }: any) {
    const isBlock = className || (typeof children === "string" && children.includes("\n"));
    if (isBlock) {
      return <CodeBlock className={className}>{children}</CodeBlock>;
    }
    return <code {...props}>{children}</code>;
  },
};

// Live streaming bubble, re-parsed only when its THROTTLED content changes
// (~10x/sec) rather than per token — avoids the O(n²) re-parse of the whole
// growing string that froze the tab. preprocessLatex matches the finalized render.
const ReviewStreamingMarkdown = memo(function ReviewStreamingMarkdown({
  content,
  components,
}: {
  content: string;
  components: ComponentProps<typeof ReactMarkdown>["components"];
}) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} components={components}>
      {preprocessLatex(content)}
    </ReactMarkdown>
  );
});

function ReviewChatMessage({ m, findings, benchmarks, feedbackContext }: {
  m: ChatMsg;
  findings: { id: string; title: string; agent: string }[];
  benchmarks: { id: string; title: string }[];
  feedbackContext?: {
    model: string | null;
    projectId: string | null;
    snapshot: { role: "user" | "assistant"; content: string }[];
  };
}) {
  const parts = (m.body || "").split(/(@F\d+|@B\d+|@(?:abstract|introduction|related|method|experiments|ablations|conclusion))/gi).filter(Boolean);
  return (
    <div
      className="fadein"
      style={{
        padding: "14px", borderBottom: "1px solid var(--rule)",
        background: m.who === "me" ? "color-mix(in oklab, var(--accent-3) 4%, var(--bg))" : "var(--bg)",
      }}
    >
      <div style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
        <div style={{
          width: 22, height: 22, borderRadius: 8, flexShrink: 0,
          display: "grid", placeItems: "center", color: "white", fontSize: 11, fontWeight: 700,
          background: m.who === "me"
            ? "var(--ink)"
            : "conic-gradient(from 200deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))",
        }}>
          {m.who === "me" ? "Y" : <Sparkles size={12} />}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase", marginBottom: 5 }}>
            {m.who === "me" ? "you" : "review assistant"}
          </div>
          {m.contextChips && (
            <div style={{ display: "flex", gap: 6, marginBottom: 8, flexWrap: "wrap" }}>
              {m.contextChips.map((c, i) => (
                <span key={i} style={{
                  fontSize: 11, padding: "3px 8px", borderRadius: 6,
                  background: "color-mix(in oklab, var(--accent-3) 10%, transparent)",
                  color: "var(--accent-3)", fontFamily: "var(--font-mono)",
                  border: "1px solid color-mix(in oklab, var(--accent-3) 30%, transparent)",
                }}>
                  {c.label} <span style={{ color: "var(--ink-4)" }}>· {c.sub}</span>
                </span>
              ))}
            </div>
          )}
          <div className="chat-markdown" style={{ fontSize: 13.5, color: "var(--ink-2)", lineHeight: 1.6 }}>
            {m.who === "ai" ? (
              <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} components={mdComponents}>
                {preprocessLatex(m.body)}
              </ReactMarkdown>
            ) : (
              parts.map((p, i) => {
                if (/^@F\d+$/i.test(p)) {
                  const f = findings.find(x => x.id.toLowerCase() === p.slice(1).toLowerCase());
                  if (f) {
                    const agent = REVIEW_AGENTS.find(a => a.id === f.agent);
                    return <MentionChip key={i} id={f.id} label={f.title} color={agent?.color ?? "var(--ink-3)"} />;
                  }
                }
                if (/^@B\d+$/i.test(p)) {
                  const b = benchmarks.find(x => x.id.toLowerCase() === p.slice(1).toLowerCase());
                  if (b) return <MentionChip key={i} id={b.id} label={b.title} color="var(--accent-3)" />;
                }
                if (/^@(abstract|introduction|related|method|experiments|ablations|conclusion)$/i.test(p)) {
                  const s = PAPER_SECTIONS.find(x => x.id === p.slice(1).toLowerCase());
                  if (s) return <MentionChip key={i} id={p.slice(1)} label={s.label} color="var(--ink-3)" />;
                }
                return <span key={i}>{p}</span>;
              })
            )}
          </div>
          {m.actions && (
            <div style={{ display: "flex", gap: 6, marginTop: 10, flexWrap: "wrap" }}>
              {m.actions.map((a, i) => (
                <button
                  key={i}
                  className="btn sm"
                  style={{
                    background: a.primary ? "var(--accent-3)" : "transparent",
                    color: a.primary ? "white" : "var(--ink-2)",
                    borderColor: a.primary ? "var(--accent-3)" : "var(--rule)",
                  }}
                >
                  {a.label}
                </button>
              ))}
            </div>
          )}
          {m.who === "ai" && m.messageId && feedbackContext && m.body?.trim() && (
            <FeedbackButtons
              messageId={m.messageId}
              mode="review"
              model={feedbackContext.model}
              projectId={feedbackContext.projectId}
              conversationSnapshot={feedbackContext.snapshot}
            />
          )}
        </div>
      </div>
    </div>
  );
}


const QUICK_ASKS = [
  "Why is @F1 critical?",
  "What should I fix first?",
  "Draft rebuttal for @F4",
];
const BENCHMARK_ASK = "Which 3 benchmarks are closest to my approach?";

export default function ReviewChat() {
  const {
    reviewFindings,
    reviewBenchmarkPapers,
    selectedModel,
    currentProjectId,
  } = useEditorStore();
  const { messages: chatMessages, streamingContent, isProcessing, sendMessage: sendReviewMessage, stopStreaming } = useReviewChat();
  // Throttle live streaming text to ~10x/sec for markdown re-parse (see ReviewStreamingMarkdown).
  const throttledStreaming = useThrottledValue(streamingContent, 100);
  const [panelWidth, setPanelWidth] = useState(380);
  const resizingRef = useRef(false);

  const [input, setInput] = useState("");
  // Per-message file uploads — pre-send chips only, cleared on send (parity
  // with writing/research chat).
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [mention, setMention] = useState<MentionState | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // Build display messages from review chat state
  const messages: ChatMsg[] = useMemo(() => {
    const welcome: ChatMsg = {
      id: 0, who: "ai",
      body: reviewBenchmarkPapers.length > 0
        ? "I have full context on your review — findings, benchmark papers, and your draft. Ask about a finding, a benchmark paper, or a paper section.\n\nTip: Use **@F1** to reference a finding, **@B3** to reference a benchmark paper, or **@section** to reference a paper section."
        : "I have full context on your review and your draft. Ask about a finding, a reviewer's report, or a paper section.\n\nTip: Use **@F1** to reference a finding, or **@section** to reference a paper section.",
      contextChips: [{ label: "Review assistant", sub: `${reviewFindings.length || 0} findings · ${reviewBenchmarkPapers.length || 0} benchmarks` }],
    };
    const mapped: ChatMsg[] = chatMessages.map((m, i) => ({
      id: i + 1,
      messageId: m.id,
      who: (m.role === "user" ? "me" : "ai") as "me" | "ai",
      body: m.content,
    }));
    return [welcome, ...mapped];
  }, [chatMessages, reviewFindings.length, reviewBenchmarkPapers.length]);

  const isAgentProcessing = isProcessing;

  // Auto-scroll on new messages or streaming
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streamingContent]);

  const mentionOptions = useMemo(() => {
    if (!mention) return [];
    const q = mention.query.toLowerCase();
    if (mention.kind === "F") return reviewFindings.filter(f => f.id.toLowerCase().includes(q) || f.title.toLowerCase().includes(q)).slice(0, 6);
    if (mention.kind === "B") return reviewBenchmarkPapers.filter(p => p.id.toLowerCase().includes(q) || p.title.toLowerCase().includes(q)).slice(0, 6);
    if (mention.kind === "S") return PAPER_SECTIONS.filter(s => s.id.includes(q) || s.label.toLowerCase().includes(q)).slice(0, 6);
    return [];
  }, [mention, reviewFindings, reviewBenchmarkPapers]);

  const onInputChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const v = e.target.value;
    setInput(v);
    const cursor = e.target.selectionStart ?? v.length;
    const upto = v.slice(0, cursor);
    const m = upto.match(/(?:^|\s)@(F|B|section)([a-zA-Z0-9_]*)$/i);
    if (m) {
      const k = m[1].toUpperCase();
      setMention({ kind: k === "SECTION" ? "S" : (k as "F" | "B"), query: m[2], pos: cursor });
    } else {
      setMention(null);
    }
  }, []);

  const insertMention = useCallback((opt: { id: string }) => {
    if (!inputRef.current) return;
    const cursor = inputRef.current.selectionStart ?? input.length;
    const before = input.slice(0, cursor);
    const after = input.slice(cursor);
    const replaced = before.replace(/@(F|B|section)([a-zA-Z0-9_]*)$/i, `@${opt.id}`);
    setInput(replaced + " " + after);
    setMention(null);
    setTimeout(() => inputRef.current?.focus(), 0);
  }, [input]);

  // Same capped, sequential multi-file upload as writing chat's paperclip —
  // one bad file never aborts the rest; chips appear as each upload lands.
  const handleFileUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    const pid = useEditorStore.getState().currentProjectId;
    if (!files.length || !pid) return;
    setUploadErrors([]);
    const room = Math.max(0, MAX_CHAT_ATTACHMENTS - attachments.length);
    const toUpload = files.slice(0, room);
    const errors: string[] = files.slice(room).map(
      (f) => `${f.name}: limit of ${MAX_CHAT_ATTACHMENTS} files per message`,
    );
    setUploading(true);
    try {
      for (const file of toUpload) {
        try {
          const result = await uploadChatAttachment(pid, file);
          setAttachments((prev) => [...prev, result]);
        } catch (err) {
          console.error("Failed to upload attachment:", err);
          errors.push(`${file.name}: ${err instanceof Error ? err.message : "upload failed"}`);
        }
      }
    } finally {
      setUploading(false);
      setUploadErrors(errors);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }, [attachments.length]);

  const removeAttachment = useCallback((id: string) => {
    setAttachments((prev) => prev.filter((a) => a.attachment_id !== id));
  }, []);

  const send = useCallback(() => {
    if (!input.trim() || isAgentProcessing || uploading) return;
    sendReviewMessage(input, attachments.length ? attachments : undefined);
    setInput("");
    setAttachments([]);
    setUploadErrors([]);
    setMention(null);
  }, [input, isAgentProcessing, uploading, attachments, sendReviewMessage]);

  return (
    <aside style={{ display: "flex", flexDirection: "row", minWidth: 0, background: "var(--bg)", height: "100%", width: panelWidth }}>
      {/* Resize handle (left edge) */}
      <div
        className="panel-handle"
        onMouseDown={e => {
          e.preventDefault();
          resizingRef.current = true;
          const startX = e.clientX;
          const startW = panelWidth;
          const onMove = (ev: MouseEvent) => {
            const diff = startX - ev.clientX;
            setPanelWidth(Math.max(280, Math.min(700, startW + diff)));
          };
          const onUp = () => {
            resizingRef.current = false;
            document.removeEventListener("mousemove", onMove);
            document.removeEventListener("mouseup", onUp);
          };
          document.addEventListener("mousemove", onMove);
          document.addEventListener("mouseup", onUp);
        }}
      />
      <div className="panel-card" style={{ display: "flex", flexDirection: "column", flex: 1, minWidth: 0 }}>
      {/* Header */}
      <div style={{ padding: "10px 12px 8px", borderBottom: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <div>
          <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>Review assistant</div>
          <div style={{ fontSize: 11, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginTop: 1 }}>
            {isAgentProcessing ? "thinking…" : reviewBenchmarkPapers.length > 0 ? "knows your review + benchmarks" : "knows your review"}
          </div>
        </div>
        <div style={{ display: "flex", gap: 4 }}>
          <button className="btn ghost icon sm" title="New chat"><Plus size={14} /></button>
          <button className="btn ghost icon sm" title="History"><Clock size={14} /></button>
        </div>
      </div>

      {/* Context strip */}
      <div style={{
        padding: "8px 12px", borderBottom: "1px solid var(--rule)", background: "var(--bg-2)",
        display: "flex", alignItems: "center", gap: 8, fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)",
      }}>
        <span style={{ width: 7, height: 7, borderRadius: "50%", background: "var(--accent-3)", boxShadow: "0 0 0 3px color-mix(in oklab, var(--accent-3) 20%, transparent)", flexShrink: 0 }} />
        <span>
          context: <b style={{ color: "var(--ink-2)" }}>your draft</b> ·{" "}
          <b style={{ color: "var(--ink-2)" }}>{reviewFindings.length} findings</b> ·{" "}
          <b style={{ color: "var(--ink-2)" }}>{reviewBenchmarkPapers.length} benchmarks</b>
        </span>
      </div>

      {/* Messages */}
      <div style={{ flex: 1, overflow: "auto", padding: "8px 0" }}>
        {messages.map((m, i) => (
          <ReviewChatMessage
            key={m.id}
            m={m}
            findings={reviewFindings}
            benchmarks={reviewBenchmarkPapers}
            feedbackContext={m.who === "ai" && m.messageId ? {
              model: selectedModel,
              projectId: currentProjectId,
              snapshot: messages
                .slice(Math.max(0, i - 8), i + 1)
                .filter(x => x.body?.trim())
                .map(x => ({ role: (x.who === "me" ? "user" : "assistant") as "user" | "assistant", content: x.body })),
            } : undefined}
          />
        ))}
        {isAgentProcessing && (
          <div className="fadein" style={{ padding: "12px 14px", borderBottom: "1px solid var(--rule)" }}>
            <div style={{ display: "flex", gap: 10, alignItems: "flex-start" }}>
              <div style={{ width: 22, height: 22, borderRadius: 8, background: "conic-gradient(from 200deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))", flexShrink: 0, display: "grid", placeItems: "center", color: "white" }}>
                <Sparkles size={12} />
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                {streamingContent ? (
                  <div className="chat-markdown" style={{ fontSize: 13.5, color: "var(--ink-2)", lineHeight: 1.6 }}>
                    {/* Live markdown re-parsed only ~10x/sec (throttledStreaming) so
                        formatting renders as it types without the per-token O(n²)
                        re-parse that froze the tab. */}
                    <ReviewStreamingMarkdown content={throttledStreaming} components={mdComponents} />
                    <span style={{ display: "inline-block", width: 6, height: 14, background: "var(--accent-3)", marginLeft: 1, animation: "blink 0.8s step-end infinite", verticalAlign: "text-bottom" }} />
                  </div>
                ) : (
                  <div style={{ display: "flex", alignItems: "center", gap: 6, color: "var(--ink-3)", fontSize: 13 }}>
                    {[0, 1, 2].map(i => (
                      <span key={i} className="thinking-dot" style={{ animationDelay: `${i * 0.15}s` }} />
                    ))}
                    <span style={{ marginLeft: 6 }}>searching review context…</span>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
        <div ref={endRef} />
      </div>

      {/* Quick asks */}
      {messages.length < 3 && !isAgentProcessing && (
        <div style={{ padding: "8px 12px", borderTop: "1px solid var(--rule)", display: "flex", flexDirection: "column", gap: 4 }}>
          <div style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)", letterSpacing: ".06em", textTransform: "uppercase" }}>try asking</div>
          {[...QUICK_ASKS, ...(reviewBenchmarkPapers.length > 0 ? [BENCHMARK_ASK] : [])].map((q, i) => (
            <button
              key={i}
              onClick={() => setInput(q)}
              className="btn ghost sm"
              style={{ justifyContent: "flex-start", textAlign: "left", fontSize: 12, padding: "5px 8px", gap: 6 }}
            >
              <span style={{ color: "var(--ink-4)" }}>›</span>
              <span>
                {q.split(/(@[A-Za-z0-9]+)/).map((p, j) =>
                  p.startsWith("@")
                    ? <span key={j} style={{ color: "var(--accent-3)", fontWeight: 600, fontFamily: "var(--font-mono)", fontSize: 11.5 }}>{p}</span>
                    : <span key={j}>{p}</span>
                )}
              </span>
            </button>
          ))}
        </div>
      )}

      {/* Input area */}
      <div style={{ padding: 12, borderTop: "1px solid var(--rule)", background: "var(--bg-2)", position: "relative" }}>
        {/* Mention autocomplete */}
        {mention && mentionOptions.length > 0 && (
          <div className="fadein" style={{
            position: "absolute", left: 12, right: 12, bottom: "calc(100% - 2px)",
            background: "var(--bg)", border: "1px solid var(--rule)", borderRadius: 10,
            boxShadow: "0 8px 24px rgba(0,0,0,.08)", padding: 4,
            maxHeight: 260, overflow: "auto", zIndex: 10,
          }}>
            <div style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)", padding: "4px 8px", letterSpacing: ".06em", textTransform: "uppercase" }}>
              {mention.kind === "F" ? "Findings" : mention.kind === "B" ? "Benchmark papers" : "Paper sections"}
            </div>
            {mentionOptions.map((opt: any) => {
              const color = mention.kind === "F"
                ? (REVIEW_AGENTS.find(x => x.id === opt.agent)?.color ?? "var(--ink-3)")
                : mention.kind === "B" ? "var(--accent-3)" : "var(--ink-3)";
              const label = mention.kind === "S" ? opt.label : opt.title;
              return (
                <button
                  key={opt.id}
                  onClick={() => insertMention(opt)}
                  style={{ width: "100%", padding: "6px 8px", borderRadius: 7, border: "none", background: "transparent", cursor: "pointer", display: "flex", alignItems: "center", gap: 8, textAlign: "left" }}
                  onMouseEnter={e => { e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 4%, transparent)"; }}
                  onMouseLeave={e => { e.currentTarget.style.background = "transparent"; }}
                >
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 11, color, fontWeight: 700, minWidth: mention.kind === "S" ? 80 : 28 }}>
                    {mention.kind === "S" ? `@${opt.id}` : opt.id}
                  </span>
                  <span style={{ fontSize: 12.5, color: "var(--ink)", flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {label}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* Attachment previews — pre-send only */}
        {attachments.length > 0 && (
          <div style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
            {attachments.map((a) => (
              <div
                key={a.attachment_id}
                className="flex items-center gap-1.5 px-2 py-1 rounded text-xs border"
                style={{
                  backgroundColor: "var(--bg-3)",
                  borderColor: a.file_type === "pdf" ? "var(--accent-3)" : "var(--accent-2)",
                  color: "var(--ink-2)",
                }}
              >
                {a.file_type === "pdf" ? <FileText size={11} style={{ color: "var(--accent-3)" }} /> : <ImageIcon size={11} style={{ color: "var(--accent-2)" }} />}
                <span style={{ maxWidth: 120, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={a.filename}>
                  {a.filename}
                </span>
                <button onClick={() => removeAttachment(a.attachment_id)} className="hover:opacity-80">
                  <X size={10} style={{ color: "var(--ink-3)" }} />
                </button>
              </div>
            ))}
          </div>
        )}
        {uploading && (
          <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 6, fontSize: 11, color: "var(--ink-3)" }}>
            <Loader2 size={12} className="animate-spin" /> Uploading attachment…
          </div>
        )}
        {uploadErrors.length > 0 && (
          <div style={{ display: "flex", alignItems: "flex-start", gap: 6, marginBottom: 6, fontSize: 11, color: "var(--err)" }}>
            <span style={{ flex: 1 }}>Couldn&apos;t attach: {uploadErrors.join("; ")}</span>
            <button onClick={() => setUploadErrors([])} className="hover:opacity-80" aria-label="Dismiss upload errors">
              <X size={10} style={{ color: "var(--ink-3)" }} />
            </button>
          </div>
        )}
        <div style={{ position: "relative" }}>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp"
            multiple
            onChange={handleFileUpload}
            style={{ display: "none" }}
          />
          <textarea
            ref={inputRef}
            value={input}
            onChange={onInputChange}
            onKeyDown={e => {
              if (mention && mentionOptions.length && e.key === "Tab") {
                e.preventDefault();
                insertMention(mentionOptions[0] as any);
                return;
              }
              if (e.key === "Escape" && mention) { e.preventDefault(); setMention(null); return; }
              if (e.key === "Enter" && !e.shiftKey && !mention) { e.preventDefault(); send(); }
            }}
            placeholder={isAgentProcessing ? "thinking…" : "Ask about the review. Use @F, @B, @section."}
            rows={2}
            className="textarea"
            style={{ fontFamily: "var(--font-ui)", paddingRight: 48, fontSize: 13 }}
          />
          <button
            onClick={send}
            disabled={!input.trim() || isAgentProcessing}
            className="btn accent icon"
            style={{
              position: "absolute", right: 8, bottom: 8,
              background: "var(--accent-3)", borderColor: "var(--accent-3)",
              opacity: (!input.trim() || isAgentProcessing) ? 0.4 : 1,
            }}
          >
            <Send size={13} />
          </button>
          {isAgentProcessing && (
            <button
              onClick={stopStreaming}
              className="btn ghost icon"
              title="Stop generating"
              style={{
                position: "absolute", right: 40, bottom: 8,
                color: "var(--err)",
              }}
            >
              <Square size={13} />
            </button>
          )}
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 8, fontSize: 11, color: "var(--ink-4)" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <VoiceInputButton
              inputRef={inputRef}
              value={input}
              onChange={setInput}
              disabled={isAgentProcessing}
            />
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading || isAgentProcessing || attachments.length >= MAX_CHAT_ATTACHMENTS}
              title={attachments.length >= MAX_CHAT_ATTACHMENTS ? `Up to ${MAX_CHAT_ATTACHMENTS} files per message` : "Attach PDFs or images"}
              style={{
                appearance: "none", background: "none", border: "none", cursor: "pointer",
                padding: 2, display: "flex", color: "var(--ink-3)",
                opacity: uploading || attachments.length >= MAX_CHAT_ATTACHMENTS ? 0.5 : 1,
              }}
              className="hover:opacity-80"
            >
              <Paperclip size={13} style={{ color: "var(--accent-3)" }} />
            </button>
            <span>
              Mentions:{" "}
              <span className="kbd">@F</span>{" "}
              <span className="kbd">@B</span>{" "}
              <span className="kbd">@section</span>
            </span>
          </div>
          <span style={{ fontFamily: "var(--font-mono)" }}>
            {isAgentProcessing
              ? <button onClick={stopStreaming} style={{ color: "var(--err)", background: "none", border: "none", cursor: "pointer", fontSize: 11, fontFamily: "var(--font-mono)" }}>■ Stop</button>
              : `${input.length}/4000`
            }
          </span>
        </div>
      </div>
      </div>{/* end inner column */}
    </aside>
  );
}
