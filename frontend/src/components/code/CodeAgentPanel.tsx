"use client";

/**
 * The agent column: transcript, steps, plan, approvals, composer.
 *
 * Everything here is built from real event data — `tool.called` carries the
 * structured arguments, `tool.success` the output, and the plan comes from the
 * agent's own todo list. Nothing is placeholder.
 *
 * Approval cards are the load-bearing part: a mutating tool call blocks inside
 * the sandbox until one is answered, so an unanswered card is a stalled agent.
 */
import { type CSSProperties, type ReactNode, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUp, AtSign, BookOpen, Check, ChevronDown, ChevronRight, CircleAlert, CircleHelp, FileText, Globe,
  ListChecks, Loader2, type LucideIcon, PencilLine, Search, Square, SquareTerminal, Wrench, X,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import ThinkingBlock from "@/components/ThinkingBlock";
import { type AgentQuestion, type AgentTodo, type CodeFile, type PermissionRequest, errorText } from "@/lib/codeApi";
import {
  type AttachedPaper, type PaperChoice, addPaper, paperPrompts, splitPapers, uploadPaper, withPapers,
} from "@/lib/codePapers";
import type { ChatItem } from "@/lib/hooks/useCodeAgent";

import FileIcon from "./FileIcon";
import PaperPicker from "./PaperPicker";

interface Props {
  projectId: string;
  /** The row of chats above the conversation. */
  tabs: ReactNode;
  items: ChatItem[];
  /** Sent, but not given to the agent yet. */
  waitingMessages: { id: string; text: string }[];
  /** The message being written. Kept by the owner, per chat. */
  draft: string;
  setDraft: (update: (prev: string) => string) => void;
  permissions: PermissionRequest[];
  questions: AgentQuestion[];
  running: boolean;
  /** What the agent is held up by, if not its own work. */
  waiting?: string;
  connectionError?: string;
  todos: AgentTodo[];
  files: CodeFile[];
  ready: boolean;
  autonomous: boolean;
  onAutonomousChange: (value: boolean) => void;
  /** Resolves to false if the message was not accepted. */
  onSend: (text: string) => Promise<boolean>;
  onStop: () => void;
  onUnqueue: (messageId: string) => void;
  onAnswer: (requestId: string, reply: "once" | "always" | "reject") => void;
  onAnswerQuestion: (requestId: string, answers: string[][] | null) => void;
  /** Open a file the agent touched, showing what changed. */
  onOpenFile: (path: string) => void;
  onOpenPaper: (path: string) => void;
  /** A paper was written into the project. */
  onFilesChanged: () => void;
  onError: (message: string) => void;
}

type ToolItem = Extract<ChatItem, { kind: "tool" }>;

const ACTION_VERB: Record<string, string> = {
  edit: "wants to edit",
  bash: "wants to run",
  webfetch: "wants to read this page",
  websearch: "wants to search the web for",
  external_directory: "wants to use files outside the project",
};

const EDIT_TOOLS = new Set(["edit", "write", "patch", "apply_patch", "applypatch", "apply-patch"]);
const FILE_TOOLS = new Set([...EDIT_TOOLS, "read", "view"]);

/** What kind of step it was, as a small icon at the start of its row. */
function iconFor(name: string): { icon: LucideIcon; color: string } {
  const n = name.toLowerCase();
  if (n === "bash" || n === "shell") return { icon: SquareTerminal, color: "var(--c-acc)" };
  if (EDIT_TOOLS.has(n)) return { icon: PencilLine, color: "var(--c-add-ink)" };
  if (n === "read" || n === "view") return { icon: FileText, color: "var(--c-faint)" };
  if (["grep", "glob", "list", "ls", "find"].includes(n)) return { icon: Search, color: "var(--c-faint)" };
  if (n === "todowrite") return { icon: ListChecks, color: "var(--c-faint)" };
  if (n === "webfetch" || n === "websearch") return { icon: Globe, color: "var(--c-faint)" };
  return { icon: Wrench, color: "var(--c-faint)" };
}

/**
 * The tool's structured arguments. Before `tool.called` lands, the only thing
 * streamed is the raw argument text — which is JSON, so parse it rather than
 * ever showing `{"patchText": "*** Begin Patch…` to a human.
 */
function argsOf(item: ToolItem): Record<string, unknown> {
  if (Object.keys(item.input).length > 0) return item.input;
  const raw = item.inputText.trim();
  if (raw.startsWith("{")) {
    try {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") return parsed as Record<string, unknown>;
    } catch {
      /* still streaming — a half-written JSON object is expected */
    }
  }
  return {};
}

/** Files touched by an apply_patch envelope, in order. */
function patchFiles(patchText: string): { op: string; path: string }[] {
  const out: { op: string; path: string }[] = [];
  const re = /^\*\*\* (Add|Update|Delete) File: (.+)$/gm;
  let m: RegExpExecArray | null;
  while ((m = re.exec(patchText)) !== null) out.push({ op: m[1], path: m[2].trim() });
  return out;
}

/** A one-line human summary of what a tool was asked to do. */
function summarise(name: string, input: Record<string, unknown>): string {
  const pick = (...keys: string[]) => {
    for (const k of keys) {
      const v = input[k];
      if (typeof v === "string" && v.trim()) return v;
    }
    return "";
  };
  const n = name.toLowerCase();
  if (n === "bash" || n === "shell") return pick("description", "command");
  if (["apply_patch", "applypatch", "apply-patch", "patch"].includes(n)) {
    const files = patchFiles(pick("patchText", "patch", "input"));
    if (files.length === 1) return files[0].path;
    if (files.length > 1) return `${files[0].path} +${files.length - 1} more`;
    return "";
  }
  if (FILE_TOOLS.has(n)) return pick("filePath", "path", "file");
  if (n === "todowrite") {
    // The raw argument is the entire plan as JSON. The plan card renders it
    // properly further down, so dumping it here is just noise.
    const todos = input.todos;
    const count = Array.isArray(todos) ? todos.length : 0;
    return count ? `Updated the plan (${count} items)` : "Updated the plan";
  }
  return pick("description", "pattern", "query", "command", "filePath", "path");
}

/** ± line counts and a short preview of the change, per edit-style tool. */
function diffOf(
  name: string,
  input: Record<string, unknown>,
): { adds: number; dels: number; preview: { sign: "+" | "-"; text: string }[] } | null {
  const n = name.toLowerCase();
  const lines: { sign: "+" | "-"; text: string }[] = [];

  const push = (sign: "+" | "-", text: string) => lines.push({ sign, text });
  const splitPush = (sign: "+" | "-", block: unknown) => {
    if (typeof block !== "string" || !block) return;
    for (const line of block.replace(/\n$/, "").split("\n")) push(sign, line);
  };

  if (["apply_patch", "applypatch", "apply-patch", "patch"].includes(n)) {
    const patch = input.patchText ?? input.patch ?? input.input;
    if (typeof patch !== "string") return null;
    for (const line of patch.split("\n")) {
      if (line.startsWith("***")) continue;
      if (line.startsWith("+")) push("+", line.slice(1));
      else if (line.startsWith("-")) push("-", line.slice(1));
    }
  } else if (n === "edit") {
    splitPush("-", input.oldString ?? input.old_string ?? input.oldText);
    splitPush("+", input.newString ?? input.new_string ?? input.newText);
  } else if (n === "write") {
    splitPush("+", input.content);
  } else {
    return null;
  }

  if (lines.length === 0) return null;
  const adds = lines.filter((l) => l.sign === "+").length;
  const dels = lines.length - adds;
  const preview = lines.filter((l) => l.text.trim()).slice(0, 6);
  return { adds, dels, preview };
}

/* Markdown mapped onto the panel's type scale — react-markdown's defaults are
   article-sized and would tower over a dense sidebar. */
const MARKDOWN = {
  p: (props: React.ComponentProps<"p">) => <p className="mb-2 last:mb-0" {...props} />,
  ul: (props: React.ComponentProps<"ul">) => <ul className="mb-2 list-disc space-y-0.5 pl-4" {...props} />,
  ol: (props: React.ComponentProps<"ol">) => <ol className="mb-2 list-decimal space-y-0.5 pl-4" {...props} />,
  li: (props: React.ComponentProps<"li">) => <li className="leading-snug" {...props} />,
  strong: (props: React.ComponentProps<"strong">) => (
    <strong className="font-semibold" style={{ color: "var(--c-ink)" }} {...props} />
  ),
  a: (props: React.ComponentProps<"a">) => (
    <a className="underline" style={{ color: "var(--c-acc)" }} target="_blank" rel="noreferrer" {...props} />
  ),
  code: (props: React.ComponentProps<"code">) => (
    <code
      className="c-mono rounded px-1 py-[1px] text-[12px]"
      style={{ background: "var(--c-elev-2)", color: "var(--c-orange)" }}
      {...props}
    />
  ),
  pre: (props: React.ComponentProps<"pre">) => (
    <pre
      className="c-mono mb-2 max-h-56 overflow-auto rounded-[10px] p-3 text-[12px] [&_code]:!bg-transparent [&_code]:!p-0 [&_code]:!text-[color:inherit]"
      style={{ background: "var(--c-bg)" }}
      {...props}
    />
  ),
  h1: (props: React.ComponentProps<"h1">) => <p className="mb-1 font-semibold" {...props} />,
  h2: (props: React.ComponentProps<"h2">) => <p className="mb-1 font-semibold" {...props} />,
  h3: (props: React.ComponentProps<"h3">) => <p className="mb-1 font-semibold" {...props} />,
  // GFM tables: without these (and remark-gfm) a status table renders as a
  // wall of pipe characters.
  table: (props: React.ComponentProps<"table">) => (
    <div className="mb-2 overflow-x-auto rounded-[10px]" style={{ background: "var(--c-bg)" }}>
      <table className="w-full border-collapse text-[12.5px]" {...props} />
    </div>
  ),
  th: (props: React.ComponentProps<"th">) => (
    <th
      className="border-b px-3 py-1.5 text-left font-semibold"
      style={{ borderColor: "var(--c-line-2)" }}
      {...props}
    />
  ),
  td: (props: React.ComponentProps<"td">) => (
    <td
      className="border-b px-3 py-1.5 align-top"
      style={{ borderColor: "var(--c-line)" }}
      {...props}
    />
  ),
};

function duration(ms?: number): string | null {
  if (!ms || ms < 0) return null;
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

/** "Thought for 2s", rounded the way a person would say it. */
function thoughtLabel(ms?: number): string | null {
  if (!ms || ms <= 0) return null;
  const secs = Math.max(1, Math.round(ms / 1000));
  return `Thought for ${secs}s`;
}

/** The shared thinking box, without its outline. */
const THINKING_STYLE = { "--c-line-2": "transparent" } as CSSProperties;

const STARTERS = [
  "Create a Python script that plots a sine wave and saves it as a PNG",
  "Build a small web page with a to-do list",
  "Look through this project and explain what it does",
];

const MODES = [
  { id: false, name: "Manual", note: "Asks you before each change or command" },
  { id: true, name: "Auto", note: "Edits files and runs commands on its own" },
] as const;

export default function CodeAgentPanel({
  projectId, tabs, items, waitingMessages, draft, setDraft, permissions, questions, running, waiting,
  connectionError, todos,
  files, ready, autonomous, onAutonomousChange, onSend, onStop, onUnqueue, onAnswer,
  onAnswerQuestion, onOpenFile, onOpenPaper, onFilesChanged, onError,
}: Props) {
  const [filePickerOpen, setFilePickerOpen] = useState(false);
  const [fileQuery, setFileQuery] = useState("");
  const [modeOpen, setModeOpen] = useState(false);
  const [paperPickerOpen, setPaperPickerOpen] = useState(false);
  /** Papers being fetched. */
  const [adding, setAdding] = useState<{ id: string; title: string }[]>([]);
  const { text: written, papers } = useMemo(() => splitPapers(draft), [draft]);
  const scrollRef = useRef<HTMLDivElement>(null);
  /** Following the conversation, until the user scrolls up to read. */
  const followRef = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const modeRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const box = scrollRef.current;
    if (box && followRef.current) box.scrollTop = box.scrollHeight;
  }, [items, permissions, questions, todos, running]);

  useEffect(() => {
    if (!modeOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!modeRef.current?.contains(e.target as Node)) setModeOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [modeOpen]);

  const planDone = todos.filter((t) => t.status === "completed").length;
  const matchingFiles = useMemo(() => {
    const q = fileQuery.trim().toLowerCase();
    const pool = q ? files.filter((f) => f.path.toLowerCase().includes(q)) : files;
    return pool.slice(0, 40);
  }, [files, fileQuery]);

  // A running step shows its own spinner; this line covers the gaps between.
  const stepRunning = items.some((item) => item.kind === "tool" && item.status === "running");

  const send = () => {
    if (!written.trim() || !ready || adding.length) return;
    const text = withPapers(written.trim(), papers);
    setDraft(() => "");
    followRef.current = true;
    // Give the text back if it didn't go, unless they have started another.
    void onSend(text).then((sent) => { if (!sent) setDraft((d) => d || text); });
  };

  /** Change what is written, keeping the papers that go with it. */
  const write = (update: (text: string) => string) => setDraft((d) => {
    const now = splitPapers(d);
    return withPapers(update(now.text), now.papers);
  });
  const changePapers = (update: (papers: AttachedPaper[]) => AttachedPaper[]) => setDraft((d) => {
    const now = splitPapers(d);
    return withPapers(now.text, update(now.papers));
  });
  const detach = (path: string) => changePapers((all) => all.filter((p) => p.path !== path));
  const attach = (paper: AttachedPaper) =>
    changePapers((all) => [...all.filter((p) => p.path !== paper.path), paper]);

  const add = async (title: string, choice: PaperChoice | File) => {
    const id = crypto.randomUUID();
    setAdding((all) => [...all, { id, title }]);
    inputRef.current?.focus();
    try {
      attach(await (choice instanceof File ? uploadPaper(projectId, choice) : addPaper(projectId, choice)));
      onFilesChanged();
    } catch (err) {
      onError(`Couldn't add the paper. ${errorText(err)}`);
    } finally {
      setAdding((all) => all.filter((p) => p.id !== id));
    }
  };

  const insertFile = (path: string) => {
    write((d) => `${d}${d && !d.endsWith(" ") ? " " : ""}@${path} `);
    setFilePickerOpen(false);
    setFileQuery("");
    inputRef.current?.focus();
  };

  const closePapers = useCallback(() => setPaperPickerOpen(false), []);

  const mode = MODES.find((m) => m.id === autonomous) ?? MODES[0];

  return (
    <aside
      className="flex h-full min-h-0 flex-col"
    >
      {tabs}

      {/* transcript */}
      <div
        ref={scrollRef}
        onScroll={(e) => {
          const box = e.currentTarget;
          followRef.current = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
        }}
        className="c-scroll min-h-0 flex-1 space-y-3 overflow-y-auto overflow-x-hidden px-2 pb-3 pt-2"
      >
        {items.length === 0 && !running && (
          <div className="c-rise flex min-h-full flex-col justify-end px-2 pb-2">
            <p className="text-[20px] font-semibold tracking-[-0.01em] [text-wrap:balance]">What should we build?</p>
            <p className="mt-1.5 text-[13.5px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
              The agent can write files, run commands and fix errors in this project.
            </p>
            <div className="-mx-2 mt-4 space-y-0.5">
              <button
                onClick={() => setPaperPickerOpen(true)}
                disabled={!ready}
                data-paper-button
                className="c-item group gap-3 px-2 py-2.5 text-[13.5px]"
                style={{ color: "var(--c-dim)" }}
              >
                <span className="min-w-0 flex-1 group-hover:text-[var(--c-ink)]">Implement a research paper, or compare several</span>
                <BookOpen className="h-3.5 w-3.5 flex-none opacity-50 group-hover:opacity-100" />
              </button>
              {STARTERS.map((text) => (
                <button
                  key={text}
                  onClick={() => { write(() => text); inputRef.current?.focus(); }}
                  className="c-item group gap-3 px-2 py-2.5 text-[13.5px]"
                  style={{ color: "var(--c-dim)" }}
                >
                  <span className="min-w-0 flex-1 group-hover:text-[var(--c-ink)]">{text}</span>
                  <ArrowUp className="h-3.5 w-3.5 flex-none rotate-45 opacity-50 group-hover:opacity-100" />
                </button>
              ))}
            </div>
          </div>
        )}

        {items.map((item) => {
          if (item.kind === "user") {
            const message = splitPapers(item.text);
            return (
              <div
                key={item.id}
                className="c-rise ml-auto mr-1 w-fit max-w-[88%] rounded-2xl rounded-br-md px-3.5 py-2.5"
                style={{ background: "var(--c-elev-2)" }}
              >
                <p className="whitespace-pre-wrap text-[13.5px] leading-relaxed [overflow-wrap:anywhere] [text-wrap:pretty]">
                  {message.text}
                </p>
                {message.papers.map((p) => (
                  <button
                    key={p.path}
                    onClick={() => onOpenPaper(p.path)}
                    title="Open the text the agent reads"
                    className="c-hover -mx-1.5 mt-1 flex max-w-full items-center gap-2 rounded-lg px-1.5 py-1 text-left text-[12.5px]"
                    style={{ color: "var(--c-dim)" }}
                  >
                    <BookOpen className="h-3.5 w-3.5 flex-none" />
                    <span className="truncate">{p.title}</span>
                  </button>
                ))}
                {item.state === "queued" && (
                  <p className="mt-1 text-[12px]" style={{ color: "var(--c-faint)" }}>
                    Queued until the agent finishes
                  </p>
                )}
              </div>
            );
          }

          if (item.kind === "reasoning") {
            if (!item.text.trim()) return null;
            return (
              <div key={item.id} style={THINKING_STYLE}>
                <ThinkingBlock
                  text={item.text}
                  live={running && !item.done && item === items[items.length - 1]}
                  label={thoughtLabel(item.ms)}
                />
              </div>
            );
          }

          if (item.kind === "assistant") {
            return item.text.trim() ? <AssistantText key={item.id} text={item.text} /> : null;
          }

          if (item.kind === "tool") return <ToolCard key={item.id} item={item} onOpenFile={onOpenFile} />;

          if (item.kind === "note") {
            return (
              <p key={item.id} className="px-2 text-[13px]" style={{ color: "var(--c-faint)" }}>
                {item.text}
              </p>
            );
          }

          return (
            <div
              key={item.id}
              className="flex items-start gap-2.5 rounded-xl px-3.5 py-3"
              style={{ background: "var(--c-del)" }}
            >
              <CircleAlert className="mt-0.5 h-3.5 w-3.5 flex-none" style={{ color: "var(--c-red)" }} />
              <p className="text-[13px] leading-relaxed" style={{ color: "var(--c-ink)" }}>
                {item.message}
              </p>
            </div>
          );
        })}

        {todos.length > 0 && (
          <div className="c-rise rounded-xl px-3.5 py-3" style={{ background: "var(--c-elev)" }}>
            <div className="mb-2.5 flex items-baseline justify-between gap-2 text-[13px]">
              <span className="font-medium">Plan</span>
              <span className="text-[12px] tabular-nums" style={{ color: "var(--c-faint)" }}>
                {planDone} of {todos.length} done
              </span>
            </div>
            <div className="c-meter mb-3">
              <span style={{ width: `${(planDone / todos.length) * 100}%` }} />
            </div>
            <ul className="space-y-1.5">
              {todos.map((todo, i) => {
                const done = todo.status === "completed";
                const active = todo.status === "in_progress";
                return (
                  <li key={`${todo.content}-${i}`} className="flex items-start gap-2">
                    <span className="mt-[2px] flex h-3.5 w-3.5 flex-none items-center justify-center">
                      {done ? (
                        <Check className="h-3 w-3" style={{ color: "var(--c-acc)" }} />
                      ) : active ? (
                        <ChevronRight className="h-3 w-3" style={{ color: "var(--c-acc)" }} />
                      ) : (
                        <span
                          className="block h-1.5 w-1.5 rounded-full border"
                          style={{ borderColor: "var(--c-faint)" }}
                        />
                      )}
                    </span>
                    <span
                      className="text-[13px] leading-snug"
                      style={{
                        color: done ? "var(--c-dim)" : active ? "var(--c-ink)" : "var(--c-faint)",
                                              }}
                    >
                      {todo.content}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {running && !stepRunning && !permissions.length && !questions.length && (
          <div role="status" className="c-fade flex items-center gap-2.5 px-2">
            <Loader2 className="h-4 w-4 flex-none animate-spin" style={{ color: "var(--c-acc)" }} />
            <span className="min-w-0 flex-1 truncate text-[13px]" style={{ color: "var(--c-dim)" }}>
              {waiting ?? "Thinking…"}
            </span>
          </div>
        )}

        {permissions.map((request) => (
          <div
            key={request.id}
            className="c-rise rounded-xl border px-3.5 py-3"
            style={{ borderColor: "color-mix(in srgb, var(--c-amber) 55%, transparent)", background: "var(--c-elev)" }}
          >
            <p className="text-[13px] font-medium [text-wrap:pretty]" style={{ color: "var(--c-ink)" }}>
              The agent {ACTION_VERB[request.action] ?? `wants to use ${request.action}`}:
            </p>
            <ul className="mt-1.5 space-y-0.5">
              {request.resources.map((resource) => (
                <li
                  key={resource}
                  className="c-mono max-h-32 overflow-y-auto whitespace-pre-wrap text-[12.5px] [overflow-wrap:anywhere]"
                  style={{ color: "var(--c-dim)" }}
                >
                  {resource}
                </li>
              ))}
            </ul>
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                onClick={() => onAnswer(request.id, "once")}
                className="c-btn-main"
              >
                Allow once
              </button>
              <button
                onClick={() => onAnswer(request.id, "always")}
                className="c-btn"
              >
                Always allow this
              </button>
              <button
                onClick={() => onAnswer(request.id, "reject")}
                className="c-btn"
                style={{ color: "var(--c-red)" }}
              >
                Deny
              </button>
            </div>
          </div>
        ))}

        {questions.map((request) => (
          <QuestionCard key={request.id} request={request} onAnswer={onAnswerQuestion} />
        ))}
      </div>

      {connectionError && (
        <p
          role="status"
          className="flex flex-none items-center gap-2 px-4 py-1.5 text-[12.5px]"
          style={{ color: "var(--c-amber)" }}
        >
          <Loader2 className="h-3 w-3 animate-spin" /> {connectionError}
        </p>
      )}

      {/* composer */}
      <div className="flex-none px-1 pb-1 pt-2">
        {waitingMessages.length > 0 && (
          <div
            className="c-rise mb-2 max-h-40 overflow-y-auto rounded-xl px-3.5 py-2.5"
            style={{ background: "var(--c-elev)" }}
          >
            <p className="text-[12px]" style={{ color: "var(--c-dim)" }}>
              Sent when the agent finishes
            </p>
            <ul>
              {waitingMessages.map((m) => (
                <li key={m.id} className="mt-1 flex items-start gap-2">
                  <span className="line-clamp-2 min-w-0 flex-1 text-[13px] leading-relaxed [overflow-wrap:anywhere]">
                    {splitPapers(m.text).text}
                  </span>
                  <button
                    onClick={() => onUnqueue(m.id)}
                    disabled={m.id.startsWith("local:")}
                    aria-label="Remove waiting message"
                    title="Don't send this"
                    className="c-hover mt-0.5 flex-none rounded p-1 disabled:opacity-30"
                    style={{ color: "var(--c-dim)" }}
                  >
                    <X className="h-3 w-3" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div
          className="c-composer relative"
        >
          {filePickerOpen && (
            <div
              className="c-pop absolute bottom-[calc(100%+8px)] left-0 z-50 max-h-64 w-full overflow-y-auto p-1.5"
            >
              <div className="pb-1.5">
                <input
                  autoFocus
                  value={fileQuery}
                  onChange={(e) => setFileQuery(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Escape") setFilePickerOpen(false); }}
                  placeholder="Find a file…"
                  className="c-field w-full rounded-lg border px-2.5 py-1.5 text-[13px] outline-none"
                />
              </div>
              {matchingFiles.length === 0 && (
                <p className="px-3 py-2 text-[12.5px]" style={{ color: "var(--c-faint)" }}>
                  No files match.
                </p>
              )}
              {matchingFiles.map((f) => (
                <button
                  key={f.path}
                  onClick={() => insertFile(f.path)}
                  className="c-item gap-2 px-2.5 py-1.5"
                  style={{ color: "var(--c-dim)" }}
                >
                  <FileIcon path={f.path} />
                  <span className="c-mono truncate text-[12.5px]">{f.path}</span>
                </button>
              ))}
            </div>
          )}

          {paperPickerOpen && (
            <PaperPicker
              projectId={projectId}
              files={files}
              attached={papers}
              onToggle={(p) => (papers.some((a) => a.path === p.path) ? detach(p.path) : attach(p))}
              onAdd={(title, choice) => void add(title, choice)}
              onClose={closePapers}
            />
          )}

          {(papers.length > 0 || adding.length > 0) && (
            <ul className="space-y-0.5 px-2 pt-2" aria-label="Attached papers">
              {papers.map((p) => (
                <li key={p.path} className="flex items-center gap-2 rounded-lg py-1 pl-2 pr-1 text-[12.5px]" style={{ background: "var(--c-hover)" }}>
                  <BookOpen className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-acc)" }} />
                  <button className="min-w-0 flex-1 truncate text-left" title={p.title} onClick={() => onOpenPaper(p.path)}>{p.title}</button>
                  <button onClick={() => detach(p.path)} aria-label={`Remove ${p.title}`} className="c-hover flex-none rounded p-1" style={{ color: "var(--c-dim)" }}>
                    <X className="h-3 w-3" />
                  </button>
                </li>
              ))}
              {adding.map((p) => (
                <li key={p.id} role="status" className="flex items-center gap-2 rounded-lg px-2 py-1 text-[12.5px]" style={{ background: "var(--c-hover)", color: "var(--c-dim)" }}>
                  <Loader2 className="h-3.5 w-3.5 flex-none animate-spin" />
                  <span className="min-w-0 flex-1 truncate">Getting the full text of {p.title}</span>
                </li>
              ))}
            </ul>
          )}
          {papers.length > 0 && !written.trim() && (
            <div className="flex flex-wrap gap-1.5 px-2 pt-2">
              {paperPrompts(papers.length).map(({ label, text }) => (
                <button
                  key={label}
                  className="c-btn"
                  style={{ padding: "4px 10px", fontSize: 12.5 }}
                  onClick={() => { write(() => text); inputRef.current?.focus(); }}
                >
                  {label}
                </button>
              ))}
            </div>
          )}

          <textarea
            ref={inputRef}
            value={written}
            onChange={(e) => { const { value } = e.target; write(() => value); }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
            disabled={!ready}
            rows={3}
            placeholder={papers.length ? "What should the agent do with it?" : running ? "Add a message for when it finishes…" : "Ask the agent to build, fix or explain something…"}
            aria-label="Message the agent"
            className="block w-full resize-none bg-transparent px-3.5 pb-1 pt-3 text-[13.5px] leading-relaxed outline-none disabled:opacity-50"
            style={{ color: "var(--c-ink)" }}
          />

          <div className="flex items-center gap-1 px-2 pb-2">
            <button
              onClick={() => { setPaperPickerOpen(false); setFilePickerOpen((v) => !v); }}
              className="c-hover flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12.5px]"
              style={{ color: "var(--c-dim)" }}
              title="Mention a file"
            >
              <AtSign className="h-3.5 w-3.5" /> File
            </button>
            <button
              onClick={() => { setFilePickerOpen(false); setPaperPickerOpen((v) => !v); }}
              disabled={!ready}
              data-paper-button
              aria-expanded={paperPickerOpen}
              className="c-hover flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12.5px] disabled:opacity-50"
              style={{ color: "var(--c-dim)" }}
              title="Give the agent a paper to work from"
            >
              <BookOpen className="h-3.5 w-3.5" /> Paper
            </button>

            <div ref={modeRef} className="relative ml-auto">
              <button
                onClick={() => setModeOpen((v) => !v)}
                className="c-hover flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12.5px]"
                style={{ color: "var(--c-dim)" }}
                title="Agent mode"
              >
                {mode.name} mode
                <ChevronDown
                  className="h-3.5 w-3.5"
                  style={{ color: "var(--c-faint)", transform: "rotate(180deg)" }}
                />
              </button>
              {modeOpen && (
                <div
                  className="c-pop absolute bottom-[calc(100%+8px)] right-0 z-50 w-[290px] p-1.5"
                >
                  {MODES.map((m) => (
                    <button
                      key={m.name}
                      onClick={() => { onAutonomousChange(m.id); setModeOpen(false); }}
                      className="c-item gap-3 px-2.5 py-2"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block text-[13px] font-medium" style={{ color: "var(--c-ink)" }}>
                          {m.name}
                        </span>
                        <span className="mt-0.5 block text-[12px]" style={{ color: "var(--c-dim)" }}>
                          {m.note}
                        </span>
                      </span>
                      {m.id === autonomous && (
                        <Check className="h-3.5 w-3.5 flex-none" style={{ color: "var(--c-acc)" }} />
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>

            {running && (
              <button
                onClick={onStop}
                className="c-btn ml-1"
                style={{ padding: "5px 10px", background: "var(--c-del)", color: "var(--c-red)" }}
                title="Stop the agent"
              >
                <Square className="h-2.5 w-2.5" fill="currentColor" /> Stop
              </button>
            )}
            {(!running || written.trim()) && (
              <button
                onClick={send}
                disabled={!written.trim() || !ready || adding.length > 0}
                className="c-btn-main ml-1"
                style={{ padding: 0, height: 30, width: 30 }}
                aria-label={running ? "Queue" : "Send"}
                title={running ? "Send when the agent finishes" : "Send"}
              >
                <ArrowUp className="h-4 w-4" strokeWidth={2.25} />
              </button>
            )}
          </div>
        </div>
      </div>
    </aside>
  );
}

/** Memoised: while one reply streams in, the finished ones need no re-parse. */
const AssistantText = memo(function AssistantText({ text }: { text: string }) {
  // The agent writes markdown; rendering it raw leaves ** and backticks
  // littered through the transcript.
  return (
    <div className="px-2 text-[14px] leading-[1.65] [overflow-wrap:anywhere]">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={MARKDOWN}>{text}</ReactMarkdown>
    </div>
  );
});

/** The agent has stopped to ask something; it waits until this is answered. */
function QuestionCard({
  request, onAnswer,
}: { request: AgentQuestion; onAnswer: (id: string, answers: string[][] | null) => void }) {
  const [picked, setPicked] = useState<string[][]>(() => request.questions.map(() => []));
  const [typed, setTyped] = useState<string[]>(() => request.questions.map(() => ""));

  const toggle = (q: number, label: string, multiple?: boolean) => {
    setPicked((prev) => prev.map((labels, i) => {
      if (i !== q) return labels;
      if (labels.includes(label)) return labels.filter((l) => l !== label);
      return multiple ? [...labels, label] : [label];
    }));
    if (!multiple) setTyped((prev) => prev.map((t, i) => (i === q ? "" : t)));
  };
  const answers = request.questions.map((_, i) =>
    [...picked[i], ...(typed[i].trim() ? [typed[i].trim()] : [])]);
  const complete = answers.every((a) => a.length > 0);

  return (
    <form
      onSubmit={(e) => { e.preventDefault(); if (complete) onAnswer(request.id, answers); }}
      className="c-rise space-y-3 rounded-xl border px-3.5 py-3"
      style={{ borderColor: "color-mix(in srgb, var(--c-acc) 50%, transparent)", background: "var(--c-elev)" }}
    >
      {request.questions.map((q, i) => (
        <fieldset key={i}>
          <legend className="flex gap-2 text-[13px] font-medium">
            <CircleHelp className="mt-[3px] h-3.5 w-3.5 flex-none" style={{ color: "var(--c-acc)" }} />
            {q.question}
          </legend>
          <div className="mt-2 space-y-1.5">
            {q.options.map((option) => {
              const on = picked[i].includes(option.label);
              return (
                <button
                  key={option.label}
                  type="button"
                  aria-pressed={on}
                  onClick={() => toggle(i, option.label, q.multiple)}
                  className="c-hover block w-full rounded-lg border px-3 py-2 text-left"
                  style={{
                    borderColor: on ? "var(--c-acc)" : "var(--c-line-2)",
                    background: on ? "var(--c-acc-dim)" : undefined,
                  }}
                >
                  <span className="block text-[13px]">{option.label}</span>
                  {option.description && (
                    <span className="block text-[12px]" style={{ color: "var(--c-dim)" }}>
                      {option.description}
                    </span>
                  )}
                </button>
              );
            })}
            {q.custom !== false && (
              <input
                value={typed[i]}
                onChange={(e) => {
                  const text = e.target.value;
                  setTyped((prev) => prev.map((t, k) => (k === i ? text : t)));
                  if (!q.multiple) setPicked((prev) => prev.map((l, k) => (k === i ? [] : l)));
                }}
                placeholder="Or type your own answer"
                aria-label={`Your answer: ${q.question}`}
                className="c-field w-full rounded-lg border px-3 py-2 text-[13px]"
              />
            )}
          </div>
        </fieldset>
      ))}
      <div className="flex gap-1.5">
        <button
          type="submit"
          disabled={!complete}
          className="c-btn-main"
        >
          Answer
        </button>
        <button
          type="button"
          onClick={() => onAnswer(request.id, null)}
          className="c-btn"
        >
          Skip
        </button>
      </div>
    </form>
  );
}

function ToolCard({
  item, onOpenFile,
}: { item: ToolItem; onOpenFile: (path: string) => void }) {
  const name = item.name.toLowerCase();
  const { icon: Icon, color } = iconFor(item.name);
  const args = argsOf(item);
  const title = summarise(item.name, args);
  const ms = duration(item.ms);
  const diff = useMemo(() => diffOf(item.name, args), [item.name, args]);
  const isEdit = EDIT_TOOLS.has(name);
  const isBash = name === "bash" || name === "shell";
  const filePath = FILE_TOOLS.has(name)
    ? (typeof args.filePath === "string" && args.filePath)
      || (typeof args.path === "string" && args.path)
      || patchFiles(typeof args.patchText === "string" ? args.patchText : "")[0]?.path
      || null
    : null;
  const command = typeof args.command === "string" ? args.command : "";

  // Commands and edits show their substance by default; quieter steps
  // (reading, finding) stay a single row.
  const [open, setOpen] = useState(isBash || isEdit);
  const hasBody = Boolean(command || item.output || diff || item.inputText);

  const failed = item.status === "failed";

  return (
    <div>
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={hasBody ? open : undefined}
        className="c-item gap-2.5 px-2 py-1.5"
        disabled={!hasBody}
      >
        {item.status === "running"
          ? <Loader2 className="h-4 w-4 flex-none animate-spin" style={{ color: "var(--c-acc)" }} />
          : <Icon className="h-4 w-4 flex-none" strokeWidth={1.75} style={{ color: failed ? "var(--c-red)" : color }} />}
        <span
          className={`min-w-0 flex-1 truncate ${filePath ? "c-mono text-[12.5px]" : "text-[13px]"}`}
          style={{ color: failed ? "var(--c-red)" : "var(--c-dim)" }}
        >
          {title || item.name}
        </span>
        {item.status !== "running" && (diff ? (
          <span className="flex-none text-[12px] font-medium tabular-nums">
            <span style={{ color: "var(--c-add-ink)" }}>+{diff.adds}</span>{" "}
            <span style={{ color: "var(--c-del-ink)" }}>−{diff.dels}</span>
          </span>
        ) : ms ? (
          <span className="flex-none text-[12px] tabular-nums" style={{ color: "var(--c-faint)" }}>{ms}</span>
        ) : null)}
        {hasBody && (
          <ChevronRight
            className="h-3.5 w-3.5 flex-none transition-transform duration-200"
            style={{ color: "var(--c-faint)", transform: open ? "rotate(90deg)" : undefined }}
          />
        )}
      </button>

      {failed && item.error && (
        <p className="c-mono px-2 pb-1 pl-[34px] text-[12px] [overflow-wrap:anywhere]" style={{ color: "var(--c-red)" }}>
          {item.error}
        </p>
      )}

      {open && diff && (
        <Well>
          <div className="c-mono py-2 text-[12px] leading-[19px]">
            {diff.preview.map((line, i) => (
              <div
                key={i}
                className="truncate px-3"
                style={{
                  background: line.sign === "+" ? "var(--c-add)" : "var(--c-del)",
                  color: line.sign === "+" ? "var(--c-ink)" : "var(--c-dim)",
                }}
              >
                {line.sign} {line.text}
              </div>
            ))}
            {diff.adds + diff.dels > diff.preview.length && (
              <div className="px-3 pt-1" style={{ color: "var(--c-faint)" }}>
                {diff.adds + diff.dels - diff.preview.length} more
              </div>
            )}
          </div>
          {filePath && item.status !== "running" && (
            <WellLink onClick={() => onOpenFile(filePath)}>View changes</WellLink>
          )}
        </Well>
      )}

      {open && !diff && (command || item.inputText || item.output) && (
        <Well>
          <div className="c-mono space-y-1.5 px-3 py-2.5 text-[12px] leading-relaxed">
            {command
              ? <Io text={command} prompt />
              : item.inputText && !FILE_TOOLS.has(name)
                ? <Io text={title || item.inputText} />
                : null}
            {item.status !== "running" && (
              item.output
                ? <Io text={item.output} dim />
                : isBash && <Io text="(no output)" dim />
            )}
          </div>
          {filePath && <WellLink onClick={() => onOpenFile(filePath)}>Open file</WellLink>}
        </Well>
      )}
    </div>
  );
}

/** The detail under a step: what was run and what came back. */
function Well({ children }: { children: ReactNode }) {
  return (
    <div className="c-fade mb-1 ml-[34px] mt-0.5 overflow-hidden rounded-[10px]" style={{ background: "var(--c-bg)" }}>
      {children}
    </div>
  );
}

function WellLink({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button onClick={onClick} className="c-hover w-full px-3 py-2 text-left text-[12.5px]" style={{ color: "var(--c-acc)" }}>
      {children}
    </button>
  );
}

function Io({ text, dim, prompt }: { text: string; dim?: boolean; prompt?: boolean }) {
  return (
    <div className="flex gap-2">
      {prompt && <span aria-hidden className="select-none" style={{ color: "var(--c-acc)" }}>$</span>}
      <pre
        className="max-h-40 min-w-0 flex-1 overflow-auto whitespace-pre-wrap break-words font-[inherit]"
        style={{ color: dim ? "var(--c-dim)" : "var(--c-ink)" }}
      >
        {text.length > 4000 ? `${text.slice(0, 4000)}\n…` : text}
      </pre>
    </div>
  );
}
