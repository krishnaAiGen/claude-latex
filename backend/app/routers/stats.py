"""Dashboard stats endpoint — aggregates per-user counts from DB and S3."""

import json
import re
import uuid as uuid_mod

from fastapi import APIRouter, Depends
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.user import Project, ChatMessage
from app.models.research import ResearchPaper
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

    # ── Research: conversations (user messages in S3 brainstorm threads) ─────
    # Research chat is NOT stored in the ChatMessage table — it lives in S3 as
    # research/{user}/{project}/chat_history.json (a shared owner+editor thread).
    # Count the user-role turns there, mirroring how writing counts user messages.
    research_convos = 0
    for pid in research_ids:
        data = _s3_read_json(f"research/{user_id_str}/{pid}/chat_history.json")
        if isinstance(data, dict):
            research_convos += sum(
                1 for m in data.get("messages", [])
                if isinstance(m, dict) and m.get("role") == "user"
            )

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

    # ── Research: notes (S3) ─────────────────────────────────────────────────
    notes_total = 0
    for pid in research_ids:
        data = _s3_read_json(f"research/{user_id_str}/{pid}/notes.json")
        if isinstance(data, dict):
            notes_total += len(data.get("notes", []))

    # ── Writing: word count (S3) ─────────────────────────────────────────────
    total_words = 0
    for pid in writing_ids:
        latex = _s3_read_text(f"users/{user_id_str}/projects/{pid}/main.tex")
        if latex:
            total_words += _count_words(latex)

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
