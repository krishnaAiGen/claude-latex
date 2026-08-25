"""Keep `projects.updated_at` honest so "most recent first" actually means it.

The dashboard has always ordered by `Project.updated_at DESC` (see
app/routers/projects.py and review.py) — but almost nothing was writing that
column. Real work landed on OTHER tables:

  * editing a document      → document_drafts.updated_at / collab_documents
  * research conversation   → research_conversations.updated_at
  * running a review        → a new reviews row

`Project.updated_at` only moved on rename or push-to-main, and push-to-main is
disabled (settings.source_control_enabled = False). So a project you edited all
week sorted as if untouched since the day you created it, and you had to scroll
to find it. This module is the missing write.

Throttled on purpose: autosave fires every few seconds while someone types, and
an UPDATE per autosave is pure waste. Bumping at most once every
`MIN_TOUCH_INTERVAL` keeps ordering correct (the resolution that matters is
"which project did I work on last", not "which second") while collapsing a
typing session into a single row write. The throttle is enforced in the WHERE
clause, so the no-op case matches zero rows and costs one indexed lookup.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research import ResearchConversation
from app.models.user import Project

logger = logging.getLogger(__name__)

# How stale `updated_at` must be before another edit re-stamps it.
MIN_TOUCH_INTERVAL = timedelta(minutes=5)


async def touch_project(
    db: AsyncSession,
    project_id: str,
    *,
    commit: bool = False,
    force: bool = False,
) -> None:
    """Mark a project as worked-on now. Never raises — activity tracking must
    not be able to fail a save, a compile, or a review.

    `force=True` skips the throttle (use for discrete events like starting a
    review, where there's no repetition to collapse). `commit=False` leaves the
    transaction to the caller.
    """
    now = datetime.now(timezone.utc)
    try:
        stmt = (
            update(Project)
            .where(Project.id == project_id)
            .values(updated_at=now)
        )
        if not force:
            stmt = stmt.where(Project.updated_at < now - MIN_TOUCH_INTERVAL)
        await db.execute(stmt)
        if commit:
            await db.commit()
    except Exception as e:
        # A failed touch means one project sorts slightly stale. That is never
        # worth propagating into the caller's request.
        logger.warning("touch_project failed for %s: %r", project_id, e)
        if commit:
            try:
                await db.rollback()
            except Exception:
                pass


async def touch_project_by_conversation(
    db: AsyncSession,
    conversation_id: str,
    *,
    commit: bool = False,
) -> None:
    """Same, for research: the caller knows the conversation, not the project.
    Resolved in one round trip rather than making callers fetch the parent."""
    try:
        project_id = await db.scalar(
            select(ResearchConversation.project_id).where(
                ResearchConversation.id == conversation_id
            )
        )
        if project_id is None:
            return
        await touch_project(db, str(project_id), commit=commit)
    except Exception as e:
        logger.warning("touch_project_by_conversation failed for %s: %r", conversation_id, e)
