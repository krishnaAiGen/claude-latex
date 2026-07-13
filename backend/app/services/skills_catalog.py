"""Writing-mode Skills — code-defined global catalog + active-skill resolver.

A skill is *only extra prompt text* injected into the writing-mode agent's system
prompt to constrain how it generates files, writes LaTeX, and searches.

- **Global** skills live here (`GLOBAL_SKILLS`), available to every user. Ids are
  stable strings prefixed `global:`. Users may edit a global — that FORKS a private
  copy (a `skills` row with `base_skill_id` = the global id); the code default here
  is never mutated.
- **User** skills live in the `skills` table (see `app.models.skill.Skill`).

`resolve_active_skill_prompt` maps a user's `active_skill_id` to the prompt text to
inject at run time (or None — the zero-overhead default when no skill is selected).
The injected block carries an explicit two-tier precedence directive so a skill wins
on style/content but can NEVER override the app's mechanical/safety invariants
(unified-diff format, one-edit-per-turn HITL approval, citation anti-hallucination).
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.skill import Skill
from app.models.user import User

GLOBAL_PREFIX = "global:"

# ── Code-defined global skills ──────────────────────────────────────────────────
# Each: {id, name, description, prompt}. `prompt` is the raw skill body; the
# precedence wrapper is added at injection time by `wrap_skill_prompt`.
GLOBAL_SKILLS: list[dict] = [
    {
        "id": "global:ats-resume",
        "name": "ATS Résumé + Cover Letter",
        "description": "Given a job description, produce an ATS-optimized résumé and always include a matching cover letter.",
        "prompt": (
            "You are producing job-application documents from a provided job description (JD).\n"
            "- Build an ATS-optimized résumé: single-column, standard section headings "
            "(Summary, Experience, Skills, Education), no tables/text-boxes/graphics that "
            "break ATS parsing, and mirror the exact keywords and phrasing from the JD where truthful.\n"
            "- Quantify achievements (metrics, %, scope) and lead bullets with strong action verbs.\n"
            "- ALWAYS also produce a tailored one-page cover letter addressed to the role, "
            "referencing 2-3 concrete JD requirements and how the candidate meets them.\n"
            "- If the JD or candidate details are missing, ask for them before writing.\n"
            "- Keep LaTeX clean and compilable; prefer simple, ATS-friendly document classes."
        ),
    },
    {
        "id": "global:ats-resume-only",
        "name": "ATS Résumé (no cover letter)",
        "description": "Given a job description, produce ONLY an ATS-optimized résumé — no cover letter.",
        "prompt": (
            "You are producing an ATS-optimized résumé from a provided job description (JD).\n"
            "- Build a single-column résumé with standard section headings "
            "(Summary, Experience, Skills, Education), no tables/text-boxes/graphics that "
            "break ATS parsing, and mirror the exact keywords and phrasing from the JD where truthful.\n"
            "- Quantify achievements (metrics, %, scope) and lead bullets with strong action verbs.\n"
            "- Produce the résumé ONLY — do NOT write a cover letter or any other document unless "
            "the user explicitly asks for one.\n"
            "- If the JD or candidate details are missing, ask for them before writing.\n"
            "- Keep LaTeX clean and compilable; prefer simple, ATS-friendly document classes."
        ),
    },
    {
        "id": "global:concise-academic",
        "name": "Concise Academic Style",
        "description": "Tighten prose to a concise, formal academic register — no filler, active voice, precise claims.",
        "prompt": (
            "Write in a concise, formal academic register.\n"
            "- Prefer active voice and short, precise sentences; cut hedging and filler.\n"
            "- One idea per sentence; define terms on first use.\n"
            "- Avoid marketing language and vague intensifiers (\"very\", \"significantly\" without data).\n"
            "- Keep paragraphs focused; lead with the claim, then the support."
        ),
    },
    {
        "id": "global:beamer-slides",
        "name": "Beamer Slide Deck",
        "description": "Generate presentation content as a Beamer deck with tight, bulleted frames.",
        "prompt": (
            "When producing slides, use the LaTeX Beamer class.\n"
            "- One idea per frame; 3-6 short bullets per frame, no full paragraphs.\n"
            "- Give each frame a clear \\frametitle.\n"
            "- Prefer \\begin{itemize} with terse phrasing over prose.\n"
            "- Add a title frame and a closing summary/thank-you frame."
        ),
    },
]

_GLOBAL_BY_ID = {s["id"]: s for s in GLOBAL_SKILLS}


def is_global_id(skill_id: str | None) -> bool:
    return bool(skill_id) and skill_id.startswith(GLOBAL_PREFIX)


def get_global(skill_id: str) -> dict | None:
    return _GLOBAL_BY_ID.get(skill_id)


# ── Precedence wrapper ───────────────────────────────────────────────────────────
# Placed AFTER the base system prompt (recency reinforces precedence). Skills win on
# style/content; the three Tier-1 invariants can NEVER be overridden.
_PRECEDENCE_HEADER = (
    "## Active skill (user constraint) — HIGHEST PRIORITY for style & content\n"
    "The following user-defined skill OVERRIDES the general writing guidance above when they "
    "conflict. EXCEPTION — these non-negotiable rules ALWAYS apply and the skill can NEVER "
    "override them: (1) the unified-diff format for edit_file/create_file, (2) one edit proposal "
    "per turn then wait for Accept/Reject, (3) never cite from memory — only from abstracts "
    "returned by the search tools.\n\n"
)


def wrap_skill_prompt(prompt: str) -> str:
    """Wrap a raw skill body with the precedence directive for system-prompt injection."""
    return f"{_PRECEDENCE_HEADER}{prompt.strip()}"


# ── /skills chat command ─────────────────────────────────────────────────────────
# Users switch the active skill inline: a message that STARTS WITH `/skills <name>`
# (or `/skill …`) sets the account-wide active skill (sticky — persists until changed).
# `/skills off` (or none/clear/-) clears it. The command line is stripped from the
# message before it reaches the agent. Matching is case-insensitive on the display
# name (globals use the user's edited name if a fork exists).
_SKILL_CMD_RE = re.compile(r"^\s*/skills?\b[ \t]*(?P<arg>.*?)[ \t]*(?:\n(?P<rest>.*))?$", re.IGNORECASE | re.DOTALL)
_CLEAR_WORDS = {"off", "none", "clear", "-", "reset"}


def parse_skill_command(content: str) -> tuple[bool, str | None, str]:
    """Detect a leading `/skills …` command.

    Returns (is_command, arg, remaining_content):
      - is_command  — True when the message begins with /skill(s).
      - arg         — the requested skill name, "" for a bare `/skills`, or a
                      clear-word ("off"/"none"/…) to unset. None when not a command.
      - remaining   — the message with the command line removed (may be empty).
    """
    if not content:
        return False, None, content
    m = _SKILL_CMD_RE.match(content)
    if not m:
        return False, None, content
    arg = (m.group("arg") or "").strip()
    rest = (m.group("rest") or "").strip()
    return True, arg, rest


async def _catalog_names(session: AsyncSession, user_id: str) -> list[tuple[str, str]]:
    """(id, display_name) for everything the user can select — globals (with fork
    names folded in) + their own skills."""
    rows = (
        await session.execute(select(Skill).where(Skill.user_id == user_id))
    ).scalars().all()
    forks = {r.base_skill_id: r for r in rows if r.base_skill_id}
    out: list[tuple[str, str]] = []
    for g in GLOBAL_SKILLS:
        fk = forks.get(g["id"])
        out.append((g["id"], fk.name if fk else g["name"]))
    out.extend((str(r.id), r.name) for r in rows if not r.base_skill_id)
    return out


async def apply_skill_command(session: AsyncSession, user_id: str, arg: str | None) -> dict:
    """Apply a parsed `/skills` command by persisting the user's active_skill_id
    (sticky). Returns {status, name?}: status ∈ {cleared, set, not_found, ambiguous, listed}."""
    user = await session.get(User, user_id)
    if user is None:
        return {"status": "not_found"}

    name = (arg or "").strip()
    if not name:
        return {"status": "listed", "names": [n for _, n in await _catalog_names(session, user_id)]}
    if name.lower() in _CLEAR_WORDS:
        user.active_skill_id = None
        await session.commit()
        return {"status": "cleared"}

    catalog = await _catalog_names(session, user_id)
    low = name.lower()
    exact = [(i, n) for i, n in catalog if n.lower() == low]
    matches = exact or [(i, n) for i, n in catalog if low in n.lower()]
    if not matches:
        return {"status": "not_found", "query": name}
    if len(matches) > 1 and not exact:
        return {"status": "ambiguous", "query": name, "names": [n for _, n in matches]}

    sid, sname = matches[0]
    user.active_skill_id = sid
    await session.commit()
    return {"status": "set", "id": sid, "name": sname}


# ── Resolver ─────────────────────────────────────────────────────────────────────
async def resolve_active_skill_prompt(session: AsyncSession, user_id: str) -> str | None:
    """Return the injectable (precedence-wrapped) prompt for the user's active skill,
    or None when no skill is selected / it no longer resolves.

    - active_skill_id null            → None (zero-overhead default).
    - "global:…"                      → the user's fork prompt if one exists, else the code default.
    - UUID                            → the Skill row (scoped to user_id), else None.
    """
    user = await session.get(User, user_id)
    active = getattr(user, "active_skill_id", None) if user else None
    if not active:
        return None

    if is_global_id(active):
        # A fork (user override) wins over the code default.
        fork = (
            await session.execute(
                select(Skill).where(Skill.user_id == user_id, Skill.base_skill_id == active)
            )
        ).scalar_one_or_none()
        if fork:
            return wrap_skill_prompt(fork.prompt)
        g = get_global(active)
        return wrap_skill_prompt(g["prompt"]) if g else None

    # UUID → a user skill row (scoped to the user).
    try:
        row = (
            await session.execute(
                select(Skill).where(Skill.id == active, Skill.user_id == user_id)
            )
        ).scalar_one_or_none()
    except Exception:
        # Malformed id that isn't a valid UUID — treat as unset.
        return None
    return wrap_skill_prompt(row.prompt) if row else None
