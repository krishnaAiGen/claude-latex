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

logger = logging.getLogger(__name__)
router = APIRouter()


# ── Schemas ──────────────────────────────────────────────────────────────────────
class SkillCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str = Field(min_length=1, max_length=8000)
    # When set to a "global:…" id, this upserts a private FORK of that global skill.
    base_skill_id: str | None = Field(default=None, max_length=120)


class SkillUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    prompt: str | None = Field(default=None, min_length=1, max_length=8000)


class ActiveSkillUpdate(BaseModel):
    skill_id: str | None = Field(default=None, max_length=120)


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)


def _user_skill_dict(row: Skill) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "prompt": row.prompt,
        "kind": "user",
        "base_skill_id": None,
        "is_edited": False,
    }


# ── List ───────────────────────────────────────────────────────────────────────
@router.get("/skills")
async def list_skills(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(select(Skill).where(Skill.user_id == user["id"]))
    ).scalars().all()
    forks = {r.base_skill_id: r for r in rows if r.base_skill_id}

    globals_out = []
    for g in cat.GLOBAL_SKILLS:
        fork = forks.get(g["id"])
        globals_out.append({
            "id": g["id"],
            "name": fork.name if fork else g["name"],
            "description": fork.description if fork else g["description"],
            "prompt": fork.prompt if fork else g["prompt"],
            "kind": "global",
            "is_edited": fork is not None,
            "fork_id": str(fork.id) if fork else None,
            "base_skill_id": None,
        })

    user_out = [_user_skill_dict(r) for r in rows if not r.base_skill_id]

    u = await db.get(User, user["id"])
    return {
        "globals": globals_out,
        "user": user_out,
        "active_skill_id": getattr(u, "active_skill_id", None),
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
            if not cat.get_global(sid):
                raise HTTPException(status_code=400, detail="Unknown skill")
        else:
            owned = (
                await db.execute(
                    select(Skill).where(Skill.id == sid, Skill.user_id == user["id"])
                )
            ).scalar_one_or_none() if _looks_uuid(sid) else None
            if owned is None:
                raise HTTPException(status_code=400, detail="Unknown skill")
    u = await db.get(User, user["id"])
    if u is None:
        raise HTTPException(status_code=404, detail="User not found")
    u.active_skill_id = sid
    await db.commit()
    return {"active_skill_id": sid}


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
    if u is not None and not base and u.active_skill_id == skill_id:
        u.active_skill_id = None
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
    try:
        resp = await llm.ainvoke([
            SystemMessage(content=_SKILL_AUTHOR_SYSTEM),
            HumanMessage(content=body.prompt),
        ])
    except Exception as e:
        logger.warning("skill generate failed: %r", e)
        raise HTTPException(status_code=502, detail="Skill generation failed. Please try again.")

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
