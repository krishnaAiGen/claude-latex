"use client";

/**
 * The agent column: transcript, tool cards, plan, approvals, composer.
 *
 * Every card here is built from real event data — `tool.called` carries the
 * structured arguments, `tool.success` the output, and the plan comes from the
 * agent's own todo list. Nothing is placeholder.
 *
 * Approval cards are the load-bearing part: a mutating tool call blocks inside
 * the sandbox until one is answered, so an unanswered card is a stalled agent.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AtSign, Check, ChevronDown, ChevronRight, CircleAlert, Loader2, Square,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import type { AgentTodo, CodeFile, PermissionRequest } from "@/lib/codeApi";
import type { ChatItem } from "@/lib/hooks/useCodeAgent";

interface Props {
  items: ChatItem[];
  pending: PermissionRequest[];
  running: boolean;
  streamError?: string;
  todos: AgentTodo[];
  modelLabel: string;
  files: CodeFile[];
  ready: boolean;
  autonomous: boolean;
  onAutonomousChange: (value: boolean) => void;
  onSend: (text: string) => void;
  onStop: () => void;
  onAnswer: (requestId: string, reply: "once" | "always" | "reject") => void;
  onOpenFile: (path: string) => void;
}

type ToolItem = Extract<ChatItem, { kind: "tool" }>;

const ACTION_VERB: Record<string, string> = {
  edit: "wants to edit",
  bash: "wants to run",
  webfetch: "wants to fetch",
};

const EDIT_TOOLS = new Set(["edit", "write", "patch", "apply_patch", "applypatch", "apply-patch"]);
const FILE_TOOLS = new Set([...EDIT_TOOLS, "read", "view"]);

/**
 * Tools get a solid coloured chip, as in the mockup: BASH on accent, EDIT on
 * blue, quieter tools on the elevated grey.
 */
function chipFor(name: string): { label: string; bg: string; fg: string } {
  const n = name.toLowerCase();
  if (n === "bash" || n === "shell") {
    return { label: "BASH", bg: "var(--c-acc)", fg: "var(--c-bg)" };
  }
  if (EDIT_TOOLS.has(n)) {
    return { label: "EDIT", bg: "var(--c-blue)", fg: "var(--c-bg)" };
  }
  if (n === "read" || n === "view") {
    return { label: "READ", bg: "var(--c-elev-2)", fg: "var(--c-dim)" };
  }
  if (["grep", "glob", "list", "ls", "find"].includes(n)) {
    return { label: "FIND", bg: "var(--c-elev-2)", fg: "var(--c-dim)" };
  }
  if (n === "todowrite") {
    return { label: "PLAN", bg: "var(--c-elev-2)", fg: "var(--c-amber)" };
  }
  return {
    label: (name || "TOOL").slice(0, 8).toUpperCase(),
    bg: "var(--c-elev-2)",
    fg: "var(--c-dim)",
  };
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
    for (const line of block.split("\n")) push(sign, line);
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
      className="c-mono rounded px-1 py-[1px] text-[11px]"
      style={{ background: "var(--c-elev-2)", color: "var(--c-orange)" }}
      {...props}
    />
  ),
  pre: (props: React.ComponentProps<"pre">) => (
    <pre
      className="c-mono mb-2 max-h-56 overflow-auto rounded p-2 text-[11px]"
      style={{ background: "var(--c-bg)", border: "1px solid var(--c-line-2)" }}
      {...props}
    />
  ),
  h1: (props: React.ComponentProps<"h1">) => <p className="mb-1 font-semibold" {...props} />,
  h2: (props: React.ComponentProps<"h2">) => <p className="mb-1 font-semibold" {...props} />,
  h3: (props: React.ComponentProps<"h3">) => <p className="mb-1 font-semibold" {...props} />,
  // GFM tables: without these (and remark-gfm) a status table renders as a
  // wall of pipe characters.
  table: (props: React.ComponentProps<"table">) => (
    <div className="mb-2 overflow-x-auto rounded border" style={{ borderColor: "var(--c-line-2)" }}>
      <table className="w-full border-collapse text-[11.5px]" {...props} />
    </div>
  ),
  th: (props: React.ComponentProps<"th">) => (
    <th
      className="border-b px-2 py-1 text-left font-semibold"
      style={{ borderColor: "var(--c-line-2)", background: "var(--c-elev)" }}
      {...props}
    />
  ),
  td: (props: React.ComponentProps<"td">) => (
    <td
      className="border-b px-2 py-1 align-top last:border-b-0"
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

const MODES = [
  { id: false, name: "Manual", note: "asks before every tool call" },
  { id: true, name: "Auto", note: "acts on its own · edits + safe commands" },
] as const;

export default function CodeAgentPanel({
  items, pending, running, streamError, todos, modelLabel, files, ready,
  autonomous, onAutonomousChange, onSend, onStop, onAnswer, onOpenFile,
}: Props) {
  const [draft, setDraft] = useState("");
  const [filePickerOpen, setFilePickerOpen] = useState(false);
  const [fileQuery, setFileQuery] = useState("");
  const [modeOpen, setModeOpen] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const modeRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items.length, pending.length, running]);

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

  // The live status line names what the agent is actually doing right now
  // rather than a generic "Working…" — mirrors the mockup's "Rewriting X…".
  const runningTool = useMemo(() => {
    for (let i = items.length - 1; i >= 0; i--) {
      const item = items[i];
      if (item.kind === "tool" && item.status === "running") return item;
    }
    return null;
  }, [items]);

  const send = () => {
    const text = draft.trim();
    if (!text || running || !ready) return;
    setDraft("");
    onSend(text);
  };

  const insertFile = (path: string) => {
    setDraft((d) => `${d}${d && !d.endsWith(" ") ? " " : ""}@${path} `);
    setFilePickerOpen(false);
    setFileQuery("");
    inputRef.current?.focus();
  };

  const mode = MODES.find((m) => m.id === autonomous) ?? MODES[0];

  return (
    <aside
      className="flex w-[431px] flex-none flex-col border-l"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      {/* header */}
      <div
        className="flex h-11 flex-none items-center gap-2 border-b px-3.5"
        style={{ borderColor: "var(--c-line)" }}
      >
        <span
          className={`h-1.5 w-1.5 rounded-full ${running ? "c-pulse" : ""}`}
          style={{ background: running ? "var(--c-acc)" : "var(--c-faint)" }}
        />
        <span className="text-[12.5px] font-semibold">Agent</span>
        <span
          className="c-mono rounded border px-1.5 py-[3px] text-[10px]"
          style={{ borderColor: "var(--c-line-2)", color: "var(--c-faint)" }}
        >
          {modelLabel}
        </span>
      </div>

      {/* transcript */}
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3.5">
        {items.length === 0 && (
          <p className="mt-8 px-2 text-center text-[12px]" style={{ color: "var(--c-faint)" }}>
            Ask the agent to build or change something. It works inside this
            project&apos;s sandbox.
          </p>
        )}

        {items.map((item) => {
          if (item.kind === "user") {
            return (
              <div
                key={item.id}
                className="ml-auto max-w-[92%] rounded-[10px] rounded-br-[4px] border px-3 py-2.5"
                style={{ background: "var(--c-elev-2)", borderColor: "var(--c-line-2)" }}
              >
                <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed [text-wrap:pretty]">
                  {item.text}
                </p>
              </div>
            );
          }

          if (item.kind === "reasoning") {
            if (!item.text.trim()) return null;
            const label = thoughtLabel(item.ms);
            return (
              <div key={item.id} className="flex gap-2.5 px-1">
                <span
                  className="mt-[6px] h-[7px] w-[7px] flex-none rounded-full"
                  style={{ background: "var(--c-faint)" }}
                />
                <p className="text-[12px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
                  {label && (
                    <span style={{ color: "var(--c-faint)" }}>{label} — </span>
                  )}
                  {item.text}
                </p>
              </div>
            );
          }

          if (item.kind === "assistant") {
            // The agent writes markdown; rendering it raw leaves ** and
            // backticks littered through the transcript.
            return (
              <div key={item.id} className="px-1 text-[12.5px] leading-relaxed">
                <ReactMarkdown remarkPlugins={[remarkGfm]} components={MARKDOWN}>
                  {item.text}
                </ReactMarkdown>
              </div>
            );
          }

          if (item.kind === "tool") return <ToolCard key={item.id} item={item} onOpenFile={onOpenFile} />;

          return (
            <div
              key={item.id}
              className="flex items-start gap-2 rounded-lg px-3 py-2.5"
              style={{ background: "var(--c-del)" }}
            >
              <CircleAlert className="mt-0.5 h-3.5 w-3.5 flex-none" style={{ color: "var(--c-red)" }} />
              <p className="text-[12px] leading-relaxed" style={{ color: "var(--c-ink)" }}>
                {item.message}
              </p>
            </div>
          );
        })}

        {todos.length > 0 && (
          <div
            className="rounded-[9px] border px-3 py-2.5"
            style={{ borderColor: "var(--c-acc-dim)", background: "var(--c-add)" }}
          >
            <div className="mb-2 flex items-baseline gap-2">
              <span
                className="c-mono text-[9.5px] font-semibold tracking-[0.08em]"
                style={{ color: "var(--c-acc)" }}
              >
                PLAN
              </span>
              <span className="c-mono text-[10.5px]" style={{ color: "var(--c-dim)" }}>
                {planDone} of {todos.length} done
              </span>
            </div>
            <ul className="space-y-1.5">
              {todos.map((todo, i) => {
                const done = todo.status === "completed";
                const active = todo.status === "in_progress";
                return (
                  <li key={`${todo.content}-${i}`} className="flex items-start gap-2">
                    <span className="mt-[2px] flex-none">
                      {done ? (
                        <Check className="h-3 w-3" style={{ color: "var(--c-acc)" }} />
                      ) : active ? (
                        <ChevronRight className="h-3 w-3" style={{ color: "var(--c-acc)" }} />
                      ) : (
                        <span
                          className="ml-[3px] mt-[3px] block h-1.5 w-1.5 rounded-full border"
                          style={{ borderColor: "var(--c-faint)" }}
                        />
                      )}
                    </span>
                    <span
                      className="text-[12px] leading-snug"
                      style={{
                        color: done ? "var(--c-dim)" : active ? "var(--c-ink)" : "var(--c-faint)",
                        textDecoration: done ? "line-through" : "none",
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

        {running && (
          <div className="flex items-center gap-2.5 px-1">
            <Loader2 className="h-3.5 w-3.5 flex-none animate-spin" style={{ color: "var(--c-acc)" }} />
            <span className="min-w-0 flex-1 truncate text-[12.5px]" style={{ color: "var(--c-dim)" }}>
              {runningTool ? (
                <>
                  Running{" "}
                  <span className="c-mono text-[11.5px]" style={{ color: "var(--c-ink)" }}>
                    {summarise(runningTool.name, argsOf(runningTool)) || runningTool.name}
                  </span>
                  …
                </>
              ) : (
                "Thinking…"
              )}
            </span>
          </div>
        )}

        {pending.map((request) => (
          <div
            key={request.id}
            className="rounded-[9px] border px-3 py-3"
            style={{ borderColor: "var(--c-amber)", background: "var(--c-elev)" }}
          >
            <p
              className="c-mono mb-2 text-[10px] font-semibold tracking-[0.08em]"
              style={{ color: "var(--c-amber)" }}
            >
              PERMISSION
            </p>
            <p className="text-[12.5px] [text-wrap:pretty]" style={{ color: "var(--c-ink)" }}>
              The agent {ACTION_VERB[request.action] ?? `wants to ${request.action}`}:
            </p>
            <ul className="mt-1.5 space-y-0.5">
              {request.resources.map((resource) => (
                <li
                  key={resource}
                  className="c-mono truncate text-[11.5px]"
                  style={{ color: "var(--c-dim)" }}
                >
                  {resource}
                </li>
              ))}
            </ul>
            <div className="mt-3 flex flex-wrap gap-1.5">
              <button
                onClick={() => onAnswer(request.id, "once")}
                className="rounded-[5px] px-2.5 py-1.5 text-[11px] font-semibold"
                style={{ background: "var(--c-acc)", color: "var(--c-bg)" }}
              >
                Allow once
              </button>
              <button
                onClick={() => onAnswer(request.id, "always")}
                className="rounded-[5px] border px-2.5 py-1.5 text-[11px] font-medium"
                style={{ borderColor: "var(--c-line-2)", color: "var(--c-dim)" }}
              >
                Always for this repo
              </button>
              <button
                onClick={() => onAnswer(request.id, "reject")}
                className="rounded-[5px] border px-2.5 py-1.5 text-[11px] font-medium"
                style={{ borderColor: "var(--c-line-2)", color: "var(--c-red)" }}
              >
                Deny
              </button>
            </div>
          </div>
        ))}

        {streamError && (
          <p className="px-1 text-[11.5px]" style={{ color: "var(--c-red)" }}>{streamError}</p>
        )}
        <div ref={bottomRef} />
      </div>

      {/* composer */}
      <div className="flex-none px-3 pb-3 pt-2">
        <div
          className="relative rounded-[10px] border"
          style={{
            borderColor: running ? "var(--c-acc)" : "var(--c-line-2)",
            background: "var(--c-elev)",
          }}
        >
          {filePickerOpen && (
            <div
              className="absolute bottom-[calc(100%+6px)] left-0 z-50 max-h-64 w-full overflow-y-auto rounded-lg border py-1 shadow-xl"
              style={{ background: "var(--c-elev)", borderColor: "var(--c-line-2)" }}
            >
              <div className="px-2 pb-1 pt-1">
                <input
                  autoFocus
                  value={fileQuery}
                  onChange={(e) => setFileQuery(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Escape") setFilePickerOpen(false); }}
                  placeholder="Find a file…"
                  className="c-mono w-full rounded border bg-transparent px-2 py-1 text-[11.5px] outline-none"
                  style={{ borderColor: "var(--c-line-2)", color: "var(--c-ink)" }}
                />
              </div>
              {matchingFiles.length === 0 && (
                <p className="px-3 py-2 text-[11.5px]" style={{ color: "var(--c-faint)" }}>
                  No files match.
                </p>
              )}
              {matchingFiles.map((f) => (
                <button
                  key={f.path}
                  onClick={() => insertFile(f.path)}
                  className="block w-full truncate px-3 py-1 text-left"
                  style={{ color: "var(--c-dim)" }}
                >
                  <span className="c-mono text-[11.5px]">{f.path}</span>
                </button>
              ))}
            </div>
          )}

          <textarea
            ref={inputRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
            disabled={!ready}
            rows={3}
            placeholder={ready ? "Queue another message…" : "Waiting for the sandbox…"}
            className="w-full resize-none bg-transparent px-3 py-2.5 text-[12.5px] outline-none disabled:opacity-50"
            style={{ color: "var(--c-ink)" }}
          />

          <div className="flex items-center gap-1.5 px-2 pb-2">
            <button
              onClick={() => setFilePickerOpen((v) => !v)}
              className="c-mono flex items-center gap-1 rounded-[5px] border px-2 py-1.5 text-[10.5px]"
              style={{ borderColor: "var(--c-line-2)", color: "var(--c-faint)" }}
              title="Reference a file"
            >
              <AtSign className="h-3 w-3" /> file
            </button>

            <div ref={modeRef} className="relative ml-auto">
              <button
                onClick={() => setModeOpen((v) => !v)}
                className="c-mono flex items-center gap-1.5 rounded-[5px] border px-2 py-1.5 text-[10.5px] font-medium"
                style={{ borderColor: "var(--c-acc)", color: "var(--c-ink)" }}
                title="Agent mode"
              >
                <span className="h-[5px] w-[5px] rounded-full" style={{ background: "var(--c-acc)" }} />
                {mode.name.toLowerCase()} mode
                <ChevronDown
                  className="h-2.5 w-2.5"
                  style={{ color: "var(--c-faint)", transform: "rotate(180deg)" }}
                />
              </button>
              {modeOpen && (
                <div
                  className="absolute bottom-[calc(100%+8px)] right-0 z-50 w-[262px] rounded-[9px] border p-1.5 shadow-xl"
                  style={{ background: "var(--c-panel)", borderColor: "var(--c-line-2)" }}
                >
                  <p
                    className="c-mono px-2 pb-1.5 pt-1 text-[9.5px] font-semibold tracking-[0.1em]"
                    style={{ color: "var(--c-faint)" }}
                  >
                    AGENT MODE
                  </p>
                  {MODES.map((m) => (
                    <button
                      key={m.name}
                      onClick={() => { onAutonomousChange(m.id); setModeOpen(false); }}
                      className="flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left"
                    >
                      <span
                        className="c-mono w-3 flex-none pt-[1px] text-[11px]"
                        style={{ color: "var(--c-acc)" }}
                      >
                        {m.id === autonomous ? "✓" : ""}
                      </span>
                      <span className="min-w-0">
                        <span className="block text-[12px] font-medium" style={{ color: "var(--c-ink)" }}>
                          {m.name}
                        </span>
                        <span className="c-mono mt-0.5 block text-[10.5px]" style={{ color: "var(--c-faint)" }}>
                          {m.note}
                        </span>
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {running ? (
              <button
                onClick={onStop}
                className="flex h-[26px] w-[26px] items-center justify-center rounded-md"
                style={{ background: "var(--c-red)" }}
                title="Stop the agent"
              >
                <Square className="h-2.5 w-2.5" fill="var(--c-bg)" style={{ color: "var(--c-bg)" }} />
              </button>
            ) : (
              <button
                onClick={send}
                disabled={!draft.trim() || !ready}
                className="rounded-md px-3 py-1.5 text-[11.5px] font-semibold disabled:opacity-30"
                style={{ background: "var(--c-acc)", color: "var(--c-bg)" }}
              >
                Send
              </button>
            )}
          </div>
        </div>
      </div>
    </aside>
  );
}

function ToolCard({
  item, onOpenFile,
}: { item: ToolItem; onOpenFile: (path: string) => void }) {
  const name = item.name.toLowerCase();
  const chip = chipFor(item.name);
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

  // BASH and EDIT cards show their substance by default, as in the mockup;
  // quieter tools (READ, FIND) stay a single collapsed row.
  const [open, setOpen] = useState(isBash || isEdit);
  const hasBody = Boolean(command || item.output || diff || item.inputText);

  return (
    <div
      className="overflow-hidden rounded-[9px] border"
      style={{ borderColor: "var(--c-line)", background: "var(--c-elev)" }}
    >
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-2.5 py-2 text-left"
        disabled={!hasBody}
      >
        <span
          className="c-mono flex-none rounded-[3px] px-[5px] py-[3px] text-[9.5px] font-semibold"
          style={{
            background: item.status === "failed" ? "var(--c-del)" : chip.bg,
            color: item.status === "failed" ? "var(--c-red)" : chip.fg,
          }}
        >
          {chip.label}
        </span>
        <span
          className={`min-w-0 flex-1 truncate text-[12px] ${filePath || isBash ? "c-mono text-[11.5px]" : ""}`}
          style={{ color: "var(--c-ink)" }}
        >
          {title || item.name}
        </span>
        {item.status === "running" ? (
          <Loader2 className="h-3 w-3 flex-none animate-spin" style={{ color: "var(--c-acc)" }} />
        ) : diff ? (
          <span className="c-mono flex-none text-[10px] font-medium">
            <span style={{ color: "var(--c-acc)" }}>+{diff.adds}</span>{" "}
            <span style={{ color: "var(--c-red)" }}>−{diff.dels}</span>
          </span>
        ) : ms ? (
          <span className="c-mono flex-none text-[10px]" style={{ color: "var(--c-faint)" }}>{ms}</span>
        ) : null}
      </button>

      {item.status === "failed" && item.error && (
        <p
          className="c-mono border-t px-2.5 py-1.5 text-[10.5px]"
          style={{ borderColor: "var(--c-line)", color: "var(--c-red)" }}
        >
          {item.error}
        </p>
      )}

      {open && diff && (
        <>
          <div className="c-mono border-t py-1.5 text-[10.5px] leading-[17px]" style={{ borderColor: "var(--c-line)" }}>
            {diff.preview.map((line, i) => (
              <div
                key={i}
                className="truncate px-2.5"
                style={{
                  background: line.sign === "+" ? "var(--c-add)" : "var(--c-del)",
                  color: line.sign === "+" ? "var(--c-ink)" : "var(--c-dim)",
                }}
              >
                {line.sign} {line.text}
              </div>
            ))}
            {diff.adds + diff.dels > diff.preview.length && (
              <div className="px-2.5" style={{ color: "var(--c-faint)" }}>
                … {diff.adds + diff.dels - diff.preview.length} more lines
              </div>
            )}
          </div>
          {filePath && item.status !== "running" && (
            <div className="flex gap-1.5 border-t px-2.5 py-2" style={{ borderColor: "var(--c-line)" }}>
              <button
                onClick={() => onOpenFile(filePath)}
                className="c-mono rounded-[5px] border px-2 py-1 text-[10.5px] font-medium"
                style={{ borderColor: "var(--c-line-2)", color: "var(--c-dim)" }}
              >
                view diff
              </button>
            </div>
          )}
        </>
      )}

      {open && !diff && (command || item.inputText || item.output) && (
        <div className="border-t" style={{ borderColor: "var(--c-line)" }}>
          {command
            ? <IoRow label="IN" text={command} />
            : item.inputText && !FILE_TOOLS.has(name)
              ? <IoRow label="IN" text={title || item.inputText} />
              : null}
          {item.status !== "running" && (
            item.output
              ? <IoRow label="OUT" text={item.output} dim />
              : isBash && <IoRow label="OUT" text="(no output)" dim />
          )}
          {filePath && (
            <div className="flex gap-1.5 px-2.5 pb-2">
              <button
                onClick={() => onOpenFile(filePath)}
                className="c-mono rounded-[5px] border px-2 py-1 text-[10.5px] font-medium"
                style={{ borderColor: "var(--c-line-2)", color: "var(--c-dim)" }}
              >
                open file
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function IoRow({ label, text, dim }: { label: string; text: string; dim?: boolean }) {
  return (
    <div className="flex gap-2 px-2.5 py-1.5">
      <span
        className="c-mono w-7 flex-none pt-[1px] text-[9.5px]"
        style={{ color: "var(--c-faint)" }}
      >
        {label}
      </span>
      <pre
        className="c-mono max-h-40 min-w-0 flex-1 overflow-auto whitespace-pre-wrap break-words text-[10.5px] leading-relaxed"
        style={{ color: dim ? "var(--c-dim)" : "var(--c-ink)" }}
      >
        {text.length > 4000 ? `${text.slice(0, 4000)}\n…` : text}
      </pre>
    </div>
  );
}
