"use client";

import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import { User, Sparkles, Code, Copy, Check, ChevronDown, ChevronUp, RotateCcw, Loader2, GitFork } from "lucide-react";
import type { ChatMessageData } from "@/lib/types";
import { preprocessLatex } from "@/lib/preprocessLatex";
import { formatDuration } from "@/lib/formatDuration";
import FeedbackButtons from "./FeedbackButtons";

// Highlight /research[/<proj>[/<paper>]] tokens inline. Used in the plain-text user
// message body so the mention stands out visually without changing the wire format.
const RESEARCH_TOKEN_RE = /\/research\/[A-Za-z0-9][A-Za-z0-9-]*(?:\/[A-Za-z0-9][A-Za-z0-9-]*)?/g;

function renderWithResearchMentions(text: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  RESEARCH_TOKEN_RE.lastIndex = 0;
  while ((match = RESEARCH_TOKEN_RE.exec(text)) !== null) {
    if (match.index > last) out.push(text.slice(last, match.index));
    out.push(
      <span
        key={match.index}
        style={{
          fontFamily: "var(--font-mono)",
          fontSize: "0.92em",
          padding: "0 4px",
          borderRadius: 4,
          background: "color-mix(in oklab, var(--accent) 18%, transparent)",
          color: "var(--accent)",
        }}
      >
        {match[0]}
      </span>,
    );
    last = match.index + match[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** Strip LaTeX document boilerplate, returning only the body content. */
function stripLatexBoilerplate(code: string): string {
  const bodyMatch = code.match(/\\begin\{document\}([\s\S]*?)\\end\{document\}/);
  const body = bodyMatch ? bodyMatch[1] : code;
  return body
    .replace(/\\(maketitle|tableofcontents|listoffigures|listoftables|clearpage|newpage|appendix)\b/g, "")
    .replace(/\\(label|ref|pageref)\{[^}]*\}/g, "")
    .trim();
}

/** Generic code block with language label and a copy button below, matching research-mode style. */
function CodeBlock({ className, children }: { className?: string; children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const code = String(children).replace(/\n$/, "");
  const lang = className?.replace("language-", "") || "";

  const handleCopy = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="my-2">
      <div style={{ borderRadius: "6px 6px 0 0", borderBottom: "none", overflow: "hidden", border: "1px solid var(--rule)" }}>
        {lang && (
          <div style={{ padding: "3px 10px", background: "var(--bg-3)", fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-3)", textTransform: "uppercase", letterSpacing: ".04em", borderBottom: "1px solid var(--rule)" }}>
            {lang}
          </div>
        )}
        <pre style={{ margin: 0, padding: "10px 12px", overflowX: "auto", fontSize: 12, lineHeight: 1.5, fontFamily: "var(--font-mono)", background: "var(--bg-3)", color: "var(--ink)" }}>
          <code>{code}</code>
        </pre>
      </div>
      <div style={{ border: "1px solid var(--rule)", borderTop: "none", borderRadius: "0 0 6px 6px", padding: "4px 8px", background: "var(--bg-2)", display: "flex" }}>
        <button
          onClick={handleCopy}
          style={{ appearance: "none", border: "1px solid var(--rule)", borderRadius: 6, background: "var(--paper)", cursor: "pointer", padding: "3px 7px", display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11, color: copied ? "var(--ok)" : "var(--ink-3)", transition: "color .15s" }}
        >
          {copied ? <Check size={11} /> : <Copy size={11} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
    </div>
  );
}

/** Rendered preview of a LaTeX code block with a "Source" toggle and copy button. */
function LaTeXPreview({ code }: { code: string }) {
  const [showSource, setShowSource] = useState(false);
  const [copied, setCopied] = useState(false);

  const copy = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const readable = preprocessLatex(stripLatexBoilerplate(code));

  return (
    <div className="card my-2" style={{ overflow: "hidden", padding: 0 }}>
      <div
        className="flex items-center justify-between px-3 py-1.5"
        style={{ background: "var(--bg-3)", borderBottom: "1px solid var(--rule)" }}
      >
        <span style={{ fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)" }}>
          LaTeX · {code.split("\n").length} lines
        </span>
        <div className="flex items-center gap-1">
          <button onClick={copy} className="btn ghost icon sm" title="Copy source">
            {copied
              ? <Check size={11} style={{ color: "var(--ok)" }} />
              : <Copy size={11} />}
          </button>
          <button onClick={() => setShowSource(s => !s)} className="btn ghost sm" style={{ fontSize: 11, gap: 4 }}>
            {showSource
              ? <><ChevronUp size={11} /> Preview</>
              : <><ChevronDown size={11} /> Source</>}
          </button>
        </div>
      </div>
      <div style={{ padding: "10px 14px", background: "var(--paper)" }}>
        {showSource ? (
          <pre className="overflow-x-auto text-xs font-mono" style={{ color: "var(--ink)", margin: 0 }}>
            {code}
          </pre>
        ) : (
          <div className="text-sm chat-markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]}>
              {readable}
            </ReactMarkdown>
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * Pre-process content to convert LaTeX environments to KaTeX-compatible format.
 * Converts \begin{equation}...\end{equation} to $$...$$ so remark-math can parse them.
 */

interface Patch { search: string; replace: string; }

// Parse a single unified-diff block into one Patch per hunk. Each hunk becomes
// a before/after pair so the existing DiffCard (with LaTeX preview) can render
// it without modification.
function parseDiffBlock(block: string): Patch[] {
  const patches: Patch[] = [];
  const lines = block.split("\n");
  let i = 0;
  while (i < lines.length) {
    if (!lines[i].startsWith("@@")) {
      i++;
      continue;
    }
    i++;
    const pre: string[] = [];
    const post: string[] = [];
    while (i < lines.length) {
      const l = lines[i];
      if (l.startsWith("@@") || l.startsWith("--- ") || l.startsWith("+++ ")) break;
      if (l.startsWith("+")) post.push(l.substring(1));
      else if (l.startsWith("-")) pre.push(l.substring(1));
      else if (l.startsWith(" ")) {
        pre.push(l.substring(1));
        post.push(l.substring(1));
      }
      // Blank lines (l === "") are skipped — they're either trailing or
      // between-hunk separators that have already been consumed by the @@ check.
      i++;
    }
    // Strip trailing blank context lines that snuck in.
    while (pre.length > 0 && post.length > 0 && pre[pre.length - 1] === "" && post[post.length - 1] === "") {
      pre.pop();
      post.pop();
    }
    if (pre.length || post.length) {
      patches.push({ search: pre.join("\n"), replace: post.join("\n") });
    }
  }
  return patches;
}

// Walk the message body, replace each unified-diff block with placeholder tokens
// that the renderer turns into DiffCard components. Tolerates an optional
// ```diff fence wrapping the block. Old SEARCH/REPLACE-format messages in chat
// history are still rendered via the legacy extractor below for backward compat.
function extractDiffs(content: string): { text: string; patches: Patch[] } {
  const patches: Patch[] = [];
  const lines = content.split("\n");
  const out: string[] = [];

  const isDiffContentLine = (l: string) =>
    l.startsWith("@@") ||
    l.startsWith("+") ||
    l.startsWith("-") ||
    l.startsWith(" ") ||
    l === "";

  let i = 0;
  while (i < lines.length) {
    // Optional ```diff (or bare ```) fence preceding a diff header.
    let fenceConsumed = false;
    let scan = i;
    const fenceLine = lines[scan]?.trim();
    if ((fenceLine === "```diff" || fenceLine === "```") &&
        lines[scan + 1]?.startsWith("--- ") &&
        lines[scan + 2]?.startsWith("+++ ")) {
      fenceConsumed = true;
      scan++;
    }

    if (lines[scan]?.startsWith("--- ") && lines[scan + 1]?.startsWith("+++ ")) {
      const block: string[] = [lines[scan], lines[scan + 1]];
      let j = scan + 2;
      while (j < lines.length) {
        const l = lines[j];
        if (fenceConsumed && l.trim() === "```") { j++; break; }
        if (l.startsWith("--- ") && lines[j + 1]?.startsWith("+++ ")) break;
        if (!isDiffContentLine(l)) break;
        block.push(l);
        j++;
      }
      const blockPatches = parseDiffBlock(block.join("\n"));
      if (blockPatches.length > 0) {
        const startIdx = patches.length;
        patches.push(...blockPatches);
        out.push(
          Array.from({ length: blockPatches.length }, (_, k) => `%%PATCH_${startIdx + k}%%`).join("\n")
        );
        i = j;
        continue;
      }
    }
    out.push(lines[i]);
    i++;
  }

  let text = out.join("\n");

  // Legacy SEARCH/REPLACE format — keeps historical chat messages rendering.
  text = text.replace(
    /<<<SEARCH\n([\s\S]*?)>>>REPLACE\n([\s\S]*?)<<<END/g,
    (_m, search, replace) => {
      patches.push({ search: search.trimEnd(), replace: replace.trimEnd() });
      return `%%PATCH_${patches.length - 1}%%`;
    }
  );

  return { text, patches };
}

// Kept as an alias so existing call sites continue to work.
const extractPatches = extractDiffs;

/** Render LaTeX diff content as real math. Wraps bare math in $$ if no delimiters present. */
function renderDiffContent(text: string) {
  let processed = preprocessLatex(text);
  // If it still has LaTeX commands but no math delimiters, wrap as display math
  if (/\\[a-zA-Z]/.test(processed) && !processed.includes("$") && !processed.includes("$$")) {
    processed = `$$\n${processed.trim()}\n$$`;
  }
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeKatex, { strict: "ignore" }]]}>
      {processed}
    </ReactMarkdown>
  );
}

function DiffCard({ patch }: { patch: Patch }) {
  return (
    <div className="card my-2" style={{ overflow: "hidden", padding: 0 }}>
      <div
        className="px-3 py-1"
        style={{ background: "var(--bg-3)", borderBottom: "1px solid var(--rule)", fontSize: 11, fontFamily: "var(--font-mono)", color: "var(--ink-3)" }}
      >
        edit
      </div>
      <div
        className="px-3 py-2 text-sm overflow-x-auto"
        style={{ background: "color-mix(in oklab, var(--err) 8%, var(--paper))", borderBottom: "1px solid var(--rule)" }}
      >
        <span style={{ fontSize: 10, color: "var(--err)", fontFamily: "var(--font-mono)", userSelect: "none", display: "block", marginBottom: 2 }}>before</span>
        {renderDiffContent(patch.search)}
      </div>
      <div
        className="px-3 py-2 text-sm overflow-x-auto"
        style={{ background: "color-mix(in oklab, var(--ok) 8%, var(--paper))" }}
      >
        <span style={{ fontSize: 10, color: "var(--ok)", fontFamily: "var(--font-mono)", userSelect: "none", display: "block", marginBottom: 2 }}>after</span>
        {renderDiffContent(patch.replace)}
      </div>
    </div>
  );
}

interface ChatMessageProps {
  message: ChatMessageData;
  /** Previous messages in the conversation — used to snapshot context with feedback. */
  priorMessages?: ChatMessageData[];
  /** Model id active when this message was produced. Optional; used for feedback metadata. */
  model?: string | null;
  /** Current project id — attached to feedback rows for admin filtering. */
  projectId?: string | null;
  /** Called when the user clicks the rewind button on an assistant message with a snapshot. */
  onRewind?: (messageId: string) => Promise<void>;
  /** Called when the user picks "Fork from here" — branches a new chat copying
   *  the conversation up to (and including) this message. */
  onFork?: (messageId: string) => void;
}

// Markdown component map for assistant messages — extracted so we don't recompute on each render.
const ASSISTANT_MD_COMPONENTS = {
  h1: ({ children }: { children?: React.ReactNode }) => (
    <h1 className="text-base font-bold mt-3 mb-2 pb-1 border-b" style={{ borderColor: "var(--rule)", color: "var(--ink)" }}>{children}</h1>
  ),
  h2: ({ children }: { children?: React.ReactNode }) => (
    <h2 className="text-sm font-bold mt-3 mb-1.5" style={{ color: "var(--ink)" }}>{children}</h2>
  ),
  h3: ({ children }: { children?: React.ReactNode }) => (
    <h3 className="text-sm font-semibold mt-2 mb-1" style={{ color: "var(--accent)" }}>{children}</h3>
  ),
  p: ({ children }: { children?: React.ReactNode }) => (
    <p className="mb-2 leading-relaxed" style={{ color: "var(--ink)" }}>{children}</p>
  ),
  ul: ({ children }: { children?: React.ReactNode }) => <ul className="list-disc ml-5 mb-2 space-y-0.5">{children}</ul>,
  ol: ({ children }: { children?: React.ReactNode }) => <ol className="list-decimal ml-5 mb-2 space-y-0.5">{children}</ol>,
  li: ({ children }: { children?: React.ReactNode }) => (
    <li className="leading-relaxed" style={{ color: "var(--ink)" }}>{children}</li>
  ),
  strong: ({ children }: { children?: React.ReactNode }) => (
    <strong className="font-semibold" style={{ color: "var(--ink)" }}>{children}</strong>
  ),
  em: ({ children }: { children?: React.ReactNode }) => (
    <em className="italic" style={{ color: "var(--ink-3)" }}>{children}</em>
  ),
  code: ({ className, children, ...props }: React.HTMLAttributes<HTMLElement>) => {
    const isInline = !className;
    const lang = (className as string | undefined)?.replace("language-", "") ?? "";
    if (!isInline && (lang === "latex" || lang === "tex")) {
      return <LaTeXPreview code={String(children).trimEnd()} />;
    }
    if (isInline) {
      return (
        <code className="px-1 py-0.5 rounded text-xs font-mono" style={{ backgroundColor: "var(--bg-3)", color: "var(--accent)", border: "1px solid var(--rule)" }} {...props}>
          {children}
        </code>
      );
    }
    return <CodeBlock className={className as string}>{children}</CodeBlock>;
  },
  pre: ({ children }: { children?: React.ReactNode }) => <>{children}</>,
  blockquote: ({ children }: { children?: React.ReactNode }) => (
    <blockquote className="pl-3 my-2 border-l-2 italic" style={{ borderColor: "var(--accent)", color: "var(--ink-3)" }}>{children}</blockquote>
  ),
  a: ({ href, children }: { href?: string; children?: React.ReactNode }) => (
    <a href={href} target="_blank" rel="noopener noreferrer" className="underline hover:opacity-80" style={{ color: "var(--accent)" }}>{children}</a>
  ),
  hr: () => <hr className="my-3" style={{ borderColor: "var(--rule)" }} />,
  table: ({ children }: { children?: React.ReactNode }) => (
    <div className="my-3 overflow-x-auto">
      <table className="w-full text-xs border-collapse rounded overflow-hidden" style={{ border: "1px solid var(--rule)" }}>{children}</table>
    </div>
  ),
  thead: ({ children }: { children?: React.ReactNode }) => <thead style={{ backgroundColor: "var(--bg-3)" }}>{children}</thead>,
  th: ({ children }: { children?: React.ReactNode }) => (
    <th className="px-3 py-2 text-left font-semibold" style={{ color: "var(--ink)", borderBottom: "1px solid var(--rule)", borderRight: "1px solid var(--rule)" }}>{children}</th>
  ),
  td: ({ children }: { children?: React.ReactNode }) => (
    <td className="px-3 py-1.5" style={{ color: "var(--ink)", borderBottom: "1px solid var(--rule)", borderRight: "1px solid var(--rule)" }}>{children}</td>
  ),
  tr: ({ children }: { children?: React.ReactNode }) => (
    <tr className="hover:bg-[var(--bg-3)]/50 transition-colors">{children}</tr>
  ),
};

export default function ChatMessage({ message, priorMessages, model, projectId, onRewind, onFork }: ChatMessageProps) {
  const isUser = message.role === "user";
  const [copied, setCopied] = useState(false);
  const [isRewinding, setIsRewinding] = useState(false);
  const [forkMenu, setForkMenu] = useState<{ x: number; y: number } | null>(null);

  const handleCopyMessage = () => {
    navigator.clipboard.writeText(message.content).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  const conversationSnapshot = !isUser
    ? [...(priorMessages ?? []).slice(-9), message].map((m) => ({
        role: m.role,
        content: m.content,
      }))
    : [];

  return (
    <div
      className="px-4 py-3 animate-fadeIn"
      onContextMenu={onFork ? (e) => { e.preventDefault(); setForkMenu({ x: e.clientX, y: e.clientY }); } : undefined}
      style={{
        display: "flex",
        gap: 10,
        alignItems: "flex-start",
        flexDirection: isUser ? "row-reverse" : "row",
      }}
    >
      {forkMenu && onFork && (
        <>
          <div onClick={() => setForkMenu(null)} onContextMenu={(e) => { e.preventDefault(); setForkMenu(null); }} style={{ position: "fixed", inset: 0, zIndex: 60 }} />
          <div
            style={{
              position: "fixed", left: forkMenu.x, top: forkMenu.y, zIndex: 61, minWidth: 170,
              background: "var(--bg-1)", border: "1px solid var(--rule)", borderRadius: 8, boxShadow: "0 8px 28px rgba(0,0,0,.22)", overflow: "hidden",
            }}
          >
            <button
              onClick={() => { setForkMenu(null); onFork(message.id); }}
              style={{ display: "flex", alignItems: "center", gap: 8, width: "100%", padding: "9px 12px", border: "none", background: "transparent", cursor: "pointer", fontSize: 13, color: "var(--ink)", textAlign: "left" }}
            >
              <GitFork size={14} /> Fork from here
            </button>
          </div>
        </>
      )}
      {/* Avatar — flips side automatically via flex direction */}
      <div
        className="w-6 h-6 rounded flex items-center justify-center flex-shrink-0 mt-0.5"
        style={{
          background: isUser
            ? "var(--accent)"
            : "conic-gradient(from 210deg, var(--accent), var(--accent-2), var(--accent-3), var(--accent))",
        }}
      >
        {isUser ? <User size={14} color="white" /> : <Sparkles size={14} color="white" />}
      </div>

      {/* Content column */}
      <div
        style={{
          flex: 1,
          minWidth: 0,
          maxWidth: "calc(100% - 36px)",
          display: "flex",
          flexDirection: "column",
          alignItems: isUser ? "flex-end" : "flex-start",
          gap: 4,
        }}
      >
        {/* Selection-context strip — only on user messages, sits above the bubble */}
        {isUser && message.context?.selected_text && (
          <div
            className="text-xs font-mono"
            style={{
              background: "var(--bg-3)",
              border: "1px solid var(--rule)",
              borderRadius: 8,
              padding: 8,
              color: "var(--ink-3)",
              maxWidth: "min(360px, 90%)",
              width: "100%",
            }}
          >
            <div className="flex items-center gap-1 mb-1">
              <Code size={10} />
              <span>
                Selected (lines {message.context.selection_range.start_line}-{message.context.selection_range.end_line})
              </span>
            </div>
            <pre className="whitespace-pre-wrap overflow-x-auto" style={{ margin: 0 }}>
              {message.context.selected_text.slice(0, 300)}
              {message.context.selected_text.length > 300 ? "..." : ""}
            </pre>
          </div>
        )}

        {/* Message body — bubble for user, plain markdown for assistant */}
        {isUser ? (
          <div
            style={{
              padding: "8px 12px",
              borderRadius: "12px 12px 2px 12px",
              background: "var(--ink)",
              color: "var(--bg)",
              fontSize: 13,
              lineHeight: 1.45,
              maxWidth: "90%",
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
            }}
          >
            {renderWithResearchMentions(message.content)}
          </div>
        ) : (
          <div className="text-sm chat-markdown" style={{ width: "100%" }}>
            {(() => {
              const { text, patches } = extractPatches(message.content);
              const parts = text.split(/%%PATCH_(\d+)%%/);
              return parts.map((part, i) => {
                if (i % 2 === 1) {
                  return <DiffCard key={i} patch={patches[Number(part)]} />;
                }
                if (!part.trim()) return null;
                return (
                  <ReactMarkdown key={i} remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeKatex, { strict: "ignore" }]]} components={ASSISTANT_MD_COMPONENTS}>
                    {preprocessLatex(part)}
                  </ReactMarkdown>
                );
              });
            })()}
          </div>
        )}

        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            fontSize: 11,
            color: "var(--ink-3)",
          }}
        >
          <span>{message.timestamp.toLocaleTimeString()}</span>
          {!isUser && typeof message.durationMs === "number" && (
            <span
              title="LLM response time"
              style={{ color: "var(--ink-4)", fontFamily: "var(--font-mono)", fontSize: 10.5 }}
            >
              · {formatDuration(message.durationMs)}
            </span>
          )}
          {!isUser && message.hasSnapshot && onRewind && (
            <button
              disabled={isRewinding}
              onClick={async () => {
                setIsRewinding(true);
                try { await onRewind(message.id); } finally { setIsRewinding(false); }
              }}
              title="Rewind editor to this point"
              style={{
                appearance: "none",
                border: "1px solid var(--rule)",
                borderRadius: 6,
                background: "var(--paper)",
                cursor: isRewinding ? "default" : "pointer",
                padding: "2px 6px",
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
                fontSize: 11,
                color: "var(--accent)",
                transition: "color .15s",
                opacity: isRewinding ? 0.7 : 1,
              }}
            >
              {isRewinding
                ? <><Loader2 size={11} className="animate-spin" />Rewinding…</>
                : <><RotateCcw size={11} />Rewind</>}
            </button>
          )}
          {message.content?.trim() && (
            <button
              onClick={handleCopyMessage}
              title={copied ? "Copied" : "Copy message"}
              style={{
                appearance: "none",
                border: "1px solid var(--rule)",
                borderRadius: 6,
                background: "var(--paper)",
                cursor: "pointer",
                padding: "2px 6px",
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
                fontSize: 11,
                color: copied ? "var(--ok)" : "var(--ink-3)",
                transition: "color .15s",
              }}
            >
              {copied ? <Check size={11} /> : <Copy size={11} />}
              {copied ? "Copied" : "Copy"}
            </button>
          )}
          {onFork && (
            <button
              onClick={() => onFork(message.id)}
              title="Fork a new chat from this point (copies the conversation up to here)"
              style={{
                appearance: "none",
                border: "1px solid var(--rule)",
                borderRadius: 6,
                background: "var(--paper)",
                cursor: "pointer",
                padding: "2px 6px",
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
                fontSize: 11,
                color: "var(--ink-3)",
                transition: "color .15s",
              }}
            >
              <GitFork size={11} />
              Fork
            </button>
          )}
        </div>

        {!isUser && message.content?.trim() && (
          <FeedbackButtons
            messageId={message.id}
            mode="writing"
            model={model ?? null}
            projectId={projectId ?? null}
            conversationSnapshot={conversationSnapshot}
          />
        )}
      </div>
    </div>
  );
}
