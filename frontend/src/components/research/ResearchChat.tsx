"use client";

import { useState, useRef, useEffect, useCallback, useMemo, memo, type ComponentProps } from "react";
import { Send, Square, Sparkles, MoreHorizontal, Copy, FileText, Check, Telescope, X, SlidersHorizontal, Database, Paperclip, Image as ImageIcon, Loader2 } from "lucide-react";
import ReactMarkdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import { useWebSocketContext } from "@/components/WebSocketProvider";
import { CHAT_SSE } from "@/lib/features";
import {
  useResearchChatStream,
  sendResearchMessageSSE,
  stopResearchSSE,
  answerNowResearchSSE,
  answerFromCollectionSSE,
} from "@/hooks/useChatStream";
import { useThrottledValue } from "@/hooks/useThrottledValue";
import ToolTimeline from "@/components/ToolTimeline";
import FigureLightbox from "@/components/research/FigureLightbox";
import FeedbackButtons from "@/components/FeedbackButtons";
import { fetchResearchChatHistory, saveResearchChatHistory, getSkills, setActiveSkill as setActiveSkillApi, readFileAsBlobUrl, uploadChatAttachment, MAX_CHAT_ATTACHMENTS } from "@/lib/api";
import { formatDuration } from "@/lib/formatDuration";
import { marked } from "marked";
import type { AnswerSource, ChatAttachment, ChatMessageData, CitationRef, Skill } from "@/lib/types";
import { ConfigSection, Segmented, footerBtnStyle, insertBtnStyle } from "@/components/chat/ChatConfigControls";
import VoiceInputButton from "@/components/chat/VoiceInputButton";

// Namespaced slash commands in research chat (parity with writing-mode chat):
//   /papers/<query>  → pick a paper from this collection (inserts a 📄 mention)
//   /skills/<query>  → switch the account-wide active writing skill
//   /                → root palette listing the two commands above
const SKILLS_SLASH_RE = /(?:^|\s)\/skills\/([^\s]*)$/i;
const PAPERS_SLASH_RE = /(?:^|\s)\/papers\/([^\s]*)$/i;
const ROOT_SLASH_RE = /(?:^|\s)\/([a-z]*)$/i;
const ROOT_CMDS: { key: "papers" | "skills"; label: string; desc: string }[] = [
  { key: "papers", label: "/papers/", desc: "Insert a paper from this collection" },
  { key: "skills", label: "/skills/", desc: "Switch the active research skill" },
];

type SlashPicker = { kind: "root" | "papers" | "skills"; query: string };

// Replace $$..$$ and $..$ math delimiters with the math-node HTML wrappers
// that Tiptap's @tiptap/extension-mathematics recognizes via its parseHTML
// rules. Runs BEFORE marked() so the markdown parser sees plain HTML it can
// pass through, and Tiptap's `insertContent(html)` materializes proper math
// nodes instead of dropping the LaTeX as literal `$..$` text.
//
// Block ($$..$$) is replaced first because the inline regex would otherwise
// match the inner content of a block delimiter pair. The currency guard
// (?!\d+\$)…(?!\d) on the inline pattern keeps `$100 to $200` text intact.
function preprocessMathForTiptap(md: string): string {
  const escapeAttr = (s: string) =>
    s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  return md
    // Block math may span multiple lines in chat output, so we allow any
    // non-$ character (including newlines) inside the delimiters.
    .replace(/\$\$([^$]+?)\$\$/g, (_m, latex) =>
      `<div data-type="block-math" data-latex="${escapeAttr(latex.trim())}"></div>`)
    // Inline stays single-line; the (?!\d+\$) / (?!\d) guards keep "$100 to
    // $200" from being mis-parsed as math.
    .replace(/(?<!\$)\$(?!\d+\$)([^$\n]+?)\$(?!\d)/g, (_m, latex) =>
      `<span data-type="inline-math" data-latex="${escapeAttr(latex.trim())}"></span>`);
}

const SUGGESTIONS = [
  "LLM advancements last 2 years major algorithms.",
  "Find me a paper on distributed training of LLMs published in A* conferences only",
  "Make a table with paper name, methodology, result and gap.",
  "Propose 3 thesis directions.",
];

import type { ResearchPaperData } from "@/lib/types";

interface Props {
  projectId: string;
  onCitationClick?: (paperId: string) => void;
  // Set by ReadMode: clicking an [Sn] marker scrolls the open PDF to that passage
  // and highlights it. Absent in the split-pane layout, where no reader is mounted.
  onSourceClick?: (t: { paperId: string | null; page: number; quote: string; exact: boolean }) => void;
}

// A [Sn] marker becomes a self-contained anchor carrying its whole target, because
// the markdown component map is built once and shared by every message — an `a`
// renderer has no way to look up which message it came from. Parens must be escaped
// on top of encodeURIComponent (which leaves them alone): a raw ")" inside a markdown
// link destination closes it early and mangles the rest of the line.
// `#src-<paperId>-<page>-<exact>-<quote>`. The paper id leads because an answer can
// cite passages from several papers, and the click has to know which PDF to open.
// It is omitted (empty segment) for transcripts saved before multi-paper answers,
// which the parser reads back as "whichever paper is already open" — the old behaviour.
/**
 * URL policy for answer markdown.
 *
 * react-markdown's default transform allows only http/https/mailto/xmpp/irc and
 * rewrites everything else to "" — which silently ate every generated figure:
 * `figure:generated/x.png` parses as an unknown protocol, so `src` reached the
 * renderer as an empty string and the image never appeared. `figure:` is our own
 * scheme, resolved client-side into an authenticated blob fetch, so it is allowed
 * through; everything else keeps the default sanitization.
 */
function markdownUrlTransform(url: string): string {
  if (url.startsWith("figure:")) return url;
  return defaultUrlTransform(url);
}

function sourceHref(s: AnswerSource): string {
  const q = encodeURIComponent(s.quote).replace(/\(/g, "%28").replace(/\)/g, "%29");
  return `#src-${s.paper_id ?? ""}-${s.page}-${s.page_exact ? 1 : 0}-${q}`;
}

export function parseSourceHref(
  href: string,
): { paperId: string | null; page: number; quote: string; exact: boolean } | null {
  if (!href.startsWith("#src-")) return null;
  // paperId is [0-9a-f-]* so it can't swallow the page digits that follow.
  const m = href.slice(5).match(/^([0-9a-fA-F-]*)-(\d+)-([01])-(.*)$/);
  if (!m) return null;
  try {
    return {
      paperId: m[1] || null,
      page: parseInt(m[2], 10),
      exact: m[3] === "1",
      quote: decodeURIComponent(m[4]),
    };
  } catch {
    return null;
  }
}

// Pre-process markdown: turn citation markers into links to the exact paper —
// [text](#paper-id) — and "Ask with AI" passage markers into #src- anchors.
//
// Primary path: the backend now hands the model a STABLE [n] number per paper
// and ships a number→paperId map with the message (`citations`). We resolve
// [n] against that map, so a click always lands on the paper the model meant.
//
// Fallback: old messages (saved before this fix) have no map and only
// [Author, Year] text. We still try to link those, but ONLY when exactly one
// paper matches — an ambiguous surname+year (the original bug) stays plain
// text. A missing link is acceptable; a wrong link is the bug we're fixing.
function linkCitations(
  content: string,
  papers: ResearchPaperData[],
  citations?: CitationRef[],
  sources?: AnswerSource[],
): string {
  const numToId = new Map<number, string>();
  if (citations) for (const c of citations) numToId.set(c.n, c.id);
  const validIds = new Set(papers.map((p) => p.id));
  const sourceNums = new Set((sources ?? []).map((s) => s.n));

  // `(?!\()` so we never corrupt a real markdown link [text](url).
  return content.replace(/\[([^\]]{1,80})\](?!\()/g, (match, inner) => {
    const trimmed = inner.trim();

    // 0) "Ask with AI" passage marker [Sn] → jump-to-page-and-highlight. Only when
    // the message shipped an anchor for that number; an unresolved marker stays
    // plain text rather than becoming a link that goes nowhere.
    const srcMatch = trimmed.match(/^S(\d{1,3})$/);
    if (srcMatch) {
      const n = parseInt(srcMatch[1], 10);
      if (!sourceNums.has(n)) return match;
      const src = (sources ?? []).find((s) => s.n === n)!;
      return `[${inner}](${sourceHref(src)})`;
    }

    // 1) Stable numbered citation [n] → resolve via the per-message map.
    const numMatch = trimmed.match(/^(\d{1,4})$/);
    if (numMatch) {
      const id = numToId.get(parseInt(numMatch[1], 10));
      if (id && validIds.has(id)) return `[${inner}](#paper-${id})`;
      return match; // unknown number → plain text, never guess
    }

    // 2) Legacy [Author, Year] fallback — link only on a unique match.
    const yearMatch = trimmed.match(/\b(\d{4})\b/);
    if (!yearMatch) return match;
    const year = parseInt(yearMatch[1], 10);
    if (year < 1990 || year > 2030) return match;
    const authorPart = trimmed.split(/[,\s]/)[0].replace(/[^a-zA-Z]/g, "");
    if (authorPart.length < 2) return match;
    const hits = papers.filter(
      (p) => p.year === year && p.authors.toLowerCase().includes(authorPart.toLowerCase()),
    );
    if (hits.length === 1) return `[${inner}](#paper-${hits[0].id})`;
    return match; // 0 or >1 candidates → no link
  });
}

// Memoized markdown bubble for FINALIZED messages. Without this, every streaming
// token re-renders ResearchChat and re-parses ReactMarkdown + linkCitations for
// EVERY prior message (research answers are long) — O(tokens × messages) → the tab
// freezes. React.memo means a finalized message only re-parses when its own
// content/citations or the paper map actually change, not on each token.
const ResearchMarkdown = memo(function ResearchMarkdown({
  content,
  papers,
  citations,
  sources,
  components,
}: {
  content: string;
  papers: ResearchPaperData[];
  citations?: CitationRef[];
  sources?: AnswerSource[];
  components: ComponentProps<typeof ReactMarkdown>["components"];
}) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm, remarkMath]}
      rehypePlugins={[[rehypeKatex, { strict: "ignore" }]]}
      urlTransform={markdownUrlTransform}
      components={components}
    >
      {linkCitations(content, papers, citations, sources)}
    </ReactMarkdown>
  );
});

// Live streaming bubble, rendered as markdown but re-parsed only when its
// THROTTLED content changes (~10x/sec), not per token. memo means the ~60fps
// store-driven re-renders of ResearchChat don't re-parse it; only a new throttled
// snapshot does. No citation linking mid-stream — the [n]→paper map only arrives
// with the finalized message (the bubble in the list above handles citations).
const StreamingMarkdown = memo(function StreamingMarkdown({
  content,
  components,
}: {
  content: string;
  components: ComponentProps<typeof ReactMarkdown>["components"];
}) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm, remarkMath]}
      rehypePlugins={[[rehypeKatex, { strict: "ignore" }]]}
      urlTransform={markdownUrlTransform}
      components={components}
    >
      {content}
    </ReactMarkdown>
  );
});

// Blob URLs for generated figures, keyed `${projectId}:${path}`.
//
// MODULE-LEVEL on purpose. The component below used to fetch on mount and revoke
// on unmount, which meant every re-parse of the markdown — a new message arriving,
// switching chats and back, a memo miss — refetched the same immutable PNG and
// flashed "Loading illustration…" again. A generated figure never changes once
// written, so it is fetched once per session and reused.
//
// Deliberately never revoked: the URL must outlive any single mount, and the set is
// bounded by how many figures one session generates (a handful). The cap below is a
// backstop against a pathological transcript, not an expected path.
const _figureBlobs = new Map<string, Promise<string>>();
const _FIGURE_CACHE_MAX = 60;

function loadFigureBlob(projectId: string, path: string): Promise<string> {
  const key = `${projectId}:${path}`;
  const hit = _figureBlobs.get(key);
  if (hit) return hit;
  const pending = readFileAsBlobUrl(projectId, path).then((r) => r.url);
  // A failed fetch must not be cached, or one network blip poisons the figure for
  // the rest of the session with no way to retry.
  pending.catch(() => _figureBlobs.delete(key));
  if (_figureBlobs.size >= _FIGURE_CACHE_MAX) {
    const oldest = _figureBlobs.keys().next().value;
    if (oldest) _figureBlobs.delete(oldest);
  }
  _figureBlobs.set(key, pending);
  return pending;
}

/**
 * An AI-generated illustration referenced from answer markdown as
 * `![caption](figure:generated/xyz.png)`.
 *
 * It can't be a plain <img src="/api/...">: the API authenticates on the
 * Authorization header only, and an <img> can't send one. So we fetch the bytes
 * with the auth header and render the object URL — once, through the cache above,
 * so re-renders are instant instead of re-showing a loading placeholder.
 */
function GeneratedFigureImage({
  projectId,
  path,
  alt,
}: {
  projectId: string;
  path: string;
  alt?: string;
}) {
  // One state object stamped with the path it belongs to, rather than a url/failed
  // pair reset at the top of the effect: a synchronous setState in an effect body
  // cascades renders. A stale stamp simply renders as "loading" until the new
  // fetch resolves, so no reset is needed.
  const [loaded, setLoaded] = useState<{ path: string; url: string | null; failed: boolean } | null>(null);
  const [zoomed, setZoomed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadFigureBlob(projectId, path)
      .then((url) => {
        // No revoke on unmount — the URL is shared through the cache and must
        // outlive this mount, which is the whole point.
        if (!cancelled) setLoaded({ path, url, failed: false });
      })
      .catch(() => {
        if (!cancelled) setLoaded({ path, url: null, failed: true });
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, path]);

  const current = loaded?.path === path ? loaded : null;
  const url = current?.url ?? null;
  const failed = !!current?.failed;

  if (failed) {
    return (
      <span style={{ fontSize: 12, fontStyle: "italic", color: "var(--ink-3)" }}>
        [illustration unavailable]
      </span>
    );
  }
  if (!url) {
    return (
      <span style={{ fontSize: 12, color: "var(--ink-3)" }}>Loading illustration…</span>
    );
  }
  return (
    <span style={{ display: "block", margin: "10px 0", textAlign: "center" }}>
      {/* Fills the column's full width; height follows the aspect ratio, however
          tall that makes it. Inline is a thumbnail — the labels in a 1024×1024
          architecture diagram are only legible in the lightbox, so it's clickable. */}
      {/* eslint-disable-next-line @next/next/no-img-element -- blob: URL from an
          authenticated fetch; next/image can't carry the auth header. */}
      <img
        src={url}
        alt={alt || "Illustration"}
        onClick={() => setZoomed(true)}
        style={{
          display: "block",
          width: "100%",
          height: "auto",
          borderRadius: 8,
          border: "1px solid var(--rule)",
          cursor: "zoom-in",
        }}
      />
      {zoomed ? (
        <FigureLightbox url={url} caption={alt} onClose={() => setZoomed(false)} />
      ) : null}
      {alt ? (
        <span style={{ display: "block", marginTop: 4, fontSize: 11, color: "var(--ink-3)" }}>
          {alt}
        </span>
      ) : null}
    </span>
  );
}

function makeMdComponents(
  projectId: string,
  onCitationClick?: (id: string) => void,
  onSourceClick?: (t: { paperId: string | null; page: number; quote: string; exact: boolean }) => void,
) {
  return {
    // `figure:<project-relative path>` is our own scheme for a generated
    // illustration (see GeneratedFigureImage). Anything else is a normal image.
    // `src` is typed `string | Blob` by react-markdown; only the string form can
    // ever carry our scheme.
    img: ({ src, alt }: { src?: string | Blob; alt?: string }) => {
      if (typeof src === "string" && src.startsWith("figure:")) {
        return (
          <GeneratedFigureImage projectId={projectId} path={src.slice(7)} alt={alt} />
        );
      }
      // eslint-disable-next-line @next/next/no-img-element -- arbitrary model output
      return <img src={typeof src === "string" ? src : ""} alt={alt || ""} style={{ maxWidth: "100%" }} />;
    },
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
      const src = href ? parseSourceHref(href) : null;
      if (src) {
        return (
          <button
            className="research-cite"
            onClick={() => onSourceClick?.(src)}
            title={
              src.exact
                ? `Show this passage on p.${src.page}`
                : `Jump to p.${src.page} (approximate — exact passage not located)`
            }
            style={src.exact ? undefined : { opacity: 0.75, borderStyle: "dashed" }}
          >
            {children}
          </button>
        );
      }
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

export default function ResearchChat({ projectId, onCitationClick, onSourceClick }: Props) {
  const {
    researchChatMessages, addResearchChatMessage, setResearchChatMessages,
    researchStreaming, clearResearchStreaming, appendResearchStreaming,
    isResearchProcessing, setResearchProcessing,
    researchToolSteps, clearResearchToolSteps, researchPapers,
    researchEditorInstance,
    user,
    selectedModel,
    setSelectedModel,
    researchDataSource,
    setResearchDataSource,
    researchEffort,
    setResearchEffort,
    lockedPaper,
    setLockedPaper,
    setPendingResponseStartedAt,
    wsConnected,
  } = useEditorStore();

  // The active RESEARCH skill — a separate account-wide pointer from the writing
  // skill (the two agents must not fight over one slot), so it's held here rather
  // than in the store's writing-skill plumbing. Hydrated with the catalog below.
  const [activeResearchSkill, setActiveResearchSkill] = useState<{ id: string; name: string } | null>(null);
  // canUseAI is false for viewers in research mode and for owners whose
  // biller is exhausted / unpaid. We disable the textarea + send button
  // when locked; the backend role gate on `research_chat_message` already
  // rejects WS frames from viewers, but the UX is much better when the
  // chat input itself is greyed out.
  const { canUseAI, aiTooltip } = useEntitlements();

  // Effort tiers pick the research STRATEGY (the backend routes on the model id):
  //   Min              — plain chat: no tools, no search, no collection; one
  //                      streamed answer from model knowledge alone.
  //   Medium (default) — sequential ReAct loop, search over abstracts; deep_read
  //                      available once the chat has an indexed paper.
  //   Max              — deep_read force-bound, so the loop reads INSIDE
  //                      paper PDFs from the first turn.
  // All tiers run on the same model (V4 Flash 0731); only the strategy differs.
  // The tier is sent explicitly (sendResearchMessage → `effort`) rather than being
  // re-derived from the model id.
  const effort = researchEffort;
  const setEffort = useCallback((v: string) => {
    // "high" (LLMCompiler) is retired — it had no tool loop, so it silently lost
    // deep_read and figure generation. Anything unrecognized is Medium.
    const tier = v === "max" ? "max" : v === "min" ? "min"
      : v === "medium" ? "medium" : "auto";
    setResearchEffort(tier);
    // Every tier runs on the cheap default model; Max just binds deep_read.
    setSelectedModel("deepseek/deepseek-v4-flash-0731");
  }, [setSelectedModel, setResearchEffort]);
  // Any non-default setting active → surface a dot on the collapsed Config button
  // so hidden state (High effort / Patent source) stays discoverable.
  const configDirty = researchEffort !== "auto" || researchDataSource !== "papers";
  // What this run collects, for user-facing copy — the backend's streaming status
  // text switches the same way (see _noun in research_agent.py).
  const itemNoun = researchDataSource === "patent" ? "patents" : "papers";

  const mdComponents = useMemo(
    () => makeMdComponents(projectId, onCitationClick, onSourceClick),
    [projectId, onCitationClick, onSourceClick]
  );

  // Throttle the live streaming text to ~10x/sec so the bubble renders markdown
  // as it types without re-parsing the whole growing string per token (the O(n²)
  // that froze the tab). Tokens still flow into the store at the pacer's rate.
  const throttledStreaming = useThrottledValue(researchStreaming, 100);

  // Every research action and every history read/write is scoped to this chat.
  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  // Bumped when a transcript is copied into the chat we're already showing.
  const researchHistoryVersion = useEditorStore((s) => s.researchHistoryVersion);
  // ⊕ opens the New-chat dialog owned by ResearchModeWrapper — signalled through the
  // store because this component is mounted from two places.

  const ws = useWebSocketContext();
  // Hold the research SSE stream open when CHAT_SSE is on (no-op otherwise); the
  // four actions below route to HTTP POSTs in that case, else the WebSocket.
  useResearchChatStream(CHAT_SSE);

  // Per-message file uploads — pre-send chips only, cleared on send (parity
  // with writing chat). Works on every effort tier, min included.
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const sendResearchMessage = useCallback(
    (content: string, model?: string, editorContent?: string, paperIds?: string[], turnAttachments?: ChatAttachment[]) => {
      if (CHAT_SSE) {
        const p = useEditorStore.getState().currentProjectId;
        if (p) sendResearchMessageSSE(p, content, paperIds, activeConversationId, turnAttachments);
      } else {
        ws.sendResearchMessage(content, model, editorContent, paperIds, activeConversationId, turnAttachments);
      }
    },
    [ws, activeConversationId],
  );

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
  const sendStopResearch = useCallback(() => {
    if (CHAT_SSE) {
      const p = useEditorStore.getState().currentProjectId;
      if (p) stopResearchSSE(p, activeConversationId);
    } else {
      ws.sendStopResearch(activeConversationId);
    }
  }, [ws, activeConversationId]);
  const sendAnswerNow = useCallback(() => {
    if (CHAT_SSE) {
      const p = useEditorStore.getState().currentProjectId;
      if (p) answerNowResearchSSE(p, activeConversationId);
    } else {
      ws.sendAnswerNow(activeConversationId);
    }
  }, [ws, activeConversationId]);
  // Pause-card "A": tool-less synthesis from the existing collection.
  const sendAnswerFromCollection = useCallback((model?: string) => {
    if (CHAT_SSE) {
      const p = useEditorStore.getState().currentProjectId;
      if (p) answerFromCollectionSSE(p, model, activeConversationId);
    } else {
      ws.sendAnswerFromCollection(model, activeConversationId);
    }
  }, [ws, activeConversationId]);
  const sendGetResearchStatus = useCallback(() => {
    // Under SSE the stream replays research_status on connect — nothing to send.
    if (!CHAT_SSE) ws.sendGetResearchStatus(activeConversationId);
  }, [ws, activeConversationId]);

  // On mount (and after each reconnect), ask the backend whether a research
  // task is still running for this project. If yes, the WS handler flips
  // isResearchProcessing back to true so the Stop button reappears — the
  // user can then cancel the ghost run instead of being locked out by the
  // research_in_progress guard with no visible affordance.
  useEffect(() => {
    if (!wsConnected) return;
    sendGetResearchStatus();
  }, [wsConnected, sendGetResearchStatus]);

  const handleStop = useCallback(() => {
    // Freeze whatever was in progress (tool steps + partial tokens) into one assistant message
    // so the user keeps full visual context of what happened before stop.
    const state = useEditorStore.getState();
    const partial = state.researchStreaming;
    const steps = state.researchToolSteps;
    const startedAt = state.pendingResponseStartedAt;

    sendStopResearch();
    setResearchProcessing(false);   // gate: any further deltas/tool_status from the backend will be dropped
    setPendingResponseStartedAt(null);
    clearResearchStreaming();
    clearResearchToolSteps();

    const content = partial
      ? partial.trimEnd() + "\n\n*Research stopped.*"
      : "*Research stopped.*";

    addResearchChatMessage({
      id: crypto.randomUUID(),
      role: "assistant",
      content,
      timestamp: new Date(),
      toolSteps: steps.length > 0 ? [...steps] : undefined,
      durationMs: startedAt ? Date.now() - startedAt : undefined,
    });
  }, [sendStopResearch, setResearchProcessing, setPendingResponseStartedAt, clearResearchStreaming, clearResearchToolSteps, addResearchChatMessage]);

  // Answer Now: signal the backend to stop tool-calling and synthesise from the
  // currently-indexed papers. Unlike Stop, we keep isResearchProcessing=true so the
  // synthesis stream continues to render into the same message.
  const handleAnswerNow = useCallback(() => {
    sendAnswerNow();
    // Visual marker so the user knows the transition happened — the next chunks
    // they see will be the synthesis pass, not more ReAct reasoning.
    appendResearchStreaming("\n\n---\n*Answering from current collection…*\n\n");
  }, [sendAnswerNow, appendResearchStreaming]);

  // Pause-card "A) Write the analysis": run a tool-less synthesis over the
  // current collection. Routes through answer_from_collection, which has no
  // search tools bound — so it cannot start searching again.
  const handlePauseAnswer = useCallback(() => {
    setResearchProcessing(true);
    setPendingResponseStartedAt(Date.now());
    sendAnswerFromCollection();
  }, [sendAnswerFromCollection, setResearchProcessing, setPendingResponseStartedAt]);

  // Pause-card "B) Continue searching": resume the normal search-capable loop.
  const handlePauseContinue = useCallback(() => {
    setResearchProcessing(true);
    setPendingResponseStartedAt(Date.now());
    sendResearchMessage("Continue searching for more papers");
  }, [sendResearchMessage, setResearchProcessing, setPendingResponseStartedAt]);
  const [input, setInput] = useState("");
  const [slashPicker, setSlashPicker] = useState<SlashPicker | null>(null);
  const [slashIdx, setSlashIdx] = useState(0);
  // Papers mentioned with /papers/ for THIS turn. A list, not one slot: selecting
  // several scopes the question to exactly those papers and the agent decides which
  // of them to read. `lockedPaper` (the sticky "chatting with" from the reader) is
  // the fallback when nothing is mentioned inline.
  const [activePapers, setActivePapers] = useState<ResearchPaperData[]>([]);
  const [skillList, setSkillList] = useState<Skill[]>([]);
  const [skillNotice, setSkillNotice] = useState<string | null>(null);
  const [configOpen, setConfigOpen] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const saveTimerRef = useRef<NodeJS.Timeout>(undefined);
  // Keyed `${projectId}:${conversationId}` — a project holds many chats.
  const loadedProjectRef = useRef<string | null>(null);
  // What a debounced save would have written. Lets `flushPendingSave` persist the
  // transcript of the chat we're leaving instead of dropping its last message.
  const pendingSaveRef = useRef<{ projectId: string; conversationId: string; payload: Parameters<typeof saveResearchChatHistory>[1] } | null>(null);

  // Write out a pending debounced save immediately. Called when switching chats and on
  // unmount; a no-op when nothing is pending.
  const flushPendingSave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    const pending = pendingSaveRef.current;
    pendingSaveRef.current = null;
    if (!pending) return;
    saveResearchChatHistory(pending.projectId, pending.payload, pending.conversationId);
  }, []);
  const skillsLoaded = useRef(false);
  const configRef = useRef<HTMLDivElement>(null);

  // Load the RESEARCH skill catalog once. Also hydrates the active-skill chip
  // from the account-wide pointer, so it's called on mount (below) rather than
  // only when the user reaches for /skills.
  const ensureSkillsLoaded = useCallback(() => {
    if (skillsLoaded.current) return;
    skillsLoaded.current = true;
    getSkills("research")
      .then((d) => {
        const all = [...d.globals, ...d.user];
        setSkillList(all);
        const active = d.active_research_skill_id
          ? all.find((s) => s.id === d.active_research_skill_id)
          : null;
        setActiveResearchSkill(active ? { id: active.id, name: active.name } : null);
      })
      .catch((err) => { skillsLoaded.current = false; console.warn("getSkills failed:", err); });
  }, []);

  // Hydrate on mount so the chip reflects a selection made earlier
  // (other tab / previous session).
  useEffect(() => { ensureSkillsLoaded(); }, [ensureSkillsLoaded]);

  // Close the Config popover on an outside click.
  useEffect(() => {
    if (!configOpen) return;
    const onDown = (e: MouseEvent) => {
      if (configRef.current && !configRef.current.contains(e.target as Node)) setConfigOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [configOpen]);

  const paperOptions = useMemo(() => {
    if (slashPicker?.kind !== "papers") return [];
    const q = slashPicker.query.toLowerCase();
    return researchPapers.filter((p) =>
      !q || p.title.toLowerCase().includes(q) || p.authors.toLowerCase().includes(q)
    ).slice(0, 7);
  }, [slashPicker, researchPapers]);

  // Skill options matching what the user typed after /skills/. A leading "Off"
  // entry (id "") clears the active skill (mirrors the writing-mode chat).
  const skillOptions = useMemo<Skill[]>(() => {
    if (slashPicker?.kind !== "skills") return [];
    const off: Skill = { id: "", name: "Off — no skill", description: "Clear the active research skill", prompt: "", kind: "user" };
    const q = slashPicker.query.trim().toLowerCase();
    const matched = q
      ? skillList.filter((s) => s.name.toLowerCase().includes(q) || (s.description ?? "").toLowerCase().includes(q))
      : skillList;
    const showOff = !q || "off none clear".includes(q) || !!activeResearchSkill;
    return showOff ? [off, ...matched] : matched;
  }, [slashPicker, skillList, activeResearchSkill]);

  const rootOptions = useMemo(() => {
    if (slashPicker?.kind !== "root") return [];
    const q = slashPicker.query.toLowerCase();
    return ROOT_CMDS.filter((c) => !q || c.key.startsWith(q));
  }, [slashPicker]);

  const insertPaperMention = useCallback((paper: ResearchPaperData) => {
    // Strip the trailing /papers/<query> token and drop in the paper mention.
    setInput((prev) => prev.replace(/(?:^|\s)\/papers\/[^\s]*$/i, (m) => (m[0] === " " || m[0] === "\n" ? m[0] : "") + `📄 ${paper.title} — `));
    setActivePapers((prev) => (prev.some((p) => p.id === paper.id) ? prev : [...prev, paper]));
    setSlashPicker(null);
    setSlashIdx(0);
    setTimeout(() => inputRef.current?.focus(), 0);
  }, []);

  const pickSkill = useCallback((skill: Skill) => {
    // Strip the whole /skills/<query> command — it switches state, never gets sent.
    setInput((prev) => prev.replace(SKILLS_SLASH_RE, (m) => (m[0] === " " || m[0] === "\n" ? m[0] : "")));
    setSlashPicker(null);
    setSlashIdx(0);
    const target = skill.id ? { id: skill.id, name: skill.name } : null;
    // Optimistic set; roll back to the previous selection if the server rejects.
    setActiveResearchSkill((prev) => {
      setActiveSkillApi(target?.id ?? null, "research").catch(() => setActiveResearchSkill(prev));
      return target;
    });
    // Only clearing needs a toast — a set skill stays visible as the chip above the composer.
    setSkillNotice(null);
    if (!target) {
      setSkillNotice("Skill cleared");
      setTimeout(() => setSkillNotice(null), 2600);
    }
    setTimeout(() => inputRef.current?.focus(), 0);
  }, []);

  // Turn the active skill off from the chip's × (same path as picking "Off").
  const clearActiveSkill = useCallback(() => {
    setActiveResearchSkill((prev) => {
      setActiveSkillApi(null, "research").catch(() => setActiveResearchSkill(prev));
      return null;
    });
    setSkillNotice("Skill cleared");
    setTimeout(() => setSkillNotice(null), 2600);
  }, []);

  // Root palette selection: rewrite "/…" to "/papers/" or "/skills/" and drill in.
  const pickRoot = useCallback((cmd: "papers" | "skills") => {
    setInput((prev) => prev.replace(ROOT_SLASH_RE, (m) => (m[0] === " " || m[0] === "\n" ? m[0] : "") + `/${cmd}/`));
    if (cmd === "skills") ensureSkillsLoaded();
    setSlashPicker({ kind: cmd, query: "" });
    setSlashIdx(0);
    setTimeout(() => inputRef.current?.focus(), 0);
  }, [ensureSkillsLoaded]);

  // Config → Insert buttons: drop the command in AND open its typeahead (plain
  // text insertion alone wouldn't re-trigger handleInputChange's match).
  const insertCommand = useCallback((cmd: "papers" | "skills") => {
    const ta = inputRef.current;
    const cursor = ta?.selectionStart ?? input.length;
    const before = input.slice(0, cursor);
    const sep = before && !before.endsWith(" ") && !before.endsWith("\n") ? " " : "";
    setInput(before + sep + `/${cmd}/` + input.slice(cursor));
    setConfigOpen(false);
    if (cmd === "skills") ensureSkillsLoaded();
    setSlashPicker({ kind: cmd, query: "" });
    setSlashIdx(0);
    setTimeout(() => ta?.focus(), 0);
  }, [input, ensureSkillsLoaded]);

  const handleInputChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    setInput(val);
    const cursorPos = e.target.selectionStart ?? val.length;
    const upto = val.slice(0, cursorPos);

    // Order matters: the fully-namespaced commands claim their prefix before the
    // bare-"/" root palette (which would otherwise also match "/skills/").
    const skillsM = upto.match(SKILLS_SLASH_RE);
    if (skillsM) { ensureSkillsLoaded(); setSlashPicker({ kind: "skills", query: skillsM[1] }); setSlashIdx(0); return; }
    const papersM = upto.match(PAPERS_SLASH_RE);
    if (papersM) { setSlashPicker({ kind: "papers", query: papersM[1] }); setSlashIdx(0); return; }
    const rootM = upto.match(ROOT_SLASH_RE);
    if (rootM) { setSlashPicker({ kind: "root", query: rootM[1] }); setSlashIdx(0); return; }

    setSlashPicker(null);
    // Drop any paper whose mention the user deleted from the text — the chips and
    // the textarea must agree, or you'd silently ask about a paper you can't see.
    setActivePapers((prev) => {
      const kept = prev.filter((p) => val.includes(`📄 ${p.title}`));
      return kept.length === prev.length ? prev : kept;
    });
  }, [ensureSkillsLoaded]);

  // Load history whenever the project OR the active chat changes. Keyed on the pair
  // because a project holds many chats and each has its own transcript blob.
  useEffect(() => {
    if (!activeConversationId) return; // wait for the conversation list to resolve
    const key = `${projectId}:${activeConversationId}:${researchHistoryVersion}`;
    if (loadedProjectRef.current === key) return; // already loaded this chat
    // Leaving a chat: flush its pending debounced save before the timer is cleared,
    // otherwise the last message of the chat you're switching away from is lost.
    flushPendingSave();
    loadedProjectRef.current = key;
    setResearchChatMessages([]); // clear the previous chat's messages immediately
    fetchResearchChatHistory(projectId, activeConversationId).then((r) => {
      if (r.messages.length > 0) {
        setResearchChatMessages(r.messages.map((m) => ({
          id: crypto.randomUUID(),
          role: m.role as "user" | "assistant",
          content: m.content,
          timestamp: new Date(m.timestamp),
          citations: m.citations,   // restore [n]→paperId map so old citations still resolve
          toolSteps: m.toolSteps,   // restore frozen timeline from stopped/paused messages
          images: m.images,         // generated illustrations (the figure: refs in content)
          mid: m.mid,
          sources: m.sources,       // [Sn] anchors — without these the markers go inert
        })));
      }
    }).catch(() => { });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, activeConversationId, researchHistoryVersion, setResearchChatMessages]);

  // Persist chat history whenever messages change (debounced)
  useEffect(() => {
    // Only save when we're fully loaded for this chat and have messages
    if (!activeConversationId) return;
    if (loadedProjectRef.current !== `${projectId}:${activeConversationId}:${researchHistoryVersion}`) return;
    if (researchChatMessages.length === 0) return;
    const payload = researchChatMessages.map((m) => ({
      role: m.role,
      content: m.content,
      timestamp: m.timestamp instanceof Date ? m.timestamp.toISOString() : String(m.timestamp),
      ...(m.mid ? { mid: m.mid } : {}),
      ...(m.citations && m.citations.length > 0 ? { citations: m.citations } : {}),
      ...(m.toolSteps && m.toolSteps.length > 0 ? { toolSteps: m.toolSteps } : {}),
      ...(m.images && m.images.length > 0 ? { images: m.images } : {}),
      ...(m.sources && m.sources.length > 0 ? { sources: m.sources } : {}),
    }));
    // Stash what a flush would need to send, so switching chats mid-debounce still
    // persists the transcript we're leaving.
    pendingSaveRef.current = { projectId, conversationId: activeConversationId, payload };
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => {
      saveResearchChatHistory(projectId, payload, activeConversationId);
      pendingSaveRef.current = null;
    }, 1000);
    return () => { if (saveTimerRef.current) clearTimeout(saveTimerRef.current); };
  }, [projectId, activeConversationId, researchHistoryVersion, researchChatMessages]);

  // Flush on unmount too (navigating away from research mode entirely).
  useEffect(() => () => { flushPendingSave(); }, [flushPendingSave]);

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
    if (!trimmed || isResearchProcessing || uploading) return;

    // Strip EVERY leading paper-mention prefix, not just the first — with several
    // papers selected the text reads "📄 A — 📄 B — question".
    const question = activePapers.length
      ? trimmed.replace(/^(?:📄 .+? — )+/, "").trim() || trimmed
      : trimmed;

    const userMsg: ChatMessageData = {
      id: crypto.randomUUID(),
      role: "user",
      content: trimmed,
      timestamp: new Date(),
    };
    addResearchChatMessage(userMsg);
    setResearchProcessing(true);
    setPendingResponseStartedAt(Date.now());
    clearResearchStreaming();

    // Inline mentions win; the reader's sticky "chatting with" paper is the fallback.
    const paperIds = activePapers.length
      ? activePapers.map((p) => p.id)
      : lockedPaper?.id
      ? [lockedPaper.id]
      : [];

    sendResearchMessage(question, undefined, undefined, paperIds, attachments.length ? attachments : undefined);
    setInput("");
    setActivePapers([]);
    setAttachments([]);
    setUploadErrors([]);
    setSlashPicker(null);
  }, [input, activePapers, lockedPaper, isResearchProcessing, uploading, attachments, addResearchChatMessage, setResearchProcessing, setPendingResponseStartedAt, clearResearchStreaming, sendResearchMessage]);

  const userInitial = (user?.name || user?.email || "U")[0].toUpperCase();

  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [copiedEditorId, setCopiedEditorId] = useState<string | null>(null);

  const handleCopy = useCallback((id: string, content: string) => {
    navigator.clipboard.writeText(content).then(() => {
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1500);
    }).catch(() => { });
  }, []);

  const handleCopyToEditor = useCallback((id: string, content: string) => {
    if (!researchEditorInstance) return;
    const html = marked(preprocessMathForTiptap(content)) as string;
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
          {/* New chat moved to the header's chat strip (ConversationTabs), next to
              "All chats" — one place for chat management instead of two corners. */}
          <div style={{ display: "flex", gap: 4 }}>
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

        {researchChatMessages.map((msg, msgIdx) => msg.kind === "divider" ? (
          <div
            key={msg.id}
            className="fadein"
            style={{
              textAlign: "center", fontSize: 10.5, color: "var(--ink-4)",
              fontFamily: "var(--font-mono)", margin: "6px 0", letterSpacing: ".05em",
              textTransform: "uppercase",
            }}
          >
            ─── {msg.content} ───
          </div>
        ) : (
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
                  {msg.toolSteps && msg.toolSteps.length > 0 && (
                    <div style={{
                      padding: "10px 12px", borderRadius: 10,
                      background: "var(--paper)", border: "1px solid var(--rule)",
                      width: "100%",
                    }}>
                      <div style={{
                        fontSize: 10.5, color: "var(--ink-3)", fontFamily: "var(--font-mono)",
                        marginBottom: 6, display: "flex", alignItems: "center", gap: 5,
                      }}>
                        🔍 <span>search progress · {msg.toolSteps.length} step{msg.toolSteps.length !== 1 ? "s" : ""}</span>
                      </div>
                      <ToolTimeline entries={msg.toolSteps} isRunning={false} />
                    </div>
                  )}
                  <div style={{ fontSize: 13, lineHeight: 1.5, color: "var(--ink-2)", width: "100%" }} className="research-md">
                    <ResearchMarkdown content={msg.content} papers={researchPapers} citations={msg.citations} sources={msg.sources} components={mdComponents} />
                  </div>
                  {msg.pauseCard && (
                    <div style={{ display: "flex", gap: 8, marginTop: 4, flexWrap: "wrap" }}>
                      <button
                        onClick={handlePauseAnswer}
                        disabled={isResearchProcessing}
                        title={`Write the analysis from the ${itemNoun} already collected — no further searching`}
                        className="btn sm accent"
                        style={{ padding: "6px 12px", display: "inline-flex", alignItems: "center", gap: 5 }}
                      >
                        <Sparkles size={11} /> Write the analysis
                      </button>
                      <button
                        onClick={handlePauseContinue}
                        disabled={isResearchProcessing}
                        title={`Keep searching for more ${itemNoun}`}
                        className="btn sm"
                        style={{ padding: "6px 12px", display: "inline-flex", alignItems: "center", gap: 5 }}
                      >
                        <Telescope size={11} /> Continue searching
                      </button>
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 4, marginTop: 2, alignItems: "center" }}>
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
                    {typeof msg.durationMs === "number" && (
                      <span
                        title="LLM response time"
                        style={{ marginLeft: 4, color: "var(--ink-4)", fontFamily: "var(--font-mono)", fontSize: 10.5 }}
                      >
                        {formatDuration(msg.durationMs)}
                      </span>
                    )}
                  </div>
                  {msg.content?.trim() && (
                    <FeedbackButtons
                      messageId={msg.id}
                      mode="research"
                      model={selectedModel}
                      projectId={projectId}
                      conversationSnapshot={[...researchChatMessages.slice(Math.max(0, msgIdx - 8), msgIdx), msg].map((m) => ({ role: m.role, content: m.content }))}
                    />
                  )}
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
            <ToolTimeline entries={researchToolSteps} isRunning={isResearchProcessing} />
          </div>
        )}

        {researchStreaming && (
          <div className="fadein" style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
            <div style={{ width: 24, height: 24, borderRadius: 6, flexShrink: 0, display: "grid", placeItems: "center", background: "linear-gradient(135deg, var(--accent), var(--accent-3))", color: "white" }}>
              <Sparkles size={12} />
            </div>
            <div style={{ flex: 1, fontSize: 13, lineHeight: 1.5, color: "var(--ink-2)" }} className="research-md">
              {/* Live markdown, re-parsed only ~10x/sec (throttledStreaming) so
                  tables/bold/math render as they type without the per-token O(n²)
                  re-parse that froze the tab. Citations are linked on the finalized
                  message (above) — no [n]→paper map exists mid-stream. */}
              <StreamingMarkdown content={throttledStreaming} components={mdComponents} />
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

        <div style={{ position: "relative" }}>
          {/* Slash picker dropdown — root palette · papers · skills */}
          {slashPicker?.kind === "root" && rootOptions.length > 0 && (
            <div style={{
              position: "absolute", bottom: "calc(100% + 6px)", left: 0, right: 0,
              background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 10,
              boxShadow: "var(--shadow-2)", zIndex: 50, overflow: "hidden",
            }}>
              <div style={{ padding: "6px 10px 4px", fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", textTransform: "uppercase", letterSpacing: ".07em" }}>
                Commands
              </div>
              {rootOptions.map((c, i) => (
                <button
                  key={c.key}
                  onMouseDown={(e) => { e.preventDefault(); pickRoot(c.key); }}
                  style={{
                    appearance: "none", border: "none", width: "100%", textAlign: "left",
                    padding: "7px 10px", cursor: "pointer", display: "flex", alignItems: "center", gap: 8,
                    background: i === slashIdx ? "color-mix(in oklab, var(--accent) 8%, transparent)" : "transparent",
                    borderLeft: i === slashIdx ? "2px solid var(--accent)" : "2px solid transparent",
                  }}
                >
                  {c.key === "skills" ? <Sparkles size={12} style={{ color: "var(--accent)" }} /> : <FileText size={12} style={{ color: "var(--accent)" }} />}
                  <span style={{ fontSize: 12.5, color: "var(--ink)", fontFamily: "var(--font-mono)" }}>{c.label}</span>
                  <span style={{ flex: 1, fontSize: 11, color: "var(--ink-4)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.desc}</span>
                </button>
              ))}
            </div>
          )}

          {slashPicker?.kind === "papers" && paperOptions.length > 0 && (
            <div style={{
              position: "absolute", bottom: "calc(100% + 6px)", left: 0, right: 0,
              background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 10,
              boxShadow: "var(--shadow-2)", zIndex: 50, overflow: "hidden",
            }}>
              <div style={{ padding: "6px 10px 4px", fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", textTransform: "uppercase", letterSpacing: ".07em" }}>
                Papers · type to filter
              </div>
              {paperOptions.map((p, i) => (
                <button
                  key={p.id}
                  onMouseDown={(e) => { e.preventDefault(); insertPaperMention(p); }}
                  style={{
                    appearance: "none", border: "none", width: "100%", textAlign: "left",
                    padding: "7px 10px", cursor: "pointer", display: "flex", alignItems: "center", gap: 8,
                    background: i === slashIdx ? "color-mix(in oklab, var(--accent) 8%, transparent)" : "transparent",
                    borderLeft: i === slashIdx ? "2px solid var(--accent)" : "2px solid transparent",
                  }}
                >
                  <span style={{ flex: 1, fontSize: 12.5, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {p.title}
                  </span>
                  <span style={{
                    fontSize: 9.5, fontFamily: "var(--font-mono)", fontWeight: 600, padding: "1px 5px", borderRadius: 4, flexShrink: 0,
                    ...(p.sections_json
                      ? { background: "color-mix(in oklab, var(--ok) 12%, transparent)", color: "var(--ok)" }
                      : p.has_pdf || p.has_full_text
                        ? { background: "color-mix(in oklab, var(--warn) 12%, transparent)", color: "var(--warn)" }
                        : { background: "color-mix(in oklab, var(--ink) 8%, transparent)", color: "var(--ink-3)" }
                    ),
                  }}>
                    {p.sections_json
                      ? (p.has_pdf ? "PDF + indexed" : "text + indexed")
                      : p.has_pdf ? "PDF" : p.has_full_text ? "full text" : "abstract only"}
                  </span>
                </button>
              ))}
            </div>
          )}

          {slashPicker?.kind === "skills" && skillOptions.length > 0 && (
            <div style={{
              position: "absolute", bottom: "calc(100% + 6px)", left: 0, right: 0,
              background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 10,
              boxShadow: "var(--shadow-2)", zIndex: 50, overflow: "hidden",
            }}>
              <div style={{ padding: "6px 10px 4px", fontSize: 10, fontFamily: "var(--font-mono)", color: "var(--ink-4)", textTransform: "uppercase", letterSpacing: ".07em" }}>
                Skills · type to filter
              </div>
              {skillOptions.map((s, i) => {
                const isOff = !s.id;
                const isActive = !isOff && activeResearchSkill?.id === s.id;
                return (
                  <button
                    key={s.id || "__off__"}
                    onMouseDown={(e) => { e.preventDefault(); pickSkill(s); }}
                    style={{
                      appearance: "none", border: "none", width: "100%", textAlign: "left",
                      padding: "7px 10px", cursor: "pointer", display: "flex", alignItems: "center", gap: 8,
                      background: i === slashIdx ? "color-mix(in oklab, var(--accent) 8%, transparent)" : "transparent",
                      borderLeft: i === slashIdx ? "2px solid var(--accent)" : "2px solid transparent",
                    }}
                  >
                    <Sparkles size={12} style={{ color: isOff ? "var(--ink-4)" : "var(--accent)", flexShrink: 0 }} />
                    <span style={{ flex: 1, fontSize: 12.5, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {s.name}
                    </span>
                    {isActive && <span style={{ fontSize: 9, color: "var(--accent)", fontFamily: "var(--font-mono)", textTransform: "uppercase", border: "1px solid var(--accent)", borderRadius: 4, padding: "0 4px", flexShrink: 0 }}>active</span>}
                    {!isOff && <span style={{ fontSize: 9, color: "var(--ink-4)", fontFamily: "var(--font-mono)", textTransform: "uppercase", flexShrink: 0 }}>{s.kind}</span>}
                  </button>
                );
              })}
            </div>
          )}

          {/* Selected-paper pills. Several means "answer from these", and the agent
              decides which of them to read. */}
          {activePapers.length > 0 && (
            <div style={{ padding: "4px 8px 0", display: "flex", flexWrap: "wrap", gap: 4 }}>
              {activePapers.map((p) => (
                <span key={p.id} style={{
                  display: "inline-flex", alignItems: "center", gap: 5, padding: "2px 8px",
                  borderRadius: 6, background: "color-mix(in oklab, var(--accent) 10%, transparent)",
                  border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--rule))",
                  fontSize: 11, color: "var(--accent)", fontWeight: 600,
                }}>
                  📄 {p.title.length > 40 ? p.title.slice(0, 40) + "…" : p.title}
                  <button
                    onClick={() => {
                      setActivePapers((prev) => prev.filter((x) => x.id !== p.id));
                      // Literal (not regex) replace — titles contain regex metacharacters.
                      setInput((v) => v.replace(`📄 ${p.title} — `, ""));
                    }}
                    style={{ appearance: "none", border: "none", background: "transparent", cursor: "pointer", color: "var(--accent)", fontSize: 13, lineHeight: 1, padding: 0 }}
                  >×</button>
                </span>
              ))}
            </div>
          )}

          {/* Active skill — persists while the skill is selected (account-wide and
              sticky server-side), so it can't read as "the selection was dropped". */}
          {activeResearchSkill && (
            <div style={{ padding: "4px 8px 0" }}>
              <span style={{
                display: "inline-flex", alignItems: "center", gap: 5, maxWidth: "100%",
                padding: "2px 6px 2px 8px", borderRadius: 6,
                background: "color-mix(in oklab, var(--accent) 10%, transparent)",
                border: "1px solid color-mix(in oklab, var(--accent) 20%, transparent)",
                fontSize: 11, color: "var(--accent)", fontWeight: 600,
              }}>
                <Sparkles size={11} style={{ flexShrink: 0 }} />
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  Skill: {activeResearchSkill.name}
                </span>
                <button
                  onClick={clearActiveSkill}
                  title="Turn off this skill"
                  style={{
                    appearance: "none", border: "none", background: "transparent",
                    cursor: "pointer", color: "var(--accent)", display: "inline-flex",
                    alignItems: "center", padding: 0, flexShrink: 0,
                  }}
                >
                  <X size={11} />
                </button>
              </span>
            </div>
          )}

          {/* Skill-cleared confirmation (auto-clears) */}
          {skillNotice && (
            <div style={{ padding: "4px 8px 0" }}>
              <span style={{
                display: "inline-flex", alignItems: "center", gap: 5, padding: "2px 8px",
                borderRadius: 6, background: "color-mix(in oklab, var(--accent) 10%, transparent)",
                fontSize: 11, color: "var(--accent)", fontWeight: 600,
              }}>
                <Sparkles size={11} /> {skillNotice}
              </span>
            </div>
          )}

          {lockedPaper && (
            <div style={{
              display: "flex", alignItems: "center", gap: 6, padding: "4px 8px",
              marginBottom: 6, borderRadius: 6,
              background: "color-mix(in oklab, var(--accent) 8%, transparent)",
              border: "1px solid color-mix(in oklab, var(--accent) 20%, transparent)",
              fontSize: 11, color: "var(--ink-2)", fontFamily: "var(--font-mono)",
            }}>
              <FileText size={11} />
              <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                Chatting with: {lockedPaper.title}
              </span>
              <button
                onClick={() => setLockedPaper(null)}
                title="Unlock"
                style={{
                  appearance: "none", background: "transparent", border: "none",
                  cursor: "pointer", padding: 2, display: "flex", color: "var(--ink-3)",
                }}
              >
                <X size={11} />
              </button>
            </div>
          )}
          {/* Attachment previews — pre-send only, same chip markup as writing chat */}
          {attachments.length > 0 && (
            <div style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap" }}>
              {attachments.map((a) => (
                <div
                  key={a.attachment_id}
                  className="flex items-center gap-1.5 px-2 py-1 rounded text-xs border"
                  style={{
                    backgroundColor: "var(--bg-3)",
                    borderColor: a.file_type === "pdf" ? "var(--accent)" : "var(--accent-2)",
                    color: "var(--ink-2)",
                  }}
                >
                  {a.file_type === "pdf" ? <FileText size={11} style={{ color: "var(--accent)" }} /> : <ImageIcon size={11} style={{ color: "var(--accent-2)" }} />}
                  <span
                    style={{ maxWidth: 120, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                    title={a.paper_id ? `In your collection as "${a.paper_title}" — the assistant can read inside it` : a.filename}
                  >
                    {a.filename}
                  </span>
                  {a.paper_id && (
                    <span style={{ fontSize: 9.5, color: "var(--ok)", fontFamily: "var(--font-mono)", letterSpacing: ".02em" }}>
                      in library
                    </span>
                  )}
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
          <div style={{
            background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12,
            transition: "border-color .15s, box-shadow .15s",
          }}>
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
              onChange={handleInputChange}
              onKeyDown={(e) => {
                if (slashPicker) {
                  const list = slashPicker.kind === "papers" ? paperOptions
                    : slashPicker.kind === "skills" ? skillOptions
                    : rootOptions;
                  if (list.length > 0) {
                    if (e.key === "ArrowDown") { e.preventDefault(); setSlashIdx((i) => Math.min(i + 1, list.length - 1)); return; }
                    if (e.key === "ArrowUp") { e.preventDefault(); setSlashIdx((i) => Math.max(i - 1, 0)); return; }
                    if (e.key === "Tab" || e.key === "Enter") {
                      e.preventDefault();
                      if (slashPicker.kind === "papers") insertPaperMention(paperOptions[slashIdx]);
                      else if (slashPicker.kind === "skills") pickSkill(skillOptions[slashIdx]);
                      else pickRoot(rootOptions[slashIdx].key);
                      return;
                    }
                    if (e.key === "Escape") { e.preventDefault(); setSlashPicker(null); return; }
                  }
                }
                if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); handleSend(); }
              }}
              placeholder={
                !canUseAI
                  ? aiTooltip
                  : activePapers.length > 1
                    ? `Ask across these ${activePapers.length} papers…`
                    : activePapers.length === 1
                    ? "Ask a question about this paper…"
                    : lockedPaper
                      ? "Ask anything about this paper…"
                      : "Ask about papers, brainstorm, draft sections… (/ for papers · skills)"
              }
              disabled={isResearchProcessing || !canUseAI}
              title={!canUseAI ? aiTooltip : undefined}
              rows={2}
              style={{
                width: "100%", padding: "10px 12px 6px", background: "transparent",
                border: "none", outline: "none", resize: "none",
                fontFamily: "var(--font-ui)", fontSize: 13, color: "var(--ink)",
                minHeight: 50, maxHeight: 180,
              }}
            />
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", padding: "4px 8px 8px" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <div ref={configRef} style={{ position: "relative" }}>
                  <button
                    onClick={() => setConfigOpen((o) => !o)}
                    title="Config — insert, data source & effort"
                    className="hover:opacity-80"
                    style={{ ...footerBtnStyle, position: "relative", background: configOpen ? "color-mix(in oklab, var(--accent) 12%, var(--bg-3))" : "var(--bg-3)" }}
                  >
                    <SlidersHorizontal size={12} style={{ color: "var(--accent)" }} />
                    <span>Config</span>
                    {configDirty && !configOpen && (
                      <span
                        title="Non-default settings active"
                        style={{ position: "absolute", top: -2, right: -2, width: 7, height: 7, borderRadius: "50%", background: "var(--accent)", border: "1.5px solid var(--bg)" }}
                      />
                    )}
                  </button>
                  {configOpen && (
                    <div
                      className="card animate-fadeIn"
                      style={{ position: "absolute", left: 0, bottom: "calc(100% + 6px)", width: 250, padding: 0, zIndex: 50, overflow: "hidden", fontFamily: "var(--font-ui)" }}
                    >
                      <ConfigSection label="Insert">
                        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                          <button onClick={() => insertCommand("papers")} className="hover:opacity-80" style={insertBtnStyle} title="Insert a paper from this collection">
                            <FileText size={12} style={{ color: "var(--accent)" }} /> / Papers
                          </button>
                          <button onClick={() => insertCommand("skills")} className="hover:opacity-80" style={insertBtnStyle} title="Switch the active writing skill">
                            <Sparkles size={12} style={{ color: "var(--accent)" }} /> / Skills
                          </button>
                        </div>
                      </ConfigSection>
                      <ConfigSection label="Data source">
                        <div style={{ opacity: isResearchProcessing ? 0.5 : 1, pointerEvents: isResearchProcessing ? "none" : "auto" }}>
                          <Segmented
                            value={researchDataSource}
                            onChange={(v) => setResearchDataSource(v as "papers" | "patent")}
                            options={[
                              { v: "papers", label: "Papers" },
                              { v: "patent", label: "Patent" },
                            ]}
                          />
                        </div>
                        <div style={{ fontSize: 10, color: "var(--ink-3)", marginTop: 6, display: "flex", alignItems: "center", gap: 4 }}>
                          <Database size={11} style={{ color: "var(--accent)" }} />
                          {researchDataSource === "patent" ? "Google Patents" : "Academic papers (Scholar / OpenAlex)"}
                        </div>
                      </ConfigSection>
                      <ConfigSection label="Effort" last>
                        <div style={{ opacity: isResearchProcessing ? 0.5 : 1, pointerEvents: isResearchProcessing ? "none" : "auto" }}>
                          <Segmented
                            value={effort}
                            onChange={setEffort}
                            options={[
                              { v: "auto", label: "Auto" },
                              { v: "min", label: "Min" },
                              { v: "medium", label: "Medium" },
                              { v: "max", label: "Max" },
                            ]}
                          />
                        </div>
                        <div style={{ fontSize: 10, color: "var(--ink-3)", marginTop: 6, display: "flex", alignItems: "center", gap: 4, lineHeight: 1.4 }}>
                          <Telescope size={11} style={{ color: "var(--accent)", flexShrink: 0 }} />
                          {effort === "auto"
                            ? "Picks per question (default): answers directly when no papers are needed, reads your collection when they're already saved, searches only when it has to."
                            : effort === "max"
                              ? "Reads inside the papers — method, results and numbers, not just abstracts. Slower on first read of each paper."
                              : effort === "min"
                                ? "Plain chat — no search, no collection, no citations. Answers from the model's knowledge only."
                                : "Always searches over abstracts. Reads inside a paper once it's already been indexed."}
                        </div>
                      </ConfigSection>
                    </div>
                  )}
                </div>
                <VoiceInputButton
                  inputRef={inputRef}
                  value={input}
                  onChange={setInput}
                  disabled={isResearchProcessing || !canUseAI}
                />
                <button
                  onClick={() => fileInputRef.current?.click()}
                  disabled={uploading || isResearchProcessing || !canUseAI || attachments.length >= MAX_CHAT_ATTACHMENTS}
                  title={attachments.length >= MAX_CHAT_ATTACHMENTS ? `Up to ${MAX_CHAT_ATTACHMENTS} files per message` : "Attach PDFs or images"}
                  className="hover:opacity-80"
                  style={{ ...footerBtnStyle, opacity: uploading || attachments.length >= MAX_CHAT_ATTACHMENTS ? 0.5 : 1 }}
                >
                  <Paperclip size={12} style={{ color: "var(--accent)" }} />
                </button>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                {isResearchProcessing ? (
                  <>
                    <button
                      onClick={handleAnswerNow}
                      className="btn sm"
                      title="Stop searching and answer from the papers already indexed"
                      style={{ padding: "5px 10px" }}
                    >
                      <Sparkles size={11} /> Answer Now
                    </button>
                    <button
                      onClick={handleStop}
                      className="btn sm"
                      style={{ background: "var(--err)", color: "white", borderColor: "var(--err)", padding: "5px 10px" }}
                    >
                      <Square size={11} fill="white" /> Stop
                    </button>
                  </>
                ) : (
                  <button
                    onClick={handleSend}
                    disabled={!input.trim() || !canUseAI}
                    title={!canUseAI ? aiTooltip : undefined}
                    className={`btn sm ${input.trim() && canUseAI ? "accent" : ""}`}
                    style={{ padding: "5px 10px" }}
                  >
                    <Send size={11} /> Send
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>

      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}
