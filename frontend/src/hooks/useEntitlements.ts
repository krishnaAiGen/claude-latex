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
 *   "upgrade"           — user is on a plan that doesn't include this feature
 *   "role"              — user's role doesn't include this feature
 *   "owner_no_credits"  — project owner is out of credits, AI paused for all
 *   "owner_not_paid"    — project owner is on free plan; collaborators can't
 *                         use AI (free owners have no credit pool to spend)
 *   null                — no lock; feature is available
 */
import { useEditorStore } from "@/store/editorStore";

type Plan = "free" | "plus" | "pro" | "unlimited";
type Role = "owner" | "editor" | "commenter" | "viewer" | null;
type Mode = "writing" | "review" | "research" | string | null;
export type LockReason = "upgrade" | "role" | "owner_no_credits" | "owner_not_paid" | null;

// Mirror of backend PRO_FEATURES set.
const PRO_FEATURES = new Set([
  "deep_review",
  "ocr_handwriting",
  "research_filters_advanced",
  "fix_all_comments_ai",
  "selection_toolbar_ai",
  "version_history",
  "draft_system",
  "export_review_pdf",
]);

// Available to Plus and above (Pro features are also in here implicitly).
const PAID_FEATURES = new Set([
  "ai_chat",
  "speed_review",
  "threaded_comments",
  "research_search_basic",
  ...PRO_FEATURES,
]);

function isPaid(plan: Plan | undefined): boolean {
  return plan === "plus" || plan === "pro" || plan === "unlimited";
}

function isProTier(plan: Plan | undefined): boolean {
  return plan === "pro" || plan === "unlimited";
}

function hasFeatureFor(plan: Plan | undefined, feature: string): boolean {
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
  const ownerPlan = useEditorStore((s) => s.currentProjectOwnerPlan);
  const ownerHasCredits = useEditorStore((s) => s.currentProjectOwnerHasCredits);
  const projectId = useEditorStore((s) => s.currentProjectId);

  const plan = (user?.plan ?? "free") as Plan;
  const paid = isPaid(plan);
  const pro = isProTier(plan);
  const effectiveRole = normalizeRole((myRole as Role) ?? null, projectSource);

  // AI access — the most consequential check, because the entire chat
  // sidebar + comment-AI buttons + fix-with-AI button + research mode
  // depend on it. Three independent gates:
  //
  //   1. Role: viewers and commenters can NEVER use AI, regardless of plan.
  //   2. Biller has budget: the owning user (whoever pays for the AI) must
  //      either be on a paid plan (plus/pro/unlimited) OR have a positive
  //      credit balance from a coupon. Pre-migration coupon-holders fall
  //      into the second bucket — `plan="free"` but `credits_limit > 0` —
  //      and the backend would happily accept their AI calls, so the UI
  //      must too.
  //   3. Credits not yet exhausted: surfaced reactively via WS errors when
  //      the per-call quota fails; we don't pre-compute it here.
  //
  // We compute the role + biller-has-budget gates here (deterministic from
  // store state). The exhaustion gate flips on via WS error path.

  // Determine who pays for AI in this project.
  // In a shared project (myRole != "owner"), the owner pays — use the
  // ownerPlan / ownerHasCredits flags pulled from the project response.
  // For solo (or no project loaded), use the caller's plan + credits_limit
  // from the auth payload.
  const inSharedProject = projectId !== null && myRole !== "owner" && myRole !== null;
  const billerPlan = (inSharedProject ? (ownerPlan as Plan) : plan) ?? "free";
  const callerHasCredits = (user?.credits_limit ?? 0) > 0;
  // "Can the biller pay?" — paid plan OR positive credit balance (coupon).
  const billerCanPay = inSharedProject
    ? isPaid(billerPlan) || ownerHasCredits
    : isPaid(billerPlan) || callerHasCredits;

  // Role-side AI gate. effectiveRole is the post-degradation role.
  const roleAllowsAI = effectiveRole === "owner" || effectiveRole === "editor";

  // canUseAI requires BOTH role permission AND a paying biller.
  const canUseAI = roleAllowsAI && billerCanPay;

  // Determine lock reason in priority order: role first (most specific),
  // then biller-can't-pay. owner_not_paid only fires when I'm a collaborator
  // and the owner is genuinely unable to pay (free plan AND no credits).
  let lockReason: LockReason = null;
  if (!roleAllowsAI) {
    lockReason = "role";
  } else if (!billerCanPay) {
    // If I'm the owner → it's me who needs to upgrade or redeem a coupon.
    // If I'm a collaborator → owner is on free + has no credits.
    lockReason = inSharedProject ? "owner_not_paid" : "upgrade";
  }

  const aiTooltip = (() => {
    if (lockReason === "role") {
      return "Your role on this project doesn't include AI. Ask the project owner for editor access.";
    }
    if (lockReason === "owner_not_paid") {
      return "Project owner is on the free plan. They need to upgrade for AI features to work here.";
    }
    if (lockReason === "upgrade") {
      return "AI features require Plus or Pro. Click here to upgrade.";
    }
    if (lockReason === "owner_no_credits") {
      return "Project owner is out of credits. They need to top up before AI works here.";
    }
    return "";
  })();

  // Compile + edit + comment gates are PURELY role-based — no plan involvement.
  // The backend enforces the same (ws.py line ~264 for edit, ~298 for compile).
  const canCompile = effectiveRole === "owner" || effectiveRole === "editor";
  const canEditText = effectiveRole === "owner" || effectiveRole === "editor";
  // Comments — owner/editor/commenter can write, viewer cannot.
  const canComment = effectiveRole !== "viewer" && effectiveRole !== null;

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
    canRunNewReview,
    canCreateProject,
    hasFeature,
    lockReason,
    effectiveRole,
    aiTooltip,
  };
}
