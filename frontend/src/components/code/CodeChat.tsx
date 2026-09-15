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
    <div className="flex h-full flex-col bg-neutral-950">
      <div className="flex items-center justify-between border-b border-neutral-800 px-3 py-2">
        <span className="text-xs font-medium text-neutral-300">Agent</span>
        <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-neutral-400">
          <input
            type="checkbox"
            checked={autonomous}
            onChange={(e) => setAutonomous(e.target.checked)}
            className="h-3 w-3 accent-emerald-500"
          />
          Autonomous
        </label>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        {items.length === 0 && (
          <p className="mt-6 text-center text-xs text-neutral-500">
            Ask the agent to build or change something. It works inside this
            project&apos;s sandbox.
          </p>
        )}

        {items.map((item) => {
          if (item.kind === "user") {
            return (
              <div key={item.id} className="ml-6 rounded-lg bg-neutral-800/70 px-3 py-2">
                <p className="whitespace-pre-wrap text-xs text-neutral-100">{item.text}</p>
              </div>
            );
          }
          if (item.kind === "assistant") {
            return (
              <p key={item.id} className="whitespace-pre-wrap px-1 text-xs leading-relaxed text-neutral-300">
                {item.text}
              </p>
            );
          }
          if (item.kind === "tool") {
            return <ToolRow key={item.id} item={item} />;
          }
          return (
            <div key={item.id} className="flex items-start gap-2 rounded-lg bg-red-950/40 px-3 py-2">
              <CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-400" />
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
                className="flex items-center gap-1 rounded bg-emerald-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-emerald-500"
              >
                <Check className="h-3 w-3" /> Allow
              </button>
              <button
                onClick={() => answer(request.id, "always")}
                className="rounded bg-neutral-700 px-2.5 py-1 text-[11px] text-neutral-100 hover:bg-neutral-600"
              >
                Always
              </button>
              <button
                onClick={() => answer(request.id, "reject")}
                className="flex items-center gap-1 rounded bg-neutral-800 px-2.5 py-1 text-[11px] text-neutral-300 hover:bg-neutral-700"
              >
                <X className="h-3 w-3" /> Reject
              </button>
            </div>
          </div>
        ))}

        {(streamError || sendError) && (
          <p className="px-1 text-[11px] text-red-400">{streamError ?? sendError}</p>
        )}
        <div ref={bottomRef} />
      </div>

      <div className="border-t border-neutral-800 p-2">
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
          className="w-full resize-none rounded bg-neutral-900 px-2.5 py-2 text-xs text-neutral-100 placeholder:text-neutral-600 focus:outline-none focus:ring-1 focus:ring-neutral-600 disabled:opacity-50"
        />
        <div className="mt-1.5 flex items-center justify-between">
          <span className="text-[10px] text-neutral-600">
            {running ? "Agent is working…" : "Enter to send"}
          </span>
          {running ? (
            <button
              onClick={stop}
              className="flex items-center gap-1 rounded bg-neutral-800 px-2.5 py-1 text-[11px] text-neutral-200 hover:bg-neutral-700"
            >
              <Square className="h-3 w-3" /> Stop
            </button>
          ) : (
            <button
              onClick={send}
              disabled={!draft.trim() || !ready}
              className="rounded bg-neutral-100 px-3 py-1 text-[11px] font-medium text-neutral-900 disabled:opacity-30"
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
    <div className="rounded border border-neutral-800 bg-neutral-900/60">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left"
      >
        <ChevronRight className={`h-3 w-3 shrink-0 text-neutral-600 transition-transform ${open ? "rotate-90" : ""}`} />
        {item.status === "running" ? (
          <Loader2 className="h-3 w-3 shrink-0 animate-spin text-blue-400" />
        ) : (
          <Wrench className={`h-3 w-3 shrink-0 ${item.status === "failed" ? "text-red-400" : "text-emerald-400"}`} />
        )}
        <span className="font-mono text-[11px] text-neutral-300">{item.name || "tool"}</span>
        {item.status === "failed" && (
          <span className="ml-auto truncate text-[10px] text-red-400">{item.error}</span>
        )}
      </button>
      {open && item.input && (
        <pre className="max-h-48 overflow-auto border-t border-neutral-800 px-2.5 py-1.5 font-mono text-[10px] text-neutral-400">
          {item.input}
        </pre>
      )}
    </div>
  );
}

type ChatItemLike = ReturnType<typeof useCodeAgent>["items"][number];
