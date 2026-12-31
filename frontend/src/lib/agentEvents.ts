/**
 * Folds the workspace feed into what the agent panel shows.
 *
 * Pure, so the stored history and the live stream go through the same code and
 * the whole thing can be tested without a browser.
 *
 * Two kinds of input arrive. opencode's own `session.next.*` events describe
 * what happened, block by block. The backend's `workspace.state`, every couple
 * of seconds, says what is true *now*: whether the agent is working and what
 * it is waiting for. The second corrects the first, because a turn that is
 * declined, stopped or crashes simply goes quiet without a closing event.
 */
import type { AgentEvent, AgentQuestion, MessageQueue, PermissionRequest } from "@/lib/codeApi";

export type ChatItem =
  | { kind: "user"; id: string; text: string; state?: "sending" | "queued" }
  | { kind: "assistant"; id: string; text: string; done?: boolean }
  | { kind: "reasoning"; id: string; text: string; ms?: number; done?: boolean; startedAt?: number }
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
      startedAt?: number;
    }
  | { kind: "error"; id: string; message: string }
  | { kind: "note"; id: string; text: string };

export interface AgentState {
  items: ChatItem[];
  permissions: PermissionRequest[];
  questions: AgentQuestion[];
  /** Messages waiting for the agent. A "local:" id has not reached the server. */
  queue: MessageQueue;
  running: boolean;
  /** A message is on its way to the server; the agent cannot look busy yet. */
  sending: boolean;
  lastSeq?: number;
  /** Tokens the model read and wrote on its latest step. */
  contextTokens?: number;
  /** Changes whenever any file in the workspace does. */
  filesVersion?: string;
  /** Why the agent is quiet, when it is waiting on something external. */
  waiting?: string;
  /** When each open request was first seen, by id. */
  firstSeen: Record<string, number>;
  /** Requests answered here, so a slightly older snapshot can't revive them. */
  answered: string[];
  /** Tool calls the user said no to. */
  declined: string[];
  idleSnapshots: number;
  endedAt: number;
}

export const EMPTY_AGENT: AgentState = {
  items: [], permissions: [], questions: [], queue: { rev: 0, items: [] }, running: false, sending: false,
  firstSeen: {}, answered: [], declined: [], idleSnapshots: 0, endedAt: 0,
};

/** Two snapshots, ~2s apart: one could predate the message just sent. */
const IDLE_SNAPSHOTS_TO_STOP = 2;
/** A snapshot taken just before a turn ended can arrive just after it. */
const ENDED_GRACE_MS = 1500;

type ToolItem = Extract<ChatItem, { kind: "tool" }>;

const str = (value: unknown): string => (typeof value === "string" ? value : "");
const num = (value: unknown): number => (typeof value === "number" ? value : 0);

/** What to tell someone when the agent's turn failed. */
export function friendlyAgentError(raw: string): string {
  if (/invalid .*stream event/i.test(raw)) {
    return "The model stopped responding partway through. Please try again.";
  }
  const http = /HTTP (\d{3}):?\s*([\s\S]*)$/.exec(raw);
  if (http) {
    if (http[1] === "401") {
      return "The sandbox's access had expired. Send your message again and it will reconnect.";
    }
    try {
      const body = JSON.parse(http[2]) as { error?: { message?: string } | string; detail?: string };
      const message = typeof body.error === "string" ? body.error : body.error?.message ?? body.detail;
      if (message) return message;
    } catch {
      /* not JSON — fall through to the status */
    }
    return `The model provider returned an error (${http[1]}). Please try again.`;
  }
  return raw || "The agent hit an error.";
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
    return JSON.stringify(s, null, 2);
  }
  return "";
}

function upsert(items: ChatItem[], item: ChatItem): ChatItem[] {
  const at = items.findIndex((i) => i.id === item.id);
  if (at === -1) return [...items, item];
  const copy = items.slice();
  copy[at] = item;
  return copy;
}

function find<K extends ChatItem["kind"]>(items: ChatItem[], id: string, kind: K) {
  const item = items.find((i) => i.id === id);
  return item?.kind === kind ? (item as Extract<ChatItem, { kind: K }>) : undefined;
}

function toolOf(items: ChatItem[], id: string): ToolItem {
  return find(items, id, "tool")
    ?? { kind: "tool", id, name: "", input: {}, inputText: "", output: "", status: "running" };
}

/** Whether anything has been shown in reply to the latest message. */
function hasReply(items: ChatItem[]): boolean {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i];
    if (item.kind === "user") return false;
    if (item.kind === "assistant" || item.kind === "reasoning") {
      if (item.text.trim()) return true;
    } else return true;
  }
  return true;
}

/** Close out a turn that went quiet, so nothing is left spinning. */
export function settle(state: AgentState, note?: string): AgentState {
  let items = state.items.map((item): ChatItem =>
    item.kind === "tool" && item.status === "running"
      ? { ...item, status: "failed", error: "Stopped before it finished." }
      : item);
  if (note) {
    items = [...items, { kind: "note", id: `note:${items.length}`, text: note }];
  } else if (!hasReply(items)) {
    items = [...items, {
      kind: "error", id: `silent:${items.length}`,
      message: "The agent stopped without replying. Please try again.",
    }];
  }
  return {
    ...state, items, running: false, sending: false, waiting: undefined,
    permissions: [], questions: [], idleSnapshots: 0,
  };
}

function seen(state: AgentState, ids: string[], now: number): Record<string, number> {
  const fresh = ids.filter((id) => !(id in state.firstSeen));
  if (!fresh.length) return state.firstSeen;
  return { ...state.firstSeen, ...Object.fromEntries(fresh.map((id) => [id, now])) };
}

/** Take the server's word for what is waiting, unless we know better already. */
export function withQueue(state: AgentState, queue: MessageQueue | undefined): AgentState {
  if (!queue || queue.rev < state.queue.rev) return state;
  const unsent = state.queue.items.filter((i) => i.id.startsWith("local:"));
  const items = [...queue.items, ...unsent];
  const same = queue.rev === state.queue.rev && items.length === state.queue.items.length
    && items.every((item, i) => item.id === state.queue.items[i].id);
  return same ? state : { ...state, queue: { rev: queue.rev, items } };
}

function applySnapshot(before: AgentState, data: Record<string, unknown>, now: number): AgentState {
  const state = withQueue(before, data.queue as MessageQueue | undefined);
  const files = str(data.files) || state.filesVersion;
  const open = <T extends { id: string }>(list: unknown): T[] =>
    (Array.isArray(list) ? (list as T[]) : []).filter((r) => !state.answered.includes(r.id));

  if (data.active) {
    const permissions = open<PermissionRequest>(data.permissions);
    const questions = open<AgentQuestion>(data.questions);
    const running = state.running || now - state.endedAt > ENDED_GRACE_MS;
    if (
      running === state.running && files === state.filesVersion && !state.idleSnapshots
      && !permissions.length && !questions.length
      && !state.permissions.length && !state.questions.length
    ) return state;
    return {
      ...state, filesVersion: files, running, idleSnapshots: 0, permissions, questions,
      firstSeen: seen(state, [...permissions, ...questions].map((r) => r.id), now),
    };
  }

  if (!state.running || state.sending) {
    return files === state.filesVersion ? state : { ...state, filesVersion: files };
  }
  const idleSnapshots = state.idleSnapshots + 1;
  const next = { ...state, filesVersion: files, idleSnapshots };
  return idleSnapshots >= IDLE_SNAPSHOTS_TO_STOP ? settle(next) : next;
}

/** Fold one event into the state. */
export function reduceAgent(state: AgentState, event: AgentEvent, now = Date.now()): AgentState {
  const data = (event.data ?? {}) as Record<string, unknown>;
  if (event.type === "workspace.state") return applySnapshot(state, data, now);

  const seq = event.durable?.seq;
  // A resumed stream may repeat what history already delivered.
  if (seq != null && state.lastSeq != null && seq <= state.lastSeq) return state;
  const next: AgentState = seq != null ? { ...state, lastSeq: seq } : { ...state };
  const at = num(data.timestamp) || now;
  const message = str(data.assistantMessageID);

  switch (event.type) {
    case "session.next.prompt.admitted": {
      const text = str((data.prompt as Record<string, unknown> | undefined)?.text);
      const queued = data.delivery === "queue" && state.running;
      const item: ChatItem = {
        kind: "user", id: `user:${str(data.messageID) || seq}`, text,
        ...(queued ? { state: "queued" as const } : {}),
      };
      // Take over the bubble shown the moment the message was sent.
      const local = next.items.findIndex((i) => i.kind === "user" && i.id.startsWith("local:") && i.text === text);
      if (local >= 0) {
        next.items = next.items.slice();
        next.items[local] = item;
      } else next.items = upsert(next.items, item);
      // It is no longer waiting. The new `rev` keeps a snapshot taken just
      // before this from putting it back.
      const sent = next.queue.items.findIndex((i) => i.text === text);
      if (sent >= 0) {
        next.queue = { rev: next.queue.rev + 1, items: next.queue.items.filter((_, i) => i !== sent) };
      }
      next.running = true;
      next.idleSnapshots = 0;
      return next;
    }

    case "session.next.prompted": {
      // A queued message is now being worked on: it belongs after the turn it
      // waited for, not in the middle of it.
      const item = find(next.items, `user:${str(data.messageID)}`, "user");
      if (item?.state === "queued") {
        next.items = [...next.items.filter((i) => i !== item), { ...item, state: undefined }];
      }
      return next;
    }

    case "session.next.step.started":
      next.running = true;
      next.waiting = undefined;
      next.idleSnapshots = 0;
      return next;

    case "session.next.text.started":
      next.items = upsert(next.items, { kind: "assistant", id: `text:${message}:${str(data.textID)}`, text: "" });
      return next;

    case "session.next.text.delta": {
      const id = `text:${message}:${str(data.textID)}`;
      const prior = find(next.items, id, "assistant");
      if (prior?.done) return state; // arrived after the finished text
      next.items = upsert(next.items, { kind: "assistant", id, text: (prior?.text ?? "") + str(data.delta) });
      return next;
    }

    case "session.next.text.ended":
      // Carries the full text, which also repairs any delta missed.
      next.items = upsert(next.items, {
        kind: "assistant", id: `text:${message}:${str(data.textID)}`, text: str(data.text), done: true,
      });
      return next;

    case "session.next.reasoning.started":
      next.items = upsert(next.items, {
        kind: "reasoning", id: `reason:${message}:${str(data.reasoningID)}`, text: "", startedAt: at,
      });
      return next;

    case "session.next.reasoning.delta": {
      const id = `reason:${message}:${str(data.reasoningID)}`;
      const prior = find(next.items, id, "reasoning");
      if (prior?.done) return state;
      next.items = upsert(next.items, {
        kind: "reasoning", id, startedAt: prior?.startedAt, text: (prior?.text ?? "") + str(data.delta),
      });
      return next;
    }

    case "session.next.reasoning.ended": {
      const id = `reason:${message}:${str(data.reasoningID)}`;
      const started = find(next.items, id, "reasoning")?.startedAt;
      next.items = upsert(next.items, {
        kind: "reasoning", id, text: str(data.text).trim(), done: true,
        ms: started != null ? Math.max(0, at - started) : undefined,
      });
      return next;
    }

    case "session.next.tool.input.started":
      next.items = upsert(next.items, {
        ...toolOf([], `tool:${str(data.callID)}`), name: str(data.name),
      });
      return next;

    case "session.next.tool.input.delta": {
      const prior = toolOf(next.items, `tool:${str(data.callID)}`);
      // Once the call is under way its full input has already been delivered.
      if (prior.startedAt || prior.status !== "running") return state;
      next.items = upsert(next.items, { ...prior, inputText: prior.inputText + str(data.delta) });
      return next;
    }

    case "session.next.tool.input.ended": {
      const prior = toolOf(next.items, `tool:${str(data.callID)}`);
      next.items = upsert(next.items, { ...prior, inputText: str(data.text) });
      return next;
    }

    case "session.next.tool.called": {
      const prior = toolOf(next.items, `tool:${str(data.callID)}`);
      next.items = upsert(next.items, {
        ...prior, name: str(data.tool) || prior.name, startedAt: at,
        input: (data.input ?? {}) as Record<string, unknown>,
      });
      return next;
    }

    case "session.next.tool.success":
    case "session.next.tool.failed": {
      const callID = str(data.callID);
      const prior = toolOf(next.items, `tool:${callID}`);
      const failed = event.type === "session.next.tool.failed";
      let error = str((data.error as Record<string, unknown> | undefined)?.message);
      if (next.declined.includes(callID)) error = "You declined this.";
      else if (/interrupted/i.test(error)) error = "Stopped before it finished.";
      next.items = upsert(next.items, {
        ...prior,
        status: failed ? "failed" : "success",
        error: failed ? error || "This step failed." : undefined,
        output: failed ? "" : toolOutput(data),
        ms: prior.startedAt ? Math.max(0, at - prior.startedAt) : undefined,
      });
      return next;
    }

    case "permission.v2.asked": {
      const id = str(data.id);
      if (!id || next.answered.includes(id) || next.permissions.some((p) => p.id === id)) return state;
      next.permissions = [...next.permissions, data as unknown as PermissionRequest];
      next.firstSeen = seen(state, [id], now);
      return next;
    }

    case "permission.v2.replied": {
      const id = str(data.requestID);
      const request = next.permissions.find((p) => p.id === id);
      next.permissions = next.permissions.filter((p) => p.id !== id);
      next.answered = [...next.answered, id];
      // Restart the tool's clock at the moment it was approved. Otherwise its
      // reported duration is mostly however long the human took to click.
      const tool = request?.source?.callID && find(next.items, `tool:${request.source.callID}`, "tool");
      if (tool) next.items = upsert(next.items, { ...tool, startedAt: at });
      return next;
    }

    case "question.v2.asked": {
      const id = str(data.id);
      if (!id || next.answered.includes(id) || next.questions.some((q) => q.id === id)) return state;
      next.questions = [...next.questions, data as unknown as AgentQuestion];
      next.firstSeen = seen(state, [id], now);
      return next;
    }

    case "question.v2.replied":
    case "question.v2.rejected":
      next.questions = next.questions.filter((q) => q.id !== str(data.requestID));
      next.answered = [...next.answered, str(data.requestID)];
      return next;

    case "session.next.retried":
      next.waiting = "The model is busy. Trying again…";
      return next;

    case "session.next.compaction.started":
      next.waiting = "Summarising the conversation to make room…";
      return next;

    case "session.next.compaction.ended":
      next.waiting = undefined;
      return next;

    case "session.next.step.ended": {
      const tokens = (data.tokens ?? {}) as Record<string, unknown>;
      const cache = (tokens.cache ?? {}) as Record<string, unknown>;
      next.contextTokens = num(tokens.input) + num(cache.read) + num(tokens.output);
      // A step that ended to call tools is the middle of a turn, not its end.
      if (data.finish !== "tool-calls") {
        next.running = false;
        next.waiting = undefined;
        next.endedAt = now;
      }
      return next;
    }

    case "session.next.step.failed":
      return {
        ...settle({
          ...next,
          items: [...next.items, {
            kind: "error", id: `error:${message}:${seq ?? next.items.length}`,
            message: friendlyAgentError(str((data.error as Record<string, unknown> | undefined)?.message)),
          }],
        }),
        endedAt: now,
      };

    default:
      return next;
  }
}

/** Rebuild a conversation from its stored events. */
export function replayAgent(events: AgentEvent[]): AgentState {
  const state = events.reduce((s, e) => reduceAgent(s, e, 0), EMPTY_AGENT);
  // History keeps no deltas, so a reply still being written has lost its start.
  // Show the gap; the finished text replaces it.
  const items = state.items.map((i): ChatItem =>
    i.kind === "assistant" && !i.done && !i.text ? { ...i, text: "… " } : i);
  // Whether it is still going is a question for the live feed, not the past.
  return { ...state, items, running: false, waiting: undefined, permissions: [], questions: [], endedAt: 0 };
}
