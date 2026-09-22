/**
 * Reduces opencode's event stream into renderable chat state.
 *
 * The stream is fine-grained (start/delta/end per text block, per tool input),
 * so the reducer's job is to fold it back into the handful of things a chat UI
 * shows: user turns, assistant text, tool calls with their status, pending
 * approvals, and errors.
 *
 * Two details carry weight:
 *
 *   * `durable.seq` is tracked as a resume cursor. On reconnect we pass it back
 *     so a dropped connection picks up mid-run rather than replaying the turn.
 *   * `permission.v2.asked` arrives from the backend's merged stream (opencode
 *     publishes it only on its global feed). Each one blocks the agent until
 *     answered, so a dropped approval is a hung agent, not a cosmetic glitch.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import {
  type AgentEvent,
  type AgentTodo,
  type PermissionRequest,
  listPendingPermissions,
  loadHistory,
  loadTodos,
  replyPermission,
  streamAgent,
} from "@/lib/codeApi";

export type ChatItem =
  | { kind: "user"; id: string; text: string }
  | { kind: "assistant"; id: string; text: string }
  | { kind: "reasoning"; id: string; text: string; ms?: number }
  | {
      kind: "tool";
      id: string;
      name: string;
      /** Structured arguments from `tool.called` — a command, a file path, … */
      input: Record<string, unknown>;
      /** Raw streamed input, the only thing available before `tool.called`. */
      inputText: string;
      output: string;
      status: "running" | "success" | "failed";
      error?: string;
      ms?: number;
    }
  | { kind: "error"; id: string; message: string };

interface AgentState {
  items: ChatItem[];
  pending: PermissionRequest[];
  running: boolean;
  lastSeq?: number;
  streamError?: string;
  /** requestID -> callID, so a reply can be attributed to its tool call. */
  gatedBy: Record<string, string>;
}

const EMPTY: AgentState = { items: [], pending: [], running: false, gatedBy: {} };

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

type ToolItem = Extract<ChatItem, { kind: "tool" }> & { startedAt?: number };

/** The tool item for `id`, or a blank one — events can arrive out of order. */
function existingTool(state: AgentState, id: string): ToolItem {
  const found = state.items.find((i) => i.id === id);
  if (found && found.kind === "tool") return found as ToolItem;
  return { kind: "tool", id, name: "", input: {}, inputText: "", output: "", status: "running" };
}

/**
 * Best-effort text for a tool's output row.
 *
 * `tool.success` carries several shapes depending on the tool, so this prefers
 * the most human-readable and falls back rather than rendering `[object Object]`.
 */
function toolOutput(data: Record<string, unknown>): string {
  if (typeof data.result === "string") return data.result;
  const content = data.content;
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    const text = content
      .map((part) => (typeof part === "string" ? part : str((part as Record<string, unknown>)?.text)))
      .filter(Boolean)
      .join("\n");
    if (text) return text;
  }
  if (data.structured && typeof data.structured === "object") {
    const s = data.structured as Record<string, unknown>;
    if (typeof s.output === "string") return s.output;
    if (typeof s.stdout === "string") return s.stdout;
    try {
      return JSON.stringify(s, null, 2);
    } catch {
      return "";
    }
  }
  return "";
}

/** Fold one event into the running state. Pure, so history and live share it. */
function reduce(state: AgentState, event: AgentEvent): AgentState {
  const data = (event.data ?? {}) as Record<string, unknown>;
  const seq = event.durable?.seq;
  const next: AgentState = {
    ...state,
    items: state.items,
    lastSeq: seq != null ? Math.max(seq, state.lastSeq ?? 0) : state.lastSeq,
  };

  const upsert = (item: ChatItem): ChatItem[] => {
    const at = next.items.findIndex((i) => i.id === item.id);
    if (at === -1) return [...next.items, item];
    const copy = next.items.slice();
    copy[at] = item;
    return copy;
  };

  switch (event.type) {
    case "session.next.prompt.admitted": {
      const prompt = (data.prompt ?? {}) as Record<string, unknown>;
      const id = `user:${str(data.messageID) || String(seq ?? next.items.length)}`;
      next.items = upsert({ kind: "user", id, text: str(prompt.text) });
      next.running = true;
      return next;
    }

    case "session.next.text.delta":
    case "session.next.text.ended": {
      const id = `text:${str(data.messageID)}:${str(data.partID) || "0"}`;
      const existing = next.items.find((i) => i.id === id);
      const prior = existing && existing.kind === "assistant" ? existing.text : "";
      // A delta appends; an `ended` carries the full text and replaces, which
      // also repairs any delta lost across a reconnect.
      const text = event.type === "session.next.text.ended"
        ? (str(data.text) || prior)
        : prior + str(data.text);
      next.items = upsert({ kind: "assistant", id, text });
      return next;
    }

    case "session.next.reasoning.started": {
      // Remember when the thought began so the ended event can report a real
      // "Thought for Ns". The item is created empty; the panel hides it until
      // deltas or the final text arrive.
      const key = str(data.reasoningID) || str(data.assistantMessageID);
      if (!key) return next;
      const id = `reason:${key}`;
      const startedAt = typeof data.timestamp === "number" ? data.timestamp : undefined;
      next.items = upsert({ kind: "reasoning", id, text: "", startedAt } as ChatItem);
      return next;
    }

    case "session.next.reasoning.delta": {
      const key = str(data.reasoningID) || str(data.assistantMessageID);
      if (!key) return next;
      const id = `reason:${key}`;
      const existing = next.items.find((i) => i.id === id);
      const prior = existing && existing.kind === "reasoning" ? existing : null;
      next.items = upsert({
        ...(prior ?? { kind: "reasoning" as const, id }),
        id,
        kind: "reasoning",
        text: (prior?.text ?? "") + str(data.text),
      } as ChatItem);
      return next;
    }

    case "session.next.reasoning.ended": {
      const key = str(data.reasoningID) || str(data.assistantMessageID);
      const id = key ? `reason:${key}` : `reason:${seq ?? 0}`;
      const existing = next.items.find((i) => i.id === id);
      const prior = existing && existing.kind === "reasoning"
        ? (existing as Extract<ChatItem, { kind: "reasoning" }> & { startedAt?: number })
        : null;
      const text = (str(data.text) || prior?.text || "").trim();
      if (!text) return next;
      const ended = typeof data.timestamp === "number" ? data.timestamp : undefined;
      const ms = prior?.startedAt && ended && ended >= prior.startedAt
        ? ended - prior.startedAt
        : prior?.ms;
      next.items = upsert({ kind: "reasoning", id, text, ms });
      return next;
    }

    case "session.next.tool.input.started": {
      const id = `tool:${str(data.callID)}`;
      next.items = upsert({
        kind: "tool", id, name: str(data.name),
        input: {}, inputText: "", output: "", status: "running",
      });
      return next;
    }

    case "session.next.tool.input.ended": {
      const id = `tool:${str(data.callID)}`;
      const prior = existingTool(next, id);
      next.items = upsert({
        ...prior,
        id,
        name: prior.name || str(data.name),
        inputText: str(data.text),
      });
      return next;
    }

    case "session.next.tool.called": {
      // The first event carrying structured arguments and a start time.
      const id = `tool:${str(data.callID)}`;
      const prior = existingTool(next, id);
      next.items = upsert({
        ...prior,
        id,
        name: str(data.tool) || prior.name,
        input: (data.input ?? {}) as Record<string, unknown>,
        startedAt: typeof data.timestamp === "number" ? data.timestamp : prior.startedAt,
      } as ChatItem & { startedAt?: number });
      return next;
    }

    case "session.next.tool.success":
    case "session.next.tool.failed": {
      const id = `tool:${str(data.callID)}`;
      const existing = next.items.find((i) => i.id === id);
      if (!existing || existing.kind !== "tool") return next;
      const failed = event.type === "session.next.tool.failed";
      const error = (data.error ?? {}) as Record<string, unknown>;
      const started = (existing as { startedAt?: number }).startedAt;
      const ended = typeof data.timestamp === "number" ? data.timestamp : undefined;
      next.items = upsert({
        ...existing,
        status: failed ? "failed" : "success",
        error: failed ? str(error.message) : undefined,
        output: failed ? "" : toolOutput(data),
        ms: started && ended && ended >= started ? ended - started : existing.ms,
      });
      return next;
    }

    case "permission.v2.asked": {
      const id = str(data.id);
      const source = (data.source ?? {}) as Record<string, unknown>;
      const callID = str(source.callID);
      if (callID) next.gatedBy = { ...next.gatedBy, [id]: callID };
      if (!id || next.pending.some((p) => p.id === id)) return next;
      next.pending = [...next.pending, {
        id,
        action: str(data.action),
        resources: Array.isArray(data.resources) ? (data.resources as string[]) : [],
        sessionID: str(data.sessionID),
      }];
      return next;
    }

    case "permission.v2.replied": {
      const id = str(data.requestID);
      next.pending = next.pending.filter((p) => p.id !== id);
      // Restart the tool's clock at the moment it was approved. Otherwise its
      // reported duration is mostly however long the human took to click, which
      // reads as a pathologically slow command.
      const callID = next.gatedBy[id];
      const at = typeof data.timestamp === "number" ? data.timestamp : undefined;
      if (callID && at) {
        const toolId = `tool:${callID}`;
        const existing = next.items.find((i) => i.id === toolId);
        if (existing && existing.kind === "tool") {
          next.items = upsert({ ...existing, startedAt: at } as ChatItem);
        }
      }
      return next;
    }

    case "session.next.step.failed": {
      const error = (data.error ?? {}) as Record<string, unknown>;
      next.items = [...next.items, {
        kind: "error",
        id: `error:${str(data.assistantMessageID)}:${seq ?? 0}`,
        message: str(error.message) || "The agent hit an error.",
      }];
      next.running = false;
      return next;
    }

    case "session.next.step.ended":
    case "session.next.session.idle":
      next.running = false;
      return next;

    case "sandbox.error":
      next.streamError = str(data.message) || "Lost contact with the sandbox.";
      next.running = false;
      return next;

    default:
      return next;
  }
}

export function useCodeAgent(projectId: string, enabled: boolean) {
  const [state, setState] = useState<AgentState>(EMPTY);
  // Bumped whenever the agent session is replaced. A live stream is bound to
  // one session id; when `chat/send` starts a fresh session (because the old
  // one vanished with its sandbox), the existing stream is watching a dead
  // one and would sit silent forever.
  const [epoch, setEpoch] = useState(0);
  const sessionRef = useRef<string | null>(null);
  const closeRef = useRef<(() => void) | null>(null);
  // Read in the stream's error handler without making it a re-subscribe
  // dependency — otherwise every event would tear down and rebuild the stream.
  const seqRef = useRef<number | undefined>(undefined);
  seqRef.current = state.lastSeq;

  // Rebuild the conversation from the durable log on mount.
  useEffect(() => {
    if (!enabled || !projectId) return;
    let cancelled = false;
    (async () => {
      try {
        const { events, sessionId } = await loadHistory(projectId);
        if (cancelled) return;
        sessionRef.current = sessionId;
        setState((prev) => {
          // History replaces rather than merges: it is the authoritative record
          // and merging risks double-rendering a turn already streamed in.
          const rebuilt = events.reduce(reduce, EMPTY);
          return { ...rebuilt, pending: prev.pending, running: false };
        });
      } catch {
        /* no session yet is the normal first-open case */
      }
    })();
    return () => { cancelled = true; };
  }, [projectId, enabled]);

  // Live stream, resuming from the last durable seq we saw.
  //
  // Two things this has to survive.
  //
  // First, it is deferred until the document has finished loading: a streaming
  // fetch opened during initial render keeps the page's load event pending for
  // as long as the stream is open — which is forever, by design. That stalls
  // anything waiting on load, from automation to the browser's own progress UI.
  //
  // Second, it reconnects. On a brand-new project there is no agent session
  // yet, so the endpoint 404s until the first message creates one; and any
  // stream can drop on a network blip or a sandbox restart. A chat that
  // silently stops updating looks identical to an agent that is thinking, so
  // giving up after one attempt is the worst possible failure mode.
  useEffect(() => {
    if (!enabled || !projectId) return;
    let close: (() => void) | null = null;
    let cancelled = false;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    /** Catch up on approvals raised while we were not listening. */
    const reconcilePending = async () => {
      try {
        const pending = await listPendingPermissions(projectId);
        if (cancelled) return;
        setState((prev) => {
          const known = new Set(prev.pending.map((p) => p.id));
          const missed = pending.filter((p) => !known.has(p.id));
          return missed.length ? { ...prev, pending: [...prev.pending, ...missed] } : prev;
        });
      } catch {
        /* no session yet — the stream retry will bring us back here */
      }
    };

    const subscribe = () => {
      if (cancelled) return;
      close = streamAgent(
        projectId,
        (event) => {
          attempt = 0; // a delivered event proves the stream is healthy
          setState((prev) => ({ ...reduce(prev, event), streamError: undefined }));
        },
        {
          after: seqRef.current,
          onError: () => scheduleRetry(),
          onClose: () => scheduleRetry(),
        },
      );
      closeRef.current = close;
      // Reconcile on every connect, not just the first: a request raised during
      // the gap between streams is invisible to both the old and new one.
      void reconcilePending();
    };

    const scheduleRetry = () => {
      if (cancelled) return;
      close?.();
      close = null;
      // Backoff to ~8s. Fast at first so the common case (no session yet, one
      // message away from existing) recovers within a second.
      const delay = Math.min(1000 * 2 ** attempt, 8000);
      attempt += 1;
      // Only surface an error once retries have clearly stopped helping;
      // flashing a banner on every blip trains people to ignore it.
      if (attempt > 4) {
        setState((prev) => ({ ...prev, streamError: "Reconnecting to the agent…" }));
      }
      timer = setTimeout(subscribe, delay);
    };

    if (typeof document !== "undefined" && document.readyState !== "complete") {
      window.addEventListener("load", subscribe, { once: true });
    } else {
      subscribe();
    }

    return () => {
      cancelled = true;
      window.removeEventListener("load", subscribe);
      if (timer) clearTimeout(timer);
      close?.();
      closeRef.current = null;
    };
  }, [projectId, enabled, epoch]);

  const answer = useCallback(
    async (requestId: string, reply: "once" | "always" | "reject") => {
      // Drop it from the queue immediately; the confirming event follows, and
      // leaving the card up while the request is in flight invites a double
      // reply to an already-closed request.
      setState((prev) => ({ ...prev, pending: prev.pending.filter((p) => p.id !== requestId) }));
      try {
        await replyPermission(projectId, requestId, reply);
      } catch (err) {
        setState((prev) => ({ ...prev, streamError: (err as Error).message }));
      }
    },
    [projectId],
  );

  const markRunning = useCallback(() => {
    setState((prev) => ({ ...prev, running: true, streamError: undefined }));
  }, []);

  const markStopped = useCallback(() => {
    setState((prev) => ({ ...prev, running: false }));
  }, []);

  /**
   * Point the stream at `sessionId`, restarting it if that is a new session.
   *
   * The resume cursor is per-session, so it is cleared too — replaying an old
   * seq against a new session would skip its opening events.
   */
  const syncSession = useCallback((sessionId: string | null) => {
    if (!sessionId || sessionId === sessionRef.current) return;
    sessionRef.current = sessionId;
    setState((prev) => ({ ...prev, items: [], pending: [], lastSeq: undefined }));
    setEpoch((e) => e + 1);
  }, []);

  // ── plan card ───────────────────────────────────────────────────────────
  // The agent's todo list lives outside the event stream, so it is polled —
  // whenever a tool settles (the agent usually rewrites the plan around tool
  // calls) and when a turn ends.
  const [todos, setTodos] = useState<AgentTodo[]>([]);
  const settledTools = state.items.filter(
    (i) => i.kind === "tool" && i.status !== "running",
  ).length;

  useEffect(() => {
    if (!enabled || !projectId) return;
    let cancelled = false;
    void loadTodos(projectId)
      .then((list) => { if (!cancelled) setTodos(list); })
      .catch(() => { /* no session yet */ });
    return () => { cancelled = true; };
  }, [projectId, enabled, settledTools, state.running]);

  return {
    items: state.items,
    pending: state.pending,
    running: state.running,
    streamError: state.streamError,
    todos,
    answer,
    markRunning,
    markStopped,
    syncSession,
  };
}
