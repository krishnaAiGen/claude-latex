import { getToken, clearToken } from "@/lib/auth";
import {
  invalidateProjects, invalidateReviewProjects, invalidateFileTree, invalidateVersionHistory,
  invalidateComments, invalidateProjectMembers, invalidateProjectInvitations,
  invalidateProjectReviews, invalidateChatMessages,
} from "@/lib/hooks/useApi";
import type {
  FileNode, Project, DocumentDraft, DocumentVersion,
  ProjectMember, Comment, MemberDraft,
  ReviewConfig, ReviewFinding, ReviewStrength, DimensionScore, MetaRecommendation, BenchmarkPaper,
  VenueSearchResult, Skill, PaperGraphResponse, AnswerSource, ResearchConversationData,
  ChatAttachment,
} from "@/lib/types";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function authHeaders(): Record<string, string> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return headers;
}

function jsonAuthHeaders(): Record<string, string> {
  return { ...authHeaders(), "Content-Type": "application/json" };
}

function check401(res: Response): void {
  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new Error("Session expired");
  }
}

// Credit-exhaustion gate. The backend returns 402 with a structured detail
// {code, reason, message} on AI endpoints when the biller has 0 credits.
//   code="out_of_credits"  → self-payable; redirect the user to /billing.
//   code="owner_no_credits" → collaborator can't fix it; throw the message
//                             so the caller surfaces it as a toast/modal.
// Returns the parsed error (after redirect or throw, depending on code).
async function check402(res: Response): Promise<void> {
  if (res.status !== 402) return;
  let detail: { code?: string; reason?: string; message?: string } | undefined;
  try {
    const body = await res.clone().json();
    detail = body?.detail ?? body;
  } catch {
    detail = undefined;
  }
  if (detail?.code === "out_of_credits") {
    // replace (not assign) so the current page isn't kept in history; otherwise
    // "back" returns to the page that just got rejected and re-fires the redirect.
    if (typeof window !== "undefined") window.location.replace("/billing");
    throw new Error(detail.message || "Out of credits");
  }
  throw new Error(detail?.message || "Payment required");
}

// ── Hybrid SSE chat (Phase 2; behind CHAT_SSE) ───────────────────────────────
// The agent run is decoupled from the connection: start it with postChatRun,
// watch it via openChatStream (SSE), and drive Accept/Reject/Stop with the POST
// helpers. All correlate by thread_id server-side (derived from the JWT + project).

export interface ChatRunContext {
  selected_text?: string;
  selection_range?: { start_line: number; end_line: number };
  selection_context?: string;
  comment_line?: number;
  comment_text?: string;
  active_file_path?: string | null;
  attachments?: ChatAttachment[];
  // AI Paraphraser Mode 2 (auto-paraphrase generated text). Omitted → disabled.
  paraphrase?: { enabled: boolean; params: { intensity: string; register: string; reading_level: string; preserve_terms: boolean } };
}

/** Start (or restart) the writing-mode agent run. Returns once accepted; events
 *  arrive on the open SSE stream. Throws on 401/402 (auth / out-of-credits). */
export async function postChatRun(
  projectId: string,
  content: string,
  context: ChatRunContext,
  model?: string | null,
  collectionRefs?: { project_id: string; paper_id?: string }[],
  reasoning?: string | null,
  editMode?: string | null,
  effort?: string | null,
  // Per-turn mode flags. These MUST be sent: the server defaults plan_mode to
  // false and auto_accept to false, so omitting them doesn't mean "unchanged",
  // it means the opposite of what the user selected — plan mode silently
  // binding the edit tools, auto-accept silently asking.
  planMode?: boolean,
  autoAccept?: boolean,
): Promise<{ thread_id: string }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/run`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({
      content, context, model, collection_refs: collectionRefs, reasoning,
      edit_mode: editMode, effort,
      plan_mode: planMode === true,
      auto_accept: autoAccept === true,
    }),
  });
  check401(res);
  await check402(res);
  if (!res.ok) {
    let msg = "Failed to start chat";
    try { const b = await res.json(); msg = b?.message || b?.detail || msg; } catch { /* ignore */ }
    throw new Error(msg);
  }
  return res.json();
}

/** Accept / Reject a pending edit proposal — resumes the checkpointed run. */
export async function postChatDecision(
  projectId: string,
  editId: string,
  decision: "accept" | "reject" | "accept_all",
  /** Why it was rejected, or the answer to a question card. */
  feedback = "",
): Promise<"ok" | "stale" | "resumed"> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/decision`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ edit_id: editId, decision, feedback }),
  });
  check401(res);
  // 409 (no_pending_edit / stale_edit): the run already moved on. Not an error, but
  // the caller must know — no resume was started, so no event will clear its spinner.
  // "resumed": another tab decided it and that run is live, so its events will come.
  if (res.status === 409) {
    const body = await res.json().catch(() => ({}));
    return body?.in_progress ? "resumed" : "stale";
  }
  if (!res.ok) throw new Error("Decision failed");
  return "ok";
}

/** Cancel the current turn. */
export async function postChatStop(projectId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/stop`, {
    method: "POST",
    headers: jsonAuthHeaders(),
  });
  check401(res);
}

/** Start a research-chat run over HTTP+SSE (events arrive on the open kind=research stream). */
export async function postResearchRun(
  projectId: string,
  body: { content: string; model?: string | null; editor_content?: string | null; paper_id?: string | null; paper_ids?: string[]; chat_history?: string | null; data_source?: "papers" | "patent"; effort?: "auto" | "min" | "medium" | "max"; conversation_id?: string | null; attachments?: ChatAttachment[] },
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/chat/run`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(body),
  });
  check401(res);
  await check402(res);
  if (!res.ok) throw new Error("Failed to start research");
}

/** Stop the current research run. */
export async function postResearchStop(projectId: string, conversationId?: string | null): Promise<void> {
  const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/chat/stop${qs}`, {
    method: "POST",
    headers: authHeaders(),
  });
  check401(res);
}

/** Ask the research agent to answer now from current state. */
export async function postResearchAnswerNow(projectId: string, conversationId?: string | null): Promise<void> {
  const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/chat/answer_now${qs}`, {
    method: "POST",
    headers: authHeaders(),
  });
  check401(res);
}

/** Pause-card "A": tool-less synthesis from the existing collection (cannot search). */
export async function postResearchAnswerFromCollection(
  projectId: string,
  body: { content?: string; model?: string | null; chat_history?: string | null; conversation_id?: string | null },
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/chat/answer_from_collection`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(body),
  });
  check401(res);
  await check402(res);
  if (!res.ok) throw new Error("Failed to start synthesis");
}

/** Start a review-chat run over HTTP+SSE (events arrive on the open kind=review stream). */
export async function postReviewRun(projectId: string, reviewId: string, content: string, attachments?: ChatAttachment[]): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/review/chat/run`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ review_id: reviewId, content, attachments }),
  });
  check401(res);
  await check402(res);
  if (!res.ok) throw new Error("Failed to start review chat");
}

/** Three missed 15s heartbeats → treat the stream as dead and reconnect. */
const STREAM_IDLE_MS = 45_000;
/** On returning to the tab, one missed heartbeat is enough to stop trusting it. */
const STREAM_STALE_ON_RETURN_MS = 20_000;

/** Open the long-lived SSE stream for a project's chat thread and yield each
 *  event. The run lives server-side, so the caller can simply re-open this on
 *  drop to resume (the server replays the pending interrupt on connect). Pass an
 *  AbortSignal to close it. */
export async function* openChatStream(
  projectId: string,
  kind: "writing" | "research" | "review" = "writing",
  signal?: AbortSignal,
): AsyncGenerator<Record<string, unknown>> {
  // The server heartbeats every 15s. Silence well beyond that means the connection
  // is half-open (laptop slept, Wi-Fi changed, proxy vanished): `reader.read()`
  // would then wait forever and the chat would spin with nobody listening. Abort
  // it ourselves so the caller's reconnect loop takes over.
  const ac = new AbortController();
  const abort = () => ac.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener("abort", abort);
  let idle = setTimeout(abort, STREAM_IDLE_MS);
  // Browsers slow or freeze timers in a hidden tab, so the check above can be late.
  let lastByte = Date.now();
  const onVisible = () => {
    if (!document.hidden && Date.now() - lastByte > STREAM_STALE_ON_RETURN_MS) abort();
  };
  document.addEventListener("visibilitychange", onVisible);

  try {
    const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/stream?kind=${kind}`, {
      headers: authHeaders(),
      signal: ac.signal,
    });
    check401(res);
    if (!res.ok || !res.body) throw new Error("Failed to open chat stream");

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      clearTimeout(idle);
      idle = setTimeout(abort, STREAM_IDLE_MS);
      lastByte = Date.now();
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() ?? "";
      for (const part of parts) {
        // SSE comments (": keepalive") and non-data lines are ignored.
        const line = part.split("\n").find((l) => l.startsWith("data: "));
        if (line) {
          try { yield JSON.parse(line.slice(6)); } catch { /* skip malformed */ }
        }
      }
    }
  } finally {
    clearTimeout(idle);
    document.removeEventListener("visibilitychange", onVisible);
    signal?.removeEventListener("abort", abort);
    ac.abort();
  }
}

// Auth APIs

export async function signupApi(body: {
  email: string; password: string; name?: string; organization: string; role: string; institution?: string;
  how_heard: string; referral_detail?: string;
}) {
  const res = await fetch(`${API_BASE}/api/auth/signup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({ detail: "Signup failed" }));
  if (!res.ok) throw new Error(data.detail || "Signup failed");
  return data;
}

export async function verifyOtpApi(email: string, otp: string) {
  const res = await fetch(`${API_BASE}/api/auth/verify-otp`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, otp }),
  });
  const data = await res.json().catch(() => ({ detail: "Verification failed" }));
  if (!res.ok) throw new Error(data.detail || "Verification failed");
  return data;
}

export async function resendOtpApi(email: string) {
  const res = await fetch(`${API_BASE}/api/auth/resend-otp`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  const data = await res.json().catch(() => ({ detail: "Failed to resend" }));
  if (!res.ok) throw new Error(data.detail || "Failed to resend");
  return data;
}

export async function forgotPasswordApi(email: string) {
  const res = await fetch(`${API_BASE}/api/auth/forgot-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  const data = await res.json().catch(() => ({ detail: "Failed to send reset code" }));
  if (!res.ok) throw new Error(data.detail || "Failed to send reset code");
  return data;
}

export async function verifyResetOtpApi(email: string, otp: string) {
  const res = await fetch(`${API_BASE}/api/auth/verify-reset-otp`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, otp }),
  });
  const data = await res.json().catch(() => ({ detail: "Verification failed" }));
  if (!res.ok) throw new Error(data.detail || "Verification failed");
  return data;
}

export async function resetPasswordApi(email: string, otp: string, newPassword: string) {
  const res = await fetch(`${API_BASE}/api/auth/reset-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, otp, new_password: newPassword }),
  });
  const data = await res.json().catch(() => ({ detail: "Password reset failed" }));
  if (!res.ok) throw new Error(data.detail || "Password reset failed");
  return data;
}

export async function loginApi(email: string, password: string) {
  const res = await fetch(`${API_BASE}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Login failed" }));
    throw new Error(err.detail || "Login failed");
  }
  return res.json();
}

export async function googleAuthApi(credential: string) {
  const res = await fetch(`${API_BASE}/api/auth/google`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ credential }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Google sign-in failed" }));
    throw new Error(err.detail || "Google sign-in failed");
  }
  return res.json();
}

export async function fetchMe() {
  const res = await fetch(`${API_BASE}/api/auth/me`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Not authenticated");
  return res.json();
}

// Project APIs

export async function listProjects(): Promise<{ projects: Project[] }> {
  const res = await fetch(`${API_BASE}/api/projects`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to list projects");
  return res.json();
}

export async function createProject(name: string, description?: string, source?: string, kind?: string): Promise<{ project: Project }> {
  const res = await fetch(`${API_BASE}/api/projects`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ name, description, source, kind }),
  });
  check401(res);
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: "Failed to create project" }));
    const err = new Error(body.detail || "Failed to create project") as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  const data = await res.json();
  invalidateProjects();
  return data;
}

export async function updateProject(projectId: string, name: string): Promise<{ project: Project }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}`, {
    method: "PUT",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ name }),
  });
  check401(res);
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: "Failed to rename project" }));
    const err = new Error(body.detail || "Failed to rename project") as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  const data = await res.json();
  invalidateProjects();
  invalidateReviewProjects();
  return data;
}

export async function deleteProject(projectId: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  invalidateProjects();
  invalidateReviewProjects();
}

// Document APIs (project-scoped)

export async function fetchDocument(projectId: string): Promise<{
  latex_content: string;
  last_modified: string;
}> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/document`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch document");
  return res.json();
}

export async function updateDocument(projectId: string, latex_content: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/document`, {
    method: "PUT",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ latex_content }),
  });
}

export async function compileVersionPdf(projectId: string, latexContent: string): Promise<Blob> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/compile-version`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ latex_content: latexContent }),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Compilation failed" }));
    throw new Error(err.detail || "Compilation failed");
  }
  return res.blob();
}

export async function compileDocument(projectId: string, latex_content: string) {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/compile`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ latex_content }),
  });
  check401(res); if (!res.ok) throw new Error("Compilation request failed");
  return res.json();
}

export async function synctexLookup(
  projectId: string,
  page: number,
  x: number,
  y: number,
): Promise<{ line: number; column: number | null }> {
  const params = new URLSearchParams({
    page: String(page),
    x: String(x),
    y: String(y),
  });
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/synctex?${params}`, {
    headers: authHeaders(),
  });
  check401(res); if (!res.ok) throw new Error("No mapping");
  return res.json();
}

// Plain URL — no auth in the query string anymore (audit C4). Callers that hit
// this endpoint must send the JWT in the `Authorization: Bearer` header.
// react-pdf accepts a `{ url, httpHeaders }` object on its <Document file=…>
// prop; use `getPdfFile` below for that path.
//
// `filePath` selects which compiled PDF to serve when the project has more
// than one .tex file (e.g. chapters/intro.tex → chapters/intro.pdf). Omit
// to serve main.pdf — the legacy default the backend already honors.
export function getPdfUrl(projectId: string, filePath?: string | null): string {
  const base = `${API_BASE}/api/projects/${projectId}/pdf`;
  if (filePath && filePath.toLowerCase().endsWith(".tex") && filePath !== "main.tex") {
    return `${base}?file_path=${encodeURIComponent(filePath)}`;
  }
  return base;
}

export function getPdfFile(projectId: string, filePath?: string | null): { url: string; httpHeaders: Record<string, string> } {
  return {
    url: getPdfUrl(projectId, filePath),
    httpHeaders: authHeaders() as Record<string, string>,
  };
}

// Fetch the PDF as a Blob (for downloads / new-tab opens, which can't send
// Authorization headers via a plain <a href>). Caller is responsible for
// revoking the resulting object URL when it's done.
export async function fetchPdfBlobUrl(projectId: string, filePath?: string | null): Promise<string> {
  const res = await fetch(getPdfUrl(projectId, filePath), { headers: authHeaders() });
  check401(res);
  if (!res.ok) {
    // Surface the status so callers can distinguish "not compiled yet" (404)
    // from other failures and show a useful message.
    const err = new Error("Failed to fetch PDF") as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

// Download the entire project as a .zip Blob (source files as shown in the file
// tree, minus build artifacts). Like the PDF download, this fetches with the
// Authorization header — a plain <a href> can't send it — so the caller turns
// the Blob into an object URL and triggers a download. Caller revokes the URL.
export async function fetchProjectZipBlob(projectId: string): Promise<Blob> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/export/zip`, { headers: authHeaders() });
  check401(res);
  if (!res.ok) {
    const err = new Error("Failed to export project") as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return res.blob();
}

// File management APIs (project-scoped)

export async function fetchFileTree(projectId: string): Promise<{ files: FileNode[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch file tree");
  return res.json();
}

export async function readFile(projectId: string, path: string): Promise<string> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files/${encodeURIComponent(path)}`, {
    headers: authHeaders(),
  });
  check401(res); if (!res.ok) throw new Error("Failed to read file");
  const data = await res.json();
  return data.content;
}

/**
 * Fetch a project file (image, PDF, anything binary) as a blob URL. Caller
 * must `URL.revokeObjectURL` when the view unmounts or the path changes,
 * otherwise the browser leaks bytes. Returns both the URL and the MIME
 * type the server set, so the caller can branch render (img vs iframe).
 */
export async function readFileAsBlobUrl(
  projectId: string,
  path: string,
): Promise<{ url: string; contentType: string }> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/files/${encodeURIComponent(path)}`,
    { headers: authHeaders() },
  );
  check401(res);
  if (!res.ok) throw new Error("Failed to read file");
  const blob = await res.blob();
  return {
    url: URL.createObjectURL(blob),
    contentType: res.headers.get("Content-Type") || blob.type || "application/octet-stream",
  };
}

export async function writeFile(projectId: string, path: string, content: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/files/${encodeURIComponent(path)}`, {
    method: "PUT",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ content }),
  });
}

export async function createFile(projectId: string, name: string, parentPath: string = ""): Promise<string> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ name, parent_path: parentPath, type: "file" }),
  });
  const data = await res.json();
  invalidateFileTree(projectId);
  return data.path;
}

export async function createFolder(projectId: string, name: string, parentPath: string = ""): Promise<string> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ name, parent_path: parentPath, type: "folder" }),
  });
  const data = await res.json();
  invalidateFileTree(projectId);
  return data.path;
}

// The backend returns which .tex file survives as the project's primary
// (null when the last .tex was just deleted) so callers can retarget the
// editor instead of leaving activeFilePath pointing at a ghost.
export async function deleteFile(
  projectId: string,
  path: string
): Promise<{ deleted: string; primary_tex: string | null }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files/${encodeURIComponent(path)}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to delete file");
  const data = await res.json();
  invalidateFileTree(projectId);
  return { deleted: data.deleted ?? path, primary_tex: data.primary_tex ?? null };
}

export async function renameFile(projectId: string, oldPath: string, newPath: string): Promise<string> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files/rename`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ old_path: oldPath, new_path: newPath }),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to rename file");
  const data = await res.json();
  invalidateFileTree(projectId);
  return data.path;
}

export async function uploadFile(projectId: string, file: File, parentPath: string = ""): Promise<string> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("parent_path", parentPath);
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/files/upload`, {
    method: "POST",
    headers: authHeaders(),
    body: formData,
  });
  check401(res);
  if (!res.ok) {
    // Surface the server's reason (413 too large, 400 bad archive, …). A
    // rejected upload used to parse as success and show "uploaded".
    let detail = `Upload failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch { /* non-JSON error body */ }
    throw new Error(detail);
  }
  const data = await res.json();
  invalidateFileTree(projectId);
  return data.path;
}

// Collaboration APIs

export async function getDraft(projectId: string): Promise<DocumentDraft> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/draft`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get draft");
  return res.json();
}

export async function saveDraft(projectId: string, content: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/draft`, {
    method: "PUT",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ content }),
  });
}

export async function getMemberDraft(projectId: string, memberUserId: string): Promise<{ content: string; forked_from_version: number; updated_at: string }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/members/${memberUserId}/draft`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get member draft");
  return res.json();
}

export async function generateDiffSummary(
  projectId: string,
  mainContent: string,
  draftContent: string,
): Promise<{ summary: string; diff_stats: { lines_added: number; lines_removed: number; sections_changed: string[] } }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/draft/summary`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ main_content: mainContent, draft_content: draftContent }),
  });
  check401(res); await check402(res); if (!res.ok) throw new Error("Failed to generate summary");
  return res.json();
}

export async function pushToMain(
  projectId: string,
  aiSummary: string,
): Promise<{ version_number: number }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/push`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ ai_summary: aiSummary }),
  });
  check401(res); if (!res.ok) throw new Error("Failed to push to main");
  const data = await res.json();
  invalidateVersionHistory(projectId);
  return data;
}

export async function getVersionHistory(projectId: string): Promise<{ versions: DocumentVersion[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/history`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get version history");
  return res.json();
}

export async function getVersion(projectId: string, versionId: string): Promise<{ content: string; version_number: number; previous_content: string }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/history/${versionId}`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get version");
  return res.json();
}

export async function restoreVersion(projectId: string, versionId: string): Promise<{ version_number: number }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/history/${versionId}/restore`, {
    method: "POST",
    headers: authHeaders(),
  });
  check401(res); if (!res.ok) throw new Error("Failed to restore version");
  return res.json();
}

export async function getProjectMembers(projectId: string): Promise<{ members: ProjectMember[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/members`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get members");
  return res.json();
}

export async function inviteToProject(
  projectId: string,
  email: string,
  role: string,
): Promise<{
  token: string | null;
  invite_url: string | null;
  email_sent: boolean;
  // Backend may downgrade the requested role (e.g. commenter → viewer in
  // a review-mode project). `role` is the effective role recorded on the
  // invitation; `degraded` is true when it differs from the request, so
  // the UI can surface a one-time toast.
  role?: string;
  degraded?: boolean;
}> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/invite`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ email, role }),
  });
  check401(res); if (!res.ok) throw new Error("Failed to send invite");
  const data = await res.json();
  invalidateProjectMembers(projectId);
  invalidateProjectInvitations(projectId);
  return data;
}

export async function removeMember(projectId: string, userId: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/members/${userId}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  invalidateProjectMembers(projectId);
}

export async function updateMemberRole(projectId: string, userId: string, role: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/members/${userId}`, {
    method: "PATCH",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ role }),
  });
  invalidateProjectMembers(projectId);
}

export async function getProjectInvitations(projectId: string): Promise<{ invitations: import("./types").ProjectInvitation[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/invitations`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get invitations");
  return res.json();
}

export async function revokeInvitation(projectId: string, invitationId: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/invitations/${invitationId}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  invalidateProjectInvitations(projectId);
}

export async function acceptInvitation(token: string): Promise<{ project_id: string; role: string; source: string }> {
  const res = await fetch(`${API_BASE}/api/invitations/accept?token=${encodeURIComponent(token)}`, {
    headers: authHeaders(),
  });
  check401(res); if (!res.ok) throw new Error("Failed to accept invitation");
  return res.json();
}

export async function getComments(projectId: string): Promise<{ comments: Comment[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/comments`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get comments");
  return res.json();
}

export async function createComment(
  projectId: string,
  content: string,
  lineNumber?: number,
  parentId?: string,
  anchor?: { startCol?: number; endLine?: number; endCol?: number; selectedText?: string },
): Promise<Comment> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/comments`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({
      content,
      line_number: lineNumber,
      parent_id: parentId,
      start_col: anchor?.startCol,
      end_line: anchor?.endLine,
      end_col: anchor?.endCol,
      selected_text: anchor?.selectedText,
    }),
  });
  check401(res); if (!res.ok) throw new Error("Failed to create comment");
  const data = await res.json();
  invalidateComments(projectId);
  return data;
}

export async function resolveComment(projectId: string, commentId: string, resolved = true): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/comments/${commentId}`, {
    method: "PATCH",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ resolved }),
  });
  invalidateComments(projectId);
}

export async function editComment(
  projectId: string,
  commentId: string,
  content: string,
): Promise<{ id: string; content: string; resolved: boolean; updatedAt: string | null }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/comments/${commentId}`, {
    method: "PATCH",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ content }),
  });
  check401(res); if (!res.ok) throw new Error("Failed to edit comment");
  const data = await res.json();
  invalidateComments(projectId);
  return data;
}

export async function deleteComment(projectId: string, commentId: string): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/comments/${commentId}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  invalidateComments(projectId);
}

export async function getMemberDrafts(projectId: string): Promise<{ member_drafts: MemberDraft[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/member-drafts`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to get member drafts");
  return res.json();
}

export async function listSharedProjects(): Promise<{ projects: Project[]; shared_projects: Project[] }> {
  const res = await fetch(`${API_BASE}/api/projects`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to list projects");
  return res.json();
}

// Chat APIs (project-scoped)

export async function fetchChatMessages(projectId: string) {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/messages`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch chat messages");
  return res.json();
}

export async function saveChatMessage(
  projectId: string,
  role: string,
  content: string,
  context?: object,
): Promise<{ id: string }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/messages`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ role, content, context }),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to save chat message");
  const data = await res.json();
  invalidateChatMessages(projectId);
  return data;
}

export async function saveSnapshot(
  projectId: string,
  messageId: string,
  content: string,
  filePath = "main.tex",
  /**
   * {path: pre-edit content} for EVERY file the turn touched. Optional — the
   * single-file args stay the fast path. Recorded because a turn now routinely
   * edits two files (the .tex gets the \cite, the .bib gets the entry) and
   * autonomous mode applies both with no review step, so a one-file undo leaves
   * the document in a state the user never saw.
   */
  files?: Record<string, string>,
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/chat/messages/${messageId}/snapshot`,
    {
      method: "POST",
      headers: jsonAuthHeaders(),
      body: JSON.stringify({
        content,
        file_path: filePath,
        ...(files && Object.keys(files).length > 1 ? { files } : {}),
      }),
    },
  );
  check401(res);
  if (!res.ok) throw new Error("Failed to save snapshot");
}

export async function getSnapshot(
  projectId: string,
  messageId: string,
): Promise<{ content: string; file_path: string; files?: Record<string, string> }> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/chat/messages/${messageId}/snapshot`,
    { headers: authHeaders() },
  );
  check401(res);
  if (!res.ok) throw new Error("Snapshot not found");
  return res.json();
}

export async function clearChatMessages(projectId: string) {
  await fetch(`${API_BASE}/api/projects/${projectId}/chat/messages`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  invalidateChatMessages(projectId);
}

// ─── Review APIs ─────────────────────────────────────────────────────────────

export interface ReviewResult {
  review_id: string;
  status: "pending" | "running" | "done" | "error";
  progress_pct: number;
  findings: ReviewFinding[];
  strengths: ReviewStrength[];
  dimension_scores: Record<string, DimensionScore>;
  meta: MetaRecommendation;
  benchmarks: BenchmarkPaper[];
}

export async function startReview(projectId: string, config: ReviewConfig): Promise<{ review_id: string }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/review`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(config),
  });
  check401(res); await check402(res);
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "The review could not be started. Please try again.");
  }
  const data = await res.json();
  invalidateProjectReviews(projectId);
  return data;
}

export async function cancelReview(projectId: string, reviewId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/review/${reviewId}/cancel`, {
    method: "POST",
    headers: jsonAuthHeaders(),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to cancel review");
}

export async function getReview(projectId: string, reviewId: string): Promise<ReviewResult> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/review/${reviewId}`, {
    headers: authHeaders(),
  });
  check401(res); if (!res.ok) throw new Error("Failed to fetch review");
  return res.json();
}

import type { ReviewSummary } from "./types";
export type { ReviewSummary } from "./types";

export async function listReviews(): Promise<ReviewSummary[]> {
  const res = await fetch(`${API_BASE}/api/reviews`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to list reviews");
  return res.json();
}

export async function getProjectReviews(projectId: string): Promise<ReviewSummary[]> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/reviews`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to list project reviews");
  return res.json();
}

// ─── Venue Lookup APIs ───────────────────────────────────────────────────────

export async function getVenueAreas(): Promise<string[]> {
  const res = await fetch(`${API_BASE}/api/venues/areas`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch venue areas");
  return res.json();
}

export async function getVenueTypes(area: string): Promise<string[]> {
  const params = new URLSearchParams({ area });
  const res = await fetch(`${API_BASE}/api/venues/types?${params}`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch venue types");
  return res.json();
}

export async function searchVenues(area: string, type?: string, q?: string, limit = 50): Promise<VenueSearchResult[]> {
  const params = new URLSearchParams({ area });
  if (type) params.set("type", type);
  if (q) params.set("q", q);
  params.set("limit", String(limit));
  const res = await fetch(`${API_BASE}/api/venues/search?${params}`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to search venues");
  return res.json();
}

// ─── Chat Attachment Upload API ──────────────────────────────────────────────

export async function uploadChatAttachment(projectId: string, file: File): Promise<ChatAttachment> {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/chat/attachment`, {
    method: "POST",
    headers: authHeaders(),
    body: formData,
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Failed to upload attachment");
  }
  return res.json();
}

// Per-message file cap, shared by every chat's paperclip. Each attachment's
// full content is echoed back on EVERY subsequent turn until cleared, so N
// files multiply the request body — keep N small.
export const MAX_CHAT_ATTACHMENTS = 5;

/** Upload several files sequentially (each triggers PDF extraction + S3 + a
 *  background embed job server-side — parallel uploads would multiply that
 *  load). One bad file never aborts the rest: failures are returned alongside
 *  the successes so the caller can surface them. */
export async function uploadChatAttachments(
  projectId: string,
  files: File[],
): Promise<{ ok: ChatAttachment[]; failed: { name: string; error: string }[] }> {
  const ok: ChatAttachment[] = [];
  const failed: { name: string; error: string }[] = [];
  for (const file of files) {
    try {
      ok.push(await uploadChatAttachment(projectId, file));
    } catch (e) {
      failed.push({ name: file.name, error: e instanceof Error ? e.message : "Upload failed" });
    }
  }
  return { ok, failed };
}

// ─── Onboarding API ─────────────────────────────────────────────────────────

export async function markTourSeen() {
  const res = await fetch(`${API_BASE}/api/auth/tour-seen`, { method: "POST", headers: jsonAuthHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to mark tour seen");
  return res.json();
}

export async function submitOnboarding(data: { role: string; organization: string; institution?: string; how_heard?: string; referral_detail?: string }) {
  const res = await fetch(`${API_BASE}/api/auth/onboarding`, { method: "POST", headers: jsonAuthHeaders(), body: JSON.stringify(data) });
  check401(res); if (!res.ok) throw new Error("Failed to save onboarding"); return res.json();
}

// ─── Message Feedback API ───────────────────────────────────────────────────

export interface FeedbackPayload {
  message_id: string;
  mode: "writing" | "research" | "review";
  model?: string | null;
  rating: "up" | "down";
  comment?: string | null;
  conversation_snapshot: { role: "user" | "assistant"; content: string }[];
  project_id?: string | null;
}

export async function submitMessageFeedback(payload: FeedbackPayload) {
  const res = await fetch(`${API_BASE}/api/feedback`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(payload),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to submit feedback");
  return res.json() as Promise<{ saved: true }>;
}

// ─── User Review API ────────────────────────────────────────────────────────

export async function submitUserReview(rating: number, text?: string) {
  const res = await fetch(`${API_BASE}/api/reviews/user-review`, { method: "POST", headers: jsonAuthHeaders(), body: JSON.stringify({ rating, text }) });
  check401(res); if (!res.ok) throw new Error("Failed to submit review"); return res.json();
}

export async function getMyReview(): Promise<{ review: { rating: number; text: string | null; created_at: string } | null }> {
  const res = await fetch(`${API_BASE}/api/reviews/user-review`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch review"); return res.json();
}

// ─── Research API ───────────────────────────────────────────────────────────

import type { ResearchPaperData } from "./types";

export async function fetchResearchPapers(
  projectId: string,
  q?: string,
  // `conversationId` restricts to ONE chat's collection. Omit it for the whole
  // project — writing mode does that for the /research/<slug> autocomplete and the
  // Paper Index panel, where no conversation exists.
  opts?: { limit?: number; offset?: number; conversationId?: string | null },
): Promise<{ papers: ResearchPaperData[]; total: number }> {
  const url = new URL(`${API_BASE}/api/projects/${projectId}/research/papers`);
  if (q) url.searchParams.set("q", q);
  if (opts?.limit != null) url.searchParams.set("limit", String(opts.limit));
  if (opts?.offset != null) url.searchParams.set("offset", String(opts.offset));
  if (opts?.conversationId) url.searchParams.set("conversation_id", opts.conversationId);
  const res = await fetch(url.toString(), { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch papers");
  return res.json();
}

// Page through the full collection. Used by the research UI (PaperLibrary,
// ReadMode) which client-side filters / sorts the entire library — so it
// needs every paper in memory, not just the first 500. Loop terminates when
// we've received at least `total` rows or a chunk comes back short (which
// also covers the case where a concurrent insert grew `total` mid-fetch).
export async function fetchAllResearchPapers(
  projectId: string,
  q?: string,
  conversationId?: string | null,
): Promise<{ papers: ResearchPaperData[]; total: number }> {
  const CHUNK = 500; // matches backend per-request ceiling (le=1000, default=500)
  const all: ResearchPaperData[] = [];
  let total = 0;
  for (let offset = 0; ; offset += CHUNK) {
    const page = await fetchResearchPapers(projectId, q, { limit: CHUNK, offset, conversationId });
    all.push(...page.papers);
    total = page.total;
    if (page.papers.length < CHUNK || all.length >= total) break;
  }
  return { papers: all, total };
}

// ── Knowledge graph ("Visualize papers") ─────────────────────────────────────

/** Read the cached graph + a `stale` flag. Cheap — no build, no LLM. */
export async function fetchPaperGraph(projectId: string, conversationId?: string | null): Promise<PaperGraphResponse> {
  const url = new URL(`${API_BASE}/api/projects/${projectId}/research/graph`);
  if (conversationId) url.searchParams.set("conversation_id", conversationId);
  const res = await fetch(url.toString(), { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch graph");
  return res.json();
}

/** Build/rebuild the graph (embeds new papers + 1 LLM label call). */
export async function buildPaperGraph(projectId: string, conversationId?: string | null): Promise<PaperGraphResponse["graph"]> {
  const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/graph/build${qs}`, {
    method: "POST", headers: jsonAuthHeaders(),
  });
  check401(res); await check402(res); if (!res.ok) throw new Error("Failed to build graph");
  return (await res.json()).graph;
}

/** On-demand: explain why two linked papers relate (1 LLM call, cached). */
export async function explainGraphEdge(projectId: string, sourceId: string, targetId: string, conversationId?: string | null): Promise<string> {
  const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/graph/edge-explain${qs}`, {
    method: "POST", headers: jsonAuthHeaders(),
    body: JSON.stringify({ source_id: sourceId, target_id: targetId }),
  });
  check401(res); await check402(res); if (!res.ok) throw new Error("Failed to explain edge");
  return (await res.json()).explanation;
}

/** On-demand: turn the graph's clusters into a lit-review outline (1 LLM call). */
export async function buildGraphOutline(projectId: string, conversationId?: string | null): Promise<string> {
  const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/graph/outline${qs}`, {
    method: "POST", headers: jsonAuthHeaders(),
  });
  check401(res); await check402(res); if (!res.ok) throw new Error("Failed to build outline");
  return (await res.json()).outline;
}

export interface ResearchProjectSummary {
  id: string;
  name: string;
  slug: string;
  paper_count: number;
}

export async function fetchResearchProjects(): Promise<{ projects: ResearchProjectSummary[] }> {
  const res = await fetch(`${API_BASE}/api/projects/research-list`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch research projects");
  return res.json();
}

// With `conversationId` this removes the paper from THAT chat only — the row survives
// if another chat still uses it, or if the user pinned / annotated / attached a PDF to
// it. Without it, the paper is deleted from the whole project (legacy behaviour).
export async function deleteResearchPaper(projectId: string, paperId: string, conversationId?: string | null): Promise<void> {
  const qs = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : "";
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}${qs}`, { method: "DELETE", headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to delete paper");
}

export async function updatePaper(projectId: string, paperId: string, data: { user_notes?: string | null; pinned?: boolean }): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}`, {
    method: "PATCH", headers: jsonAuthHeaders(), body: JSON.stringify(data),
  });
  check401(res); if (!res.ok) throw new Error("Failed to update paper");
}

export interface AddPaperInput {
  title: string;
  authors?: string;
  year?: number | null;
  venue?: string | null;
  abstract?: string | null;
  abstract_source?: string;   // "full" if abstract present, else "none"
  link?: string | null;
  pdf_url?: string | null;     // open-access PDF source URL (enables one-click fetch)
  doi?: string | null;
  citations?: number;
  // Which chat to make the paper visible in. Omit → the project's default chat.
  conversation_id?: string | null;
}

export type AddPaperResult =
  // "linked" = the paper row already existed (another chat had it) and was added to
  // THIS chat. Distinct from "duplicate", which means it was already in this chat.
  | { status: "added"; paper_id: string }
  | { status: "linked"; paper_id: string; message: string }
  | { status: "duplicate"; message: string };

// Manually add a paper to a research collection. The backend dedups on
// (project_id, title) and returns the "duplicate" case as a 200 — so we parse
// the JSON body rather than throwing on it; only non-ok HTTP statuses throw.
export async function addPaper(projectId: string, data: AddPaperInput): Promise<AddPaperResult> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers`, {
    method: "POST", headers: jsonAuthHeaders(), body: JSON.stringify(data),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to add paper" }));
    throw new Error(err.detail || "Failed to add paper");
  }
  return res.json();
}

// One result card from the live Semantic Scholar search (manual Search tab).
// Not persisted until the user adds it via addPaper(); shape mirrors the
// backend search_semantic_scholar_ui() dicts.
export interface ExternalPaperAuthor {
  name: string;
  authorId?: string | null;
}

export interface ExternalPaper {
  paperId: string;
  title: string;
  authors: ExternalPaperAuthor[];
  year: number | null;
  publicationDate: string | null;
  venue: string;
  citations: number;
  influentialCitations: number;
  fieldsOfStudy: string[];
  tldr: string;
  abstract: string;
  doi: string;
  url: string;
  pdfUrl: string;
  hasPdf: boolean;
  source: string;
}

export type ExternalSort = "relevance" | "citations" | "recency" | "influential";

export interface ExternalSearchFilters {
  yearMin?: number | null;
  yearMax?: number | null;
  hasPdf?: boolean;
  fieldsOfStudy?: string[];
  venue?: string;
  author?: string;
}

export interface ExternalSearchResponse {
  total: number;
  results: ExternalPaper[];
  next_cursor: string | null;
  pool_capped: boolean;
}

// Live Semantic Scholar search for the manual Search sub-tab. `cursor` is the
// opaque pagination token returned as `next_cursor`; pass it back for the next
// page. Filters/sort map to the backend query params.
export async function searchExternalPapers(
  projectId: string,
  q: string,
  opts?: {
    sort?: ExternalSort;
    cursor?: string | null;
    pageSize?: number;
    filters?: ExternalSearchFilters;
  },
): Promise<ExternalSearchResponse> {
  const url = new URL(`${API_BASE}/api/projects/${projectId}/research/search`);
  url.searchParams.set("q", q);
  if (opts?.sort) url.searchParams.set("sort", opts.sort);
  if (opts?.cursor) url.searchParams.set("cursor", opts.cursor);
  if (opts?.pageSize != null) url.searchParams.set("page_size", String(opts.pageSize));
  const f = opts?.filters;
  if (f) {
    if (f.yearMin != null) url.searchParams.set("year_min", String(f.yearMin));
    if (f.yearMax != null) url.searchParams.set("year_max", String(f.yearMax));
    if (f.hasPdf) url.searchParams.set("has_pdf", "true");
    if (f.fieldsOfStudy?.length) url.searchParams.set("fields_of_study", f.fieldsOfStudy.join(","));
    if (f.venue?.trim()) url.searchParams.set("venue", f.venue.trim());
    if (f.author?.trim()) url.searchParams.set("author", f.author.trim());
  }
  const res = await fetch(url.toString(), { headers: authHeaders() });
  check401(res);
  if (!res.ok) throw new Error("Search failed");
  return res.json();
}

export async function fetchResearchContent(projectId: string): Promise<{ content: object | null }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/content`, { headers: authHeaders() });
  check401(res); if (!res.ok) throw new Error("Failed to fetch content");
  return res.json();
}

export async function saveResearchContent(projectId: string, content: object): Promise<void> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/content`, {
    method: "PUT", headers: jsonAuthHeaders(), body: JSON.stringify({ content }),
  });
  check401(res); if (!res.ok) throw new Error("Failed to save content");
}

// 50 MB — keep in sync with the proxy client_max_body_size and the editor
// upload cap (backend MAX_UPLOAD_BYTES in app/routers/files.py).
export const MAX_PDF_UPLOAD_BYTES = 50 * 1024 * 1024;

export async function uploadPaperPdf(projectId: string, paperId: string, file: File): Promise<void> {
  if (file.size > MAX_PDF_UPLOAD_BYTES) {
    throw new Error("PDF is too large (max 50 MB).");
  }
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/pdf`, {
    method: "POST",
    headers: authHeaders(),
    body: formData,
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Failed to upload PDF");
  }
}

// Fetch a paper's open-access PDF from its source and store it server-side
// (no manual upload). Resolves the PDF via the stored pdf_url or a live
// Semantic Scholar lookup. Throws with a readable message when none is found
// (404) or the source didn't return a real PDF (422).
export async function fetchPaperPdfFromSource(
  projectId: string,
  paperId: string,
): Promise<{ status: string; has_pdf: boolean }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/pdf/fetch`, {
    method: "POST",
    headers: authHeaders(),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to fetch PDF" }));
    throw new Error(err.detail || "Failed to fetch PDF");
  }
  return res.json();
}

// Manual fallback: fetch a PDF from a user-supplied URL (any source) and store it.
// SSRF-guarded + editor-gated server-side. Throws the backend detail on failure so
// the caller can surface "Failed to fetch".
export async function fetchPaperPdfFromUrl(
  projectId: string,
  paperId: string,
  url: string,
): Promise<{ status: string; has_pdf: boolean }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/pdf/fetch-url`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ url }),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to fetch" }));
    throw new Error(err.detail || "Failed to fetch");
  }
  return res.json();
}

// Batch-check the project's papers against Semantic Scholar and populate
// pdf_url for those with an open-access PDF. Lights up the "Get PDF" button for
// existing / agent-indexed papers without re-indexing. Rate-limit-safe (one SS
// call per 500 papers).
export async function refreshPdfAvailability(
  projectId: string,
  opts?: { titleFallback?: boolean },
): Promise<{ checked: number; resolvable: number; updated: number }> {
  const url = new URL(`${API_BASE}/api/projects/${projectId}/research/papers/refresh-availability`);
  // Fast path (auto-resolve on indexing): DOI batch only, skip the slow title search.
  if (opts?.titleFallback === false) url.searchParams.set("include_title_fallback", "false");
  const res = await fetch(url.toString(), { method: "POST", headers: authHeaders() });
  check401(res);
  if (!res.ok) throw new Error("Failed to refresh PDF availability");
  return res.json();
}

export function getPaperStreamUrl(projectId: string, paperId: string): string {
  return `${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/pdf`;
}

// Readable body for a source with no PDF — a patent scraped from Google Patents.
// Kept out of the papers list (tens of KB per row); Read Mode pulls it for the
// one paper it is showing.
export async function fetchPaperFullText(
  projectId: string,
  paperId: string,
): Promise<{ id: string; title: string; full_text: string; source: string | null }> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/full-text`,
    { headers: authHeaders() },
  );
  check401(res);
  if (!res.ok) throw new Error("No stored text for this paper");
  return res.json();
}

// Fetch the paper's PDF with saved highlights baked in as annotations. Uses a
// fetch (not a plain <a download>) so the Bearer token is sent.
export async function downloadHighlightedPdf(projectId: string, paperId: string): Promise<Blob> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/pdf/highlighted`, { headers: authHeaders() });
  check401(res);
  if (!res.ok) throw new Error("Failed to generate highlighted PDF");
  return res.blob();
}

type SavedChatMessage = {
  role: string;
  content: string;
  timestamp: string;
  mid?: string; // server-assigned id of a persisted answer (see ChatMessageData.mid)
  citations?: { n: number; id: string }[];
  toolSteps?: { label: string; message: string; color: string; isSubItem?: boolean }[];
  // Generated illustrations. `content` references them as figure:<path>, so they
  // MUST round-trip through the saved transcript or a reload leaves dead refs.
  images?: { path: string; caption?: string }[];
  // [Sn] passage anchors. Same rule: linkCitations only linkifies a marker it has
  // an anchor for, so without these the markers survive a reload as inert text.
  sources?: AnswerSource[];
};

export async function fetchResearchChatHistory(
  projectId: string,
  conversationId?: string | null,
): Promise<{ messages: SavedChatMessage[] }> {
  const url = new URL(`${API_BASE}/api/projects/${projectId}/research/chat/history`);
  if (conversationId) url.searchParams.set("conversation_id", conversationId);
  const res = await fetch(url.toString(), { headers: authHeaders() });
  // Not an empty chat: the caller would then save over the transcript it couldn't read.
  check401(res); if (!res.ok) throw new Error("Failed to load chat history");
  return res.json();
}

export async function saveResearchChatHistory(
  projectId: string,
  messages: SavedChatMessage[],
  conversationId?: string | null,
): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/research/chat/history`, {
    method: "PUT",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ messages, conversation_id: conversationId ?? null }),
  }).catch(() => {});
}

// ── Research conversations (chats within a project) ──────────────────────────

export async function fetchResearchConversations(
  projectId: string,
): Promise<{ conversations: ResearchConversationData[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/conversations`, {
    headers: authHeaders(),
  });
  check401(res); if (!res.ok) throw new Error("Failed to load chats");
  return res.json();
}

// What to bring into a chat. The two are INDEPENDENT: papers, messages, or both.
// Papers are LINKED (shared rows); messages are COPIED as a point-in-time snapshot,
// so the two chats diverge from that moment.
export interface ConversationSeed {
  papers_source?: "project" | "conversation" | null;
  papers_conversation_id?: string | null;
  messages_from?: string | null;
}

export interface SeedResult {
  papers_linked: number;
  messages_copied: number;
}

export async function createResearchConversation(
  projectId: string,
  opts?: { title?: string; seed?: ConversationSeed },
): Promise<{ conversation: ResearchConversationData } & SeedResult> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/conversations`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ title: opts?.title ?? null, seed: opts?.seed ?? null }),
  });
  check401(res); if (!res.ok) throw new Error("Failed to create chat");
  return res.json();
}

export async function renameResearchConversation(
  projectId: string,
  conversationId: string,
  title: string,
): Promise<{ status: string; title: string }> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/research/conversations/${conversationId}`,
    { method: "PATCH", headers: jsonAuthHeaders(), body: JSON.stringify({ title }) },
  );
  check401(res); if (!res.ok) throw new Error("Failed to rename chat");
  return res.json();
}

export async function deleteResearchConversation(
  projectId: string,
  conversationId: string,
): Promise<{ status: string; next_conversation_id: string; papers_deleted: number; papers_relinked: number }> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/research/conversations/${conversationId}`,
    { method: "DELETE", headers: authHeaders() },
  );
  check401(res); if (!res.ok) throw new Error("Failed to delete chat");
  return res.json();
}

export async function importIntoResearchConversation(
  projectId: string,
  conversationId: string,
  seed: ConversationSeed,
): Promise<{ status: string } & SeedResult> {
  const res = await fetch(
    `${API_BASE}/api/projects/${projectId}/research/conversations/${conversationId}/import`,
    { method: "POST", headers: jsonAuthHeaders(), body: JSON.stringify(seed) },
  );
  check401(res); if (!res.ok) throw new Error("Failed to import");
  return res.json();
}

export interface ResearchHighlight {
  id: string;
  paper_id: string;
  color: string;   // HL_COLORS id, e.g. "hl-y"
  quote: string;
  page: number;    // PDF page; 0 = abstract
}

type ResearchNote = { id: string; color: string; subject: string; text: string; time: string };

export async function fetchResearchNotes(projectId: string): Promise<{ notes: ResearchNote[]; highlights: ResearchHighlight[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/notes`, { headers: authHeaders() });
  check401(res); if (!res.ok) return { notes: [], highlights: [] };
  const data = await res.json();
  return { notes: data.notes ?? [], highlights: data.highlights ?? [] };
}

export async function saveResearchNotes(projectId: string, notes: ResearchNote[], highlights: ResearchHighlight[] = []): Promise<void> {
  await fetch(`${API_BASE}/api/projects/${projectId}/research/notes`, {
    method: "PUT", headers: jsonAuthHeaders(), body: JSON.stringify({ notes, highlights }),
  }).catch(() => {});
}

export async function* askPaperQuestion(
  projectId: string,
  paperId: string,
  question: string,
  selectedText?: string,
  page?: number,
  abstract?: string,
  model?: string,
): AsyncGenerator<{ type: string; text?: string; step?: string; message?: string; color?: string; sources?: AnswerSource[] }> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/research/papers/${paperId}/ask`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ question, selected_text: selectedText, page, abstract, model }),
  });
  check401(res);
  await check402(res);
  if (!res.ok) throw new Error("Ask failed");

  const reader = res.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      if (part.startsWith("data: ")) {
        try { yield JSON.parse(part.slice(6)); } catch { /* skip malformed */ }
      }
    }
  }
}

// ─── Dashboard Stats API ─────────────────────────────────────────────────────

export async function fetchDashboardStats(): Promise<{
  research: { papers: number; conversations: number; notes: number };
  writing: { words: number; conversations: number };
  review: { reviewed: number };
}> {
  const res = await fetch(`${API_BASE}/api/stats`, { headers: authHeaders() });
  check401(res);
  if (!res.ok) return { research: { papers: 0, conversations: 0, notes: 0 }, writing: { words: 0, conversations: 0 }, review: { reviewed: 0 } };
  return res.json();
}

// ─── Usage API ──────────────────────────────────────────────────────────────

import type { UsageSummary, ReviewUsage } from "./types";

export async function fetchUsage(): Promise<UsageSummary> {
  const res = await fetch(`${API_BASE}/api/usage`, { headers: authHeaders() });
  check401(res);
  if (!res.ok) throw new Error("Failed to fetch usage");
  return res.json();
}

// Monthly Speed/Deep review cap status for a project — used to disable the
// Start button once the cap is hit.
export async function fetchReviewUsage(projectId: string): Promise<ReviewUsage> {
  const res = await fetch(`${API_BASE}/api/projects/${projectId}/review-usage`, { headers: authHeaders() });
  check401(res);
  if (!res.ok) throw new Error("Failed to fetch review usage");
  return res.json();
}

export async function redeemCoupon(code: string): Promise<{ success: boolean; credits_added: number; new_balance: number; is_unlimited: boolean; message: string }> {
  const res = await fetch(`${API_BASE}/api/coupons/redeem`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ code }),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Invalid coupon" }));
    throw new Error(err.detail || "Failed to redeem coupon");
  }
  return res.json();
}

// ─── Razorpay Payments API ───────────────────────────────────────────────────

export interface CreateRazorpayOrderResponse {
  order_id: string;
  amount: number;            // smallest unit of `currency` (paise / USD cents)
  currency: string;          // INR | USD, decided server-side by GeoIP
  key_id: string;
  plan_id: string;
  billing_cycle: string;
  amount_usd_cents: number;  // what we advertised
  fx_rate: number | null;    // USD→INR reference at order time; null for USD orders
}

// Server-decided pricing in the currency the user will be charged (GeoIP-based).
// The billing page renders from this so display matches checkout. Public route.
export interface PricingItem {
  id: string;            // plan id (plus|pro) or pack id
  billing_cycle: string; // monthly | annual | once
  amount: number;        // in major units of `currency` (₹ or $)
  credits: number;
}

export interface PricingResponse {
  currency: string; // INR | USD
  symbol: string;   // ₹ | $
  plans: PricingItem[];
  packs: PricingItem[];
}

export async function getPricing(): Promise<PricingResponse> {
  const res = await fetch(`${API_BASE}/api/payments/pricing`);
  if (!res.ok) throw new Error("Could not load pricing");
  return res.json();
}

// The client picks a (plan_id, billing_cycle) only — the backend looks the
// price up from its server-side map. Anything the client sent for `amount`
// would be ignored, so we don't pass one.
export async function createRazorpayOrder(input: {
  // A plan id ("plus"|"pro") OR a one-time credit-pack id ("pack_1k" etc.).
  // billing_cycle is ignored for packs (the server stores "once").
  plan_id: string;
  billing_cycle: "monthly" | "annual";
}): Promise<CreateRazorpayOrderResponse> {
  const res = await fetch(`${API_BASE}/api/payments/create-order`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(input),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not start checkout" }));
    throw new Error(err.detail || "Could not start checkout");
  }
  return res.json();
}

export interface VerifyRazorpayPaymentResponse {
  status: "success";
  order_id: string;
  payment_id: string;
  plan: string;
  credits_granted: number;
  new_balance: number;
}

export async function verifyRazorpayPayment(input: {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
}): Promise<VerifyRazorpayPaymentResponse> {
  const res = await fetch(`${API_BASE}/api/payments/verify-payment`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(input),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Payment verification failed" }));
    throw new Error(err.detail || "Payment verification failed");
  }
  return res.json();
}

// ─── Razorpay Subscriptions (recurring) ──────────────────────────────────────

export interface CreateRazorpaySubscriptionResponse {
  subscription_id: string;
  key_id: string;
  plan_id: string;
  billing_cycle: string;
  discount_applied: boolean;
  discount_percent: number | null;
}

export async function createRazorpaySubscription(input: {
  plan_id: "plus" | "pro";
  billing_cycle: "monthly" | "annual";
  discount_code?: string;
  payment_method?: "card" | "upi";
}): Promise<CreateRazorpaySubscriptionResponse> {
  const res = await fetch(`${API_BASE}/api/payments/create-subscription`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(input),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not start subscription" }));
    throw new Error(err.detail || "Could not start subscription");
  }
  return res.json();
}

export interface ValidateDiscountResponse {
  valid: boolean;
  reason: string | null;
  percent_off: number | null;
  currency: string | null;
  original_amount: number | null;
  discounted_amount: number | null;
}

// Pre-checkout check so the billing UI can show "20% off first month" before
// opening Razorpay. Eligibility mirrors create-subscription; read-only.
export async function validateDiscount(input: {
  code: string;
  plan_id: "plus" | "pro";
  billing_cycle: "monthly" | "annual";
}): Promise<ValidateDiscountResponse> {
  const qs = new URLSearchParams(input).toString();
  const res = await fetch(`${API_BASE}/api/payments/validate-discount?${qs}`, {
    headers: authHeaders(),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not validate code" }));
    throw new Error(err.detail || "Could not validate code");
  }
  return res.json();
}

export interface VerifyRazorpaySubscriptionResponse {
  status: "success";
  subscription_id: string;
  plan: string;
}

export async function verifyRazorpaySubscription(input: {
  razorpay_payment_id: string;
  razorpay_subscription_id: string;
  razorpay_signature: string;
}): Promise<VerifyRazorpaySubscriptionResponse> {
  const res = await fetch(`${API_BASE}/api/payments/verify-subscription`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(input),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Subscription verification failed" }));
    throw new Error(err.detail || "Subscription verification failed");
  }
  return res.json();
}

export async function cancelSubscription(): Promise<{ status: string; active_until: string | null }> {
  const res = await fetch(`${API_BASE}/api/payments/cancel-subscription`, {
    method: "POST",
    headers: jsonAuthHeaders(),
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not cancel subscription" }));
    throw new Error(err.detail || "Could not cancel subscription");
  }
  return res.json();
}

// ─── Review Upload API ───────────────────────────────────────────────────────

export async function uploadForReview(file: File): Promise<{ project_id: string }> {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE}/api/reviews/upload`, {
    method: "POST",
    headers: authHeaders(),
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Failed to upload file for review");
  }
  const data = await res.json();
  invalidateReviewProjects();
  return data;
}

// Support — submit a help request (title + message + optional screenshot/PDF).
// Multipart so the optional attachment rides along in a single request.
export async function submitSupportRequest(
  title: string,
  message: string,
  file?: File | null,
): Promise<{ request_id: string; created_at: string }> {
  const formData = new FormData();
  formData.append("title", title);
  formData.append("message", message);
  if (file) formData.append("file", file);
  const res = await fetch(`${API_BASE}/api/support/requests`, {
    method: "POST",
    headers: authHeaders(),
    body: formData,
  });
  check401(res);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to submit" }));
    throw new Error(err.detail || "Failed to submit support request");
  }
  return res.json();
}

// Public Loop-tier waitlist form (loop landing) — unauthenticated, like the
// contact form below. A 409 means the email is already on the list; callers
// treat that as a friendly outcome, not an error, so it's flagged here.
export class AlreadyOnWaitlistError extends Error {}

export async function joinWaitlist(body: {
  name: string;
  email: string;
  institution: string;
  referrer: string;
  position: string;
  other_info?: string;
}): Promise<{ message: string }> {
  const res = await fetch(`${API_BASE}/api/waitlist`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (res.status === 409) throw new AlreadyOnWaitlistError("You're already on the waitlist");
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to join the waitlist" }));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : "Failed to join the waitlist");
  }
  return res.json();
}

// Public contact form (login page) — no auth, so no authHeaders/check401 here.
// A 401 redirect would be wrong for a visitor who was never signed in.
export async function submitContactRequest(
  name: string,
  email: string,
  title: string,
  message: string,
): Promise<{ request_id: string; created_at: string }> {
  const res = await fetch(`${API_BASE}/api/support/contact`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, email, title, message }),
  });
  if (res.status === 429) throw new Error("Too many messages — please try again in a few minutes.");
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Failed to send" }));
    const detail = err.detail;
    throw new Error(typeof detail === "string" ? detail : "Failed to send your message");
  }
  return res.json();
}

// ── Writing-mode Skills ──────────────────────────────────────────────────────
// A skill is only extra prompt text that constrains writing-mode generation. The
// active skill is resolved + injected server-side, so the chat-run path is unchanged;
// these helpers only drive the Skills management modal.

/** Full skills catalog for the current user: code-defined globals (with the user's
 *  edits folded in) + the user's own skills + the active selection. */
export async function getSkills(mode?: "writing" | "research"): Promise<{
  globals: Skill[];
  user: Skill[];
  active_skill_id: string | null;
  active_research_skill_id: string | null;
}> {
  const qs = mode ? `?mode=${mode}` : "";
  const res = await fetch(`${API_BASE}/api/skills${qs}`, { headers: authHeaders() });
  check401(res);
  if (!res.ok) throw new Error("Failed to load skills");
  return res.json();
}

/** Create a user skill. Pass `base_skill_id` (a "global:…" id) to upsert a private
 *  fork/edit of a global skill instead of creating a from-scratch one. */
export async function createSkill(body: {
  name: string;
  description?: string | null;
  prompt: string;
  base_skill_id?: string | null;
  mode?: "writing" | "research";
}): Promise<Skill & { fork_id?: string }> {
  const res = await fetch(`${API_BASE}/api/skills`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(body),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to save skill");
  return res.json();
}

/** Update a user skill (or a fork) by its UUID. */
export async function updateSkill(
  skillId: string,
  body: { name?: string; description?: string | null; prompt?: string },
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/skills/${skillId}`, {
    method: "PATCH",
    headers: jsonAuthHeaders(),
    body: JSON.stringify(body),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to update skill");
}

/** Delete a user skill, or reset an edited global back to its default (delete the fork). */
export async function deleteSkill(skillId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/api/skills/${skillId}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  check401(res);
  if (!res.ok) throw new Error("Failed to delete skill");
}

/** Set the account-wide active skill (a global id, a user-skill UUID, or null to clear).
 *  `mode` picks which pointer: the writing skill (default) or the research skill —
 *  the two selections are independent. */
export async function setActiveSkill(
  skillId: string | null,
  mode: "writing" | "research" = "writing",
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/skills/active`, {
    method: "PATCH",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ skill_id: skillId, mode }),
  });
  check401(res);
  if (!res.ok) {
    // Attach the HTTP status so callers can tell a genuine server rejection
    // (4xx — roll back to server truth) from a transient network/5xx blip.
    const err = new Error("Failed to set active skill") as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
}

/** Generate a skill draft with Claude Sonnet 5 from a natural-language prompt.
 *  Returns an unsaved draft — the user reviews it, then calls createSkill to save. */
export async function generateSkill(
  prompt: string,
  mode: "writing" | "research" = "writing",
): Promise<{ name: string; description: string | null; prompt: string }> {
  const res = await fetch(`${API_BASE}/api/skills/generate`, {
    method: "POST",
    headers: jsonAuthHeaders(),
    body: JSON.stringify({ prompt, mode }),
  });
  check401(res);
  await check402(res);
  if (!res.ok) throw new Error("Failed to generate skill");
  return res.json();
}

// ── Workshops (public — no auth) ─────────────────────────────────────────────
// The registration form is a shareable link, so none of these send a token and
// none of them run check401: a 401 redirect would be wrong for a visitor with
// no account. Prices always come from the server; the client only picks seats.

export interface WorkshopPriceRow {
  seats: number;
  tier: "early" | "standard";
  unit_amount: number;   // per seat, smallest currency unit (paise / cents)
  total_amount: number;  // unit_amount × seats
}

export interface WorkshopBatchRow {
  id: string;
  position: number;
  label: string;
  /** Only "open" is selectable. Batches fill in order — the next unlocks when
   *  the current one is full. The last batch is uncapped and never fills. */
  status: "full" | "open" | "locked" | "closed";
  capacity: number | null;        // null = uncapped
  seats_remaining: number | null; // null = uncapped
  starts_on: string | null;
  ends_on: string | null;
}

export interface WorkshopInfo {
  code: string;
  title: string;
  subtitle: string | null;
  status: "draft" | "open" | "closed";
  currency: string;
  symbol: string;
  form_version: number;
  max_seats_per_registration: number;
  starts_at: string | null;
  prices: WorkshopPriceRow[];
  early_seats_remaining: number;
  early_bird_seat_limit: number;
  batches: WorkshopBatchRow[];
}

export interface WorkshopParticipantInput {
  name: string;
  email: string;
  university: string;
  whatsapp: string;
  role: "undergraduate" | "masters" | "phd" | "other";
  preferred_topic?: string | null;
  role_other?: string | null;
  challenge?: string | null;
  mentorship_reason?: string | null;
}

export interface WorkshopOrder {
  registration_id: string;
  order_id: string;
  key_id: string;
  amount: number;
  unit_amount: number;
  currency: string;
  price_tier: "early" | "standard";
  seats: number;
  workshop_title: string;
  // The batch the SERVER assigned — the client's choice is only a staleness
  // check, so this is the authoritative answer for the checkout summary.
  batch_label: string | null;
  batch_dates: string | null;
}

export interface WorkshopVerifyResponse {
  status: string;
  order_id: string;
  workshop_title: string;
  seats: number;
  attendees: { name: string; email: string; code: string }[];
  batch_label: string | null;
  batch_dates: string | null;
}

/** Public workshop config + the live price table. Returns null when the code is
 *  unknown or the workshop is still a draft, so callers (e.g. the site banner)
 *  can simply render nothing. */
export async function getWorkshop(code: string): Promise<WorkshopInfo | null> {
  const res = await fetch(`${API_BASE}/api/workshops/${encodeURIComponent(code)}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("Could not load the workshop");
  return res.json();
}

/** Submit the group and get a Razorpay order back. The server prices it — the
 *  amount is never sent from here. */
export async function registerForWorkshop(
  code: string,
  input: {
    seats: number;
    participants: WorkshopParticipantInput[];
    // The batch shown to the user. The server re-resolves the open batch and
    // 409s on a mismatch, so a form left open while the batch filled can't
    // silently register into a closed one.
    batch_id?: string | null;
    source?: string | null;
  },
): Promise<WorkshopOrder> {
  const res = await fetch(`${API_BASE}/api/workshops/${encodeURIComponent(code)}/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not start your registration" }));
    // FastAPI validation errors arrive as an array of {loc, msg}; surface the
    // first message rather than "[object Object]".
    const detail = Array.isArray(err.detail)
      ? err.detail[0]?.msg || "Please check the form and try again"
      : err.detail;
    throw new Error(detail || "Could not start your registration");
  }
  return res.json();
}

// ── Workshop applications ────────────────────────────────────────────────────

export interface WorkshopApplicantRow {
  id: string;
  position: number;
  name: string;
  email: string;
  university: string;
  preferred_topic: string | null;
  whatsapp: string;
  role: "undergraduate" | "masters" | "phd" | "other";
  role_other: string | null;
  challenge: string | null;
  mentorship_reason: string | null;
  code: string | null;
  answers: Record<string, unknown> | null;
}

export interface WorkshopRegistrationRow {
  id: string;
  status: "pending" | "paid" | "failed";
  seats: number;
  contact_name: string;
  contact_email: string;
  contact_phone: string;
  batch_label: string | null;
  price_tier: "early" | "standard";
  unit_amount: number;
  total_amount: number;
  currency: string;
  symbol: string;
  source: string | null;
  created_at: string;
  paid_at: string | null;
  participants: WorkshopApplicantRow[];
}

export interface WorkshopRegistrationList {
  workshop_code: string;
  workshop_title: string;
  total: number;
  status_counts: Record<string, number>;
  registrations: WorkshopRegistrationRow[];
}

/** List of a workshop's registrations, form answers inline. */
export async function listWorkshopRegistrations(
  code: string,
): Promise<WorkshopRegistrationList> {
  const res = await fetch(
    `${API_BASE}/api/workshops/${encodeURIComponent(code)}/registrations`,
  );
  if (!res.ok) throw new Error("Could not load the applications");
  return res.json();
}

/** Confirm the checkout callback and receive every attendee's code. */
export async function verifyWorkshopPayment(input: {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
}): Promise<WorkshopVerifyResponse> {
  const res = await fetch(`${API_BASE}/api/workshops/verify-payment`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Payment verification failed" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "Payment verification failed");
  }
  return res.json();
}
