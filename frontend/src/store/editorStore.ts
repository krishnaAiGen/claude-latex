import { create } from "zustand";
import * as Sentry from "@sentry/nextjs";
import { startReview as startReviewApi, getSkills, setActiveSkill as setActiveSkillApi } from "@/lib/api";
import { joinThoughts } from "@/lib/liveThinking";
import type { Editor } from "@tiptap/react";
import type {
  ChatMessageData,
  Comment,
  CompilationError,
  DiffEntry,
  FileDiffEntry,
  UnifiedReview,
  FileNode,
  PresenceUser,
  SelectionContext,
  AppMode,
  ReviewPhase,
  ReviewFinding,
  ReviewStrength,
  DimensionScore,
  MetaRecommendation,
  BenchmarkPaper,
  ReviewConfig,
  UsageSummary,
  ResearchPaperData,
  ResearchConversationData,
} from "@/lib/types";

export interface ParaphraserParams {
  intensity: "light" | "moderate" | "heavy";
  register: string;
  readingLevel: string;
  preserveTerms: boolean;
}

export interface ParaphraseState {
  requestId: string;
  status: "streaming" | "done" | "error";
  originalText: string;
  result: string;
  // Source span to replace on Accept: absolute CodeMirror offsets. Null when the
  // PDF→source mapping was low-confidence (copy-only fallback).
  range: { from: number; to: number } | null;
  error?: string;
}

const DEFAULT_PARAPHRASER_PARAMS: ParaphraserParams = {
  intensity: "moderate",
  register: "academic",
  readingLevel: "graduate",
  preserveTerms: true,
};

function loadParaphraserParams(): ParaphraserParams {
  if (typeof window === "undefined") return DEFAULT_PARAPHRASER_PARAMS;
  try {
    const raw = localStorage.getItem("paraphraserParams");
    if (raw) return { ...DEFAULT_PARAPHRASER_PARAMS, ...JSON.parse(raw) };
  } catch {
    /* ignore corrupt value */
  }
  return DEFAULT_PARAPHRASER_PARAMS;
}

interface AuthUser {
  id: string;
  email: string;
  name: string | null;
  onboarding_completed?: boolean;
  has_reviewed?: boolean;
  has_seen_tour?: boolean;
  // Collected at signup, editable in account settings.
  role?: string | null;
  organization?: string | null;
  institution?: string | null;
  // Billing — populated by /auth/me, /auth/verify-otp, /auth/google.
  // Used by useEntitlements to derive isPaid, isPro, canUseAI, etc.
  plan?: "free" | "plus" | "pro" | "unlimited";
  // Two-bucket credits: spendable balance + breakdown. `credits_limit` is kept
  // as a back-compat alias for this cycle's budget (allowance + bonus).
  credits_remaining?: number;
  monthly_allowance?: number;
  bonus_credits?: number;
  credits_limit?: number;
  monthly_credit_grant?: number;
  billing_period_end?: string | null;
  signup_bonus_granted?: boolean;
  is_paid?: boolean;        // server-computed: plan !== "free"
  is_pro_tier?: boolean;    // server-computed: plan in {pro, unlimited}
  // The user's LIVE Razorpay subscription (null when the plan came from a
  // coupon/comp or there is no subscription). /auth/me only. The billing page
  // disables checkout only for the tier this subscription is paying for.
  subscription?: {
    plan_id: "plus" | "pro";
    status: string;
    billing_cycle: "monthly" | "annual";
    current_period_end: string | null;
  } | null;
}

interface EditorStore {
  // Auth
  user: AuthUser | null;
  token: string | null;
  setAuth: (user: AuthUser, token: string) => void;
  logout: () => void;

  // Project
  currentProjectId: string | null;
  currentProjectName: string | null;
  // Mode the project was created in ("writing" | "review" | "research").
  // Drives the role × mode capability matrix in useEntitlements.
  currentProjectSource: string | null;
  // What a writing project produces: "paper" (article) or "ppt" (beamer deck).
  // Drives the editor's kind badge, the compile button label, and the
  // frame-vs-section outline. Null until project metadata arrives.
  currentProjectKind: string | null;
  // Plan of the project's OWNER. AI access for invited collaborators is
  // determined by the owner's plan (project-owner-pays-for-AI model), so
  // useEntitlements reads this — not user.plan — when computing canUseAI
  // inside a shared project.
  currentProjectOwnerPlan: string | null;
  // Whether the owner currently has spendable credits (either a paid plan
  // with budget remaining, or a free-plan owner with coupon credits). This
  // lets useEntitlements unlock AI for pre-migration coupon-holders whose
  // plan is "free" but credits_limit > 0 — the backend would accept their
  // AI call, so we shouldn't pre-emptively disable the UI.
  currentProjectOwnerHasCredits: boolean;
  setCurrentProjectId: (id: string | null) => void;
  setCurrentProjectName: (name: string | null) => void;
  setCurrentProjectMeta: (
    source: string | null,
    ownerPlan: string | null,
    ownerHasCredits: boolean,
    kind?: string | null,
  ) => void;

  // Document
  latexContent: string;
  savedContent: string;
  isDirty: boolean;

  // PDF
  pdfUrl: string | null;
  pdfTimestamp: number;

  // Compilation
  compilationStatus: "idle" | "compiling" | "success" | "error";
  compilationErrors: CompilationError[];

  // Chat
  messages: ChatMessageData[];
  isAgentProcessing: boolean;
  streamingContent: string;
  /** The model's working-out this turn, shown in a small box. */
  streamingReasoning: string;
  appendStreamingReasoning: (content: string) => void;
  /** What the model said just before its latest tool call; null before the first. */
  stepNarration: string | null;
  /** The streamed text led to a tool call, so it was working-out, not the answer. */
  foldStreamingContent: () => void;
  /** The narration to show above an edit card, or "" when there's none short enough. */
  takeNarration: () => string;
  // Wall-clock when the most recent user message was dispatched. Read once on
  // assistant-finalize to compute durationMs, then cleared. Single field is
  // safe because writing and research modes are mutually exclusive.
  pendingResponseStartedAt: number | null;

  // Editor selection
  selectedText: string | null;
  // startCol/endCol are 1-indexed columns within startLine/endLine — used to anchor
  // a comment to the EXACT selected span (not just the line).
  selectionRange: { startLine: number; endLine: number; startCol: number; endCol: number } | null;
  // ±N words of text surrounding the selection, captured at selection time
  // (from the PDF page text or the .tex source). Sent with question-mode chat
  // so the AI answers about the selected passage in context.
  selectionContext: string | null;
  editorReadOnly: boolean;

  // Diff
  activeDiff: DiffEntry[] | null;

  // Review mode (pending AI changes to accept/reject)
  reviewMode: boolean;
  pendingLatex: string | null;   // Full proposed document
  originalLatex: string | null;  // Doc before AI change (for reject)
  pendingPdfUrl: string | null;  // PDF URL from agent response
  // Maps client-side message UUID → server DB UUID (needed by ChatPanel rewind).
  messageServerIds: Record<string, string>;
  // True while the active review is a Rewind (undo), not a fresh AI suggestion.
  // ReviewBanner uses this to skip re-saving a snapshot on accept, which would
  // otherwise overwrite the rewound-from message's snapshot.
  reviewIsRewind: boolean;
  startReview: (proposed: string, pdfUrl: string | null, currentContent?: string, isRewind?: boolean) => void;
  acceptReview: () => void;
  rejectReview: () => void;

  // Multi-file review (file_editor_agent path)
  pendingFileEdits: FileDiffEntry[] | null;
  startFileReview: (fileDiffs: FileDiffEntry[]) => void;
  acceptFileReview: () => void;
  rejectFileReview: () => void;

  // Unified editor agent (Claude-Code-style): a single pending proposal shown
  // inline. Unlike the banners above, the BACKEND applies the edit on Accept and
  // broadcasts the Y.Doc update — so the frontend only renders the diff and sends
  // an edit_decision; it never mutates the Y.Text itself.
  unifiedReview: UnifiedReview | null;
  autoAcceptEdits: boolean;
  setUnifiedReview: (review: UnifiedReview | null) => void;
  setAutoAcceptEdits: (on: boolean) => void;

  setMessageServerId: (clientId: string, serverId: string) => void;
  markMessageHasSnapshot: (clientId: string) => void;

  // Collaboration
  myRole: "owner" | "editor" | "commenter" | "viewer" | null;
  draftVersion: number;       // forked_from_version of current draft
  mainVersion: number;        // current doc_version on main
  mainAhead: boolean;         // true when main was pushed since draft was forked
  mainContent: string;        // actual content on main branch
  mainContentLoaded: boolean; // true after mainContent has been fetched
  presence: PresenceUser[];
  comments: Comment[];
  showShareModal: boolean;
  showPushModal: boolean;
  setMyRole: (role: "owner" | "editor" | "commenter" | "viewer" | null) => void;
  setDraftInfo: (draftVersion: number, mainVersion: number, mainAhead: boolean) => void;
  setMainAhead: (ahead: boolean) => void;
  setMainContent: (content: string) => void;
  setPresence: (users: PresenceUser[]) => void;
  addPresenceUser: (user: PresenceUser) => void;
  removePresenceUser: (userId: string) => void;
  updatePresenceActivity: (userId: string, activity: "idle" | "ai_thinking") => void;
  setComments: (comments: Comment[]) => void;
  addComment: (comment: Comment) => void;
  updateCommentResolved: (commentId: string, resolved: boolean) => void;
  updateCommentContent: (commentId: string, content: string, updatedAt?: string | null) => void;
  setShowShareModal: (show: boolean) => void;
  setShowPushModal: (show: boolean) => void;

  // Writing-mode Skills. `activeSkill` is a lightweight {id,name} for the settings
  // label; the full catalog is owned by the SkillsModal. Selection is account-wide
  // and persisted server-side — the store just mirrors it. null = no skill.
  showSkillsModal: boolean;
  setShowSkillsModal: (show: boolean) => void;
  activeSkill: { id: string; name: string } | null;
  // Last error from an active-skill write, surfaced to the UI. null = no error.
  skillError: string | null;
  setSkillError: (msg: string | null) => void;
  // Reads the account-wide selection back from the server. Reads that race a save
  // are dropped (the local value is newer); `force` bypasses that for the rollback.
  refreshActiveSkill: (opts?: { force?: boolean }) => Promise<void>;
  applyActiveSkill: (skill: { id: string; name: string } | null) => Promise<void>;

  // App mode (writing vs review)
  appMode: AppMode;
  setAppMode: (mode: AppMode) => void;

  // AI Review pipeline state
  reviewProjectId: string | null;
  setReviewProjectId: (id: string) => void;
  reviewPhase: ReviewPhase;
  reviewConfig: ReviewConfig | null;
  reviewId: string | null;
  reviewFindings: ReviewFinding[];
  reviewStrengths: ReviewStrength[];
  reviewDimensionScores: Record<string, DimensionScore>;
  reviewMetaRecommendation: MetaRecommendation | null;
  reviewBenchmarkPapers: BenchmarkPaper[];
  activeReviewFinding: string | null;
  reviewOutputTab: "meta" | "sections" | "benchmark";
  setReviewConfig: (config: ReviewConfig) => void;
  startReviewRun: (projectId: string, config: ReviewConfig) => Promise<void>;
  setReviewPhase: (phase: ReviewPhase) => void;
  setReviewId: (id: string | null) => void;
  setReviewResults: (
    findings: ReviewFinding[],
    strengths: ReviewStrength[],
    scores: Record<string, DimensionScore>,
    meta: MetaRecommendation,
    benchmarks: BenchmarkPaper[]
  ) => void;
  setActiveReviewFinding: (id: string | null) => void;
  setReviewOutputTab: (tab: "meta" | "sections" | "benchmark") => void;
  clearReviewOutput: () => void;

  // Review chat (separate from editor chat)
  reviewChatMessages: ChatMessageData[];
  reviewChatStreaming: string;
  isReviewChatProcessing: boolean;
  addReviewChatMessage: (msg: ChatMessageData) => void;
  setReviewChatMessages: (msgs: ChatMessageData[]) => void;
  setReviewChatProcessing: (processing: boolean) => void;
  appendReviewChatStreaming: (content: string) => void;
  clearReviewChatStreaming: () => void;

  // Research mode
  researchPapers: ResearchPaperData[];
  // Bumped when the backend signals the collection changed server-side (e.g. the
  // post-answer prune deleted uncited papers). PaperLibrary watches this to refetch.
  researchPapersVersion: number;
  bumpResearchPapersVersion: () => void;
  researchLibraryFilters: {
    query: string; filter: string; sortBy: string;
    advPublisher: string; advQuartile: string; advMinSjr: string; advMinCitations: string; advPaperType: string; advCoreRank: string;
  };
  setResearchLibraryFilters: (f: Partial<{
    query: string; filter: string; sortBy: string;
    advPublisher: string; advQuartile: string; advMinSjr: string; advMinCitations: string; advPaperType: string; advCoreRank: string;
  }>) => void;
  // Conversations (chats) within the active research project. A project holds many;
  // each has its OWN paper collection, so switching the active one re-scopes the
  // library, the reader queue and the knowledge graph as well as the transcript.
  researchConversations: ResearchConversationData[];
  activeResearchConversationId: string | null;
  researchConversationsLoaded: boolean;
  // Chats with a run in flight — drives the per-tab busy badge. Keyed by id because
  // a sibling chat running must not lock this chat's composer.
  runningResearchConversationIds: string[];
  setResearchConversations: (list: ResearchConversationData[]) => void;
  setActiveResearchConversation: (id: string | null) => void;
  addResearchConversation: (conv: ResearchConversationData) => void;
  renameResearchConversation: (id: string, title: string) => void;
  removeResearchConversation: (id: string) => void;
  setRunningResearchConversationIds: (ids: string[]) => void;
  // Bumped when the chat panel's ⊕ is pressed. ResearchModeWrapper owns the New-chat
  // dialog but the button lives in ResearchChat, which is mounted from two different
  // places (the split pane and ReadMode) — a signal avoids threading a callback
  // through both. A counter, not a boolean, so pressing ⊕ twice re-opens it.
  newChatRequests: number;
  requestNewChat: () => void;
  // Bumped when a chat's transcript changes underneath the UI (a copied conversation),
  // forcing ResearchChat to re-read history for the chat it is already showing.
  researchHistoryVersion: number;
  bumpResearchHistoryVersion: () => void;
  researchChatMode: "plan" | "edit";
  researchChatMessages: ChatMessageData[];
  researchStreaming: string;
  isResearchProcessing: boolean;
  researchEditorInstance: Editor | null;
  lockedPaper: { id: string; title: string } | null;
  setResearchPapers: (papers: ResearchPaperData[]) => void;
  addResearchPaper: (paper: ResearchPaperData) => void;
  removeResearchPaper: (id: string) => void;
  setResearchChatMode: (mode: "plan" | "edit") => void;
  addResearchChatMessage: (msg: ChatMessageData) => void;
  setResearchChatMessages: (msgs: ChatMessageData[]) => void;
  appendResearchStreaming: (content: string) => void;
  clearResearchStreaming: () => void;
  setResearchProcessing: (p: boolean) => void;
  setResearchEditorInstance: (editor: Editor | null) => void;
  setLockedPaper: (paper: { id: string; title: string } | null) => void;

  // Left sidebar
  leftTab: "files" | "comments" | "outline" | "source" | "history" | "papers" | "review-agents" | "review-findings" | "review-benchmarks";
  setLeftTab: (tab: "files" | "comments" | "outline" | "source" | "history" | "papers" | "review-agents" | "review-findings" | "review-benchmarks") => void;
  setSidebarOpen: (open: boolean) => void;

  // Model
  selectedModel: string;
  setSelectedModel: (model: string) => void;

  // Research data source — "papers" (SS/OpenAlex/Google Scholar) or "patent" (Google Patents)
  researchDataSource: "papers" | "patent";
  // Effort tier. Min is plain chat — no tools, no search, answers from model
  // knowledge alone. Medium and Max run the same sequential ReAct loop — between
  // those two the tier only controls deep_read, which retrieves inside paper PDFs
  // instead of matching abstracts. Max force-binds it; Medium gets it once the
  // chat has an indexed paper, so the tier really only gates the first, indexing
  // read. (A "high" tier that ran the LLMCompiler was removed: that path has no
  // tool loop, so it silently dropped deep_read and figure generation.)
  researchEffort: "auto" | "min" | "medium" | "max";
  setResearchDataSource: (src: "papers" | "patent") => void;
  setResearchEffort: (v: "auto" | "min" | "medium" | "max") => void;

  // ── AI Paraphraser (editor setting) ──────────────────────────────────────
  // Toggle arms BOTH modes: Mode 1 (on-demand selection paraphrase) shows its
  // affordances, and Mode 2 (auto-paraphrase of AI-generated text) is sent with
  // each chat_message. OFF → zero-overhead bypass (today's behavior). Persisted
  // to localStorage, like `theme`.
  paraphraserEnabled: boolean;
  paraphraserParams: ParaphraserParams;
  setParaphraserEnabled: (on: boolean) => void;
  setParaphraserParams: (patch: Partial<ParaphraserParams>) => void;
  // Editor reasoning control, sent with each chat_message. 3-state:
  //   on=reason on every call, off=none, hybrid=each mode's natural placement.
  // Default "hybrid". Persisted to localStorage.
  reasoningMode: "on" | "off" | "hybrid";
  setReasoningMode: (m: "on" | "off" | "hybrid") => void;
  // Editor edit mode: manual (per-edit Accept/Reject) | autonomous (NO human in
  // the loop — edits are applied as they are produced, with no Accept card).
  // Sent with each chat_message. DEFAULT IS "autonomous" (see the initialiser).
  // That is a deliberate product choice: the mode used to mean "batched edits,
  // still approve each" and now means "applied without review", so the default
  // carries real weight — an auto-applied edit is announced in the tool timeline
  // and undoable via Rewind on the turn's message.
  editMode: "manual" | "autonomous";
  setEditMode: (m: "manual" | "autonomous") => void;
  // Plan mode: the agent investigates and proposes a plan, and cannot change
  // anything (the server binds no edit tool). Sent with each chat_message.
  // Contradictory with autonomous — the server ignores plan_mode there — so the
  // UI keeps them from being on together.
  planMode: boolean;
  setPlanMode: (v: boolean) => void;
  // The agent's todo list for the current turn (todo_update frames). Cleared at
  // turn start. Per-turn and not persisted, matching the server.
  agentTodos: { id: number; task: string; status: "pending" | "in_progress" | "completed" }[];
  setAgentTodos: (t: { id: number; task: string; status: "pending" | "in_progress" | "completed" }[]) => void;
  // Messages the user typed WHILE the agent was working, queued server-side and
  // delivered at the agent's next tool boundary. Shown so the user knows it was
  // received rather than dropped.
  queuedSteering: string[];
  addQueuedSteering: (m: string) => void;
  clearQueuedSteering: () => void;
  // Writing-mode depth: "min" is chat + LaTeX editing with no literature tools
  // at all (no classifier either — straight to the editing loop, which binds no
  // paper search, no collection and no deep_read); "medium" reads abstracts;
  // "max" binds deep_read, which retrieves INSIDE paper PDFs (fetching and indexing
  // on first touch). Every deep read costs seconds, so it's a choice, not a default.
  // Sent with each chat_message. Persisted to localStorage.
  writingEffort: "min" | "medium" | "max";
  setWritingEffort: (m: "min" | "medium" | "max") => void;
  // Transient in-flight Mode 1 paraphrase, surfaced by ParaphraseReviewBanner.
  paraphrase: ParaphraseState | null;
  setParaphrase: (p: ParaphraseState | null) => void;
  appendParaphraseResult: (chunk: string) => void;

  // File sidebar
  sidebarOpen: boolean;
  fileTree: FileNode[];
  activeFilePath: string;

  // Theme
  theme: "light" | "obsidian" | "parchment" | "slate" | "dusk";
  setTheme: (theme: "light" | "obsidian" | "parchment" | "slate" | "dusk") => void;

  // WebSocket
  wsConnected: boolean;

  // Actions
  toggleSidebar: () => void;
  setFileTree: (tree: FileNode[]) => void;
  setActiveFile: (path: string) => void;
  retargetAfterDelete: (deletedPath: string, primaryTex: string | null) => void;
  toggleTheme: () => void; // kept for compat — cycles through themes
  setLatexContent: (content: string) => void;
  setSavedContent: (content: string) => void;
  setSelectedText: (
    text: string | null,
    range: { startLine: number; endLine: number; startCol: number; endCol: number } | null,
    context?: string | null
  ) => void;
  addMessage: (message: ChatMessageData) => void;
  setMessages: (messages: ChatMessageData[]) => void;
  setAgentProcessing: (processing: boolean) => void;
  setPendingResponseStartedAt: (ts: number | null) => void;
  appendStreamingContent: (content: string) => void;
  clearStreamingContent: () => void;
  usage: UsageSummary | null;
  setUsage: (u: UsageSummary) => void;
  toolSteps: { label: string; message: string; color: string; isSubItem?: boolean }[];
  addToolStep: (step: { label: string; message: string; color: string; isSubItem?: boolean }) => void;
  clearToolSteps: () => void;
  researchToolSteps: { label: string; message: string; color: string; isSubItem?: boolean }[];
  addResearchToolStep: (step: { label: string; message: string; color: string; isSubItem?: boolean }) => void;
  clearResearchToolSteps: () => void;
  setCompilationStatus: (
    status: "idle" | "compiling" | "success" | "error"
  ) => void;
  setCompilationErrors: (errors: CompilationError[]) => void;
  // When a collaborator triggers a compile, this carries their display name
  // so the toolbar can show "Alice is compiling…". Null when no one else is
  // compiling, OR when the current user is the one who triggered it.
  remoteCompilerName: string | null;
  setRemoteCompilerName: (name: string | null) => void;
  // Set when a peer's compile succeeds. The PDF panel renders a small "Alice
  // compiled · refresh" chip the local user can click to load the fresh PDF
  // (a cheap re-fetch — no new compile). Cleared when the user clicks the
  // chip, when the user runs their own compile, or on project change.
  peerCompileHint: { name: string; at: number } | null;
  setPeerCompileHint: (hint: { name: string; at: number } | null) => void;
  setPdfUrl: (url: string | null) => void;
  refreshPdf: () => void;
  setActiveDiff: (diff: DiffEntry[] | null) => void;
  setEditorReadOnly: (readOnly: boolean) => void;
  setWsConnected: (connected: boolean) => void;
  applyAgentResponse: (
    latexContent: string,
    diff: DiffEntry[] | null,
    pdfUrl: string | null
  ) => void;
}

// Monotonic counter bumped on every active-skill selection. Lets an in-flight
// refreshActiveSkill() detect that a newer user pick landed while its getSkills()
// was pending, so a stale server read can't clobber the fresh selection.
let skillSelectionSeq = 0;
// Shared in-flight hydration read. Several components mount at once and each wants
// the active skill (toolbar menu label, chat composer chip) — they share one GET
// instead of firing duplicates. Cleared when the request settles.
let activeSkillRefresh: Promise<void> | null = null;
// Saves not yet settled, plus a counter bumped as each one settles. A read that
// overlaps a save can only be reporting pre-save truth, so it must not be applied:
// without this, picking a skill and then mounting anything that hydrates (the
// composer chip, the toolbar label) blanks the selection a moment later.
let skillWritesInFlight = 0;
let skillWriteSeq = 0;

export const useEditorStore = create<EditorStore>((set, get) => ({
  // Auth
  user: null,
  token: typeof window !== "undefined" ? localStorage.getItem("academic_os_token") : null,

  setAuth: (user, token) => {
    if (typeof window !== "undefined") {
      localStorage.setItem("academic_os_token", token);
      localStorage.setItem("academic_os_user", JSON.stringify(user));
    }
    Sentry.setUser({ id: user.id, email: user.email });
    set({ user, token });
  },

  logout: () => {
    if (typeof window !== "undefined") {
      localStorage.removeItem("academic_os_token");
      localStorage.removeItem("academic_os_user");
    }
    Sentry.setUser(null);
    set({ user: null, token: null, messages: [], latexContent: "", fileTree: [] });
  },

  // Project
  currentProjectId: null,
  currentProjectName: null,
  currentProjectSource: null,
  currentProjectKind: null,
  currentProjectOwnerPlan: null,
  currentProjectOwnerHasCredits: false,
  setCurrentProjectId: (id) => set({
    currentProjectId: id,
    // Reset project-scoped state. The caller should follow up with
    // setCurrentProjectMeta(source, owner_plan, owner_has_credits, kind) once
    // project metadata arrives so useEntitlements has correct values.
    currentProjectSource: null,
    currentProjectKind: null,
    currentProjectOwnerPlan: null,
    currentProjectOwnerHasCredits: false,
    messages: [], latexContent: "", fileTree: [],
    pdfUrl: null, compilationStatus: "idle",
    mainContent: "", mainContentLoaded: false,
    // Clear in-flight streaming/processing so a previous project's response
    // can't bleed into the new project's display
    streamingContent: "",
    streamingReasoning: "",
    stepNarration: null,
    researchStreaming: "",
    isAgentProcessing: false,
    isResearchProcessing: false,
    researchToolSteps: [],
    // Research chat is now per-conversation, and conversations are per-project — so a
    // stale list would render another project's tabs. `researchChatMessages` was
    // previously left behind here (ResearchChat cleared it via its own load effect);
    // clearing it centrally stops a visible flash of the old project's transcript.
    researchChatMessages: [],
    researchConversations: [],
    activeResearchConversationId: null,
    researchConversationsLoaded: false,
    runningResearchConversationIds: [],
    researchPapers: [],
    toolSteps: [],
    reviewMode: false,
    pendingLatex: null,
    originalLatex: null,
    messageServerIds: {},
    pendingFileEdits: null,
    unifiedReview: null,
    // Reset review-pipeline state so a prior project's review can't leak into
    // the newly opened project (the store is in-memory and survives SPA nav).
    reviewProjectId: null,
    reviewPhase: "history",
    reviewConfig: null,
    reviewId: null,
    reviewFindings: [],
    reviewStrengths: [],
    reviewDimensionScores: {},
    reviewMetaRecommendation: null,
    reviewBenchmarkPapers: [],
    activeReviewFinding: null,
  }),
  setCurrentProjectName: (name) => set({ currentProjectName: name }),
  setCurrentProjectMeta: (source, ownerPlan, ownerHasCredits, kind = null) =>
    set({
      currentProjectSource: source,
      currentProjectOwnerPlan: ownerPlan,
      currentProjectOwnerHasCredits: ownerHasCredits,
      currentProjectKind: kind,
    }),

  // Document
  latexContent: "",
  savedContent: "",
  isDirty: false,

  pdfUrl: null,
  pdfTimestamp: 0,

  compilationStatus: "idle",
  compilationErrors: [],

  messages: [],
  isAgentProcessing: false,
  streamingContent: "",
  streamingReasoning: "",
  stepNarration: null,
  pendingResponseStartedAt: null,

  selectedText: null,
  selectionRange: null,
  selectionContext: null,
  editorReadOnly: false,

  activeDiff: null,

  // Review mode defaults
  reviewMode: false,
  pendingLatex: null,
  originalLatex: null,
  pendingPdfUrl: null,
  messageServerIds: {},
  reviewIsRewind: false,
  pendingFileEdits: null,
  unifiedReview: null,
  autoAcceptEdits: false,

  startReview: (proposed, pdfUrl, currentContent, isRewind = false) =>
    set((state) => ({
      reviewMode: true,
      pendingLatex: proposed,
      originalLatex: currentContent ?? state.latexContent,
      pendingPdfUrl: pdfUrl,
      editorReadOnly: true,
      reviewIsRewind: isRewind,
    })),

  acceptReview: () => {
    const { pendingLatex, pendingPdfUrl, latexContent } = get();
    set({
      latexContent: pendingLatex || latexContent,
      savedContent: pendingLatex || latexContent,
      isDirty: false,
      pdfUrl: pendingPdfUrl,
      pdfTimestamp: Date.now(),
      reviewMode: false,
      pendingLatex: null,
      originalLatex: null,
      pendingPdfUrl: null,
      editorReadOnly: false,
      isAgentProcessing: false,
      compilationStatus: pendingPdfUrl ? "success" : "idle",
      reviewIsRewind: false,
    });
  },

  rejectReview: () =>
    set({
      reviewMode: false,
      pendingLatex: null,
      originalLatex: null,
      pendingPdfUrl: null,
      editorReadOnly: false,
      isAgentProcessing: false,
      compilationStatus: "idle",
      reviewIsRewind: false,
    }),

  setUnifiedReview: (review) => set({ unifiedReview: review }),
  setAutoAcceptEdits: (on) => set({ autoAcceptEdits: on }),

  startFileReview: (fileDiffs) => set({ pendingFileEdits: fileDiffs }),

  acceptFileReview: () => set({ pendingFileEdits: null, isAgentProcessing: false }),

  rejectFileReview: () => set({ pendingFileEdits: null, isAgentProcessing: false }),

  setMessageServerId: (clientId, serverId) =>
    set((s) => ({ messageServerIds: { ...s.messageServerIds, [clientId]: serverId } })),

  markMessageHasSnapshot: (clientId) =>
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === clientId ? { ...m, hasSnapshot: true } : m,
      ),
    })),

  // App mode
  appMode: "writing",
  setAppMode: (mode) => set((state) => ({
    appMode: mode,
    selectedModel: "deepseek/deepseek-v4-flash-0731",
    // Switch to appropriate sidebar tab when entering review mode
    leftTab: mode === "review" ? "review-agents" : state.leftTab === "review-agents" || state.leftTab === "review-findings" || state.leftTab === "review-benchmarks" ? "files" : state.leftTab,
    reviewPhase: mode === "review" ? state.reviewPhase : "history",
  })),

  // Review pipeline state
  reviewProjectId: null,
  setReviewProjectId: (id) => set({ reviewProjectId: id }),
  reviewPhase: "history",
  reviewConfig: null,
  reviewId: null,
  reviewFindings: [],
  reviewStrengths: [],
  reviewDimensionScores: {},
  reviewMetaRecommendation: null,
  reviewBenchmarkPapers: [],
  activeReviewFinding: null,
  reviewOutputTab: "meta",

  setReviewConfig: (config) => set({ reviewConfig: config }),
  startReviewRun: async (projectId, config) => {
    set({ reviewConfig: config, reviewProjectId: projectId });
    try {
      const { review_id } = await startReviewApi(projectId, config);
      set({ reviewId: review_id, reviewPhase: "running" });
    } catch (err) {
      console.error("Failed to start review:", err);
      throw err; // the setup screen shows why
    }
  },
  setReviewPhase: (phase) => set({ reviewPhase: phase }),
  setReviewId: (id) => set({ reviewId: id }),
  setReviewResults: (findings, strengths, scores, meta, benchmarks) =>
    set({ reviewFindings: findings, reviewStrengths: strengths, reviewDimensionScores: scores, reviewMetaRecommendation: meta, reviewBenchmarkPapers: benchmarks, reviewPhase: "done" }),
  // Clear the loaded review's results (without touching the phase) so a
  // previously-opened review can't linger when the next one has no results.
  clearReviewOutput: () =>
    set({ reviewFindings: [], reviewStrengths: [], reviewDimensionScores: {}, reviewMetaRecommendation: null, reviewBenchmarkPapers: [], activeReviewFinding: null }),
  setActiveReviewFinding: (id) => set({ activeReviewFinding: id }),
  setReviewOutputTab: (tab) => set({ reviewOutputTab: tab }),

  // Review chat state (separate from editor chat)
  reviewChatMessages: [],
  reviewChatStreaming: "",
  isReviewChatProcessing: false,
  addReviewChatMessage: (msg) => set((s) => ({ reviewChatMessages: [...s.reviewChatMessages, msg] })),
  setReviewChatMessages: (msgs) => set({ reviewChatMessages: msgs }),
  setReviewChatProcessing: (processing) => set({ isReviewChatProcessing: processing }),
  appendReviewChatStreaming: (content) => set((s) => ({ reviewChatStreaming: s.reviewChatStreaming + content })),
  clearReviewChatStreaming: () => set({ reviewChatStreaming: "" }),

  // Research mode
  researchPapers: [],
  researchPapersVersion: 0,
  researchLibraryFilters: { query: "", filter: "all", sortBy: "relevance", advPublisher: "", advQuartile: "", advMinSjr: "", advMinCitations: "", advPaperType: "", advCoreRank: "" },
  setResearchLibraryFilters: (f) => set((s) => ({ researchLibraryFilters: { ...s.researchLibraryFilters, ...f } })),
  researchConversations: [],
  activeResearchConversationId: null,
  researchConversationsLoaded: false,
  runningResearchConversationIds: [],
  setResearchConversations: (list) => set({ researchConversations: list, researchConversationsLoaded: true }),
  // Switching chats clears the visible transcript and any in-flight stream, and bumps
  // the papers version so every pane refetches for the new chat. Messages are
  // reloaded from S3 by ResearchChat rather than cached per chat — a background run's
  // final answer is saved server-side, so nothing is lost.
  // Re-selecting the open chat happens every time its project is reopened. Clearing it
  // then blanked the chat and dropped the rest of a live answer.
  setActiveResearchConversation: (id) => set((s) => (s.activeResearchConversationId === id ? {} : {
    activeResearchConversationId: id,
    researchChatMessages: [],
    researchStreaming: "",
    researchToolSteps: [],
    // Belongs to the chat being left. Kept, it locked the one being opened behind a
    // spinner for a run it doesn't have; reconnecting restores it if there is one.
    isResearchProcessing: false,
    pendingResponseStartedAt: null,
    researchPapers: [],
    researchPapersVersion: s.researchPapersVersion + 1,
  })),
  addResearchConversation: (conv) => set((s) => ({
    researchConversations: [...s.researchConversations, conv],
  })),
  renameResearchConversation: (id, title) => set((s) => ({
    researchConversations: s.researchConversations.map((c) => (c.id === id ? { ...c, title } : c)),
  })),
  removeResearchConversation: (id) => set((s) => ({
    researchConversations: s.researchConversations.filter((c) => c.id !== id),
  })),
  setRunningResearchConversationIds: (ids) => set({ runningResearchConversationIds: ids }),
  newChatRequests: 0,
  requestNewChat: () => set((s) => ({ newChatRequests: s.newChatRequests + 1 })),
  researchHistoryVersion: 0,
  bumpResearchHistoryVersion: () => set((s) => ({ researchHistoryVersion: s.researchHistoryVersion + 1 })),
  researchChatMode: "plan",
  researchChatMessages: [],
  researchStreaming: "",
  isResearchProcessing: false,
  researchEditorInstance: null,
  lockedPaper: null,
  setResearchPapers: (papers) => set({ researchPapers: papers }),
  bumpResearchPapersVersion: () => set((s) => ({ researchPapersVersion: s.researchPapersVersion + 1 })),
  addResearchPaper: (paper) => set((s) => ({ researchPapers: [paper, ...s.researchPapers] })),
  removeResearchPaper: (id) => set((s) => ({ researchPapers: s.researchPapers.filter((p) => p.id !== id) })),
  setResearchChatMode: (mode) => set({ researchChatMode: mode }),
  addResearchChatMessage: (msg) => set((s) => ({ researchChatMessages: [...s.researchChatMessages, msg] })),
  setResearchChatMessages: (msgs) => set({ researchChatMessages: msgs }),
  appendResearchStreaming: (content) => set((s) => ({ researchStreaming: s.researchStreaming + content })),
  clearResearchStreaming: () => set({ researchStreaming: "" }),
  setResearchProcessing: (p) => set({ isResearchProcessing: p }),
  setResearchEditorInstance: (editor) => set({ researchEditorInstance: editor }),
  setLockedPaper: (paper) => set({ lockedPaper: paper }),

  // Collaboration
  myRole: null,
  draftVersion: 0,
  mainVersion: 0,
  mainAhead: false,
  mainContent: "",
  mainContentLoaded: false,
  presence: [],
  comments: [],
  showShareModal: false,
  showPushModal: false,

  // Left sidebar
  leftTab: "files",
  setLeftTab: (tab) => set({ leftTab: tab }),
  setSidebarOpen: (open) => set({ sidebarOpen: open }),

  setMyRole: (role) => set({ myRole: role }),

  setDraftInfo: (draftVersion, mainVersion, mainAhead) =>
    set({ draftVersion, mainVersion, mainAhead }),

  setMainAhead: (ahead) => set({ mainAhead: ahead }),

  setMainContent: (content) => set({ mainContent: content, mainContentLoaded: true }),

  setPresence: (users) => set({ presence: users }),

  addPresenceUser: (user) =>
    set((state) => {
      if (state.presence.some((p) => p.userId === user.userId)) return {};
      return { presence: [...state.presence, user] };
    }),

  removePresenceUser: (userId) =>
    set((state) => ({ presence: state.presence.filter((p) => p.userId !== userId) })),

  updatePresenceActivity: (userId, activity) =>
    set((state) => ({
      presence: state.presence.map((p) =>
        p.userId === userId ? { ...p, activity } : p
      ),
    })),

  setComments: (comments) => set({ comments }),

  addComment: (comment) =>
    set((state) => {
      if (state.comments.some((c) => c.id === comment.id)) return {};
      return { comments: [...state.comments, comment] };
    }),

  updateCommentResolved: (commentId, resolved) =>
    set((state) => ({
      comments: state.comments.map((c) =>
        c.id === commentId ? { ...c, resolved } : c
      ),
    })),

  // Edits can land on a thread root or on any reply, so walk both levels.
  updateCommentContent: (commentId, content, updatedAt) =>
    set((state) => ({
      comments: state.comments.map((c) =>
        c.id === commentId
          ? { ...c, content, updatedAt: updatedAt ?? c.updatedAt }
          : {
              ...c,
              replies: c.replies.map((r) =>
                r.id === commentId ? { ...r, content, updatedAt: updatedAt ?? r.updatedAt } : r
              ),
            }
      ),
    })),

  setShowShareModal: (show) => set({ showShareModal: show }),

  showSkillsModal: false,
  setShowSkillsModal: (show) => set({ showSkillsModal: show }),
  activeSkill: null,
  refreshActiveSkill: async (opts) => {
    // `force` is for the post-rejection rollback, which needs its own read rather
    // than whatever happened to be in flight, and must be allowed to apply it.
    const force = opts?.force === true;
    if (!force && activeSkillRefresh) return activeSkillRefresh;  // join the in-flight read
    // Snapshot the selection counter before the async read. If the user picks a
    // skill while getSkills() is in flight, seqAtStart goes stale and we bail
    // before set(), so this older server value can't overwrite the newer pick.
    const seqAtStart = skillSelectionSeq;
    // Same idea for saves: a read racing an unsettled save (or one that settles
    // mid-read) can only carry pre-save truth, so its result is dropped.
    const writeSeqAtStart = skillWriteSeq;
    const racedWrite = skillWritesInFlight > 0;
    const refreshP = (async () => {
      try {
        const { globals, user, active_skill_id } = await getSkills("writing");
        if (seqAtStart !== skillSelectionSeq) return;  // a newer selection won
        if (!force && (racedWrite || skillWritesInFlight > 0 || writeSeqAtStart !== skillWriteSeq)) {
          return;  // a save overlapped this read — the local value is the newer truth
        }
        if (!active_skill_id) { set({ activeSkill: null }); return; }
        const all = [...globals, ...user];
        const match = all.find((s) => s.id === active_skill_id);
        set({ activeSkill: match ? { id: match.id, name: match.name } : null });
      } catch {
        /* non-fatal — the label just shows "None" */
      } finally {
        if (!force) activeSkillRefresh = null;
      }
    })();
    if (!force) activeSkillRefresh = refreshP;
    return refreshP;
  },
  skillError: null,
  setSkillError: (msg) => set({ skillError: msg }),
  applyActiveSkill: async (skill) => {
    // Optimistic; the server persists the account-wide selection. Bump the
    // selection counter so a concurrent in-flight refreshActiveSkill() knows this
    // pick superseded it and won't overwrite it with a stale read.
    const mySeq = ++skillSelectionSeq;
    set({ activeSkill: skill, skillError: null });
    // Mark the save as in flight so any read started meanwhile drops its (pre-save)
    // result instead of blanking the chip. Released before the rollback below, so
    // that rollback's own read is free to apply.
    skillWritesInFlight++;
    let failure: unknown = null;
    try {
      await setActiveSkillApi(skill ? skill.id : null);
    } catch (e) {
      failure = e;
    } finally {
      skillWritesInFlight--;
      skillWriteSeq++;
    }
    if (failure) {
      const e = failure;
      const status = (e as { status?: number }).status;
      set({ skillError: e instanceof Error ? e.message : "Failed to set active skill" });
      // Only roll back to the server's truth on a genuine 4xx rejection (the
      // selection was invalid), and only if this is still the latest pick — a
      // newer selection landing during the request wins. Network/5xx blips keep
      // the optimistic value so a successful pick doesn't silently vanish.
      if (mySeq === skillSelectionSeq && typeof status === "number" && status >= 400 && status < 500) {
        await get().refreshActiveSkill({ force: true });
      }
      throw e;
    }
  },
  setShowPushModal: (show) => set({ showPushModal: show }),

  selectedModel: "deepseek/deepseek-v4-flash-0731",
  setSelectedModel: (model) => set({ selectedModel: model }),

  researchDataSource: "papers",
  setResearchDataSource: (src) => set({ researchDataSource: src }),
  // Depth — default "medium" in BOTH modes, and persisted in both. This used to
  // be session-only here while writingEffort persisted, so the same control
  // remembered your choice in one mode and silently reset to medium in the other.
  // Default AUTO: the corpus router picks none/collection/web/inside per question
  // and binds the toolset to that answer. The three manual tiers conflate two
  // independent axes (which corpus, how deep), which is why none of them can
  // express "use my papers, don't search the web" — and why "medium" sent a
  // question like "thanks, that's helpful" to the live web. An explicit tier
  // already in localStorage is respected; nobody's choice is overridden.
  researchEffort:
    (typeof window !== "undefined"
      ? (localStorage.getItem("researchEffort") as "auto" | "min" | "medium" | "max" | null)
      : null) || "auto",
  setResearchEffort: (v) => {
    if (typeof window !== "undefined") localStorage.setItem("researchEffort", v);
    set({ researchEffort: v });
  },

  // AI Paraphraser — default OFF so out-of-the-box behavior is unchanged.
  paraphraserEnabled:
    typeof window !== "undefined" && localStorage.getItem("paraphraserEnabled") === "true",
  paraphraserParams: loadParaphraserParams(),
  setParaphraserEnabled: (on) => {
    if (typeof window !== "undefined") localStorage.setItem("paraphraserEnabled", String(on));
    set({ paraphraserEnabled: on });
  },
  setParaphraserParams: (patch) =>
    set((s) => {
      const next = { ...s.paraphraserParams, ...patch };
      if (typeof window !== "undefined") localStorage.setItem("paraphraserParams", JSON.stringify(next));
      return { paraphraserParams: next };
    }),
  // Editor reasoning control — default "off" (fastest; users opt into precision).
  reasoningMode:
    (typeof window !== "undefined"
      ? (localStorage.getItem("reasoningMode") as "on" | "off" | "hybrid" | null)
      : null) || "off",
  setReasoningMode: (m) => {
    if (typeof window !== "undefined") localStorage.setItem("reasoningMode", m);
    set({ reasoningMode: m });
  },
  // Default "autonomous" — edits apply with NO review step. Kept as the default
  // by product decision after the semantics changed; an explicit "manual"
  // already in localStorage is respected, so anyone who chose review keeps it.
  editMode:
    (typeof window !== "undefined"
      ? (localStorage.getItem("editMode") as "manual" | "autonomous" | null)
      : null) || "autonomous",
  setEditMode: (m) => {
    if (typeof window !== "undefined") localStorage.setItem("editMode", m);
    // Autonomous applies edits without review; plan mode changes nothing at all.
    // Both on at once is contradictory, and the server resolves it by ignoring
    // plan_mode — so turn it off here rather than let the UI lie about it.
    set({ editMode: m, ...(m === "autonomous" ? { planMode: false } : {}) });
  },
  planMode:
    typeof window !== "undefined"
      ? localStorage.getItem("planMode") === "1"
      : false,
  setPlanMode: (v) => {
    if (typeof window !== "undefined") localStorage.setItem("planMode", v ? "1" : "0");
    // Plan mode cannot coexist with autonomous (see the interface note).
    set({ planMode: v, ...(v ? { editMode: "manual" as const } : {}) });
    if (v && typeof window !== "undefined") localStorage.setItem("editMode", "manual");
  },
  agentTodos: [],
  setAgentTodos: (t) => set({ agentTodos: t }),
  queuedSteering: [],
  addQueuedSteering: (m) =>
    set((st) => ({ queuedSteering: [...st.queuedSteering, m] })),
  clearQueuedSteering: () => set({ queuedSteering: [] }),
  // Reading depth — default "medium" (abstracts): the fast path.
  writingEffort:
    (typeof window !== "undefined"
      ? (localStorage.getItem("writingEffort") as "min" | "medium" | "max" | null)
      : null) || "medium",
  setWritingEffort: (m) => {
    if (typeof window !== "undefined") localStorage.setItem("writingEffort", m);
    set({ writingEffort: m });
  },
  paraphrase: null,
  setParaphrase: (p) => set({ paraphrase: p }),
  appendParaphraseResult: (chunk) =>
    set((s) => (s.paraphrase ? { paraphrase: { ...s.paraphrase, result: s.paraphrase.result + chunk } } : {})),

  sidebarOpen: true,
  fileTree: [],
  activeFilePath: "main.tex",

  // Default DARK (obsidian). An explicit choice already in localStorage always
  // wins, so nobody who picked a theme gets overridden — this only changes what
  // a new visitor sees first. `light` is still one click away in the theme menu.
  //
  // Note the SSR branch must match the client's default or the first paint
  // flashes the wrong theme before hydration corrects it.
  theme: (() => {
    if (typeof window === "undefined") return "obsidian";
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "obsidian" || saved === "parchment" || saved === "slate" || saved === "dusk") return saved;
    if (saved === "dark") return "obsidian"; // migrate old value
    return "obsidian";
  })() as "light" | "obsidian" | "parchment" | "slate" | "dusk",

  wsConnected: false,

  toggleSidebar: () =>
    set((state) => ({ sidebarOpen: !state.sidebarOpen })),

  setFileTree: (tree) => set({ fileTree: tree }),

  setActiveFile: (path) => set({ activeFilePath: path }),

  // After a file/folder delete, move the editor off the ghost path. The
  // backend supplies the surviving primary .tex (null when none is left);
  // an empty activeFilePath means "no file open" and consumers (load
  // effects, compile) must treat it as such rather than defaulting back to
  // main.tex — that default was one of the resurrection paths.
  retargetAfterDelete: (deletedPath, primaryTex) =>
    set((state) => {
      const active = state.activeFilePath;
      const affected = active === deletedPath || active.startsWith(deletedPath + "/");
      if (!affected) return {};
      return {
        activeFilePath: primaryTex ?? "",
        latexContent: "",
        savedContent: "",
        isDirty: false,
      };
    }),

  setTheme: (next) => {
    if (typeof window !== "undefined") {
      localStorage.setItem("theme", next);
      document.documentElement.setAttribute("data-theme", next === "light" ? "" : next);
    }
    set({ theme: next });
  },

  toggleTheme: () =>
    set((state) => {
      const order = ["light", "obsidian", "parchment", "slate", "dusk"] as const;
      const next = order[(order.indexOf(state.theme) + 1) % order.length];
      if (typeof window !== "undefined") {
        localStorage.setItem("theme", next);
        document.documentElement.setAttribute("data-theme", next === "light" ? "" : next);
      }
      return { theme: next };
    }),

  setLatexContent: (content) =>
    set((state) => ({
      latexContent: content,
      isDirty: content !== state.savedContent,
    })),

  setSavedContent: (content) =>
    set({ savedContent: content, isDirty: false }),

  setSelectedText: (text, range, context) =>
    set({
      selectedText: text,
      selectionRange: range,
      // Clear context when the selection is cleared so a stale window can't
      // leak into a later non-selection question.
      selectionContext: text ? (context ?? null) : null,
    }),

  addMessage: (message) =>
    set((state) => ({ messages: [...state.messages, message] })),

  setMessages: (messages) => set({ messages }),

  setAgentProcessing: (processing) =>
    set({ isAgentProcessing: processing, editorReadOnly: processing }),

  setPendingResponseStartedAt: (ts) => set({ pendingResponseStartedAt: ts }),

  appendStreamingContent: (content) =>
    set((state) => ({
      streamingContent: state.streamingContent + content,
    })),

  appendStreamingReasoning: (content) =>
    set((state) => ({ streamingReasoning: state.streamingReasoning + content })),

  foldStreamingContent: () =>
    set((state) => {
      const said = state.streamingContent.trim();
      const thought = joinThoughts(state.streamingReasoning, said);
      return { streamingContent: "", streamingReasoning: thought && `${thought}\n\n`, stepNarration: said };
    }),

  takeNarration: () => {
    if (get().streamingContent.trim()) get().foldStreamingContent();
    const said = get().stepNarration ?? "";
    set({ stepNarration: "" });
    return said.length <= 280 ? said : "";
  },

  clearStreamingContent: () => set({ streamingContent: "", streamingReasoning: "", stepNarration: null }),
  usage: null,
  setUsage: (u) => set({ usage: u }),
  toolSteps: [],
  addToolStep: (step) => set((state) => ({ toolSteps: [...state.toolSteps, step] })),
  clearToolSteps: () => set({ toolSteps: [] }),
  researchToolSteps: [],
  addResearchToolStep: (step) => set((state) => ({ researchToolSteps: [...state.researchToolSteps, step] })),
  clearResearchToolSteps: () => set({ researchToolSteps: [] }),

  setCompilationStatus: (status) => set({ compilationStatus: status }),
  remoteCompilerName: null,
  setRemoteCompilerName: (name) => set({ remoteCompilerName: name }),
  peerCompileHint: null,
  setPeerCompileHint: (hint) => set({ peerCompileHint: hint }),

  setCompilationErrors: (errors) => set({ compilationErrors: errors }),

  setPdfUrl: (url) => set({ pdfUrl: url }),

  refreshPdf: () => set({ pdfTimestamp: Date.now() }),

  setActiveDiff: (diff) => set({ activeDiff: diff }),

  setEditorReadOnly: (readOnly) => set({ editorReadOnly: readOnly }),

  setWsConnected: (connected) => set({ wsConnected: connected }),

  applyAgentResponse: (latexContent, diff, pdfUrl) =>
    set({
      latexContent,
      savedContent: latexContent,
      isDirty: false,
      activeDiff: diff,
      pdfUrl,
      pdfTimestamp: Date.now(),
      editorReadOnly: false,
      isAgentProcessing: false,
      compilationStatus: pdfUrl ? "success" : "idle",
    }),
}));
