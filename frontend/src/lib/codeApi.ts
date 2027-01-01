/**
 * Code-mode API client.
 *
 * Everything here addresses a *project*, never a sandbox. The browser is never
 * told where the sandbox lives, and holds no orchestrator credential — the
 * backend resolves the project to a container after checking the caller's role.
 */
import { getToken, clearToken } from "@/lib/auth";
import { API_BASE } from "@/lib/api";

/** "offline": the project runs on a computer that isn't connected right now. */
export type SandboxStatus = "stopped" | "starting" | "ready" | "error" | "offline";

export interface SandboxState {
  sandbox_id?: string;
  status: SandboxStatus;
  idle_seconds?: number;
  /** Set when the project runs on its owner's computer, not in a sandbox. */
  computer?: { name: string; folder: string; system?: string; paired_at?: string };
  error?: string | null;
}

export interface CodeFile {
  path: string;
  size: number;
  mtime: number;
}

export interface GitEntry {
  status: string;
  path: string;
}

export interface ExecResult {
  exit_code: number;
  stdout: string;
  stderr: string;
  timed_out: boolean;
}

/** An opencode event as it reaches the browser. */
export interface AgentEvent {
  id?: string;
  type: string;
  durable?: { seq: number; aggregateID: string };
  data?: Record<string, unknown>;
}

/** A pending approval, built from a `permission.v2.asked` event. */
export interface PermissionRequest {
  id: string;
  action: string;
  resources: string[];
  sessionID?: string;
  source?: { callID?: string };
}

/** Something the agent has stopped to ask the user. */
export interface AgentQuestion {
  id: string;
  questions: {
    question: string;
    header: string;
    options: { label: string; description: string }[];
    multiple?: boolean;
    /** Whether a typed answer is allowed. Absent means yes. */
    custom?: boolean;
  }[];
}

function headers(json = false): Record<string, string> {
  const token = getToken();
  const h: Record<string, string> = {};
  if (token) h["Authorization"] = `Bearer ${token}`;
  if (json) h["Content-Type"] = "application/json";
  return h;
}

/** Words for a failed request. The browser's own say only "Failed to fetch". */
export function errorText(err: unknown): string {
  if (err instanceof TypeError) return "Can't reach the server. Check your connection and try again.";
  return (err as Error)?.message || "Something went wrong.";
}

async function handle<T>(res: Response): Promise<T> {
  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new Error("Session expired");
  }
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      /* non-JSON error body — keep the status-based message */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

/** For the other files that talk to code mode's endpoints. */
export async function codeRequest<T>(
  url: string, { json, ...init }: RequestInit & { json?: unknown } = {},
): Promise<T> {
  return handle<T>(await fetch(url, {
    ...init, headers: headers(json !== undefined),
    ...(json !== undefined && { body: JSON.stringify(json) }),
  }));
}

const base = (projectId: string) => `${API_BASE}/api/code/projects/${projectId}`;

export interface CodeProject {
  id: string;
  name: string;
  source: string;
  description?: string | null;
}

/** Fetch one project. `api.ts` only exposes list + per-resource fetchers. */
export async function fetchProjectMeta(projectId: string): Promise<CodeProject> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}`, { headers: headers() });
  const body = await handle<{ project?: CodeProject } & CodeProject>(res);
  return body.project ?? body;
}

// ── sandbox lifecycle ───────────────────────────────────────────────────────
export async function startSandbox(projectId: string): Promise<SandboxState> {
  const res = await fetch(`${base(projectId)}/sandbox`, { method: "POST", headers: headers() });
  const body = await handle<{ sandbox: SandboxState }>(res);
  return body.sandbox;
}

export async function getSandbox(projectId: string): Promise<SandboxState> {
  const res = await fetch(`${base(projectId)}/sandbox`, { headers: headers() });
  const body = await handle<{ sandbox: SandboxState }>(res);
  return body.sandbox;
}

export async function stopSandbox(projectId: string): Promise<void> {
  await handle(await fetch(`${base(projectId)}/sandbox/stop`, { method: "POST", headers: headers() }));
}

// ── the user's own computer ─────────────────────────────────────────────────
export const CODE_API = `${API_BASE}/api/code`;

/** A one-time code to type into the connector. */
export async function requestComputerCode(projectId: string): Promise<{ code: string; expires_in: number }> {
  return handle(await fetch(`${base(projectId)}/computer`, { method: "POST", headers: headers() }));
}

/** Go back to the cloud sandbox. Files on the computer are left alone. */
export async function disconnectComputer(projectId: string): Promise<void> {
  await handle(await fetch(`${base(projectId)}/computer`, { method: "DELETE", headers: headers() }));
}

// ── filesystem ──────────────────────────────────────────────────────────────
export async function listFiles(projectId: string): Promise<{ files: CodeFile[]; dirs: string[] }> {
  const res = await fetch(`${base(projectId)}/files`, { headers: headers() });
  const body = await handle<{ files: CodeFile[]; dirs?: string[] }>(res);
  return { files: body.files, dirs: body.dirs ?? [] };
}

export async function readFile(projectId: string, path: string): Promise<string> {
  const res = await fetch(`${base(projectId)}/file?path=${encodeURIComponent(path)}`, {
    headers: headers(),
  });
  const body = await handle<{ content: string }>(res);
  return body.content;
}

/** A file's bytes, for what isn't text. */
export async function readRawFile(projectId: string, path: string): Promise<Blob> {
  const res = await fetch(`${base(projectId)}/file/raw?path=${encodeURIComponent(path)}`, { headers: headers() });
  if (!res.ok) await handle(res);
  return res.blob();
}

/** What to type next, or "" when there is no good suggestion. */
export async function suggestCode(
  projectId: string, path: string, before: string, after: string, signal: AbortSignal,
): Promise<string> {
  const res = await fetch(`${base(projectId)}/complete`, {
    method: "POST", headers: headers(true), signal, body: JSON.stringify({ path, before, after }),
  });
  return (await handle<{ text: string }>(res)).text;
}

export function saveBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

/** Save the whole project as a zip. Resolves to how many files were left out. */
export async function downloadProject(projectId: string, name: string): Promise<number> {
  const res = await fetch(`${base(projectId)}/download`, { headers: headers() });
  if (!res.ok) await handle(res);
  saveBlob(await res.blob(), `${name.replace(/[^\p{L}\p{N}._-]+/gu, "-").replace(/^[-.]+|[-.]+$/g, "") || "project"}.zip`);
  return Number(res.headers.get("X-Left-Out")) || 0;
}

/** Save a file. With `create`, fails if the path is already taken. */
export async function writeFile(
  projectId: string, path: string, content: string, create = false,
): Promise<void> {
  await handle(await fetch(`${base(projectId)}/file`, {
    method: "PUT", headers: headers(true), body: JSON.stringify({ path, content, create }),
  }));
}

export async function createFolder(projectId: string, path: string): Promise<void> {
  await handle(await fetch(`${base(projectId)}/folder`, {
    method: "POST", headers: headers(true), body: JSON.stringify({ path }),
  }));
}

export async function deleteFile(projectId: string, path: string): Promise<void> {
  await handle(await fetch(`${base(projectId)}/file/delete`, {
    method: "POST", headers: headers(true), body: JSON.stringify({ path }),
  }));
}

export async function renameFile(
  projectId: string, fromPath: string, toPath: string,
): Promise<void> {
  await handle(await fetch(`${base(projectId)}/file/rename`, {
    method: "POST", headers: headers(true),
    body: JSON.stringify({ from_path: fromPath, to_path: toPath }),
  }));
}

/** Per-file change counts against git HEAD — drives the tree's badges. */
export interface VcsFileStatus {
  file: string;
  additions: number;
  deletions: number;
  status: "added" | "deleted" | "modified";
}

export interface VcsFileDiff extends VcsFileStatus {
  patch: string;
}

export interface SandboxStats {
  status: string;
  cpu_percent: number | null;
  cpu_limit_percent?: number;
  memory_bytes: number | null;
  memory_limit_bytes?: number;
}

/** The agent's own task list, as shown in the plan card. */
export interface AgentTodo {
  content: string;
  status: "pending" | "in_progress" | "completed" | "cancelled";
  priority: "high" | "medium" | "low";
}

export async function sandboxStats(projectId: string): Promise<SandboxStats> {
  const res = await fetch(`${base(projectId)}/sandbox/stats`, { headers: headers() });
  return handle<SandboxStats>(res);
}

export async function vcsStatus(
  projectId: string,
): Promise<{ files: VcsFileStatus[]; branch: string | null }> {
  const res = await fetch(`${base(projectId)}/vcs/status`, { headers: headers() });
  const body = await handle<{ files: VcsFileStatus[]; branch: string | null }>(res);
  return { files: body.files ?? [], branch: body.branch ?? null };
}

export async function vcsDiff(projectId: string): Promise<VcsFileDiff[]> {
  const res = await fetch(`${base(projectId)}/vcs/diff`, { headers: headers() });
  const body = await handle<{ files: VcsFileDiff[] }>(res);
  return body.files ?? [];
}

export async function loadTodos(projectId: string, chatId: string): Promise<AgentTodo[]> {
  const res = await fetch(chatUrl(projectId, chatId, "todo"), { headers: headers() });
  const body = await handle<{ todos: AgentTodo[] }>(res);
  return body.todos ?? [];
}

export async function listModels(
  projectId: string,
): Promise<{ models: { id: string; label: string }[]; default: string }> {
  const res = await fetch(`${base(projectId)}/models`, { headers: headers() });
  return handle<{ models: { id: string; label: string }[]; default: string }>(res);
}

export async function gitStatus(projectId: string): Promise<GitEntry[]> {
  const res = await fetch(`${base(projectId)}/git/status`, { headers: headers() });
  const body = await handle<{ entries: GitEntry[] }>(res);
  return body.entries;
}

export async function execCommand(
  projectId: string, command: string, timeout = 120,
): Promise<ExecResult> {
  const res = await fetch(`${base(projectId)}/exec`, {
    method: "POST", headers: headers(true), // `figures`: keep what matplotlib would have shown in a window.
    body: JSON.stringify({ command, timeout, figures: true }),
  });
  return handle<ExecResult>(res);
}

// ── agent ───────────────────────────────────────────────────────────────────
/** One agent conversation. A project can have several, working side by side. */
export interface Chat {
  id: string;
  title: string | null;
}

/** What a chat's agent is doing, for the tabs that are not on screen. */
export interface ChatStatus extends Chat {
  active: boolean;
  /** It is waiting for an approval or an answer. */
  asking: boolean;
}

/** Messages the agent has not been given yet. A higher `rev` is newer. */
export interface MessageQueue {
  rev: number;
  items: { id: string; text: string }[];
}

const chatUrl = (projectId: string, chatId: string, path: string) =>
  `${base(projectId)}/chat/${path}?chat=${encodeURIComponent(chatId)}`;

export async function listChats(projectId: string): Promise<Chat[]> {
  const res = await fetch(`${base(projectId)}/chats`, { headers: headers() });
  return (await handle<{ chats: Chat[] }>(res)).chats;
}

export async function createChat(projectId: string): Promise<Chat> {
  const res = await fetch(`${base(projectId)}/chats`, { method: "POST", headers: headers() });
  return (await handle<{ chat: Chat }>(res)).chat;
}

/** Stop a chat's agent and delete the conversation. */
export async function closeChat(projectId: string, chatId: string): Promise<void> {
  await handle(await fetch(`${base(projectId)}/chats/${chatId}`, {
    method: "DELETE", headers: headers(),
  }));
}

/** Send a message. The server keeps it (`queued`) while the agent is busy. */
export async function sendMessage(
  projectId: string,
  chatId: string,
  text: string,
  opts: { autonomous: boolean; model: string },
): Promise<{ session_id: string | null; queued: boolean; queue: MessageQueue }> {
  const res = await fetch(chatUrl(projectId, chatId, "send"), {
    method: "POST",
    headers: headers(true),
    body: JSON.stringify({
      text,
      edit_mode: opts.autonomous ? "autonomous" : "manual",
      model: opts.model || null,
    }),
  });
  return handle(res);
}

/** Take back a message the agent has not been given yet. */
export async function unqueueMessage(
  projectId: string, chatId: string, messageId: string,
): Promise<MessageQueue> {
  const res = await fetch(chatUrl(projectId, chatId, `queue/${messageId}`), {
    method: "DELETE", headers: headers(),
  });
  return (await handle<{ queue: MessageQueue }>(res)).queue;
}

/** Switch every run in progress between automatic and manual approval. */
export async function setAgentMode(projectId: string, autonomous: boolean): Promise<void> {
  await handle(await fetch(`${base(projectId)}/chat/mode`, {
    method: "POST", headers: headers(true), body: JSON.stringify({ autonomous }),
  }));
}

/** The whole conversation, oldest event first. */
export async function loadHistory(
  projectId: string, chatId: string,
): Promise<{ events: AgentEvent[]; sessionId: string | null }> {
  const res = await fetch(chatUrl(projectId, chatId, "history"), { headers: headers() });
  const body = await handle<{ data: AgentEvent[]; session_id: string | null }>(res);
  return { events: body.data ?? [], sessionId: body.session_id ?? null };
}

/** Answer the agent's questions, or pass null to decline. */
export async function answerQuestion(
  projectId: string, chatId: string, requestId: string, answers: string[][] | null,
): Promise<void> {
  await handle(await fetch(chatUrl(projectId, chatId, "question"), {
    method: "POST", headers: headers(true),
    body: JSON.stringify({ request_id: requestId, answers }),
  }));
}

export async function replyPermission(
  projectId: string, chatId: string, requestId: string, reply: "once" | "always" | "reject",
): Promise<void> {
  await handle(await fetch(chatUrl(projectId, chatId, "permission"), {
    method: "POST", headers: headers(true),
    body: JSON.stringify({ request_id: requestId, reply }),
  }));
}

/** Stop the agent. Messages that were waiting come back, unsent. */
export async function interrupt(
  projectId: string, chatId: string,
): Promise<{ returned?: string[]; queue?: MessageQueue }> {
  return handle(await fetch(chatUrl(projectId, chatId, "interrupt"), {
    method: "POST", headers: headers(),
  }));
}

/**
 * Subscribe to the agent's event stream.
 *
 * Uses fetch + a ReadableStream rather than EventSource because EventSource
 * cannot send an Authorization header. `after` is opencode's durable cursor —
 * passing the last seq seen makes a dropped connection resume mid-run instead
 * of replaying the conversation.
 *
 * Returns a function that closes the stream.
 */
export function streamAgent(
  projectId: string,
  chatId: string,
  onEvent: (event: AgentEvent) => void,
  opts: {
    after?: number;
    onError?: (err: Error) => void;
    /** Fired when the stream ends cleanly — the caller decides whether to
     *  reconnect. Without it a server-side close looks like an idle agent. */
    onClose?: () => void;
  } = {},
): () => void {
  const controller = new AbortController();

  (async () => {
    const url = new URL(chatUrl(projectId, chatId, "stream"));
    if (opts.after != null) url.searchParams.set("after", String(opts.after));

    try {
      const res = await fetch(url.toString(), {
        headers: headers(),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        throw new Error(`Stream failed (${res.status})`);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        // SSE frames are newline-delimited; hold the trailing partial line.
        let newline: number;
        while ((newline = buffer.indexOf("\n")) !== -1) {
          const line = buffer.slice(0, newline).trim();
          buffer = buffer.slice(newline + 1);
          if (!line.startsWith("data:")) continue;
          try {
            onEvent(JSON.parse(line.slice(5).trim()) as AgentEvent);
          } catch {
            /* a partial or malformed frame is not worth tearing down for */
          }
        }
      }
      // Reached only when the server closed the stream.
      if (!controller.signal.aborted) opts.onClose?.();
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        opts.onError?.(err as Error);
      }
    }
  })();

  return () => controller.abort();
}

// ── terminal ────────────────────────────────────────────────────────────────
export async function createPty(projectId: string): Promise<string> {
  const res = await fetch(`${base(projectId)}/pty`, { method: "POST", headers: headers() });
  const body = await handle<{ pty_id: string }>(res);
  return body.pty_id;
}

export async function resizePty(
  projectId: string, ptyId: string, rows: number, cols: number,
): Promise<void> {
  await fetch(`${base(projectId)}/pty/${ptyId}/resize?rows=${rows}&cols=${cols}`, {
    method: "POST", headers: headers(),
  }).catch(() => {
    /* a failed resize is cosmetic; never surface it */
  });
}

export function ptySocketUrl(projectId: string, ptyId: string): string {
  const wsBase = API_BASE.replace(/^http/, "ws");
  // The token rides in the query string because browsers cannot set headers on
  // a WebSocket handshake. It is the user's own short-lived session token.
  return `${wsBase}/api/code/projects/${projectId}/pty/${ptyId}/ws?token=${encodeURIComponent(getToken() ?? "")}`;
}

/** The caller's code projects, for the top bar's tabs. */
export async function listCodeProjects(): Promise<CodeProject[]> {
  const res = await fetch(`${API_BASE}/api/projects?source=code`, { headers: headers() });
  const body = await handle<{ projects: CodeProject[]; shared_projects?: CodeProject[] }>(res);
  return [...(body.projects ?? []), ...(body.shared_projects ?? [])];
}

/** Create a code project and return it. */
export async function createCodeProject(name: string): Promise<CodeProject> {
  const res = await fetch(`${API_BASE}/api/projects`, {
    method: "POST", headers: headers(true),
    body: JSON.stringify({ name, source: "code" }),
  });
  const body = await handle<{ project: CodeProject }>(res);
  return body.project;
}
