"use client";

/**
 * Agent chat for code mode, including the approval cards.
 *
 * An approval card is not decoration: every mutating tool call blocks inside
 * the sandbox until it is answered, so an unanswered card is a stalled agent.
 * Autonomous mode answers them server-side instead (see the driver in
 * backend/app/routers/code.py), which is why closing the tab does not strand a
 * run mid-turn.
 */
import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, CircleAlert, Loader2, Square, Wrench, X } from "lucide-react";

import { interrupt, sendMessage } from "@/lib/codeApi";
import { useCodeAgent } from "@/lib/hooks/useCodeAgent";

interface Props {
  projectId: string;
  ready: boolean;
  /** Called when the agent touches the filesystem, so the tree can refresh. */
  onFilesChanged?: () => void;
}

const ACTION_LABEL: Record<string, string> = {
  edit: "wants to edit",
  bash: "wants to run",
  webfetch: "wants to fetch",
};

export default function CodeChat({ projectId, ready, onFilesChanged }: Props) {
  const { items, pending, running, streamError, answer, markRunning, markStopped } =
    useCodeAgent(projectId, ready);
  const [draft, setDraft] = useState("");
  const [autonomous, setAutonomous] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  // Count *settled* tool calls, not started ones. A tool that is still running
  // has not written anything yet, and an edit blocked on an approval has not
  // either — refreshing then shows a tree that is still missing the new file.
  const settledTools = items.filter((i) => i.kind === "tool" && i.status !== "running").length;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [items, pending]);

  // The agent edits files directly in the sandbox, so the tree goes stale
  // whenever a tool call settles or a turn ends.
  useEffect(() => {
    if (settledTools > 0) onFilesChanged?.();
  }, [settledTools, onFilesChanged]);

  useEffect(() => {
    if (!running) onFilesChanged?.();
  }, [running, onFilesChanged]);

  const send = async () => {
    const text = draft.trim();
    if (!text || running || !ready) return;
    setDraft("");
    setSendError(null);
    markRunning();
    try {
      await sendMessage(projectId, text, autonomous ? "autonomous" : "manual");
    } catch (err) {
      setSendError((err as Error).message);
      markStopped();
    }
  };

  const stop = async () => {
    try {
      await interrupt(projectId);
    } finally {
      markStopped();
    }
  };

  return (
    <div className="flex h-full flex-col bg-[var(--bg)]">
      <div className="flex items-center justify-between border-b border-[var(--rule)] px-3 py-2">
        <span className="text-xs font-medium text-[var(--ink-2)]">Agent</span>
        <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-[var(--ink-3)]">
          <input
            type="checkbox"
            checked={autonomous}
            onChange={(e) => setAutonomous(e.target.checked)}
            className="h-3 w-3 accent-[var(--accent)]"
          />
          Autonomous
        </label>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        {items.length === 0 && (
          <p className="mt-6 text-center text-xs text-[var(--ink-3)]">
            Ask the agent to build or change something. It works inside this
            project&apos;s sandbox.
          </p>
        )}

        {items.map((item) => {
          if (item.kind === "user") {
            return (
              <div key={item.id} className="ml-6 rounded-lg bg-[var(--bg-3)]/70 px-3 py-2">
                <p className="whitespace-pre-wrap text-xs text-[var(--ink)]">{item.text}</p>
              </div>
            );
          }
          if (item.kind === "assistant") {
            return (
              <p key={item.id} className="whitespace-pre-wrap px-1 text-xs leading-relaxed text-[var(--ink-2)]">
                {item.text}
              </p>
            );
          }
          if (item.kind === "tool") {
            return <ToolRow key={item.id} item={item} />;
          }
          return (
            <div key={item.id} className="flex items-start gap-2 rounded-lg bg-red-950/40 px-3 py-2">
              <CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--err)]" />
              <p className="text-xs text-red-200">{item.message}</p>
            </div>
          );
        })}

        {pending.map((request) => (
          <div key={request.id} className="rounded-lg border border-amber-700/50 bg-amber-950/30 p-3">
            <p className="text-xs text-amber-100">
              The agent {ACTION_LABEL[request.action] ?? `wants to ${request.action}`}:
            </p>
            <ul className="mt-1.5 space-y-0.5">
              {request.resources.map((resource) => (
                <li key={resource} className="truncate font-mono text-[11px] text-amber-200/90">
                  {resource}
                </li>
              ))}
            </ul>
            <div className="mt-2.5 flex gap-2">
              <button
                onClick={() => answer(request.id, "once")}
                className="flex items-center gap-1 rounded bg-[var(--accent)] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-[var(--accent)]"
              >
                <Check className="h-3 w-3" /> Allow
              </button>
              <button
                onClick={() => answer(request.id, "always")}
                className="rounded bg-[var(--bg-3)] px-2.5 py-1 text-[11px] text-[var(--ink)] hover:bg-[var(--rule)]"
              >
                Always
              </button>
              <button
                onClick={() => answer(request.id, "reject")}
                className="flex items-center gap-1 rounded bg-[var(--bg-3)] px-2.5 py-1 text-[11px] text-[var(--ink-2)] hover:bg-[var(--bg-3)]"
              >
                <X className="h-3 w-3" /> Reject
              </button>
            </div>
          </div>
        ))}

        {(streamError || sendError) && (
          <p className="px-1 text-[11px] text-[var(--err)]">{streamError ?? sendError}</p>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="border-t border-[var(--rule)] p-2">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          disabled={!ready}
          rows={3}
          placeholder={ready ? "Ask the agent to build something…" : "Waiting for the sandbox…"}
          className="w-full resize-none rounded bg-[var(--bg-2)] px-2.5 py-2 text-xs text-[var(--ink)] placeholder:text-[var(--ink-4)] focus:outline-none focus:ring-1 focus:ring-[var(--accent)] disabled:opacity-50"
        />
        <div className="mt-1.5 flex items-center justify-between">
          <span className="text-[10px] text-[var(--ink-4)]">
            {running ? "Agent is working…" : "Enter to send"}
          </span>
          {running ? (
            <button
              onClick={stop}
              className="flex items-center gap-1 rounded bg-[var(--bg-3)] px-2.5 py-1 text-[11px] text-[var(--ink-2)] hover:bg-[var(--bg-3)]"
            >
              <Square className="h-3 w-3" /> Stop
            </button>
          ) : (
            <button
              onClick={send}
              disabled={!draft.trim() || !ready}
              className="rounded bg-[var(--accent)] px-3 py-1 text-[11px] font-medium text-white disabled:opacity-30"
            >
              Send
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function ToolRow({ item }: { item: Extract<ChatItemLike, { kind: "tool" }> }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="rounded border border-[var(--rule)] bg-[var(--bg-2)]/60">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left"
      >
        <ChevronRight className={`h-3 w-3 shrink-0 text-[var(--ink-4)] transition-transform ${open ? "rotate-90" : ""}`} />
        {item.status === "running" ? (
          <Loader2 className="h-3 w-3 shrink-0 animate-spin text-blue-400" />
        ) : (
          <Wrench className={`h-3 w-3 shrink-0 ${item.status === "failed" ? "text-[var(--err)]" : "text-[var(--accent)]"}`} />
        )}
        <span className="font-mono text-[11px] text-[var(--ink-2)]">{item.name || "tool"}</span>
        {item.status === "failed" && (
          <span className="ml-auto truncate text-[10px] text-[var(--err)]">{item.error}</span>
        )}
      </button>
      {open && item.input && (
        <pre className="max-h-48 overflow-auto border-t border-[var(--rule)] px-2.5 py-1.5 font-mono text-[10px] text-[var(--ink-3)]">
          {item.input}
        </pre>
      )}
    </div>
  );
}

type ChatItemLike = ReturnType<typeof useCodeAgent>["items"][number];
