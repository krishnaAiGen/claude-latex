"""Account-wide PDF attach cap, shared by every path that can attach a PDF.

Each plan has a LIFETIME total of papers with a stored PDF (free 10 / plus 50 /
pro+unlimited unlimited), counted across all the owner's projects — the collection
is owner-scoped and editors share it, so the cap belongs to the owner.

This lives in its own module rather than in `routers/research` because the research
agent now fetches PDFs on demand too (a selected paper with no stored PDF is worth
one fetch attempt rather than an abstract-only answer). Two callers counting the
same rows two ways is how a quota quietly stops being a quota.

The router wants an exception; the agent wants a boolean it can degrade on. So this
returns the facts and lets each caller decide.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research import ResearchPaper
from app.models.user import Project, User
from app.services import entitlements


async def pdf_slot_available(
    db: AsyncSession, project_id: str
) -> tuple[bool, str, int | None]:
    """Whether ONE more paper may store a PDF for this project's owner.

    Returns ``(allowed, owner_plan, limit)``; `limit` is None for unlimited plans.

    Call only for a genuinely NEW attach (``paper.has_pdf`` is False) — re-fetching
    or overwriting an existing PDF neither consumes a slot nor should be blocked at
    the cap.
    """
    project = await db.get(Project, project_id)
    owner = await db.get(User, project.user_id) if project else None
    owner_plan = owner.plan if owner else "free"
    limit = entitlements.limits_for(owner_plan).pdf_limit
    if limit is None:
        return True, owner_plan, None

    owner_project_ids = select(Project.id).where(Project.user_id == project.user_id)
    count = int(
        (
            await db.execute(
                select(func.count())
                .select_from(ResearchPaper)
                .where(ResearchPaper.project_id.in_(owner_project_ids))
                .where(ResearchPaper.has_pdf.is_(True))
            )
        ).scalar()
        or 0
    )
    return count < limit, owner_plan, limit
