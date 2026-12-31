"""Research conversations — the chat threads inside a research project.

Central rules live here so callers cannot drift:

* **Every** path that creates a `ResearchPaper` must call `link_papers`, or the paper
  is invisible in every chat (the library is conversation-scoped) while still counting
  against the account-wide PDF cap.
* The "default conversation" is a project's OLDEST row. The legacy single-thread chat
  endpoints, the lazy S3 blob seed, and the delete re-link rule all resolve to it.
* Deleting a chat must not silently destroy work — see `unlink_and_gc`.

Imports models + app.db only, never routers, so both the routers and the agent can
use it without a cycle.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, func, delete, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.research import (
    ResearchConversation,
    ResearchConversationPaper,
    ResearchPaper,
)

logger = logging.getLogger("research_conversations")

DEFAULT_TITLE = "New chat"
MAX_TITLE_LEN = 80


class ConversationNotFound(Exception):
    """Raised when a conversation id does not belong to the given project. Routers
    translate this to a 404 — never leak whether the id exists in another project."""


# ─── Lookup / creation ────────────────────────────────────────────────────────


async def get_default(db: AsyncSession, project_id: str) -> ResearchConversation | None:
    """The project's oldest conversation, or None when it has none."""
    result = await db.execute(
        select(ResearchConversation)
        .where(ResearchConversation.project_id == project_id)
        .order_by(ResearchConversation.created_at.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_or_create_default(
    db: AsyncSession, project_id: str, *, created_by: str | None = None
) -> ResearchConversation:
    """The project's oldest conversation, creating one if it somehow has none.

    Self-heals a project created after migration 038 (whose backfill only covered
    projects existing at that time) and any project whose last chat was deleted.
    Commits, because callers treat the returned row as durable.
    """
    existing = await get_default(db, project_id)
    if existing is not None:
        return existing
    conv = ResearchConversation(
        project_id=project_id,
        title="Research chat",
        # A project's first chat is its only chat; a generated title adds nothing.
        title_generated=True,
        created_by=created_by,
        last_message_at=datetime.now(timezone.utc),
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


async def resolve_conversation(
    db: AsyncSession,
    project_id: str,
    conversation_id: str | None,
    *,
    created_by: str | None = None,
) -> ResearchConversation:
    """Validate a client-supplied conversation id against the project.

    `None` resolves to the default conversation, which is what keeps the pre-feature
    clients and the legacy chat-history routes working. A mismatched id raises
    ConversationNotFound rather than silently falling back — a wrong chat's papers
    would be worse than an error.
    """
    if not conversation_id:
        return await get_or_create_default(db, project_id, created_by=created_by)
    try:
        cid = uuid.UUID(str(conversation_id))
    except (ValueError, AttributeError, TypeError):
        raise ConversationNotFound(conversation_id)
    result = await db.execute(
        select(ResearchConversation).where(
            ResearchConversation.id == cid,
            ResearchConversation.project_id == project_id,
        )
    )
    conv = result.scalar_one_or_none()
    if conv is None:
        raise ConversationNotFound(conversation_id)
    return conv


async def create_conversation(
    db: AsyncSession,
    project_id: str,
    *,
    title: str | None = None,
    created_by: str | None = None,
) -> ResearchConversation:
    """Create an EMPTY conversation — no paper links. That emptiness is the feature:
    a new chat starts with a clean collection. Use `import_papers` to seed it."""
    conv = ResearchConversation(
        project_id=project_id,
        title=sanitize_title(title) if title else DEFAULT_TITLE,
        title_generated=bool(title),
        created_by=created_by,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


# ─── Paper links ──────────────────────────────────────────────────────────────


async def link_papers(
    db: AsyncSession,
    conversation_id: str,
    paper_ids: list[str] | list[uuid.UUID],
    *,
    added_by: str = "ai",
    commit: bool = True,
) -> int:
    """Make papers visible in a conversation. Idempotent.

    `added_by` describes the LINK: an "import" link must never become a prune
    candidate in the chat that imported it, even though the paper row itself may have
    been found by an agent search elsewhere.
    """
    ids = [str(p) for p in (paper_ids or []) if p]
    if not ids:
        return 0
    now = datetime.now(timezone.utc)
    rows = [
        {
            "conversation_id": str(conversation_id),
            "paper_id": pid,
            "added_by": added_by,
            "created_at": now,
        }
        for pid in dict.fromkeys(ids)  # de-dupe, preserve order
    ]
    stmt = pg_insert(ResearchConversationPaper).values(rows).on_conflict_do_nothing(
        index_elements=["conversation_id", "paper_id"]
    )
    result = await db.execute(stmt)
    if commit:
        await db.commit()
    return result.rowcount or 0


async def linked_paper_ids(db: AsyncSession, conversation_id: str) -> list[str]:
    result = await db.execute(
        select(ResearchConversationPaper.paper_id).where(
            ResearchConversationPaper.conversation_id == conversation_id
        )
    )
    return [str(r[0]) for r in result.all()]


async def import_papers(
    db: AsyncSession,
    target_conversation_id: str,
    *,
    project_id: str,
    source: str,
    source_conversation_id: str | None = None,
) -> tuple[int, int]:
    """Copy a paper SET into a conversation. Returns (linked, already_present).

    `source` is "project" (every paper in the project) or "conversation" (another
    chat's set). Selection is always constrained to `project_id`, so this can never
    pull papers across projects.
    """
    if source == "conversation":
        if not source_conversation_id:
            return (0, 0)
        # Constrain through research_papers so a hostile/stale conversation id from
        # another project cannot leak its papers in.
        stmt = (
            select(ResearchPaper.id)
            .join(ResearchConversationPaper, ResearchConversationPaper.paper_id == ResearchPaper.id)
            .where(
                ResearchConversationPaper.conversation_id == source_conversation_id,
                ResearchPaper.project_id == project_id,
            )
        )
    else:
        stmt = select(ResearchPaper.id).where(ResearchPaper.project_id == project_id)

    source_ids = [str(r[0]) for r in (await db.execute(stmt)).all()]
    if not source_ids:
        return (0, 0)
    existing = set(await linked_paper_ids(db, target_conversation_id))
    fresh = [pid for pid in source_ids if pid not in existing]
    linked = await link_papers(db, target_conversation_id, fresh, added_by="import")
    return (linked, len(source_ids) - len(fresh))


# ─── Deletion ─────────────────────────────────────────────────────────────────

# A paper the user invested in is never deleted as a side effect of deleting a chat.
# Same protection set prune_uncited_papers uses (research_agent.prune_uncited_papers):
# a manual add, a pin, notes, an attached PDF, or an indexed PDF all mean "keep".
# `has_pdf` matters most — _require_pdf_quota counts those rows account-wide, so a
# stranded PDF would keep consuming the user's cap while being invisible.
_PROTECTED = (
    "(rp.added_by = 'manual' OR rp.pinned OR rp.user_notes IS NOT NULL "
    "OR rp.has_pdf OR rp.sections_json IS NOT NULL)"
)


async def unlink_and_gc(
    db: AsyncSession,
    conversation_id: str,
    paper_ids: list[str] | None = None,
    *,
    fallback_conversation_id: str | None = None,
    commit: bool = True,
) -> tuple[int, int]:
    """Remove papers from a conversation and clean up what nothing else references.

    Returns (relinked, deleted). For each paper losing its last link:
      * protected (see `_PROTECTED`) → re-linked to `fallback_conversation_id` so it
        stays reachable in the UI instead of becoming an invisible row;
      * otherwise → the paper row is deleted (AI search residue with no PDF, no notes).
    Papers still linked to another conversation are only unlinked here.
    """
    from sqlalchemy import text as _text

    target_ids = [str(p) for p in (paper_ids or [])] or await linked_paper_ids(db, conversation_id)
    if not target_ids:
        return (0, 0)

    # Papers whose ONLY remaining link is this conversation.
    orphan_rows = (
        await db.execute(
            _text(
                """
                SELECT rp.id::text, """ + _PROTECTED + """ AS protected
                FROM research_papers rp
                JOIN research_conversation_papers link
                  ON link.paper_id = rp.id AND link.conversation_id = :cid
                WHERE rp.id = ANY(:ids)
                  AND NOT EXISTS (
                    SELECT 1 FROM research_conversation_papers other
                    WHERE other.paper_id = rp.id AND other.conversation_id <> :cid
                  )
                """
            ),
            {"cid": str(conversation_id), "ids": target_ids},
        )
    ).all()

    protected = [r[0] for r in orphan_rows if r[1]]
    disposable = [r[0] for r in orphan_rows if not r[1]]

    # Drop this conversation's links first so the re-link below is the paper's only one.
    await db.execute(
        delete(ResearchConversationPaper).where(
            ResearchConversationPaper.conversation_id == conversation_id,
            ResearchConversationPaper.paper_id.in_(target_ids),
        )
    )

    relinked = 0
    if protected and fallback_conversation_id:
        relinked = await link_papers(
            db, fallback_conversation_id, protected, added_by="manual", commit=False
        )

    deleted = 0
    if disposable:
        result = await db.execute(delete(ResearchPaper).where(ResearchPaper.id.in_(disposable)))
        deleted = result.rowcount or 0

    if commit:
        await db.commit()
    logger.info(
        "unlink_and_gc conv=%s targets=%d relinked=%d deleted=%d",
        str(conversation_id)[:8], len(target_ids), relinked, deleted,
    )
    return (relinked, deleted)


async def delete_conversation(
    db: AsyncSession, conversation: ResearchConversation
) -> tuple[str, int, int]:
    """Delete a conversation, preserving papers worth keeping.

    Returns (next_conversation_id, relinked, deleted). Always leaves the project with
    at least one conversation so the UI never has to render an empty tab strip.
    """
    project_id = str(conversation.project_id)
    cid = str(conversation.id)

    # A sibling to re-link protected orphans into. None → this is the last chat, so
    # create the replacement FIRST and hand the papers to it.
    sibling = (
        await db.execute(
            select(ResearchConversation)
            .where(
                ResearchConversation.project_id == project_id,
                ResearchConversation.id != conversation.id,
            )
            .order_by(ResearchConversation.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if sibling is None:
        sibling = ResearchConversation(
            project_id=project_id,
            title="Research chat",
            title_generated=True,
            created_by=conversation.created_by,
        )
        db.add(sibling)
        await db.commit()
        await db.refresh(sibling)

    relinked, deleted = await unlink_and_gc(
        db, cid, fallback_conversation_id=str(sibling.id), commit=False
    )
    await db.delete(conversation)  # cascades remaining links + its graph row
    await db.commit()
    return (str(sibling.id), relinked, deleted)


# ─── Metadata ─────────────────────────────────────────────────────────────────


def sanitize_title(raw: str | None) -> str:
    """Collapse whitespace, unwrap surrounding quotes, cap length. Never empty.

    Only strips quotes when they WRAP the whole title (models like to answer
    `"Data Poisoning"`); a plain `.strip('"')` would turn `Data "poisoning" attacks`
    into an unbalanced `Data "poisoning` when the quote landed on an end.
    """
    cleaned = re.sub(r"\s+", " ", (raw or "")).strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in "\"'":
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return DEFAULT_TITLE
    return cleaned[:MAX_TITLE_LEN].rstrip()


async def touch(
    db: AsyncSession,
    conversation_id: str,
    *,
    user_message_count: int | None = None,
    commit: bool = True,
) -> None:
    """Record activity. `user_message_count` is recomputed from the saved blob by the
    history PUT, so the stats endpoint can count turns without reading S3."""
    values: dict = {
        "updated_at": datetime.now(timezone.utc),
        "last_message_at": datetime.now(timezone.utc),
    }
    if user_message_count is not None:
        values["user_message_count"] = user_message_count
    await db.execute(
        update(ResearchConversation)
        .where(ResearchConversation.id == conversation_id)
        .values(**values)
    )
    # Roll the activity up to the parent project too, so a research project you
    # chatted in today outranks one you last opened months ago on the dashboard.
    from app.services.project_activity import touch_project_by_conversation
    await touch_project_by_conversation(db, conversation_id)
    if commit:
        await db.commit()


async def set_title(
    db: AsyncSession, conversation_id: str, title: str, *, commit: bool = True
) -> str:
    clean = sanitize_title(title)
    await db.execute(
        update(ResearchConversation)
        .where(ResearchConversation.id == conversation_id)
        .values(title=clean, title_generated=True, updated_at=datetime.now(timezone.utc))
    )
    if commit:
        await db.commit()
    return clean


async def paper_counts(db: AsyncSession, project_id: str) -> dict[str, int]:
    """conversation_id → linked paper count for a whole project, in one grouped
    query (the tab strip shows every count, so per-conversation queries would be N+1)."""
    result = await db.execute(
        select(
            ResearchConversationPaper.conversation_id,
            func.count(ResearchConversationPaper.paper_id),
        )
        .join(
            ResearchConversation,
            ResearchConversation.id == ResearchConversationPaper.conversation_id,
        )
        .where(ResearchConversation.project_id == project_id)
        .group_by(ResearchConversationPaper.conversation_id)
    )
    return {str(row[0]): int(row[1]) for row in result.all()}


# ─── LLM title ────────────────────────────────────────────────────────────────


def _fallback_title(user_message: str) -> str:
    words = re.sub(r"\s+", " ", (user_message or "")).strip().split()
    return sanitize_title(" ".join(words[:6])) if words else DEFAULT_TITLE


async def generate_conversation_title(
    user_message: str, answer_text: str = ""
) -> tuple[str, dict]:
    """Short label for a chat. Returns (title, {"input": n, "output": n}).

    Uses `settings.light_model` — the config's explicit cheap-calls tier, already used
    for graph cluster labels. NOT meta_model (Sonnet) and NOT the user's selected chat
    model: a title is internal plumbing and must not be user-priced.

    Never raises; falls back to the opening words of the question. The caller bills the
    returned usage.
    """
    usage = {"input": 0, "output": 0}
    prompt = (
        "Name this research chat with a 3-5 word title in Title Case. No quotes, no "
        "trailing period, no 'Chat about' preamble — just the topic.\n\n"
        f"Question:\n{(user_message or '')[:400]}\n\n"
        f"Start of the answer:\n{(answer_text or '')[:400]}\n\n"
        'Respond as JSON: {"title": "..."}'
    )
    try:
        from openai import AsyncOpenAI

        from app.services.openrouter_extras import openrouter_extra_body

        client = AsyncOpenAI(
            api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url
        )
        resp = await client.chat.completions.create(
            # 40 tokens leaves no room for chain-of-thought.
            extra_body=openrouter_extra_body(settings.light_model, reasoning=False) or None,
            model=settings.light_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
            max_tokens=40,
            response_format={"type": "json_object"},
        )
        if resp.usage:
            usage = {
                "input": resp.usage.prompt_tokens or 0,
                "output": resp.usage.completion_tokens or 0,
            }
        parsed = json.loads(resp.choices[0].message.content or "{}")
        title = sanitize_title(parsed.get("title"))
        if title == DEFAULT_TITLE:
            title = _fallback_title(user_message)
        return (title, usage)
    except Exception as e:
        logger.warning("title generation failed (%r) — using fallback", e)
        return (_fallback_title(user_message), usage)
