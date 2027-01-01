"""Plan-based entitlements — the single source of truth for what a user can do.

Why centralize here:
    Plan rules (seat caps, project caps, per-month review caps, feature flags) are
    consulted from at least 6 places: project creation, invite, every AI WS handler,
    Speed/Deep Review endpoints, the /auth/me payload sent to the frontend, and any
    new gate added later. Without a single module they drift.

Pricing today (subject to Stripe integration):
    free       — invited-only or freshly-signed-up; 250 one-time signup credits,
                 no monthly grant; up to 4 projects, 1 seat each;
                 1 Speed Review/month (Deep Review is paid-only)
    plus       — $12/mo or $120/yr; 6,000 credits/mo; 10 projects; 3 seats/project;
                 5 Speed + 2 Deep reviews/project/month (Pro-only features excluded)
    pro        — $25/mo or $250/yr; 13,000 credits/mo; unlimited projects;
                 6 seats/project; same features as Plus, with unlimited reviews
    unlimited  — coupon-granted; skip all caps (no quota check, no review counter)

A "free" user with `signup_bonus_granted=true` and `credits_limit=0` has spent their
250 trial credits and must pick a plan (or redeem another coupon) to continue using
AI in their *own* projects. AI inside *invited* projects always bills the project
owner — see `check_quota(user_id, project_id)`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.config import settings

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
    # Per-account per-month review caps (across ALL of the owner's projects),
    # tracked SEPARATELY for Speed and Deep.
    # None = unlimited; 0 = none allowed (Deep on Free is also feature-gated).
    speed_reviews_per_month: int | None
    deep_reviews_per_month: int | None
    # Total attached research PDFs an owner may hold across ALL their projects
    # (account-wide lifetime total, not a monthly reset). None = unlimited.
    # Replaces the old `research_pdf_fetch` all-or-nothing feature flag: PDF
    # attach/fetch is now available to every tier, bounded by this number.
    pdf_limit: int | None


PLAN_LIMITS: dict[str, PlanLimits] = {
    "free": PlanLimits(
        monthly_credits=0,
        max_projects=4,
        # Owner + 1 invitee (editor / commenter / viewer). Enough to try
        # collaboration; real teams upgrade to Plus (3) or Pro (6). AI inside
        # the project still bills the owner, so an invitee on a broke owner's
        # project sees `owner_no_credits` rather than a hard cap surprise.
        seats_per_project=2,
        # Free gets 1 Speed Review/month total (account-wide, not per project) as
        # a trial; Deep is unavailable (0) and also feature-gated. Still
        # credit-gated — runs while trial credits last.
        speed_reviews_per_month=1,
        deep_reviews_per_month=0,
        pdf_limit=10,   # total attached PDFs, account-wide
    ),
    "plus": PlanLimits(
        monthly_credits=6000,
        max_projects=10,
        seats_per_project=3,
        speed_reviews_per_month=5,   # per account per month (across all projects)
        deep_reviews_per_month=2,
        pdf_limit=50,   # total attached PDFs, account-wide
    ),
    "pro": PlanLimits(
        monthly_credits=13000,
        max_projects=None,
        seats_per_project=6,
        speed_reviews_per_month=None,   # unlimited
        deep_reviews_per_month=None,
        pdf_limit=None,   # unlimited
    ),
    "unlimited": PlanLimits(
        monthly_credits=None,
        max_projects=None,
        seats_per_project=None,
        speed_reviews_per_month=None,
        deep_reviews_per_month=None,
        pdf_limit=None,
    ),
}


# Feature flag sets keyed by plan tier.
#
# Pro-exclusive features (Free and Plus are both blocked). These are unlocked
# only for `pro` / `unlimited` via `is_pro_tier`. Mirror this set exactly in
# the frontend `useEntitlements.ts` PRO_FEATURES.
PRO_FEATURES: frozenset[str] = frozenset({
    "version_history",
    "export_review_pdf",
    "fix_all_comments_ai",
    "ocr_handwriting",
    "research_filters_advanced",   # Q1/A*/SJR filters — Pro-only
    # NOTE: PDF fetch/attach is no longer a feature flag — it's available to every
    # tier, bounded by PlanLimits.pdf_limit (free 10 / plus 50 / pro unlimited).
})

# Available to Plus and above (Free is blocked):
PAID_FEATURES: frozenset[str] = frozenset({
    "ai_chat",
    "speed_review",
    "threaded_comments",
    "research_search_basic",
    "deep_review",
    "ocr_handwriting",
    "research_filters_advanced",   # Q1/A*/SJR filters
    "research_graph",              # 3D knowledge graph ("Visualize papers") — Plus+
    "voice_dictation",             # mic → speech-to-text in the chat composers — Plus+
    "image_generation",            # AI-generated figures/illustrations — Plus+.
                                   # A feature flag rather than a MODEL_MIN_TIER entry:
                                   # the image model is never user-selectable, and
                                   # gate_model DOWNGRADES an over-tier request, which
                                   # would silently swap in a text model that cannot
                                   # draw. The tool is simply not bound below Plus.
    "fix_all_comments_ai",
    "selection_toolbar_ai",
    "version_history",
    "draft_system",
    "export_review_pdf",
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
    if feature == "image_generation" and settings.local_provider == "ollama":
        return False  # local text models cannot draw
    if plan == "unlimited":
        return True
    if feature in PRO_FEATURES:
        return is_pro_tier(plan)
    if feature in PAID_FEATURES:
        return is_paid(plan)
    return False


# ─── Model → tier gating ───────────────────────────────────────────────────
#
# Which user-SELECTABLE model each plan may request. This gates only the
# `model` field a client sends with a chat/ask request — NOT the models the
# pipelines pick internally (review meta/dedup, editor apply-failure fallback
# all legitimately use Sonnet regardless of the caller's plan). Gating internals
# would break Free/Plus reviews and editor retries.
#
# Tiers (pricing page): DeepSeek V4 Flash 0731 = all; mid-tier (Gemini Flash,
# Kimi) = Plus+; Claude Sonnet 5 = Pro-only.
_TIER_RANK: dict[str, int] = {"free": 0, "plus": 1, "pro": 2, "unlimited": 3}

# Sonnet appears as both "...-4.6" (frontend / research whitelist) and "...-4-6"
# (config.py / OpenRouter); both spellings are mapped so the gate can't be
# bypassed by spelling.
MODEL_MIN_TIER: dict[str, str] = {
    "deepseek/deepseek-v4-flash-0731": "free",
    "openai/gpt-4.1-nano": "free",
    "google/gemini-3-flash-preview": "plus",
    "moonshotai/kimi-k2.6": "plus",
    "z-ai/glm-5.2": "plus",
    "anthropic/claude-sonnet-5": "pro",
}
# Unknown / unmapped models require a paid plan (don't hand Free users a model
# we haven't classified — they could be premium).
_DEFAULT_MODEL_MIN_TIER = "plus"

# Best user-selectable model each tier may use. A disallowed request is
# downgraded to this rather than hard-erroring mid-chat.
_BEST_MODEL_BY_TIER: dict[str, str] = {
    "free": "deepseek/deepseek-v4-flash-0731",
    "plus": "deepseek/deepseek-v4-flash-0731",
    "pro": "anthropic/claude-sonnet-5",
    "unlimited": "anthropic/claude-sonnet-5",
}


def model_min_tier(model_id: str) -> str:
    """Minimum plan tier required to select `model_id`."""
    return MODEL_MIN_TIER.get(model_id.strip(), _DEFAULT_MODEL_MIN_TIER)


def model_allowed(plan: str, model_id: str) -> bool:
    """Whether `plan` may select `model_id`."""
    have = _TIER_RANK.get(plan, 0)
    need = _TIER_RANK.get(model_min_tier(model_id), _TIER_RANK[_DEFAULT_MODEL_MIN_TIER])
    return have >= need


def gate_model(plan: str, requested: str | None) -> str | None:
    """Resolve a user-requested model to one the plan is entitled to use.

    - `requested` falsy → return it unchanged; the caller's internal default
      applies (internal defaults are intentionally NOT gated).
    - allowed → returned unchanged.
    - disallowed → downgraded to the best model the plan may select.
    """
    if not requested:
        return requested
    if model_allowed(plan, requested):
        return requested
    return _BEST_MODEL_BY_TIER.get(plan, _BEST_MODEL_BY_TIER["free"])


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
    return 250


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
