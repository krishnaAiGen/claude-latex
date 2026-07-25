"use client";

/**
 * Single source of truth for plan + role gating on the frontend.
 *
 * Mirrors `backend/app/services/entitlements.py` — keep the two in sync. The
 * backend is authoritative (every gated action also rejects server-side), but
 * the frontend uses these flags to disable affordances and show tooltips so
 * users see what's locked and how to unlock it.
 *
 * Three sources of input:
 *   1. `user.plan` — the caller's own plan ("free" | "plus" | "pro" | "unlimited")
 *   2. `currentProjectOwnerPlan` — the plan of the project's OWNER, which
 *      determines AI access for invited collaborators (project-owner-pays).
 *   3. `myRole` — the caller's role on this project ("owner" | "editor" |
 *      "commenter" | "viewer")
 *
 * `lockReason` is the string the UI uses to pick tooltip wording:
 *   "role"              — user's role (viewer / commenter in review|research)
 *                         doesn't include AI. Plan-tier locks are computed
 *                         separately via `hasFeature` (see PRO_FEATURES /
 *                         PAID_FEATURES). Credit exhaustion is handled
 *                         reactively: the user clicks, the backend rejects
 *                         with code="out_of_credits", and useWebSocket /
 *                         lib/api redirect to /billing.
 *   null                — no lock; feature is available
 */
import { useEditorStore } from "@/store/editorStore";

type Plan = "free" | "plus" | "pro" | "unlimited";
type Role = "owner" | "editor" | "commenter" | "viewer" | null;
type Mode = "writing" | "review" | "research" | string | null;
export type LockReason = "role" | null;

// Mirror of backend PRO_FEATURES set — Pro-exclusive (Free AND Plus blocked).
// Keep in sync with backend/app/services/entitlements.py PRO_FEATURES.
const PRO_FEATURES = new Set<string>([
  "version_history",
  "export_review_pdf",
  "fix_all_comments_ai",
  "ocr_handwriting",
  "research_filters_advanced",
  // NOTE: PDF fetch/attach is no longer a feature flag — available to every tier,
  // bounded server-side by a per-plan total cap (free 10 / plus 50 / pro unlimited).
]);

// Available to Plus and above (Free is blocked). Members also in PRO_FEATURES
// are gated to Pro by hasFeatureFor (PRO check runs first).
const PAID_FEATURES = new Set([
  "ai_chat",
  "speed_review",
  "threaded_comments",
  "research_search_basic",
  "deep_review",
  "ocr_handwriting",
  "research_filters_advanced",
  "research_graph",
  "voice_dictation",             // mic → speech-to-text in the chat composers — Plus+
  "fix_all_comments_ai",
  "selection_toolbar_ai",
  "version_history",
  "draft_system",
  "export_review_pdf",
  ...PRO_FEATURES,
]);

function isPaid(plan: Plan | undefined): boolean {
  return plan === "plus" || plan === "pro" || plan === "unlimited";
}

function isProTier(plan: Plan | undefined): boolean {
  return plan === "pro" || plan === "unlimited";
}

function hasFeatureFor(plan: Plan | undefined, feature: string): boolean {
  // Tier-gated: Pro-exclusive features require Pro/Unlimited; paid features
  // require any paid plan; everything else is denied. Mirrors backend
  // entitlements.has_feature (PRO check first). The backend is authoritative
  // and re-checks server-side; this just drives the UI lock + tooltip.
  if (plan === "unlimited") return true;
  if (PRO_FEATURES.has(feature)) return isProTier(plan);
  if (PAID_FEATURES.has(feature)) return isPaid(plan);
  return false;
}

/**
 * Apply commenter→viewer degradation. Mirrors backend
 * `entitlements.normalize_role_for_mode`. A commenter has no meaningful
 * surface in review/research projects (no inline comments), so the role
 * collapses to viewer for capability calculations. The invite endpoint
 * does the same at write-time; this is defense-in-depth at read-time.
 */
function normalizeRole(role: Role, mode: Mode): Role {
  if (role === "commenter" && (mode === "review" || mode === "research")) return "viewer";
  return role;
}

export interface Entitlements {
  // Caller's own plan
  plan: Plan;
  isPaid: boolean;
  isPro: boolean;

  // Per-action booleans — UI disables when these are false.
  canUseAI: boolean;       // any AI surface (chat, fix-with-AI, etc.)
  canCompile: boolean;     // compile button
  canEditText: boolean;    // CodeMirror editable state
  canComment: boolean;     // add/reply on comments (read still permitted always)
  canUseCollections: boolean; // see/use research collections (Paper Index, /research mentions, Research mode) — owner/editor only
  canFetchPdfs: boolean; // can access PDF fetch/attach UI (owner/editor) — the per-plan total cap is enforced server-side
  canRunNewReview: boolean; // start Speed/Deep Review — owner-only per spec
  canCreateProject: boolean; // dashboard "New Project" button

  // Feature checks (Pro-only / paid-only). Use for fine-grained gates.
  hasFeature: (name: string) => boolean;

  // Why is the lock in effect? Drives tooltip wording.
  lockReason: LockReason;

  // Effective role after commenter→viewer degradation.
  effectiveRole: Role;

  // Convenience copy for tooltips on the AI surfaces.
  aiTooltip: string;
}

/**
 * Returns all gating flags + the tooltip reason for the current
 * (user, project, role) tuple. Reads from editorStore — no props needed.
 */
export function useEntitlements(): Entitlements {
  const user = useEditorStore((s) => s.user);
  const myRole = useEditorStore((s) => s.myRole);
  const projectSource = useEditorStore((s) => s.currentProjectSource);

  const plan = (user?.plan ?? "free") as Plan;
  const paid = isPaid(plan);
  const pro = isProTier(plan);
  const effectiveRole = normalizeRole((myRole as Role) ?? null, projectSource);

  // AI access is now purely role-based on the frontend. The credit gate
  // moved server-side: every AI endpoint checks credits in check_quota and
  // rejects with code="out_of_credits" if the biller can't pay. The
  // useWebSocket hook + lib/api intercept that code and redirect to /billing.
  //
  // Why role still lives here: viewers and commenters can NEVER use AI
  // regardless of credits (a viewer with 1M credits still has no AI
  // affordance). This is a permanent UI lock the components should reflect
  // with `disabled` + tooltip.
  const roleAllowsAI = effectiveRole === "owner" || effectiveRole === "editor";
  const canUseAI = roleAllowsAI;

  const lockReason: LockReason = roleAllowsAI ? null : "role";

  const aiTooltip = lockReason === "role"
    ? "Your role on this project doesn't include AI. Ask the project owner for editor access."
    : "";

  // Compile + edit + comment gates are PURELY role-based — no plan involvement.
  // The backend enforces the same (ws.py line ~264 for edit, ~298 for compile).
  const canCompile = effectiveRole === "owner" || effectiveRole === "editor";
  const canEditText = effectiveRole === "owner" || effectiveRole === "editor";
  // Comments — owner/editor/commenter can write, viewer cannot.
  const canComment = effectiveRole !== "viewer" && effectiveRole !== null;
  // Research collections (Paper Index tab, /research chat mentions, Research mode) are
  // editor+ only — commenters and viewers can't see collections at all. Backend mirrors
  // this with _require_research_access on every research read/ask endpoint.
  const canUseCollections = effectiveRole === "owner" || effectiveRole === "editor";

  // PDF fetch/attach (OpenAlex/arXiv/URL/upload) is available to every tier now —
  // access is purely collection role (owner/editor). The per-plan TOTAL cap (free
  // 10 / plus 50 / pro unlimited) is enforced server-side in _require_pdf_quota and
  // surfaced as a 403 when the owner is at their cap.
  const canFetchPdfs = canUseCollections;

  // Only the project owner can START a new Speed/Deep Review. Editors invited
  // to a review-mode project can chat with existing reviews + download PDF,
  // but cannot create new ones.
  const canRunNewReview = effectiveRole === "owner";

  // Project creation — backend lets free users create with seats=1; Plus users
  // hit a 10-project cap; Pro is unlimited. The dashboard component knows the
  // current project count and combines with this flag.
  const canCreateProject = true; // backend enforces cap; UI shows tooltip at cap

  const hasFeature = (name: string) => hasFeatureFor(plan, name);

  return {
    plan,
    isPaid: paid,
    isPro: pro,
    canUseAI,
    canCompile,
    canEditText,
    canComment,
    canUseCollections,
    canFetchPdfs,
    canRunNewReview,
    canCreateProject,
    hasFeature,
    lockReason,
    effectiveRole,
    aiTooltip,
  };
}
