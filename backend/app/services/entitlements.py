"""Plan-based entitlements — the single source of truth for what a user can do.

Why centralize here:
    Plan rules (seat caps, project caps, per-month review caps, feature flags) are
    consulted from at least 6 places: project creation, invite, every AI WS handler,
    Speed/Deep Review endpoints, the /auth/me payload sent to the frontend, and any
    new gate added later. Without a single module they drift.

Pricing today (subject to Stripe integration):
    free       — invited-only or freshly-signed-up; 1000 one-time signup credits,
                 no monthly grant, can create projects but with 1 seat each
    plus       — $12/mo or $120/yr; 7,000 credits/mo; 10 projects; 3 seats/project;
                 3 Speed Reviews/project/month; no Deep Review
    pro        — $25/mo or $250/yr; 15,000 credits/mo; unlimited projects;
                 6 seats/project; 7 Speed Reviews/project/month; 5 Deep Reviews/project/month
    unlimited  — coupon-granted; skip all caps (no quota check, no review counter)

A "free" user with `signup_bonus_granted=true` and `credits_limit=0` has spent their
1000 trial credits and must pick a plan (or redeem another coupon) to continue using
AI in their *own* projects. AI inside *invited* projects always bills the project
owner — see `check_quota(user_id, project_id)`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PlanName = Literal["free", "plus", "pro", "unlimited"]


@dataclass(frozen=True)
class PlanLimits:
    # Monthly credit grant — refilled on billing_period_end rollover.
    # None means "no limit" (unlimited plan); 0 means "no recurring grant" (free).
    monthly_credits: int | None
    # Max projects the user can OWN. None = unlimited. 0 means they shouldn't
    # be creating projects at all (currently we still allow free users to create
    # projects, but with seats=1 — see seats_per_project below).
    max_projects: int | None
    # Total seats per project, including the owner. So plus=3 means owner + 2 others.
    # None = unlimited.
    seats_per_project: int | None
    # Per-project per-month Speed Review cap. None = unlimited.
    speed_reviews_per_month: int | None
    # Per-project per-month Deep Review cap. None = unlimited. 0 = feature locked.
    deep_reviews_per_month: int | None


PLAN_LIMITS: dict[str, PlanLimits] = {
    "free": PlanLimits(
        monthly_credits=0,
        max_projects=None,
        # Owner + 1 invitee (editor / commenter / viewer). Enough to try
        # collaboration; real teams upgrade to Plus (3) or Pro (6). AI inside
        # the project still bills the owner, so an invitee on a broke owner's
        # project sees `owner_no_credits` rather than a hard cap surprise.
        seats_per_project=2,
        # Review counts stay 0 here, but they're not the gate anymore — the AI
        # quota check at start-review is what actually decides. These exist for
        # any analytics that still slices by plan tier.
        speed_reviews_per_month=0,
        deep_reviews_per_month=0,
    ),
    "plus": PlanLimits(
        monthly_credits=7000,
        max_projects=10,
        seats_per_project=3,
        speed_reviews_per_month=3,
        deep_reviews_per_month=0,   # Plus does not include Deep Review
    ),
    "pro": PlanLimits(
        monthly_credits=15000,
        max_projects=None,
        seats_per_project=6,
        speed_reviews_per_month=7,
        deep_reviews_per_month=5,
    ),
    "unlimited": PlanLimits(
        monthly_credits=None,
        max_projects=None,
        seats_per_project=None,
        speed_reviews_per_month=None,
        deep_reviews_per_month=None,
    ),
}


# Feature flag sets keyed by plan tier.
#
# Pro-only features the user listed (Pro is the highest paid tier; unlimited
# inherits everything):
PRO_FEATURES: frozenset[str] = frozenset({
    "deep_review",
    "ocr_handwriting",
    "research_filters_advanced",   # Q1/A*/SJR filters
    "fix_all_comments_ai",
    "selection_toolbar_ai",
    "version_history",
    "draft_system",
    "export_review_pdf",
})

# Available to Plus and above:
PAID_FEATURES: frozenset[str] = frozenset({
    "ai_chat",
    "speed_review",
    "threaded_comments",
    "research_search_basic",
}) | PRO_FEATURES


def limits_for(plan: str) -> PlanLimits:
    """Return PlanLimits for a plan name; defaults to free for unknown plans."""
    return PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])


def is_paid(plan: str) -> bool:
    """True for any plan that grants AI features (excludes free)."""
    return plan in ("plus", "pro", "unlimited")


def is_pro_tier(plan: str) -> bool:
    """True for Pro and Unlimited (the tier that unlocks Pro-only features)."""
    return plan in ("pro", "unlimited")


def has_feature(plan: str, feature: str) -> bool:
    """Gate a single feature. Unknown features default to deny."""
    if plan == "unlimited":
        return True
    if feature in PRO_FEATURES:
        return is_pro_tier(plan)
    if feature in PAID_FEATURES:
        return is_paid(plan)
    return False


def seat_limit(plan: str) -> int | None:
    """How many total members (including owner) a project owned by this plan
    can have. None = unlimited."""
    return limits_for(plan).seats_per_project


def project_limit(plan: str) -> int | None:
    """How many projects this user can OWN. None = unlimited."""
    return limits_for(plan).max_projects


def can_invite_more(owner_plan: str, current_member_count: int) -> bool:
    """Whether one more invitation can be sent to a project owned by `owner_plan`.

    `current_member_count` must include the owner. Caller is responsible for
    counting correctly (ProjectMember rows + 1 for the owner).
    """
    limit = seat_limit(owner_plan)
    if limit is None:
        return True
    return current_member_count < limit


def can_create_project(plan: str, current_project_count: int) -> bool:
    """Whether the user can create one more project."""
    limit = project_limit(plan)
    if limit is None:
        return True
    return current_project_count < limit


def signup_bonus_credits() -> int:
    """One-time grant on direct (non-invited) signup. Picked off the plan table
    intentionally — it doesn't belong to any plan, it's a trial."""
    return 500


# ─── Role × Mode access matrix ─────────────────────────────────────────────
#
# Three roles (editor/commenter/viewer) × three modes (writing/review/research)
# = nine cells. Commenter is only valid in writing mode; in review/research the
# invite endpoint degrades it to viewer (with a notification) per product spec.

def normalize_role_for_mode(role: str, mode: str) -> str:
    """Translate the requested role into the effective role given the project mode.

    Commenter in review/research → viewer.
    Everything else passes through unchanged.

    The frontend should show a notification when a degradation happens; the
    invite endpoint returns the effective role so the caller can surface it.
    """
    if role == "commenter" and mode in ("review", "research"):
        return "viewer"
    return role


# Capability matrix for a (role, mode) combination. The boolean flags map
# 1:1 to UI gates the frontend will key off of via the /auth/me + project
# fetch payloads. `can_run_new_review` is owner-only across the board —
# even editors invited to a review project cannot start new reviews per spec.
@dataclass(frozen=True)
class Capabilities:
    can_edit_text: bool
    can_comment: bool
    can_compile: bool
    can_use_ai: bool              # general AI access (chat, fix-with-AI, etc.)
    can_run_new_review: bool      # Speed/Deep Review *start*; owner-only


_OWNER_CAPS = Capabilities(True, True, True, True, True)
_EDITOR_CAPS_WRITING = Capabilities(True, True, True, True, False)
_EDITOR_CAPS_REVIEW = Capabilities(False, False, False, True, False)       # AI chat + download PDF, no new reviews
_EDITOR_CAPS_RESEARCH = Capabilities(True, False, False, True, False)
_COMMENTER_CAPS_WRITING = Capabilities(False, True, False, False, False)
_VIEWER_CAPS = Capabilities(False, False, False, False, False)


def capabilities(role: str, mode: str) -> Capabilities:
    """Resolve (role, mode) → capabilities, applying the commenter degradation."""
    effective_role = normalize_role_for_mode(role, mode)

    if effective_role == "owner":
        return _OWNER_CAPS
    if effective_role == "editor":
        if mode == "writing":
            return _EDITOR_CAPS_WRITING
        if mode == "review":
            return _EDITOR_CAPS_REVIEW
        if mode == "research":
            return _EDITOR_CAPS_RESEARCH
        return _EDITOR_CAPS_WRITING  # default
    if effective_role == "commenter" and mode == "writing":
        return _COMMENTER_CAPS_WRITING
    # viewer, or any unrecognised role
    return _VIEWER_CAPS
