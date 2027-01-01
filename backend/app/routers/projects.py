import asyncio
import contextlib

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, or_, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.user import Project, User
from app.models.research import ResearchPaper
from app.models.collaboration import ProjectMember
from app.services.s3_store import ensure_default_tex, delete_project_files
from app.services import entitlements
from app.services.computers import computers
from app.services.sandbox_client import orchestrator, sandbox_id_for
from app.constants import DEFAULT_LATEX, build_beamer_seed
from app.utils.slug import slugify

router = APIRouter()


class CreateProjectRequest(BaseModel):
    name: str
    description: str | None = None
    source: str | None = None  # "writing" | "research"
    kind: str | None = None  # "paper" | "ppt" — writing projects only


class UpdateProjectRequest(BaseModel):
    name: str | None = None
    description: str | None = None


@router.get("/projects")
async def list_projects(
    source: str | None = None,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Caller's own plan + credit flag — needed so the frontend knows
    # owner_plan/owner_has_credits for owned projects (caller IS the owner).
    me = await db.get(User, user["id"])
    my_plan = me.plan if me else "free"
    my_has_credits = bool(me and ((me.monthly_credit_grant + me.bonus_credits) > 0 or me.plan == "unlimited"))

    # Owned projects
    query = select(Project).where(Project.user_id == user["id"])
    if source:
        query = query.where(Project.source == source)
    query = query.order_by(Project.updated_at.desc())
    owned_result = await db.execute(query)
    owned = owned_result.scalars().all()

    # Shared projects — join owner so frontend can derive AI access. We pull
    # both `User.plan` and a derived `has_credits` boolean (no need to leak
    # the owner's actual balance — collaborators only need to know whether
    # the owner's pool is non-empty). Pre-migration coupon-holders with
    # `plan="free"` but `credits_limit>0` qualify as biller via has_credits;
    # without this flag they'd be locked out despite the backend accepting
    # the call.
    shared_query = (
        select(
            Project,
            ProjectMember,
            User.plan,
            (((User.monthly_credit_grant + User.bonus_credits) > 0) | (User.plan == "unlimited")).label("has_credits"),
        )
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .join(User, User.id == Project.user_id)
        .where(ProjectMember.user_id == user["id"])
    )
    if source:
        shared_query = shared_query.where(Project.source == source)
    shared_query = shared_query.order_by(Project.updated_at.desc())
    shared_result = await db.execute(shared_query)
    shared_rows = shared_result.all()

    def fmt(p: Project, role: str, owner_plan: str, owner_has_credits: bool) -> dict:
        return {
            "id": str(p.id),
            "name": p.name,
            "description": p.description,
            "source": p.source,
            "kind": p.kind,
            "created_at": p.created_at.isoformat(),
            "updated_at": p.updated_at.isoformat(),
            "role": role,
            "owner_plan": owner_plan,
            "owner_has_credits": owner_has_credits,
        }

    return {
        "projects": [fmt(p, "owner", my_plan, my_has_credits) for p in owned],
        "shared_projects": [
            fmt(p, m.role, owner_plan, bool(has_credits))
            for p, m, owner_plan, has_credits in shared_rows
        ],
    }


@router.get("/projects/research-list")
async def list_research_projects(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Research-mode projects owned by the user, with paper counts.

    Used by the writing-mode chat /research/... autocomplete. Slugs are computed
    server-side so the textarea label matches what the resolver expects.
    """
    stmt = (
        select(Project, func.count(ResearchPaper.id))
        .outerjoin(ResearchPaper, ResearchPaper.project_id == Project.id)
        .where(Project.user_id == user["id"], Project.source == "research")
        .group_by(Project.id)
        .order_by(Project.updated_at.desc())
    )
    rows = (await db.execute(stmt)).all()
    return {
        "projects": [
            {
                "id": str(p.id),
                "name": p.name,
                "slug": slugify(p.name),
                "paper_count": int(count or 0),
            }
            for p, count in rows
        ],
    }


@router.post("/projects")
async def create_project(
    body: CreateProjectRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    source = body.source or "writing"
    if source not in ("writing", "research", "review", "code"):
        raise HTTPException(status_code=400, detail=f"Unknown project source {source!r}")
    if source == "code" and not settings.code_mode:
        raise HTTPException(status_code=404, detail="Code mode is not enabled")
    # `kind` only means something for writing projects — a collection or a review
    # queue is neither a paper nor a deck. Anything unrecognised falls back to
    # "paper" so a malformed client can't create a project the UI can't render.
    kind = body.kind if (source == "writing" and body.kind in ("paper", "ppt")) else "paper"

    # Plan-based project cap (total owned across all modes). Free = 4, Plus = 10,
    # Pro/Unlimited = unlimited. See entitlements.PLAN_LIMITS.
    me = await db.get(User, user["id"])
    if me is None:
        raise HTTPException(status_code=401, detail="User not found")
    limit = entitlements.project_limit(me.plan)
    if limit is not None:
        count_row = await db.execute(
            select(func.count()).select_from(Project).where(Project.user_id == user["id"])
        )
        owned_count = int(count_row.scalar() or 0)
        if owned_count >= limit:
            raise HTTPException(
                status_code=403,
                detail=f"Your {me.plan.title()} plan allows {limit} projects. Upgrade to Pro for unlimited.",
            )

    project = Project(
        user_id=user["id"],
        name=body.name,
        description=body.description,
        source=source,
        kind=kind,
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)

    # Create the seed main.tex in S3 (only for writing projects). A deck gets the
    # beamer skeleton with the project name and the creator's name already filled
    # in, so the first compile shows their own title page instead of a placeholder.
    # Both kinds are named main.tex — the compiler, the agent router and the
    # collab doc all key off that name today.
    if source == "writing":
        seed = build_beamer_seed(body.name, me.name) if kind == "ppt" else DEFAULT_LATEX
        await asyncio.to_thread(ensure_default_tex, user["id"], str(project.id), seed)

    return {
        "project": {
            "id": str(project.id),
            "name": project.name,
            "description": project.description,
            "source": project.source,
            "kind": project.kind,
            "created_at": project.created_at.isoformat(),
            "updated_at": project.updated_at.isoformat(),
            "owner_plan": me.plan,
        }
    }


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Access check: owner or member
    is_owner = str(project.user_id) == user["id"]
    if not is_owner:
        member_result = await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user["id"],
            )
        )
        if not member_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Project not found")

    role = "owner" if is_owner else None
    if not role:
        member_result2 = await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user["id"],
            )
        )
        m = member_result2.scalar_one_or_none()
        role = m.role if m else "viewer"

    # Owner's plan determines AI access for collaborators: in shared projects
    # the owner pays for AI, so the frontend gates on whether the owner CAN
    # pay. Two ways the owner can pay:
    #   1. They're on a paid plan (plus/pro/unlimited) — handled by `owner_plan`.
    #   2. They're on free plan but redeemed a coupon → credits_limit > 0.
    # Pre-migration coupon-holders are case (2). We expose a boolean
    # `owner_has_credits` (not the actual balance — that's owner-private) so
    # the frontend recognizes them as a valid biller too. Without this flag,
    # everyone in a coupon-owner's project would see AI disabled even though
    # the backend would happily accept and debit the call.
    owner = await db.get(User, project.user_id)
    owner_plan = owner.plan if owner else "free"
    owner_has_credits = bool(owner and ((owner.monthly_credit_grant + owner.bonus_credits) > 0 or owner.plan == "unlimited"))

    return {
        "project": {
            "id": str(project.id),
            "name": project.name,
            "description": project.description,
            "source": project.source,
            "kind": project.kind,
            "created_at": project.created_at.isoformat(),
            "updated_at": project.updated_at.isoformat(),
            "role": role,
            "doc_version": project.doc_version,
            "owner_plan": owner_plan,
            "owner_has_credits": owner_has_credits,
        }
    }


@router.put("/projects/{project_id}")
async def update_project(
    project_id: str,
    body: UpdateProjectRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user["id"])
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if body.name is not None:
        project.name = body.name
    if body.description is not None:
        project.description = body.description
    await db.commit()

    return {"project": {"id": str(project.id), "name": project.name}}


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.user_id == user["id"])
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Delete S3 files
    await asyncio.to_thread(delete_project_files, user["id"], project_id)
    # Locally nobody else clears away the sandbox a paper's Python runs made.
    if settings.code_mode and (project.source == "code" or settings.local_mode):
        if project.source == "code":
            # Files on the user's own computer are theirs; only the link goes.
            await computers.unlink(project, keep_files=False)
        # Otherwise its container keeps running with nothing left to open it.
        with contextlib.suppress(httpx.HTTPError):
            await orchestrator.delete_sandbox(
                sandbox_id_for(str(project.user_id), project_id), delete_workspace=True
            )

    # Delete from DB (cascades to chat messages)
    await db.delete(project)
    await db.commit()

    return {"deleted": project_id}
