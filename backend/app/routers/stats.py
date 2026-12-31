"""Dashboard stats endpoint — aggregates per-user counts from DB and S3."""

import asyncio
import json
import re
import uuid as uuid_mod

from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.user import Project, ChatMessage
from app.models.research import ResearchPaper, ResearchConversation
from app.models.review import Review
from app.services.s3_store import get_s3
from app.config import settings

router = APIRouter()


def _count_words(latex: str) -> int:
    text = re.sub(r"%.*", "", latex)
    text = re.sub(r"\\[a-zA-Z]+\{[^}]*\}", " ", text)
    text = re.sub(r"\\[a-zA-Z]+", " ", text)
    text = re.sub(r"\$+.*?\$+", " ", text, flags=re.DOTALL)
    return len(text.split())


def _s3_read_text(key: str) -> str | None:
    s3 = get_s3()
    try:
        obj = s3.get_object(Bucket=settings.s3_bucket, Key=key)
        return obj["Body"].read().decode("utf-8")
    except Exception:
        return None


def _s3_read_json(key: str) -> dict | list | None:
    raw = _s3_read_text(key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _count_user_messages(key: str) -> int:
    data = _s3_read_json(key)
    if not isinstance(data, dict):
        return 0
    return sum(1 for m in data.get("messages", []) if isinstance(m, dict) and m.get("role") == "user")


def _count_notes(key: str) -> int:
    data = _s3_read_json(key)
    return len(data.get("notes", [])) if isinstance(data, dict) else 0


def _count_file_words(key: str) -> int:
    return _count_words(_s3_read_text(key) or "")


async def _sum_over(count, keys: list[str], slots: asyncio.Semaphore) -> int:
    """Total of `count(key)`, each read in a worker thread. These are blocking S3 calls,
    one per project: made on the event loop they froze the server for EVERY user, every
    live answer included, for as long as they took (23s+ seen)."""
    async def one(key: str) -> int:
        async with slots:
            return await asyncio.to_thread(count, key)

    return sum(await asyncio.gather(*(one(k) for k in keys)))


@router.get("/stats")
async def get_dashboard_stats(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    user_id_str: str = user["id"]
    user_uuid = uuid_mod.UUID(user_id_str)

    # ── Fetch project IDs by source ──────────────────────────────────────────
    proj_result = await db.execute(
        select(Project.id, Project.source).where(Project.user_id == user_uuid)
    )
    all_projects = proj_result.all()
    research_uuids = [r.id for r in all_projects if r.source == "research"]
    writing_uuids = [r.id for r in all_projects if r.source in ("writing", None, "")]
    research_ids = [str(uid) for uid in research_uuids]
    writing_ids = [str(uid) for uid in writing_uuids]

    # ── Research: papers ────────────────────────────────────────────────────
    papers = 0
    if research_uuids:
        result = await db.execute(
            select(func.count()).select_from(ResearchPaper).where(
                ResearchPaper.project_id.in_(research_uuids)
            )
        )
        papers = result.scalar() or 0

    # ── Research: conversations (user messages across the project's chats) ───
    # Research chat is NOT stored in the ChatMessage table — it lives in S3, one blob
    # per conversation. `research_conversations.user_message_count` is maintained by
    # the history PUT precisely so this stays a single query instead of one S3 GET per
    # project. Conversations that predate this feature and haven't been re-saved sit at
    # 0, so fall back to the legacy blob for those — and only those, so nothing is
    # double-counted.
    research_convos = 0
    legacy_ids: list[str] = []
    if research_uuids:
        rows = (
            await db.execute(
                select(ResearchConversation.project_id, ResearchConversation.user_message_count)
                .where(ResearchConversation.project_id.in_(research_uuids))
                .order_by(ResearchConversation.created_at.asc())
            )
        ).all()
        research_convos = sum(int(r[1] or 0) for r in rows)

        # Projects whose every conversation is still at 0 may have an unread legacy
        # thread. Keeps the caller-id key the old code used — switching to the owner
        # id here would silently change reported numbers.
        counted_by_project: dict[str, int] = {}
        for project_id_val, count in rows:
            key = str(project_id_val)
            counted_by_project[key] = counted_by_project.get(key, 0) + int(count or 0)
        legacy_ids = [pid for pid in research_ids if counted_by_project.get(pid, 0) == 0]

    # ── Writing: total conversations (all projects) ──────────────────────────
    result = await db.execute(
        select(func.count()).select_from(ChatMessage).where(
            ChatMessage.user_id == user_uuid,
            ChatMessage.role == "user",
        )
    )
    all_convos = result.scalar() or 0

    # ── Review: papers fully reviewed by agent ───────────────────────────────
    # Review.user_id is Mapped[str] so compare with string
    result = await db.execute(
        select(func.count()).select_from(Review).where(
            Review.user_id == user_id_str,
            Review.status == "done",
        )
    )
    reviewed = result.scalar() or 0

    # ── S3: legacy research threads, notes, word counts ──────────────────────
    await db.close()  # don't hold a pooled connection while S3 answers
    slots = asyncio.Semaphore(8)  # one user's dashboard must not take every worker thread
    legacy_convos, notes_total, total_words = await asyncio.gather(
        _sum_over(_count_user_messages, [f"research/{user_id_str}/{p}/chat_history.json" for p in legacy_ids], slots),
        _sum_over(_count_notes, [f"research/{user_id_str}/{p}/notes.json" for p in research_ids], slots),
        _sum_over(_count_file_words, [f"users/{user_id_str}/projects/{p}/main.tex" for p in writing_ids], slots),
    )
    research_convos += legacy_convos

    return {
        "research": {
            "papers": papers,
            "conversations": research_convos,
            "notes": notes_total,
        },
        "writing": {
            "words": total_words,
            "conversations": all_convos,
        },
        "review": {
            "reviewed": reviewed,
        },
    }
