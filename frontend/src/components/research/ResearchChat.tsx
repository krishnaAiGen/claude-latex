"use client";

import { useState, useRef, useEffect, useCallback, useMemo } from "react";
import { Send, Square, Sparkles, Plus, MoreHorizontal, Copy, FileText, Check } from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import { useEditorStore } from "@/store/editorStore";
import { useWebSocket } from "@/hooks/useWebSocket";
import ToolTimeline from "@/components/ToolTimeline";
import { fetchResearchChatHistory, saveResearchChatHistory } from "@/lib/api";
import { marked } from "marked";
import type { ChatMessageData } from "@/lib/types";

const SUGGESTIONS = [
  "Find a research gap in the indexed set",
  "Cluster papers by topic",
  "What are the most cited papers?",
  "Propose 3 thesis directions",
  "Draft the introduction",
  "Add a section on privacy",
  "Make a comparison table",
];

import type { ResearchPaperData } from "@/lib/types";

interface Props {
  projectId: string;
  onCitationClick?: (paperId: string) => void;
}

// Pre-process markdown: replace [Author, Year] citation patterns with
// markdown links pointing to matching papers — [text](#paper-id)
function linkCitations(content: string, papers: ResearchPaperData[]): string {
  return content.replace(/\[([^\]]{3,80})\]/g, (match, inner) => {
    const yearMatch = inner.match(/\b(\d{4})\b/);
    if (!yearMatch) return match; // no year → not a citation
    const year = parseInt(yearMatch[1]);
    if (year < 1990 || year > 2030) return match;

    // Extract first "word" as the author surname guess
    const authorPart = inner.split(/[,\s]/)[0].replace(/[^a-zA-Z]/g, "");
    if (authorPart.length < 2) return match;

    const paper = papers.find((p) =>
      p.year === year &&
      p.authors.toLowerCase().includes(authorPart.toLowerCase())
    );
    if (!paper) return match;
    return `[${inner}](#paper-${paper.id})`;
  });
}

function makeMdComponents(onCitationClick?: (id: string) => void) {
  return {
    code: ({ className, children, ...props }: { className?: string; children?: React.ReactNode }) => {
      const isInline = !className;
      if (isInline) return <code style={{ backgroundColor: "var(--bg-3)", color: "var(--accent)", padding: "1px 4px", borderRadius: 3, fontSize: "0.85em", border: "1px solid var(--rule)" }} {...props}>{children}</code>;
      return <code className={className} {...props}>{children}</code>;
    },
    pre: ({ children }: { children?: React.ReactNode }) => (
      <pre style={{ padding: 12, borderRadius: 8, margin: "8px 0", overflowX: "auto", fontSize: 12, fontFamily: "var(--font-mono)", backgroundColor: "var(--bg-3)", border: "1px solid var(--rule)", color: "var(--ink)" }}>{children}</pre>
    ),
    table: ({ children }: { children?: React.ReactNode }) => (
      <div style={{ margin: "12px 0", overflowX: "auto" }}>
        <table style={{ width: "100%", fontSize: 12, borderCollapse: "collapse", border: "1px solid var(--rule)" }}>{children}</table>
      </div>
    ),
    thead: ({ children }: { children?: React.ReactNode }) => <thead style={{ backgroundColor: "var(--bg-3)" }}>{children}</thead>,
    th: ({ children }: { children?: React.ReactNode }) => (
      <th style={{ padding: "6px 10px", textAlign: "left", fontWeight: 600, color: "var(--ink)", borderBottom: "1px solid var(--rule)", borderRight: "1px solid var(--rule)" }}>{children}</th>
    ),
    td: ({ children }: { children?: React.ReactNode }) => (
      <td style={{ padding: "5px 10px", color: "var(--ink)", borderBottom: "1px solid var(--rule)", borderRight: "1px solid var(--rule)" }}>{children}</td>
    ),
    blockquote: ({ children }: { children?: React.ReactNode }) => (
      <blockquote style={{ paddingLeft: 12, margin: "8px 0", borderLeft: "2px solid var(--accent)", color: "var(--ink-3)", fontStyle: "italic" }}>{children}</blockquote>
    ),
    a: ({ href, children }: { href?: string; children?: React.ReactNode }) => {
      if (href?.startsWith("#paper-")) {
        const paperId = href.slice(7);
        return (
          <button
            className="research-cite"
            onClick={() => onCitationClick?.(paperId)}
            title="View paper in collection"
          >
            {children}
          </button>
        );
      }
      return <a href={href} target="_blank" rel="noopener noreferrer" style={{ color: "var(--accent)", textDecoration: "underline" }}>{children}</a>;
    },
  };
}

export default function ResearchChat({ projectId, onCitationClick }: Props) {
  const {
    researchChatMessages, addResearchChatMessage, setResearchChatMessages,
    researchStreaming, clearResearchStreaming,
    isResearchProcessing, setResearchProcessing,
    researchToolSteps, researchPapers,
    researchEditorInstance,
    user,
  } = useEditorStore();

  const mdComponents = useMemo(
    () => makeMdComponents(onCitationClick),
    [onCitationClick]
  );

  const { sendResearchMessage } = useWebSocket();
  const [input, setInput] = useState("");
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const saveTimerRef = useRef<NodeJS.Timeout>(undefined);
  const loadedProjectRef = useRef<string | null>(null);

  // Load history whenever projectId changes — clears old messages first
  useEffect(() => {
    if (loadedProjectRef.current === projectId) return; // already loaded this project
    loadedProjectRef.current = projectId;
    setResearchChatMessages([]); // clear previous project's messages immediately
    fetchResearchChatHistory(projectId).then((r) => {
      if (r.messages.length > 0) {
        setResearchChatMessages(r.messages.map((m) => ({
          id: crypto.randomUUID(),
          role: m.role as "user" | "assistant",
          content: m.content,
          timestamp: new Date(m.timestamp),
        })));
      }
    }).catch(() => {});
  }, [projectId, setResearchChatMessages]);

  // Persist chat history whenever messages change (debounced)
  useEffect(() => {
    // Only save when we're fully loaded for this project and have messages
    if (loadedProjectRef.current !== projectId || researchChatMessages.length === 0) return;
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      saveResearchChatHistory(projectId, researchChatMessages.map((m) => ({
        role: m.role,
        content: m.content,
        timestamp: m.timestamp instanceof Date ? m.timestamp.toISOString() : String(m.timestamp),
      })));
    }, 1000);
    return () => { if (saveTimerRef.current) clearTimeout(saveTimerRef.current); };
  }, [projectId, researchChatMessages]);

  // Auto-scroll
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [researchChatMessages, researchStreaming]);

  // Auto-resize textarea
  useEffect(() => {
    const ta = inputRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 180) + "px";
  }, [input]);

  const handleSend = useCallback(() => {
    const trimmed = input.trim();
    if (!trimmed || isResearchProcessing) return;

    const userMsg: ChatMessageData = {
      id: crypto.randomUUID(),
      role: "user",
      content: trimmed,
      timestamp: new Date(),
    };
    addResearchChatMessage(userMsg);
    setResearchProcessing(true);
    clearResearchStreaming();

    sendResearchMessage(trimmed);
    setInput("");
  }, [input, isResearchProcessing, addResearchChatMessage, setResearchProcessing, clearResearchStreaming, sendResearchMessage]);

  const userInitial = (user?.name || user?.email || "U")[0].toUpperCase();

  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [copiedEditorId, setCopiedEditorId] = useState<string | null>(null);

  const handleCopy = useCallback((id: string, content: string) => {
    navigator.clipboard.writeText(content).then(() => {
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1500);
    }).catch(() => {});
  }, []);

  const handleCopyToEditor = useCallback((id: string, content: string) => {
    if (!researchEditorInstance) return;
    const html = marked(content) as string;
    const end = researchEditorInstance.state.doc.content.size;
    researchEditorInstance.chain().focus().setTextSelection(end).insertContent(html).run();
    setCopiedEditorId(id);
    setTimeout(() => setCopiedEditorId(null), 1500);
  }, [researchEditorInstance]);

  return (
    <div style={{ height: "100%", display: "flex", flexDirection: "column", overflow: "hidden", background: "var(--bg)" }}>
      {/* Header */}
      <div style={{ padding: "10px 12px", borderBottom: "1px solid var(--rule)", display: "flex", flexDirection: "column", gap: 8 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)", display: "flex", alignItems: "center", gap: 6 }}>
            <Sparkles size={13} style={{ color: "var(--accent)" }} />
            Research assistant
          </div>
          <div style={{ display: "flex", gap: 4 }}>
            <button className="btn ghost icon sm" title="New chat"><Plus size={12} /></button>
            <button className="btn ghost icon sm" title="More"><MoreHorizontal size={12} /></button>
          </div>
        </div>
        <div style={{ fontSize: 10.5, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
          Search papers, brainstorm directions, draft sections — all in one conversation.
        </div>
      </div>

      {/* Messages */}
      <div style={{ flex: 1, overflow: "auto", padding: "14px 12px", display: "flex", flexDirection: "column", gap: 14 }}>
        {researchChatMessages.length === 0 && !researchStreaming && !isResearchProcessing && (
          <div style={{ textAlign: "center", padding: "40px 16px", color: "var(--ink-4)" }}>
            <div style={{ fontSize: 28, marginBottom: 8 }}>🔬</div>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6, color: "var(--ink-2)" }}>
              Ask me anything
            </div>
            <div style={{ fontSize: 11, lineHeight: 1.5 }}>
              &quot;Research federated learning in mental health and write a report&quot;
            </div>
          </div>
        )}

        {researchChatMessages.map((msg) => (
          <div
            key={msg.id}
            className="fadein"
            style={{ display: "flex", gap: 8, alignItems: "flex-start", flexDirection: msg.role === "user" ? "row-reverse" : "row" }}
          >
            <div style={{
              width: 24, height: 24, borderRadius: 6, flexShrink: 0, display: "grid", placeItems: "center",
              background: msg.role === "user" ? "var(--ink)" : "linear-gradient(135deg, var(--accent), var(--accent-3))",
              color: "white", fontSize: 11, fontWeight: 700,
            }}>
              {msg.role === "user" ? userInitial : <Sparkles size={12} />}
            </div>
            <div style={{ flex: 1, minWidth: 0, maxWidth: "calc(100% - 36px)", display: "flex", flexDirection: "column", alignItems: msg.role === "user" ? "flex-end" : "flex-start", gap: 6 }}>
              {msg.role === "user" ? (
                <div style={{
                  padding: "8px 12px", borderRadius: "12px 12px 2px 12px",
                  background: "var(--ink)", color: "var(--bg)", fontSize: 13, lineHeight: 1.45, maxWidth: "90%",
                }}>
                  {msg.content}
                </div>
              ) : (
                <>
                  <div style={{ fontSize: 13, lineHeight: 1.5, color: "var(--ink-2)", width: "100%" }} className="research-md">
                    <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeKatex, { strict: "ignore" }]]} components={mdComponents}>{linkCitations(msg.content, researchPapers)}</ReactMarkdown>
                  </div>
                  <div style={{ display: "flex", gap: 4, marginTop: 2 }}>
                    <button
                      onClick={() => handleCopy(msg.id, msg.content)}
                      title="Copy"
                      style={{ appearance: "none", border: "1px solid var(--rule)", borderRadius: 6, background: "var(--paper)", cursor: "pointer", padding: "3px 7px", display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, color: copiedId === msg.id ? "var(--ok)" : "var(--ink-3)", transition: "color .15s" }}
                    >
                      {copiedId === msg.id ? <Check size={11} /> : <Copy size={11} />}
                      {copiedId === msg.id ? "Copied" : "Copy"}
                    </button>
                    <button
                      onClick={() => handleCopyToEditor(msg.id, msg.content)}
                      title="Copy to editor"
                      style={{ appearance: "none", border: "1px solid var(--rule)", borderRadius: 6, background: "var(--paper)", cursor: "pointer", padding: "3px 7px", display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, color: copiedEditorId === msg.id ? "var(--ok)" : "var(--ink-3)", transition: "color .15s" }}
                    >
                      {copiedEditorId === msg.id ? <Check size={11} /> : <FileText size={11} />}
                      {copiedEditorId === msg.id ? "Added" : "Copy to editor"}
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        ))}

        {researchToolSteps.length > 0 && (
          <div className="fadein" style={{ padding: "10px 12px", borderRadius: 10, background: "var(--paper)", border: "1px solid var(--rule)" }}>
            <div style={{ fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)", marginBottom: 6, display: "flex", alignItems: "center", gap: 5 }}>
              🔍 <span>indexing · {researchToolSteps.length} step{researchToolSteps.length !== 1 ? "s" : ""}</span>
            </div>
            <ToolTimeline entries={researchToolSteps} isRunning={isResearchProcessing && !researchStreaming} />
          </div>
        )}

        {researchStreaming && (
          <div className="fadein" style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
            <div style={{ width: 24, height: 24, borderRadius: 6, flexShrink: 0, display: "grid", placeItems: "center", background: "linear-gradient(135deg, var(--accent), var(--accent-3))", color: "white" }}>
              <Sparkles size={12} />
            </div>
            <div style={{ flex: 1, fontSize: 13, lineHeight: 1.5, color: "var(--ink-2)" }} className="research-md">
              <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeKatex, { strict: "ignore" }]]} components={mdComponents}>{researchStreaming}</ReactMarkdown>
            </div>
          </div>
        )}

        {isResearchProcessing && !researchStreaming && researchToolSteps.length === 0 && (
          <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
            <div style={{ width: 24, height: 24, borderRadius: 6, flexShrink: 0, display: "grid", placeItems: "center", background: "linear-gradient(135deg, var(--accent), var(--accent-3))", color: "white" }}>
              <Sparkles size={12} />
            </div>
            <div style={{ padding: "8px 12px", borderRadius: 10, background: "var(--paper)", border: "1px solid var(--rule)", fontSize: 12, color: "var(--ink-3)", display: "flex", alignItems: "center", gap: 8, fontFamily: "var(--font-mono)" }}>
              <span style={{ display: "inline-block", width: 11, height: 11, border: "1.5px solid var(--accent)", borderTopColor: "transparent", borderRadius: "50%", animation: "spin .9s linear infinite" }} />
              researching…
            </div>
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Composer */}
      <div style={{ padding: 10, borderTop: "1px solid var(--rule)", background: "var(--bg-2)" }}>
        {researchChatMessages.length <= 2 && !isResearchProcessing && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 5, marginBottom: 8 }}>
            {SUGGESTIONS.slice(0, 4).map((s) => (
              <button
                key={s}
                className="btn ghost sm"
                style={{ border: "1px solid var(--rule)", fontSize: 11, padding: "4px 9px" }}
                onClick={() => setInput(s)}
              >
                <Sparkles size={10} style={{ color: "var(--accent)" }} /> {s}
              </button>
            ))}
          </div>
        )}

        <div style={{
          background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
          transition: "border-color .15s, box-shadow .15s",
        }}>
          <textarea
            ref={inputRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); handleSend(); } }}
            placeholder="Ask about papers, brainstorm, draft sections…"
            disabled={isResearchProcessing}
            rows={2}
            style={{
              width: "100%", padding: "10px 12px 6px", background: "transparent",
              border: "none", outline: "none", resize: "none",
              fontFamily: "var(--font-ui)", fontSize: 13, color: "var(--ink)",
              minHeight: 50, maxHeight: 180,
            }}
          />
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "4px 8px 8px" }}>
            <div style={{ display: "flex", gap: 2 }}>
              <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>/papername to ask with AI</span>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              {isResearchProcessing ? (
                <button
                  onClick={() => setResearchProcessing(false)}
                  className="btn sm"
                  style={{ background: "var(--err)", color: "white", borderColor: "var(--err)", padding: "5px 10px" }}
                >
                  <Square size={11} fill="white" /> Stop
                </button>
              ) : (
                <button
                  onClick={handleSend}
                  disabled={!input.trim()}
                  className={`btn sm ${input.trim() ? "accent" : ""}`}
                  style={{ padding: "5px 10px" }}
                >
                  <Send size={11} /> Send
                </button>
              )}
            </div>
          </div>
        </div>
      </div>

      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}
