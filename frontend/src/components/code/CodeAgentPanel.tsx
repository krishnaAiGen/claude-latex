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
  AtSign, Check, ChevronRight, CircleAlert, Loader2, Square,
} from "lucide-react";
import ReactMarkdown from "react-markdown";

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

const ACTION_VERB: Record<string, string> = {
  edit: "wants to edit",
  bash: "wants to run",
  webfetch: "wants to fetch",
};

/** Tools get a coloured chip; the label is the tool's own name, uppercased. */
function chipFor(name: string): { label: string; tint: string } {
  const n = name.toLowerCase();
  if (n === "bash" || n === "shell") return { label: "BASH", tint: "var(--c-acc)" };
  if (n === "edit" || n === "write" || n === "patch") return { label: "EDIT", tint: "var(--c-violet)" };
  if (n === "read" || n === "view") return { label: "READ", tint: "var(--c-dim)" };
  if (n === "grep" || n === "glob" || n === "list") return { label: "FIND", tint: "var(--c-dim)" };
  if (n === "todowrite") return { label: "PLAN", tint: "var(--c-amber)" };
  return { label: (name || "TOOL").slice(0, 8).toUpperCase(), tint: "var(--c-dim)" };
}

/** A one-line summary of what a tool was asked to do. */
function summarise(name: string, input: Record<string, unknown>, fallback: string): string {
  const pick = (...keys: string[]) => {
    for (const k of keys) {
      const v = input[k];
      if (typeof v === "string" && v.trim()) return v;
    }
    return "";
  };
  const n = name.toLowerCase();
  if (n === "bash" || n === "shell") return pick("description", "command") || fallback;
  if (["edit", "write", "patch", "read", "view"].includes(n)) {
    return pick("filePath", "path", "file") || fallback;
  }
  if (n === "todowrite") {
    // The raw argument is the entire plan as JSON. The plan card renders it
    // properly further down, so dumping it here is just noise.
    const todos = input.todos;
    const count = Array.isArray(todos) ? todos.length : 0;
    return count ? `Updated the plan (${count} items)` : "Updated the plan";
  }
  return pick("description", "pattern", "query", "command", "filePath", "path") || fallback;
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
};

function duration(ms?: number): string | null {
  if (!ms || ms < 0) return null;
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`;
}

export default function CodeAgentPanel({
  items, pending, running, streamError, todos, modelLabel, files, ready,
  autonomous, onAutonomousChange, onSend, onStop, onAnswer, onOpenFile,
}: Props) {
  const [draft, setDraft] = useState("");
  const [filePickerOpen, setFilePickerOpen] = useState(false);
  const [fileQuery, setFileQuery] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items.length, pending.length, running]);

  const planDone = todos.filter((t) => t.status === "completed").length;
  const matchingFiles = useMemo(() => {
    const q = fileQuery.trim().toLowerCase();
    const pool = q ? files.filter((f) => f.path.toLowerCase().includes(q)) : files;
    return pool.slice(0, 40);
  }, [files, fileQuery]);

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
        <label className="ml-auto flex cursor-pointer items-center gap-1.5">
          <input
            type="checkbox"
            checked={autonomous}
            onChange={(e) => onAutonomousChange(e.target.checked)}
            className="h-3 w-3"
            style={{ accentColor: "var(--c-acc)" }}
          />
          <span className="c-mono text-[10.5px]" style={{ color: "var(--c-dim)" }}>
            autonomous
          </span>
        </label>
      </div>

      {/* transcript */}
      <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-3">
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
                className="rounded-lg px-3 py-2.5"
                style={{ background: "var(--c-elev)", border: "1px solid var(--c-line-2)" }}
              >
                <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed">{item.text}</p>
              </div>
            );
          }

          if (item.kind === "reasoning") {
            return (
              <div key={item.id} className="flex gap-2 px-1">
                <span
                  className="mt-[7px] h-1.5 w-1.5 flex-none rounded-full"
                  style={{ background: "var(--c-faint)" }}
                />
                <p className="text-[12px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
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
                <ReactMarkdown components={MARKDOWN}>{item.text}</ReactMarkdown>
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
            className="rounded-lg border px-3 py-2.5"
            style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
          >
            <div className="mb-2 flex items-baseline gap-2">
              <span
                className="c-mono rounded px-1.5 py-[2px] text-[9.5px] font-semibold"
                style={{ background: "var(--c-acc-dim)", color: "var(--c-acc)" }}
              >
                PLAN
              </span>
              <span className="c-mono text-[10.5px]" style={{ color: "var(--c-faint)" }}>
                {planDone} of {todos.length} done
              </span>
            </div>
            <ul className="space-y-1">
              {todos.map((todo, i) => {
                const done = todo.status === "completed";
                const active = todo.status === "in_progress";
                return (
                  <li key={`${todo.content}-${i}`} className="flex items-start gap-1.5">
                    <span className="mt-[3px] flex-none">
                      {done ? (
                        <Check className="h-3 w-3" style={{ color: "var(--c-add-ink)" }} />
                      ) : active ? (
                        <ChevronRight className="h-3 w-3" style={{ color: "var(--c-acc)" }} />
                      ) : (
                        <span
                          className="ml-[3px] block h-1.5 w-1.5 rounded-full border"
                          style={{ borderColor: "var(--c-faint)" }}
                        />
                      )}
                    </span>
                    <span
                      className="text-[12px] leading-snug"
                      style={{
                        color: done ? "var(--c-faint)" : active ? "var(--c-ink)" : "var(--c-dim)",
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
          <div className="flex items-center gap-2 px-1">
            <Loader2 className="h-3.5 w-3.5 animate-spin" style={{ color: "var(--c-acc)" }} />
            <span className="text-[12px]" style={{ color: "var(--c-dim)" }}>
              Working…
            </span>
          </div>
        )}

        {pending.map((request) => (
          <div
            key={request.id}
            className="rounded-lg border-2 px-3 py-3"
            style={{ borderColor: "var(--c-amber)", background: "var(--c-bg)" }}
          >
            <p
              className="c-mono mb-1.5 text-[9.5px] font-semibold tracking-wide"
              style={{ color: "var(--c-amber)" }}
            >
              PERMISSION
            </p>
            <p className="text-[12.5px]" style={{ color: "var(--c-ink)" }}>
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
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                onClick={() => onAnswer(request.id, "once")}
                className="rounded px-2.5 py-1.5 text-[11.5px] font-semibold"
                style={{ background: "var(--c-acc)", color: "#fff" }}
              >
                Allow once
              </button>
              <button
                onClick={() => onAnswer(request.id, "always")}
                className="rounded border px-2.5 py-1.5 text-[11.5px]"
                style={{ borderColor: "var(--c-line-2)", color: "var(--c-dim)" }}
              >
                Always for this repo
              </button>
              <button
                onClick={() => onAnswer(request.id, "reject")}
                className="rounded border px-2.5 py-1.5 text-[11.5px]"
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
      <div className="flex-none border-t p-2.5" style={{ borderColor: "var(--c-line)" }}>
        <div
          className="relative rounded-lg border"
          style={{
            borderColor: running ? "var(--c-acc)" : "var(--c-line-2)",
            background: "var(--c-bg)",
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
              className="c-mono flex items-center gap-1 rounded border px-2 py-1 text-[10.5px]"
              style={{ borderColor: "var(--c-line-2)", color: "var(--c-dim)" }}
              title="Reference a file"
            >
              <AtSign className="h-3 w-3" /> file
            </button>

            <span
              className="c-mono ml-auto text-[10.5px]"
              style={{ color: "var(--c-faint)" }}
            >
              {autonomous ? "auto" : "manual"}
            </span>

            {running ? (
              <button
                onClick={onStop}
                className="flex h-6 w-6 items-center justify-center rounded"
                style={{ background: "var(--c-red)", color: "#fff" }}
                title="Stop the agent"
              >
                <Square className="h-3 w-3" fill="currentColor" />
              </button>
            ) : (
              <button
                onClick={send}
                disabled={!draft.trim() || !ready}
                className="rounded px-3 py-1 text-[11.5px] font-semibold disabled:opacity-30"
                style={{ background: "var(--c-acc)", color: "#fff" }}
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
}: { item: Extract<ChatItem, { kind: "tool" }>; onOpenFile: (path: string) => void }) {
  const [open, setOpen] = useState(false);
  const chip = chipFor(item.name);
  const title = summarise(item.name, item.input, item.inputText.slice(0, 120));
  const ms = duration(item.ms);
  const isFile = ["edit", "write", "patch", "read", "view"].includes(item.name.toLowerCase());
  const filePath = isFile ? title : null;
  const command = typeof item.input.command === "string" ? item.input.command : "";

  return (
    <div
      className="overflow-hidden rounded-lg border"
      style={{ borderColor: "var(--c-line-2)", background: "var(--c-bg)" }}
    >
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 px-2.5 py-2 text-left"
      >
        <span
          className="c-mono flex-none rounded px-1.5 py-[2px] text-[9.5px] font-semibold"
          style={{
            background: item.status === "failed" ? "var(--c-del)" : "var(--c-elev-2)",
            color: item.status === "failed" ? "var(--c-red)" : chip.tint,
          }}
        >
          {chip.label}
        </span>
        <span
          className="c-mono min-w-0 flex-1 truncate text-[11.5px]"
          style={{ color: "var(--c-ink)" }}
        >
          {title || item.name}
        </span>
        {item.status === "running" ? (
          <Loader2 className="h-3 w-3 flex-none animate-spin" style={{ color: "var(--c-acc)" }} />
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

      {open && (
        <div className="border-t" style={{ borderColor: "var(--c-line)" }}>
          {command && <IoRow label="IN" text={command} />}
          {!command && item.inputText && <IoRow label="IN" text={item.inputText} />}
          {item.output && <IoRow label="OUT" text={item.output} dim />}
          {filePath && (
            <div className="flex gap-2 px-2.5 py-1.5">
              <button
                onClick={() => onOpenFile(filePath)}
                className="c-mono rounded border px-2 py-1 text-[10.5px]"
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
