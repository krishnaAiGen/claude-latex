"""Writing-mode Skills — CRUD, active-selection, and AI generation.

A skill is *only extra prompt text* injected into the writing-mode agent's system
prompt (resolved server-side at run time; see `app.services.skills_catalog`). Global
skills are code-defined; user skills live in the `skills` table. Editing a global
forks a private copy (never mutates the catalog). One skill is active at a time,
account-wide, stored on `users.active_skill_id` (null = none — the default).
"""
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.skill import Skill
from app.models.user import User
from app.config import settings
from app.services import skills_catalog as cat
from app.services.llm_errors import error_text

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ──────────────────────────────────────────────────────────────────────
_MODES = {"writing", "research"}


class SkillCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str = Field(min_length=1, max_length=8000)
    # When set to a "global:…" id, this upserts a private FORK of that global skill.
    base_skill_id: str | None = Field(default=None, max_length=120)
    # Which agent the skill constrains. Ignored for forks — a fork inherits its
    # global's mode (a research global can only fork into a research skill).
    mode: str = Field(default="writing", pattern="^(writing|research)$")


class SkillUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str | None = Field(default=None, min_length=1, max_length=8000)


class ActiveSkillUpdate(BaseModel):
    skill_id: str | None = Field(default=None, max_length=120)
    # Which pointer to set — writing and research selections are independent.
    mode: str = Field(default="writing", pattern="^(writing|research)$")


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    mode: str = Field(default="writing", pattern="^(writing|research)$")


def _user_skill_dict(row: Skill) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "prompt": row.prompt,
        "kind": "user",
        "mode": row.mode,
        "base_skill_id": None,
        "is_edited": False,
    }


# ── List ───────────────────────────────────────────────────────────────────────
@router.get("/skills")
async def list_skills(
    mode: str | None = None,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """All skills the user can select. `?mode=writing|research` filters; omitted →
    both modes (each entry carries its `mode`)."""
    if mode is not None and mode not in _MODES:
        raise HTTPException(status_code=400, detail="mode must be 'writing' or 'research'")
    rows = (
        await db.execute(select(Skill).where(Skill.user_id == user["id"]))
    ).scalars().all()
    forks = {r.base_skill_id: r for r in rows if r.base_skill_id}

    globals_out = []
    for g in [*cat.GLOBAL_SKILLS, *cat.GLOBAL_RESEARCH_SKILLS]:
        if mode and g["mode"] != mode:
            continue
        fork = forks.get(g["id"])
        globals_out.append({
            "id": g["id"],
            "name": fork.name if fork else g["name"],
            "description": fork.description if fork else g["description"],
            "prompt": fork.prompt if fork else g["prompt"],
            "kind": "global",
            "mode": g["mode"],
            "is_edited": fork is not None,
            "fork_id": str(fork.id) if fork else None,
            "base_skill_id": None,
        })

    user_out = [
        _user_skill_dict(r) for r in rows
        if not r.base_skill_id and (mode is None or r.mode == mode)
    ]

    u = await db.get(User, user["id"])
    return {
        "globals": globals_out,
        "user": user_out,
        "active_skill_id": getattr(u, "active_skill_id", None),
        "active_research_skill_id": getattr(u, "active_research_skill_id", None),
    }


# ── Create (user skill, or fork of a global) ─────────────────────────────────────
@router.post("/skills")
async def create_skill(
    body: SkillCreate,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if body.base_skill_id:
        if not cat.is_global_id(body.base_skill_id) or not cat.get_global(body.base_skill_id):
            raise HTTPException(status_code=400, detail="Unknown base skill")
        # Upsert the user's single fork for this global (idempotent — the edit case).
        fork = (
            await db.execute(
                select(Skill).where(
                    Skill.user_id == user["id"], Skill.base_skill_id == body.base_skill_id
                )
            )
        ).scalar_one_or_none()
        if fork:
            fork.name, fork.description, fork.prompt = body.name, body.description, body.prompt
        else:
            fork = Skill(
                user_id=user["id"],
                name=body.name,
                description=body.description,
                prompt=body.prompt,
                base_skill_id=body.base_skill_id,
                # A fork inherits its global's mode — body.mode is ignored here.
                mode=cat.get_global(body.base_skill_id)["mode"],
            )
            db.add(fork)
        await db.commit()
        await db.refresh(fork)
        return {"id": str(fork.id), "base_skill_id": body.base_skill_id, "is_edited": True}

    row = Skill(
        user_id=user["id"],
        name=body.name,
        description=body.description,
        prompt=body.prompt,
        mode=body.mode,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _user_skill_dict(row)


# ── Set the active skill (account-wide) ──────────────────────────────────────────
# MUST stay above `/skills/{skill_id}`: routes match in declaration order, so with
# the parameterised route first, "active" is read as a skill id and every selection
# 404s ("Failed to set active skill"). Keep any other literal /skills/… route here too.
@router.patch("/skills/active")
async def set_active_skill(
    body: ActiveSkillUpdate,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sid = body.skill_id
    if sid:
        if cat.is_global_id(sid):
            g = cat.get_global(sid)
            if not g or g["mode"] != body.mode:
                raise HTTPException(status_code=400, detail="Unknown skill")
        else:
            owned = (
                await db.execute(
                    select(Skill).where(
                        Skill.id == sid, Skill.user_id == user["id"], Skill.mode == body.mode
                    )
                )
            ).scalar_one_or_none() if _looks_uuid(sid) else None
            if owned is None:
                raise HTTPException(status_code=400, detail="Unknown skill")
    u = await db.get(User, user["id"])
    if u is None:
        raise HTTPException(status_code=404, detail="User not found")
    if body.mode == "research":
        u.active_research_skill_id = sid
    else:
        u.active_skill_id = sid
    await db.commit()
    return {"active_skill_id": sid, "mode": body.mode}


# ── Update a user skill (or a fork) by UUID ──────────────────────────────────────
@router.patch("/skills/{skill_id}")
async def update_skill(
    skill_id: str,
    body: SkillUpdate,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_owned(db, skill_id, user["id"])
    if body.name is not None:
        row.name = body.name
    if body.description is not None:
        row.description = body.description
    if body.prompt is not None:
        row.prompt = body.prompt
    await db.commit()
    return {"ok": True}


# ── Delete a user skill / reset a fork back to the global default ────────────────
@router.delete("/skills/{skill_id}")
async def delete_skill(
    skill_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_owned(db, skill_id, user["id"])
    base = row.base_skill_id
    await db.delete(row)
    # If the deleted row was the active skill (a from-scratch user skill referenced
    # by its UUID), clear the pointer. Fork deletions leave a "global:…" pointer
    # intact — it simply resolves back to the code default.
    u = await db.get(User, user["id"])
    if u is not None and not base:
        if u.active_skill_id == skill_id:
            u.active_skill_id = None
        if getattr(u, "active_research_skill_id", None) == skill_id:
            u.active_research_skill_id = None
    await db.commit()
    return {"ok": True}


# ── AI generation (Claude Sonnet 5) ──────────────────────────────────────────────
_SKILL_AUTHOR_SYSTEM = """You author reusable "skills" for a LaTeX writing assistant. A skill is a compact block of instructions that shapes the assistant's STYLE and CONTENT (tone, structure, what artefacts to produce, formatting conventions).

Given the user's description, produce ONE skill as strict JSON with exactly these keys:
{"name": "<=60 chars, title-case", "description": "<=160 chars, one sentence", "prompt": "the skill instructions, imperative voice, 60-250 words"}

Rules for the prompt you write:
- Constrain STYLE and CONTENT only. Never instruct the model to change output MECHANICS or to fabricate.
- NEVER tell it to skip unified-diff formatting, to apply edits without user approval, or to cite papers from memory / invent citations.
- Be concrete and actionable; avoid meta-commentary.
Respond with ONLY the JSON object — no prose, no code fences."""

_RESEARCH_SKILL_AUTHOR_SYSTEM = """You author reusable "research skills" for an academic research agent that searches scholarly literature with tools and writes cited syntheses. A skill is a compact methodology block: it tells the agent HOW to research a class of task and WHAT the output must contain.

Given the user's description, produce ONE skill as strict JSON with exactly these keys:
{"name": "<=60 chars, title-case", "description": "<=160 chars, one sentence", "prompt": "the skill instructions, imperative voice, 120-350 words"}

Structure the prompt you write in three labeled parts:
- METHOD — numbered steps, starting with restating the user's topic precisely, then a concrete search strategy (what angles to search, what quality signals to prefer).
- OUTPUT CONTRACT — the exact sections/tables the answer must contain, citing papers as [n].
- ANTI-PATTERNS — 2-4 specific failure modes to avoid.

Rules:
- NEVER instruct the agent to cite from memory, invent papers/numbers, or claim searches it did not run.
- Be concrete and methodological; avoid meta-commentary.
Respond with ONLY the JSON object — no prose, no code fences."""


@router.post("/skills/generate")
async def generate_skill(
    body: GenerateRequest,
    user: dict = Depends(get_current_user),
):
    from langchain_core.messages import SystemMessage, HumanMessage
    from app.agent.nodes.modify_latex import _build_llm
    from app.services.usage_tracker import track_llm_response

    model = settings.heavy_model  # anthropic/claude-sonnet-5
    llm = _build_llm(model, max_tokens=1200, reasoning=False)
    author_system = (
        _RESEARCH_SKILL_AUTHOR_SYSTEM if body.mode == "research" else _SKILL_AUTHOR_SYSTEM
    )
    try:
        resp = await llm.ainvoke([
            SystemMessage(content=author_system),
            HumanMessage(content=body.prompt),
        ])
    except Exception as e:
        logger.warning("skill generate failed: %r", e)
        raise HTTPException(status_code=502, detail=error_text(e, "Skill generation failed. Please try again."))

    try:
        await track_llm_response("writing", "skill_generate", model, resp, user_id=user["id"])
    except Exception:
        pass  # billing is best-effort; never fail the request on it

    draft = _parse_skill_json(resp.content if hasattr(resp, "content") else str(resp))
    if not draft:
        raise HTTPException(status_code=502, detail="Could not parse a skill from the model response.")
    return draft


# ── Helpers ──────────────────────────────────────────────────────────────────────
def _looks_uuid(s: str) -> bool:
    import uuid
    try:
        uuid.UUID(str(s))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


async def _get_owned(db: AsyncSession, skill_id: str, user_id: str) -> Skill:
    if not _looks_uuid(skill_id):
        raise HTTPException(status_code=404, detail="Skill not found")
    row = (
        await db.execute(select(Skill).where(Skill.id == skill_id, Skill.user_id == user_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Skill not found")
    return row


def _parse_skill_json(text: str) -> dict | None:
    """Best-effort extraction of {name, description, prompt} from the model output."""
    if not text:
        return None
    s = text.strip()
    # Strip accidental code fences.
    if s.startswith("```"):
        s = s.strip("`")
        nl = s.find("\n")
        if nl != -1:
            s = s[nl + 1:]
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        obj = json.loads(s[start:end + 1])
    except json.JSONDecodeError:
        return None
    name = (obj.get("name") or "").strip()
    prompt = (obj.get("prompt") or "").strip()
    if not name or not prompt:
        return None
    return {
        "name": name[:120],
        "description": (obj.get("description") or "").strip()[:2000] or None,
        "prompt": prompt[:8000],
    }
