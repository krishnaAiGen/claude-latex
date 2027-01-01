// Writing-mode Skill — a reusable prompt fragment that constrains generation.
// `kind` "global" = code-defined (shipped to everyone); "user" = the user's own.
// For a global, `is_edited` marks a private fork and `fork_id` is that fork's UUID
// (used to reset/update the edit). Selection is account-wide; see `activeSkillId`.
export interface Skill {
  id: string;              // "global:…" for globals, or a UUID for user skills
  name: string;
  description: string | null;
  prompt: string;
  kind: "global" | "user";
  // Which agent the skill constrains — "writing" (editor) or "research" (chat loop).
  // Optional because older cached payloads may lack it; absent → writing.
  mode?: "writing" | "research";
  is_edited?: boolean;
  fork_id?: string | null;
  base_skill_id?: string | null;
}

export interface ModelOption {
  id: string;
  name: string;
  tier: "Best" | "Medium" | "Lowest";
  inputPrice: string;
  outputPrice: string;
  reasoning?: boolean;
  // `disabled: true` and `disabledInModes` keep the entry visible-but-greyed
  // (sorted to bottom of the dropdown). `hideInModes` is stronger — the entry
  // is filtered out entirely for that mode. Use hideInModes when the model
  // shouldn't be offered at all (e.g. unsupported in research), reserve the
  // disabled variants for "coming soon" / "not yet enabled here" affordances.
  disabled?: boolean;
  disabledInModes?: AppMode[];
  hideInModes?: AppMode[];
  // 1-3 signal bars (network-strength style), surfaced in the model dropdown
  // as a Brain (intelligence) gauge and a Zap (speed) gauge so users can pick
  // by trade-off, not just tier+price. The dropdown's sort control reads these
  // two scores: "Intelligence" sorts by reasoningScore, "Latency" by speedScore
  // (higher = faster / lower latency), "Optimal" by the two combined.
  reasoningScore?: 1 | 2 | 3; // intelligence
  speedScore?: 1 | 2 | 3;     // speed — higher means lower latency
  // Minimum plan tier required to SELECT this model. Mirrors backend
  // entitlements.MODEL_MIN_TIER: "free" = all; "plus" = mid-tier (Plus+);
  // "pro" = premium (Sonnet 5 etc.). Undefined defaults to "plus".
  minTier?: "free" | "plus" | "pro";
}

export const AVAILABLE_MODELS: ModelOption[] = [
  { id: "anthropic/claude-sonnet-5", name: "Claude Sonnet 5", tier: "Best", inputPrice: "$2", outputPrice: "$10", reasoningScore: 3, speedScore: 3, minTier: "pro" },
  { id: "qwen/qwen3-235b-a22b-2507", name: "Qwen 3 235B", tier: "Lowest", inputPrice: "$0.07", outputPrice: "$0.10", disabled: true, minTier: "plus" },
  { id: "deepseek/deepseek-v4-flash-0731", name: "DeepSeek V4 Flash 0731", tier: "Medium", inputPrice: "$0.20", outputPrice: "$0.80", reasoningScore: 2, speedScore: 2, minTier: "free" },
  { id: "openai/gpt-4.1-nano", name: "GPT-4.1 Nano", tier: "Medium", inputPrice: "$0.10", outputPrice: "$0.40", reasoningScore: 1, speedScore: 3, minTier: "free" },
  { id: "deepseek/deepseek-v3.2", name: "DeepSeek V3.2", tier: "Medium", inputPrice: "$0.25", outputPrice: "$0.38", disabledInModes: ["writing", "research"], minTier: "plus" },
  { id: "moonshotai/kimi-k2.6", name: "Kimi K2.6", tier: "Medium", inputPrice: "$0.75", outputPrice: "$3.50", reasoning: true, reasoningScore: 1, speedScore: 3, minTier: "plus" },
  { id: "z-ai/glm-5.2", name: "GLM 5.2", tier: "Medium", inputPrice: "$0.60", outputPrice: "$2.20", reasoning: true, reasoningScore: 2, speedScore: 2, minTier: "plus" },
  { id: "google/gemini-3-flash-preview", name: "Gemini 3 Flash Preview", tier: "Medium", inputPrice: "$0.50", outputPrice: "$3", disabledInModes: ["review"], reasoningScore: 1, speedScore: 3, minTier: "plus" },
  { id: "google/gemini-3.1-pro-preview", name: "Gemini 3.1 Pro Preview", tier: "Best", inputPrice: "$2–$4", outputPrice: "$12–$18", reasoning: true, disabledInModes: ["research", "review"], reasoningScore: 3, speedScore: 2, minTier: "pro" },
  { id: "google/gemini-3.5-flash", name: "Gemini 3.5 Flash", tier: "Medium", inputPrice: "$1.50", outputPrice: "$9", reasoning: true, disabledInModes: ["research", "review"], reasoningScore: 2, speedScore: 3, minTier: "plus" },
];

export interface Project {
  id: string;
  name: string;
  description: string | null;
  // "code" projects open a sandboxed workspace (/code/<id>) rather than the
  // LaTeX editor — see app/code and orchestrator/README.md.
  source?: "writing" | "review" | "research" | "code";
  // What a writing project produces. Absent on projects created before the
  // ppt feature shipped — treat undefined as "paper".
  kind?: "paper" | "ppt";
  created_at: string;
  updated_at: string;
  role?: "owner" | "editor" | "commenter" | "viewer";
  doc_version?: number;
}

export interface DocumentDraft {
  content: string;
  forked_from_version: number;
  updated_at: string;
  main_version: number;
  main_ahead: boolean;
  main_content: string;
}

export interface DocumentVersion {
  id: string;
  version_number: number;
  pushed_by: { id: string; name: string };
  ai_summary: string;
  diff_stats: { lines_added: number; lines_removed: number; sections_changed: string[] } | null;
  created_at: string;
}

export interface ProjectMember {
  user_id: string;
  name: string | null;
  email: string;
  role: "owner" | "editor" | "commenter" | "viewer";
}

export interface ProjectInvitation {
  id: string;
  email: string;
  role: "viewer" | "commenter" | "editor";
  created_at: string;
  expires_at: string | null;
}

export interface Comment {
  id: string;
  userId: string;
  userName: string;
  parentId: string | null;
  lineNumber: number | null;
  // Precise selection anchor (1-indexed; lineNumber is the start line). Optional —
  // replies and pre-existing comments have no anchor and fall back to line highlight.
  startCol?: number | null;
  endLine?: number | null;
  endCol?: number | null;
  selectedText?: string | null;
  content: string;
  resolved: boolean;
  replies: Comment[];
  createdAt: string;
  // Set on every write; only meaningful as an "edited" marker when it differs
  // from createdAt. Older payloads omit it.
  updatedAt?: string | null;
}

export interface PresenceUser {
  userId: string;
  name: string;
  role: string;
  activity: "idle" | "ai_thinking";
}

export interface MemberDraft {
  user_id: string;
  name: string | null;
  email: string;
  role: string;
  lines_changed: number;
  updated_at: string;
}

export interface FileNode {
  name: string;
  path: string;
  type: "file" | "folder";
  size?: number;
  children?: FileNode[];
}

export interface CompilationError {
  line: number | null;
  message: string;
  file: string | null;
}

export interface CompilationResult {
  success: boolean;
  pdf_url: string | null;
  log: string;
  errors: CompilationError[];
  warnings: string[];
}

export interface DiffEntry {
  type: "insert" | "delete";
  line: number;
  content: string;
}

export interface FileDiffEntry {
  file_path: string;
  original: string;
  diff: DiffEntry[];
  is_new: boolean;
}

// A single pending proposal from the unified editor agent, awaiting Accept/Reject.
export interface UnifiedReview {
  editId: string;
  tool: string;
  filePath: string;
  diff: DiffEntry[];
  original: string;
  proposed: string;
  isNew: boolean;
  failedHunks: number | null;
  // generate_figure only: the rendered image as a data: URL, plus the caption the
  // agent intends to use. Present means "approve this picture", not "approve this
  // diff" — the banner renders the image instead of a diff.
  previewImage?: string | null;
  caption?: string | null;
  // Something to know before accepting: what is overwritten, that a picture is AI-made.
  note?: string | null;
  // ask_user only. The card is a question, and the answer goes back as `feedback`.
  question?: string | null;
  options?: string[] | null;
  // One card that changes several files: {path: text before the change}.
  files?: Record<string, string> | null;
}

export interface SelectionContext {
  selected_text: string;
  selection_range: {
    start_line: number;
    end_line: number;
  };
}

export interface UsageSummary {
  credits_used: number;
  credits_limit: number;
  by_category: { writing: number; research: number; review: number };
  plan: string;
  is_unlimited: boolean;
  has_credits: boolean;
}

// Monthly review-cap status for a project, tracked separately for Speed and
// Deep. Lets the client disable the Start button before the user clicks. A
// `*_per_month` of null means the owner's plan grants unlimited of that type.
export interface ReviewUsage {
  speed_used_this_month: number;
  deep_used_this_month: number;
  speed_reviews_per_month: number | null;
  deep_reviews_per_month: number | null;
  plan: string;
}

// Stable number→paperId map shipped with a research assistant message so the
// client resolves an inline [n] citation to the exact paper.
export interface CitationRef {
  n: number;
  id: string;
}

// One chat inside a research project. Each carries its own paper collection, so
// `paper_count` is that chat's set — not the project's total.
export interface ResearchConversationData {
  id: string;
  title: string;
  title_generated: boolean;
  paper_count: number;
  user_message_count: number;
  // The project's oldest chat. Legacy single-thread history seeds into this one.
  is_default: boolean;
  last_message_at: string | null;
  created_at: string | null;
}

// "Ask with AI": one retrieved PDF passage the answer cited as [Sn]. Clicking the
// marker jumps the PDF viewer to `page` and highlights `quote`.
export interface AnswerSource {
  n: number;
  page: number;
  quote: string;
  section: string;
  // Which paper this passage lives in. An answer can span several papers, so the
  // click target is per-source — the message-level `sourcePaperId` only ever
  // worked because the old path was single-paper by construction. Optional so
  // transcripts saved before multi-paper answers still parse.
  paper_id?: string;
  paper_title?: string;
  // false → `page` is the indexer's interpolated estimate, not a located match, so
  // the highlight may not land. Drives the "couldn't locate exactly" hint.
  page_exact: boolean;
  // "sentence" = the specific sentence behind the claim; "passage-start" = the
  // model paraphrased too far to pin down, so we point at the passage's opening.
  match: "sentence" | "passage-start";
}

// An AI-generated illustration stored in the project's file prefix. `path` is a
// project-relative file path (e.g. "generated/ab12.png"), NOT a URL — the answer
// markdown references it as `figure:<path>` and the renderer resolves it through
// an authenticated blob fetch, since a bare <img src> can't send the auth header.
export interface GeneratedFigure {
  path: string;
  caption?: string;
}

// A per-message file upload, exactly as returned by POST .../chat/attachment.
// The FULL object (including the extracted text / base64 data URL in `content`)
// is echoed back in the run body of whichever chat sends it — writing, research
// or review. `paper_id`/`paper_title` are present when a PDF was ingested into
// the project's paper collection (enables retrieval + deep_read server-side).
export interface ChatAttachment {
  attachment_id: string;
  filename: string;
  file_type: "pdf" | "image";
  content: string;
  size_bytes?: number;
  s3_key?: string;
  // Set when an attached PDF joined the project's collection. The agent then
  // reads it with deep_read instead of receiving the whole document inline, so
  // this doubles as the "readable in depth" flag for the chip.
  paper_id?: string | null;
  paper_title?: string | null;
}

export interface ChatMessageData {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: Date;
  context?: SelectionContext;
  // Research mode: illustrations drawn during this answer.
  images?: GeneratedFigure[];
  // Research mode: number→paperId map for resolving [n] citations in `content`.
  citations?: CitationRef[];
  // "Ask with AI": passage targets for resolving inline [Sn] markers in `content`.
  sources?: AnswerSource[];
  // The paper those [Sn] markers belong to — a source click is only actionable
  // while that paper is the one open in the reader.
  sourcePaperId?: string;
  // Snapshot of tool-step timeline frozen into a stopped/paused assistant message.
  toolSteps?: { label: string; message: string; color: string; isSubItem?: boolean }[];
  kind?: "divider";
  // Research mode: marks the assistant message as a paused ReAct run. The
  // renderer shows real A)/B) buttons instead of relying on the markdown text —
  // A routes to a tool-less synthesis that cannot search, B resumes searching.
  pauseCard?: boolean;
  // Wall-clock ms from user-message send → assistant-message finalize. Surfaced as
  // a subtle footer chip so model-vs-model latency is visible while benchmarking.
  durationMs?: number;
  // The model's working-out, shown collapsed above the answer.
  reasoning?: string;
  // Pictures the answer shows as ![..](preview:N): data: URLs, in order.
  previews?: string[];
  hasSnapshot?: boolean;
  // Research mode: id the server gave a persisted answer. Saved back with the
  // transcript so a reconnect can tell "already have it" from "missed it".
  mid?: string;
}

export interface AgentResponse {
  type: "agent_response";
  message: string;
  reasoning?: string | null;
  previews?: string[] | null;
  latex_content: string | null;
  diff: DiffEntry[] | null;
  pdf_url: string | null;
  compilation: CompilationResult | null;
  file_edits_diff: FileDiffEntry[] | null;
}

// ─── Review Mode ───────────────────────────────────────────────────────────────

export type AppMode = "writing" | "review" | "research" | "code";

export interface ResearchPaperData {
  id: string;
  title: string;
  authors: string;
  year: number | null;
  venue: string | null;
  abstract: string | null;
  abstract_source: string;
  link: string | null;
  pdf_url: string | null;
  doi: string | null;
  citations: number;
  source: string | null;
  tags: string[];
  pinned: boolean;
  has_pdf: boolean;
  // Readable body stored server-side for sources that never have a PDF (patents
  // scraped from Google Patents). Flag only — Read Mode fetches the text itself.
  has_full_text?: boolean;
  sections_json: string | null;
  paper_type: string | null;
  core_rank: string | null;
  score: number;
  sjr: number | null;
  h_index: number | null;
  sjr_quartile: string | null;  // Q1, Q2, Q3, Q4
  publisher: string | null;
  user_notes: string | null;
  added_by: string;
  created_at: string | null;
}

// ── Knowledge graph ("Visualize papers") ─────────────────────────────────────
export interface GraphNode {
  id: string;
  title: string;
  authors: string;
  year: number | null;
  venue: string | null;
  citations: number;
  has_abstract: boolean;
  cluster: number;
  color: string;
  degree?: number;
  isolated?: boolean;
  hub?: boolean;
}
export interface GraphEdge {
  source: string;
  target: string;
  type: "similarity" | "citation";
  weight: number;
  explanation?: string;
}
export interface GraphCluster {
  id: number;
  label: string;
  summary: string;
  color: string;
  size: number;
}
export interface GraphGap {
  a: number; b: number; a_label: string; b_label: string;
}
export interface PaperGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  clusters: GraphCluster[];
  meta: {
    empty?: boolean;
    gaps?: GraphGap[];
    edge_counts?: { similarity: number; citation: number };
    outline?: string;
    analysis?: string;
  };
}
export interface PaperGraphResponse {
  graph: PaperGraph | null;
  exists: boolean;
  stale: boolean;
  paper_count: number;
  built_at?: string;
}

export type ReviewPhase = "history" | "setup" | "running" | "done";

export interface ReviewFinding {
  id: string;
  agent: "novelty" | "soundness" | "rigor" | "clarity";
  severity: "critical" | "major" | "minor" | "nit";
  title: string;
  section: string;
  line: number | null;
  body: string;
  fix: string;
  relatedBenchmarks: string[];
  confidence: number;
  fixability?: "easy" | "moderate" | "hard";
  /** The paper's own words, checked to be in it. Speed review only. */
  quote?: string;
}

export interface ReviewStrength {
  agent: string;
  significance: "groundbreaking" | "major" | "minor";
  title: string;
  body: string;
  relatedBenchmarks: string[];
}

export interface DimensionScore {
  score: number;
  of: number;  // Now 5.0 instead of 10.0
  label: string;
}

export interface MetaRecommendation {
  verdict: string;
  confidence: number;
  overall: number;
  summary: string;
  strengths: string[];
  weaknesses: string[];
  actionPlan: { label: string; items: string[] }[];
  acceptance_criteria?: string[];
  /** Speed review only. */
  reviewers?: ReviewerReport[];
  venue_expects?: string;
}

export interface ReviewerReport {
  id: string;
  role: string;
  score: number;
  confidence: number;
  summary: string;
  accept_because: string;
  reject_because: string;
  questions: string[];
}

export interface BenchmarkPaper {
  id: string;
  title: string;
  authors: string;
  venue: string;
  year: number;
  citations: number;
  similarity: number;
  tags: string[];
  abstract?: string;
  link?: string;
  context_type?: "paper_local" | "paper_global" | "paper_methodology" | "not_paper_local";
}

export interface ReviewProject {
  id: string;
  name: string;
  description: string | null;
  created_at: string;
  // Last activity (a review started, the project renamed). This is what the
  // list is ordered by, so it's what the card should show.
  updated_at: string;
  review_count: number;
  latest_status: "pending" | "running" | "done" | "error" | null;
  latest_venue: string | null;
  latest_verdict: string | null;
  latest_overall: number | null;
}

export interface ReviewSummary {
  id: string;
  project_id: string;
  project_name?: string;
  venue: string;
  topic: string;
  mode: string;
  status: "pending" | "running" | "done" | "error";
  progress_pct: number;
  created_at: string;
  completed_at: string | null;
  meta_verdict: string | null;
  meta_overall: number | null;
  finding_count?: number;
}

export interface ReviewVenue {
  id: string;
  name: string;
  track: string;
  pages: number | string;
  deadline: string;
  color: string;
}

export interface VenueSearchResult {
  sourceid: string;
  title: string;
  type: string;
  sjr: number | null;
  sjr_quartile: string | null;
  h_index: number | null;
  country: string | null;
  publisher: string | null;
}

export interface ReviewConfig {
  venue: string;
  topic: string;
  mode: "speed" | "depth" | "novelty" | "rebuttal";
}

// ───────────────────────────────────────────────────────────────────────────────

export type WSMessage =
  | { type: "agent_thinking"; content: string }
  | { type: "agent_message_delta"; content: string }
  | { type: "agent_reasoning_delta"; content: string }
  | { type: "agent_working" }
  | { type: "paraphrase_delta"; request_id: string; content: string }
  | { type: "paraphrase_done"; request_id: string; result: string }
  | { type: "paraphrase_error"; request_id: string; message?: string; code?: string }
  | AgentResponse
  | {
      type: "compile_status";
      status: string;
      triggered_by?: string;
      triggered_by_name?: string;
      job_id?: string;
      pdf_url?: string | null;
      errors?: CompilationError[];
      warnings?: string[];
    }
  | { type: "error"; message: string; code?: string }
  | { type: "main_updated"; version_number: number; pushed_by: string; ai_summary: string }
  | { type: "presence_join"; user_id: string; name: string; role: string }
  | { type: "presence_leave"; user_id: string }
  | { type: "ai_thinking"; user_id: string; user_name: string }
  | { type: "ai_done"; user_id: string }
  | { type: "comment_added"; comment: Comment }
  | { type: "comment_resolved"; comment_id: string; resolved: boolean }
  | { type: "comment_updated"; comment_id: string; content: string; updated_at: string }
  | { type: "tool_status"; tool?: string; step?: string; message: string; color?: string; is_sub_item?: boolean; paper_count?: number }
  | {
      type: "research_chat_response";
      message: string;
      citations?: CitationRef[];
      sources?: AnswerSource[];
      source_paper_id?: string;
      images?: GeneratedFigure[];
    }
  | { type: "research_stopped"; message: string }
  | { type: "research_paused"; message: string }
  | {
      type: "research_status";
      in_progress: boolean;
      // Which chats have a run in flight. Absent from pre-conversations servers, in
      // which case `in_progress` is read as "the project is busy".
      running_conversation_ids?: string[];
    }
  // The LLM named an untitled chat after its first exchange.
  | { type: "research_conversation_titled"; conversation_id: string; title: string }
  | { type: "research_papers_updated" }
  | { type: "file_created"; path: string }
  | { type: "file_renamed"; old_path: string; new_path: string }
  | { type: "file_deleted"; path: string; primary_tex: string | null }
  // Unified editor agent (Claude-Code-style interleaved approval). A mutating
  // tool proposes a change and the run pauses on `edit_review` until the user
  // sends an `edit_decision`; the backend then applies it live and emits
  // `edit_applied` (or `edit_rejected`). `chat_status` answers get_chat_status.
  | {
      type: "edit_review";
      edit_id: string;
      tool: string;
      file_path: string;
      udiff: string | null;
      diff: DiffEntry[];
      original: string;
      proposed: string;
      is_new: boolean;
      failed_hunks: number | null;
      // generate_figure only — the render to approve (data: URL) + its caption.
      preview_image?: string | null;
      caption?: string | null;
      note?: string | null;
      question?: string | null;
      options?: string[] | null;
      files?: Record<string, string> | null;
    }
  | { type: "edit_applied"; edit_id: string; file_path: string; auto?: boolean; tool?: string }
  | { type: "edit_rejected"; edit_id: string; file_path: string }
  | { type: "chat_status"; in_progress: boolean }
  // The agent's plan for the current turn, resent whole on every change.
  | {
      type: "todo_update";
      todos: { id: number; task: string; status: "pending" | "in_progress" | "completed" }[];
      rendered?: string;
    }
  // A message the user typed mid-run: QUEUED server-side (rather than the old
  // agent_busy rejection) and delivered at the agent's next tool boundary.
  | { type: "steering_queued"; message: string; pending?: number }
  // Yjs collab — awareness (cursors / selections / colors) over JSON. Yjs
  // sync deltas themselves travel as binary frames and are handled outside
  // this discriminated union.
  | { type: "awareness_update"; user_id: string; state: { user?: { name: string; color: string; id: string }; cursor?: unknown; selection?: unknown } }
  | { type: "awareness_leave"; user_id: string };
