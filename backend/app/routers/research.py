"""Research mode endpoints — paper collection CRUD + content storage."""

import asyncio
import json
import logging
import re
import socket
from urllib.parse import urlparse
from uuid import uuid4

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import select, func, or_, and_
from sqlalchemy.orm import undefer
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db, with_deadlock_retry
from app.middleware.auth import get_current_user
from app.models.research import (
    ResearchPaper,
    ResearchConversation,
    ResearchConversationPaper,
)
from app.models.user import Project, User
from app.services.collaboration import get_member_role
from app.services import entitlements
from app.services import research_conversations as convs
from app.services.s3_store import (
    get_s3,
    aget_object_bytes,
    aput_object_bytes,
    adelete_object,
)
from app.services.paper_search import search_semantic_scholar_ui
from app.services.openalex_pdf import (
    resolve_pdf_url,
    download_pdf,
    batch_pdf_urls_by_doi,
    is_openalex_content_url,
    _clean_doi,
)
from app.services.arxiv_pdf import resolve_arxiv_pdf, download_arxiv_pdf, is_arxiv_pdf_url
from app.services.geo import _is_non_public
from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter()


async def _resolve_research_owner_and_role(
    db: AsyncSession,
    project_id: str,
    user_id: str,
) -> tuple[str, str]:
    """Return (owner_id, effective_role) for a research-mode project.

    Used by chat history endpoints to (a) read/write against the OWNER's S3
    key so editors share a single brainstorm thread with the owner, and
    (b) gate viewers out of the chat entirely. Treats project-not-found as
    a viewer-fallback so the endpoint returns an empty list rather than 500.
    """
    project = await db.get(Project, project_id)
    if project is None:
        return user_id, "viewer"
    owner_id = str(project.user_id)
    if owner_id == user_id:
        return owner_id, "owner"
    role = await get_member_role(db, project_id, user_id) or "viewer"
    return owner_id, role


async def _require_research_editor(
    db: AsyncSession,
    project_id: str,
    user_id: str,
) -> None:
    """Reject viewers from mutating the research project (add/delete/edit
    papers, upload PDFs). Editors and owner are allowed. Raises 403 directly
    so callers can chain it before any DB writes."""
    _, role = await _resolve_research_owner_and_role(db, project_id, user_id)
    if role not in ("owner", "editor"):
        raise HTTPException(
            status_code=403,
            detail="Viewers can't modify the research collection. Ask the project owner for editor access.",
        )


async def _require_research_access(
    db: AsyncSession,
    project_id: str,
    user_id: str,
) -> None:
    """Gate the research collection to owner/editor for READING too — commenters
    and viewers can't see collections at all (papers, PDFs, content, notes, ask).
    Raises 403. Mirrors the frontend `canUseCollections` (owner/editor only)."""
    _, role = await _resolve_research_owner_and_role(db, project_id, user_id)
    if role not in ("owner", "editor"):
        raise HTTPException(
            status_code=403,
            detail="Only editors can view this project's research collection. Ask the project owner for editor access.",
        )


async def _require_pdf_quota(db: AsyncSession, project_id: str) -> None:
    """Reject a NEW PDF attach when the owner is at their plan's total PDF cap.

    PDF attach/fetch is available to every tier now (not Pro-only); instead each
    plan has a lifetime total cap (free 10 / plus 50 / pro+unlimited None). Counts
    has_pdf rows across ALL the owner's projects (account-wide), so the cap is on
    the owner — the collection is owner-scoped, so editors share it — mirroring how
    review.py gates its per-account monthly caps. Raises 403 at the cap.

    Call only on a genuinely new attach (paper.has_pdf is False) so overwriting or
    re-fetching an existing PDF neither consumes a slot nor is blocked at the cap.
    """
    project = await db.get(Project, project_id)
    owner = await db.get(User, project.user_id) if project else None
    owner_plan = owner.plan if owner else "free"
    limit = entitlements.limits_for(owner_plan).pdf_limit
    if limit is None:
        return  # unlimited (pro / unlimited)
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
    if count >= limit:
        raise HTTPException(
            status_code=403,
            detail=(
                f"You've reached your {limit}-PDF limit on the {owner_plan} plan. "
                "Upgrade for more."
            ),
        )


# ─── PDF resolution / download (OpenAlex → arXiv fallback) ───────────────────

async def _resolve_pdf(doi: str | None, title: str | None) -> str | None:
    """Resolve a downloadable PDF URL: OpenAlex first (cached copy, reliable), then
    an arXiv title search as a fallback. Returns None when neither has one."""
    url = await resolve_pdf_url(doi, title)
    if url:
        return url
    return await resolve_arxiv_pdf(title)


async def _download_pdf(url: str) -> bytes | None:
    """Download a PDF, dispatching on the URL: OpenAlex content (keyed) vs a plain
    GET for arXiv / other direct links."""
    if is_openalex_content_url(url):
        return await download_pdf(url)
    return await download_arxiv_pdf(url)


def _normalize_pdf_url(url: str) -> str:
    """Small nicety: turn an arXiv abstract URL into its direct PDF URL."""
    u = (url or "").strip()
    m = re.match(r"https?://arxiv\.org/abs/(.+)$", u, re.IGNORECASE)
    return f"https://arxiv.org/pdf/{m.group(1)}" if m else u


async def _url_is_safe(url: str) -> bool:
    """SSRF guard for user-supplied PDF URLs: http(s) only, and EVERY resolved IP
    must be public — blocks localhost / private / link-local / reserved targets."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo, parsed.hostname, port, 0, socket.SOCK_STREAM
        )
    except Exception:
        return False
    ips = {info[4][0] for info in infos}
    return bool(ips) and all(not _is_non_public(ip) for ip in ips)


# ─── Paper Collection ────────────────────────────────────────────────────────

@router.get("/projects/{project_id}/research/papers")
async def list_papers(
    project_id: str,
    q: str = Query(default="", description="Search within titles/abstracts"),
    # Per-request cap raised to 1000 so small/medium libraries fetch in one
    # round-trip. Frontend uses fetchAllResearchPapers which loops with offset
    # until `received.length >= total` — so the real "all papers" guarantee
    # comes from the client loop, not from a single huge response.
    limit: int = Query(default=500, le=1000),
    offset: int = Query(default=0, ge=0),
    conversation_id: str | None = Query(
        default=None,
        description="Restrict to one chat's papers. Omit for the whole project.",
    ),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_research_access(db, project_id, user["id"])

    # conversation_id is OPTIONAL and omitting it must stay byte-identical to the
    # pre-conversations behaviour: writing mode calls this with a DIFFERENT project's
    # id for the /research/<slug> autocomplete (ChatInput.tsx) and with its own
    # project id for the Paper Index panel — neither has a conversation.
    conv = None
    if conversation_id:
        try:
            conv = await convs.resolve_conversation(db, project_id, conversation_id)
        except convs.ConversationNotFound:
            raise HTTPException(status_code=404, detail="Conversation not found")

    query = select(ResearchPaper).where(ResearchPaper.project_id == project_id)
    count_q = select(func.count()).select_from(ResearchPaper).where(ResearchPaper.project_id == project_id)
    if conv is not None:
        link = select(ResearchConversationPaper.paper_id).where(
            ResearchConversationPaper.conversation_id == conv.id
        )
        query = query.where(ResearchPaper.id.in_(link))
        count_q = count_q.where(ResearchPaper.id.in_(link))

    if q:
        pattern = f"%{q}%"
        query = query.where(
            ResearchPaper.title.ilike(pattern) | ResearchPaper.abstract.ilike(pattern)
        )
    query = query.order_by(ResearchPaper.created_at.desc()).offset(offset).limit(limit)

    result = await db.execute(query)
    papers = result.scalars().all()

    total = (await db.execute(count_q)).scalar() or 0

    return {
        "papers": [
            {
                "id": str(p.id),
                "title": p.title,
                "authors": p.authors,
                "year": p.year,
                "venue": p.venue,
                "abstract": p.abstract,
                "abstract_source": p.abstract_source,
                "link": p.link,
                "pdf_url": p.pdf_url,
                "doi": p.doi,
                "citations": p.citations,
                "source": p.source,
                "tags": p.tags or [],
                "pinned": p.pinned,
                "has_pdf": p.has_pdf,
                # Flag only — the text itself is fetched per-paper by Read Mode
                # (see /papers/{id}/full-text); shipping it in a list of 100 rows
                # would be megabytes.
                "has_full_text": bool(p.full_text_source),
                "sections_json": p.sections_json,
                "doi": p.doi,
                "paper_type": p.paper_type,
                "core_rank": p.core_rank,
                "score": p.score,
                "sjr": p.sjr,
                "h_index": p.h_index,
                "sjr_quartile": p.sjr_quartile,
                "publisher": p.publisher,
                "user_notes": p.user_notes,
                "added_by": p.added_by,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in papers
        ],
        "total": total,
    }


class AddPaperRequest(BaseModel):
    title: str
    authors: str = ""
    year: int | None = None
    venue: str | None = None
    abstract: str | None = None
    abstract_source: str = "none"
    link: str | None = None
    pdf_url: str | None = None
    doi: str | None = None
    citations: int = 0
    # Which chat to make this paper visible in. Omitted → the project's default
    # conversation, so pre-conversations clients keep working.
    conversation_id: str | None = None


@router.post("/projects/{project_id}/research/papers")
async def add_paper(
    project_id: str,
    body: AddPaperRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_research_editor(db, project_id, user["id"])
    try:
        conv = await convs.resolve_conversation(
            db, project_id, body.conversation_id, created_by=user["id"]
        )
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    new_id = uuid4()

    # Hybrid availability: best-effort resolve (OpenAlex → arXiv) so the "Get PDF"
    # button appears immediately for newly saved papers. Never blocks the save —
    # failures just leave pdf_url null (the "Find PDFs" button can backfill later).
    # Available to every tier now (PDF attach is capped, not gated), so resolve
    # unconditionally.
    pdf_url = None
    try:
        pdf_url = await _resolve_pdf(body.doi, body.title)
    except Exception:
        pdf_url = None

    # Single upsert — collisions with a concurrent agent insert resolve via
    # ON CONFLICT instead of raising IntegrityError, and rare deadlocks (40P01)
    # are retried by with_deadlock_retry.
    async def _do_insert() -> int:
        stmt = (
            pg_insert(ResearchPaper)
            .values(
                id=new_id,
                project_id=project_id,
                title=body.title,
                authors=body.authors,
                year=body.year,
                venue=body.venue,
                abstract=body.abstract,
                abstract_source=body.abstract_source,
                link=body.link,
                pdf_url=pdf_url,
                doi=body.doi,
                citations=body.citations,
                added_by="manual",
            )
            .on_conflict_do_nothing(index_elements=["project_id", "title"])
        )
        res = await db.execute(stmt)
        await db.commit()
        return res.rowcount or 0

    inserted = await with_deadlock_retry(_do_insert)

    if inserted == 0:
        # The (project_id, title) row already exists — possibly in ANOTHER chat, or
        # created by a concurrent agent search. ON CONFLICT DO NOTHING gives no id
        # back, so look it up and link THAT row: the user asked for this paper in this
        # chat, and a bare "duplicate" would leave the chat without it.
        existing = (
            await db.execute(
                select(ResearchPaper.id).where(
                    ResearchPaper.project_id == project_id,
                    ResearchPaper.title == body.title,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            # Vanished between the insert and this read (deleted concurrently).
            return {"status": "duplicate", "message": "Paper already in collection"}
        linked = await convs.link_papers(db, str(conv.id), [str(existing)], added_by="manual")
        if linked:
            return {
                "status": "linked",
                "paper_id": str(existing),
                "message": "Added to this chat from your project library",
            }
        return {"status": "duplicate", "message": "Paper already in this chat"}

    await convs.link_papers(db, str(conv.id), [str(new_id)], added_by="manual")
    return {"status": "added", "paper_id": str(new_id)}


@router.get("/projects/{project_id}/research/search")
async def search_external_papers(
    project_id: str,
    q: str = Query(..., min_length=1, description="Keyword query for Semantic Scholar"),
    sort: str = Query("relevance", description="relevance | citations | recency | influential"),
    cursor: str | None = Query(None, description="Opaque pagination cursor from a prior response"),
    page_size: int = Query(10, ge=1, le=25),
    year_min: int | None = Query(None, ge=0),
    year_max: int | None = Query(None, ge=0),
    has_pdf: bool = Query(False),
    fields_of_study: str | None = Query(None, description="Comma-separated SS fields of study"),
    venue: str | None = Query(None, description="Journal/conference filter"),
    author: str | None = Query(None, description="Author name to bias results toward"),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Live Semantic Scholar search powering the manual 'Search' sub-tab.

    Returns rich result cards (tldr, fields of study, dates, influence, PDF) plus
    the corpus total and an opaque pagination cursor. Results are NOT persisted —
    the user picks which ones to keep via POST .../research/papers. Searches across
    all fields of study unless filtered. Gated to owner/editor like the rest of the
    collection, mirroring the frontend `canUseCollections`.
    """
    await _require_research_access(db, project_id, user["id"])
    if sort not in ("relevance", "citations", "recency", "influential"):
        sort = "relevance"
    return await search_semantic_scholar_ui(
        q,
        sort=sort,
        cursor=cursor,
        page_size=page_size,
        min_year=year_min,
        max_year=year_max,
        has_pdf=has_pdf,
        fields_of_study=fields_of_study,
        venue=venue,
        author=author,
    )


@router.delete("/projects/{project_id}/research/papers/{paper_id}")
async def delete_paper(
    project_id: str,
    paper_id: str,
    conversation_id: str | None = Query(
        default=None,
        description="Remove from this chat only; the paper survives if another chat uses it.",
    ),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_research_editor(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")

    if conversation_id:
        # Scoped delete: the user removed it from THIS chat. Unlink, and only drop the
        # row when no other chat references it and the user hasn't invested in it
        # (pin / notes / PDF) — see unlink_and_gc.
        try:
            conv = await convs.resolve_conversation(db, project_id, conversation_id)
        except convs.ConversationNotFound:
            raise HTTPException(status_code=404, detail="Conversation not found")
        default = await convs.get_default(db, project_id)
        fallback = str(default.id) if default and default.id != conv.id else None
        _relinked, deleted = await convs.unlink_and_gc(
            db, str(conv.id), [paper_id], fallback_conversation_id=fallback
        )
        return {"status": "deleted" if deleted else "removed_from_chat"}

    # Unscoped delete keeps the pre-conversations behaviour: drop the paper from the
    # whole project (links cascade).
    await db.delete(paper)
    await db.commit()
    return {"status": "deleted"}


class UpdatePaperRequest(BaseModel):
    user_notes: str | None = None
    pinned: bool | None = None


@router.patch("/projects/{project_id}/research/papers/{paper_id}")
async def update_paper(
    project_id: str,
    paper_id: str,
    body: UpdatePaperRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_research_editor(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if body.user_notes is not None:
        paper.user_notes = body.user_notes
    if body.pinned is not None:
        paper.pinned = body.pinned
    await db.commit()
    return {"status": "updated"}


# ─── PDF Upload ──────────────────────────────────────────────────────────────

def _pdf_key(paper_id: str) -> str:
    return f"research/pdfs/{paper_id}.pdf"


@router.post("/projects/{project_id}/research/papers/{paper_id}/pdf")
async def upload_paper_pdf(
    project_id: str,
    paper_id: str,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_research_editor(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not paper.has_pdf:
        await _require_pdf_quota(db, project_id)

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    if data[:5] != b"%PDF-":
        raise HTTPException(status_code=400, detail="That file isn't a PDF.")

    await aput_object_bytes(_pdf_key(paper_id), data, "application/pdf")

    paper.has_pdf = True
    await db.commit()
    return {"status": "uploaded", "has_pdf": True}


@router.post("/projects/{project_id}/research/papers/{paper_id}/pdf/fetch")
async def fetch_paper_pdf(
    project_id: str,
    paper_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch the paper's open-access PDF from OpenAlex and store it — the
    one-click alternative to a manual upload.

    Resolution order: the stored OpenAlex ``pdf_url`` (set at save time or by
    "Find PDFs"), else a live OpenAlex lookup by DOI/title (covers agent-indexed
    rows or legacy non-OpenAlex URLs). OpenAlex serves its own cached PDF, so the
    download is reliable; the file is validated as a real PDF and stored at the
    same S3 key the manual upload uses, so reading/highlighting/RAG all work
    identically.
    """
    await _require_research_editor(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if paper.has_pdf:
        return {"status": "exists", "has_pdf": True}
    await _require_pdf_quota(db, project_id)

    pdf_url = (paper.pdf_url or "").strip()
    if not (is_openalex_content_url(pdf_url) or is_arxiv_pdf_url(pdf_url)):
        # Empty, or a legacy (Semantic Scholar) link — resolve a reliable URL
        # (OpenAlex cached PDF, else arXiv by title).
        pdf_url = await _resolve_pdf(paper.doi, paper.title) or ""
    if not pdf_url:
        raise HTTPException(status_code=404, detail="No open-access PDF is available for this paper.")

    data = await _download_pdf(pdf_url)
    if not data:
        raise HTTPException(
            status_code=422,
            detail="Couldn't retrieve the PDF from its source. Please try again.",
        )

    await aput_object_bytes(_pdf_key(paper_id), data, "application/pdf")
    paper.has_pdf = True
    paper.pdf_url = pdf_url  # cache the resolved PDF URL (OpenAlex or arXiv)
    await db.commit()
    return {"status": "fetched", "has_pdf": True}


class FetchUrlRequest(BaseModel):
    url: str


@router.post("/projects/{project_id}/research/papers/{paper_id}/pdf/fetch-url")
async def fetch_paper_pdf_from_url(
    project_id: str,
    paper_id: str,
    body: FetchUrlRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch a PDF from a user-supplied URL and store it — the manual fallback when
    OpenAlex/arXiv don't have it (PDFs live across many sources). SSRF-guarded
    (scheme + resolved-IP allowlist + no redirects) and editor-gated. Stored at the
    same S3 key as every other path, so Read/highlight/RAG work identically.
    """
    await _require_research_editor(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not paper.has_pdf:
        await _require_pdf_quota(db, project_id)

    url = _normalize_pdf_url(body.url)
    if not url:
        raise HTTPException(status_code=400, detail="No URL provided.")
    if not await _url_is_safe(url):
        raise HTTPException(status_code=400, detail="That URL isn't allowed.")

    # No redirect-following: a public URL must not be used to bounce to an internal
    # host after the SSRF host check.
    data = await download_arxiv_pdf(url, follow_redirects=False)
    if not data:
        raise HTTPException(status_code=422, detail="Failed to fetch a PDF from that URL.")

    await aput_object_bytes(_pdf_key(paper_id), data, "application/pdf")
    paper.has_pdf = True
    paper.pdf_url = url
    await db.commit()
    return {"status": "fetched", "has_pdf": True}


@router.post("/projects/{project_id}/research/papers/refresh-availability")
async def refresh_pdf_availability(
    project_id: str,
    include_title_fallback: bool = Query(True),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Populate ``pdf_url`` (an OpenAlex content URL) for the project's papers via
    an OpenAlex availability lookup, so the UI shows a "Get PDF" button only where
    a downloadable PDF actually exists.

    Checks papers without a stored PDF whose ``pdf_url`` isn't already an OpenAlex
    URL (so legacy Semantic Scholar links get re-resolved). DOI papers go through
    one free batch call; the remaining no-DOI papers fall back to a title search,
    bounded per request to keep the call count modest.
    """
    # Availability discovery only — populates pdf_url so "Get PDF" appears where a
    # downloadable PDF exists. Doesn't attach a PDF, so it's not quota-gated.
    await _require_research_editor(db, project_id, user["id"])

    rows = (
        await db.execute(
            select(ResearchPaper).where(
                ResearchPaper.project_id == project_id,
                ResearchPaper.has_pdf.is_(False),
                or_(
                    ResearchPaper.pdf_url.is_(None),
                    # Re-resolve legacy (Semantic Scholar) links, but leave already-
                    # resolved OpenAlex content URLs and arXiv PDF URLs alone.
                    and_(
                        ResearchPaper.pdf_url.notlike("https://content.openalex.org/%"),
                        ResearchPaper.pdf_url.notlike("%arxiv.org/pdf/%"),
                    ),
                ),
            )
        )
    ).scalars().all()

    # DOI papers → one free OpenAlex batch call.
    doi_to_papers: dict[str, list[ResearchPaper]] = {}
    for p in rows:
        c = _clean_doi(p.doi)
        if c:
            doi_to_papers.setdefault(c, []).append(p)

    updated = 0
    if doi_to_papers:
        resolved = await batch_pdf_urls_by_doi(list(doi_to_papers.keys()))
        for c, url in resolved.items():
            if not url:
                continue
            for p in doi_to_papers.get(c, []):
                p.pdf_url = url
                updated += 1

    # Title fallback (OpenAlex-by-title, then arXiv) for every paper still without a
    # PDF URL — no-DOI papers AND DOI papers OpenAlex has no cached PDF for. Slower +
    # fuzzier than the DOI batch (arXiv is 3s/req), so it's opt-out: the auto-resolve
    # on indexing skips it (fast, DOI-only); the manual "Find PDFs" button includes it.
    _TITLE_CAP = 20
    unresolved = [p for p in rows if not p.pdf_url and p.title]
    title_batch = unresolved[:_TITLE_CAP] if include_title_fallback else []
    for p in title_batch:
        url = await _resolve_pdf(None, p.title)
        if url:
            p.pdf_url = url
            updated += 1
    if include_title_fallback and len(unresolved) > _TITLE_CAP:
        logger.info(
            "[refresh-availability] project %s: title fallback capped at %d, %d skipped",
            project_id, _TITLE_CAP, len(unresolved) - _TITLE_CAP,
        )

    if updated:
        await db.commit()

    return {
        "checked": len(rows),
        "resolvable": sum(len(v) for v in doi_to_papers.values()) + len(title_batch),
        "updated": updated,
    }


@router.get("/projects/{project_id}/research/papers/{paper_id}/pdf")
async def stream_paper_pdf(
    project_id: str,
    paper_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from fastapi.responses import StreamingResponse

    await _require_research_access(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not paper.has_pdf:
        raise HTTPException(status_code=404, detail="No PDF uploaded for this paper")

    s3 = get_s3()
    # Open the S3 stream off the loop; the chunked body.read() below runs inside
    # a sync generator that Starlette already iterates in a threadpool.
    obj = await asyncio.to_thread(s3.get_object, Bucket=settings.s3_bucket, Key=_pdf_key(paper_id))
    body = obj["Body"]

    def _iter():
        while chunk := body.read(65536):
            yield chunk

    return StreamingResponse(
        _iter(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{paper_id}.pdf"'},
    )


@router.get("/projects/{project_id}/research/papers/{paper_id}/full-text")
async def get_paper_full_text(
    project_id: str,
    paper_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Readable body for a source with no PDF — today, a scraped patent.

    Served on its own instead of in the papers list: it's tens of KB per row and
    only the one paper open in Read Mode needs it. `full_text` is a deferred
    column, so it isn't loaded by any other query either.
    """
    await _require_research_access(db, project_id, user["id"])
    # undefer: full_text is a deferred column, and a lazy load inside async
    # SQLAlchemy raises MissingGreenlet rather than fetching it.
    paper = (await db.execute(
        select(ResearchPaper)
        .options(undefer(ResearchPaper.full_text))
        .where(ResearchPaper.id == paper_id)
    )).scalar_one_or_none()
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not paper.full_text:
        raise HTTPException(status_code=404, detail="No stored text for this paper")

    return {
        "id": str(paper.id),
        "title": paper.title,
        "full_text": paper.full_text,
        "source": paper.full_text_source,
    }


# Approximate the frontend HL_COLORS pastels as PDF stroke colors (0..1 floats).
_HL_RGB = {
    "hl-y": (1.0, 0.91, 0.40),
    "hl-p": (1.0, 0.74, 0.80),
    "hl-b": (0.66, 0.83, 1.0),
    "hl-g": (0.72, 0.93, 0.72),
}


def _render_highlighted_pdf(pdf_bytes: bytes, highlights: list[dict]) -> bytes:
    """Bake text highlights into a PDF as native highlight annotations.

    Each highlight's ``quote`` is located on its (1-indexed) page via PyMuPDF
    text search; matches that can't be found are skipped — the same limitation
    the browser overlay has. CPU-bound; call via ``asyncio.to_thread``.
    """
    import pymupdf

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        for hl in highlights:
            try:
                pno = int(hl.get("page", 0)) - 1
            except (TypeError, ValueError):
                continue
            quote = (hl.get("quote") or "").strip()
            if pno < 0 or pno >= doc.page_count or not quote:
                continue
            page = doc[pno]
            quads = page.search_for(quote, quads=True)
            if not quads:
                continue
            annot = page.add_highlight_annot(quads)
            annot.set_colors(stroke=_HL_RGB.get(hl.get("color"), _HL_RGB["hl-y"]))
            annot.update()
        return doc.tobytes()
    finally:
        doc.close()


@router.get("/projects/{project_id}/research/papers/{paper_id}/pdf/highlighted")
async def download_highlighted_pdf(
    project_id: str,
    paper_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the paper's PDF with the project's saved highlights baked in.

    Read-only, but gated to owner/editor — viewing the collection is editor+ only.
    """
    from fastapi.responses import Response

    await _require_research_access(db, project_id, user["id"])
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not paper.has_pdf:
        raise HTTPException(status_code=404, detail="No PDF uploaded for this paper")

    pdf_bytes = await aget_object_bytes(_pdf_key(paper_id))

    # Load the project's shared highlights from the owner's notes.json.
    owner_id, _ = await _resolve_research_owner_and_role(db, project_id, user["id"])
    highlights: list[dict] = []
    try:
        notes_data = json.loads((await aget_object_bytes(_notes_key(owner_id, project_id))).decode("utf-8"))
        highlights = [
            h for h in notes_data.get("highlights", [])
            if h.get("paper_id") == paper_id and int(h.get("page", 0) or 0) > 0
        ]
    except Exception:
        highlights = []

    if highlights:
        pdf_bytes = await asyncio.to_thread(_render_highlighted_pdf, pdf_bytes, highlights)

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{paper_id}.pdf"'},
    )


# ─── Editor Content (S3) ────────────────────────────────────────────────────

def _content_key(user_id: str, project_id: str) -> str:
    return f"research/{user_id}/{project_id}/content.json"


@router.get("/projects/{project_id}/research/content")
async def get_content(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Read the project's shared TipTap content.

    Stored under the owner's S3 prefix; editors and viewers both read from
    the same key so a research project has one canonical document. Without
    this, an invited editor would open the project and see an empty editor
    (their per-user key would be empty).
    """
    await _require_research_access(db, project_id, user["id"])
    owner_id, _ = await _resolve_research_owner_and_role(db, project_id, user["id"])
    key = _content_key(owner_id, project_id)
    try:
        content = (await aget_object_bytes(key)).decode("utf-8")
        return {"content": json.loads(content)}
    except Exception:
        return {"content": None}


class SaveContentRequest(BaseModel):
    content: dict  # TipTap JSON content


@router.put("/projects/{project_id}/research/content")
async def save_content(
    project_id: str,
    body: SaveContentRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save to the project's shared TipTap content. Owner + editors only.
    Viewers are read-only — they see the doc but can't mutate it."""
    owner_id, role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    if role not in ("owner", "editor"):
        raise HTTPException(status_code=403, detail="Viewers can't edit research content.")
    key = _content_key(owner_id, project_id)
    await aput_object_bytes(key, json.dumps(body.content).encode("utf-8"), "application/json")
    return {"status": "saved"}


# ─── Research Conversations (chat threads) ──────────────────────────────────


def _conversation_payload(conv: ResearchConversation, paper_count: int, is_default: bool) -> dict:
    return {
        "id": str(conv.id),
        "title": conv.title,
        "title_generated": conv.title_generated,
        "paper_count": paper_count,
        "user_message_count": conv.user_message_count,
        "is_default": is_default,
        "last_message_at": conv.last_message_at.isoformat() if conv.last_message_at else None,
        "created_at": conv.created_at.isoformat() if conv.created_at else None,
    }


@router.get("/projects/{project_id}/research/conversations")
async def list_conversations(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every chat in this project, oldest first (tab order).

    Self-heals a project with no conversations — projects created after migration
    038, or one whose last chat was deleted — so the UI never has to render an empty
    tab strip.
    """
    await _require_research_access(db, project_id, user["id"])
    result = await db.execute(
        select(ResearchConversation)
        .where(ResearchConversation.project_id == project_id)
        .order_by(ResearchConversation.created_at.asc())
    )
    rows = list(result.scalars().all())
    if not rows:
        rows = [await convs.get_or_create_default(db, project_id, created_by=user["id"])]

    counts = await convs.paper_counts(db, project_id)
    default_id = rows[0].id
    return {
        "conversations": [
            _conversation_payload(c, counts.get(str(c.id), 0), c.id == default_id) for c in rows
        ]
    }


class SeedSpec(BaseModel):
    """What to bring into a chat. The two are INDEPENDENT — papers, messages, or both.

    `papers_source`  : "project" (whole library) | "conversation" (one chat's set) | None
    `messages_from`  : copy that chat's transcript so the new chat opens mid-discussion
    """
    papers_source: str | None = None
    papers_conversation_id: str | None = None
    messages_from: str | None = None


async def _seed_conversation(
    db: AsyncSession,
    project_id: str,
    owner_id: str,
    target_id: str,
    seed: SeedSpec,
) -> dict:
    """Apply a SeedSpec to a conversation. Returns {papers_linked, messages_copied}.

    Papers are LINKED (shared rows, see research_conversation_papers) while messages
    are COPIED — a transcript is a point-in-time snapshot, so the two chats diverge
    from here rather than staying in sync.
    """
    papers_linked = 0
    if seed.papers_source in ("project", "conversation"):
        if seed.papers_source == "conversation":
            # Validate the source belongs to this project so a stale id can't pull
            # papers across projects.
            await convs.resolve_conversation(db, project_id, seed.papers_conversation_id)
        papers_linked, _skipped = await convs.import_papers(
            db,
            target_id,
            project_id=project_id,
            source=seed.papers_source,
            source_conversation_id=seed.papers_conversation_id,
        )

    messages_copied = 0
    if seed.messages_from:
        source = await convs.resolve_conversation(db, project_id, seed.messages_from)
        default = await convs.get_default(db, project_id)
        messages = await _load_chat_history(
            owner_id, project_id, str(source.id), bool(default and default.id == source.id)
        )
        if messages:
            await aput_object_bytes(
                _conv_chat_history_key(owner_id, project_id, target_id),
                json.dumps({"messages": messages}).encode("utf-8"),
                "application/json",
            )
            messages_copied = len(messages)
            await convs.touch(
                db,
                target_id,
                user_message_count=sum(
                    1 for m in messages if (m or {}).get("role") == "user"
                ),
            )
    return {"papers_linked": papers_linked, "messages_copied": messages_copied}


class CreateConversationRequest(BaseModel):
    title: str | None = None
    # Optional seed applied in the SAME round-trip, so "New chat + bring things in" is
    # one request and the chat only exists once the user has confirmed.
    seed: SeedSpec | None = None


@router.post("/projects/{project_id}/research/conversations")
async def create_conversation(
    project_id: str,
    body: CreateConversationRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a chat, optionally seeded with papers and/or another chat's transcript.

    Empty by default — that's the feature. The seed is applied here rather than in a
    follow-up call so the chat is only created once the user has confirmed what they
    want; cancelling the dialog leaves nothing behind.
    """
    await _require_research_editor(db, project_id, user["id"])
    owner_id, _role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    conv = await convs.create_conversation(
        db, project_id, title=body.title, created_by=user["id"]
    )
    seeded = {"papers_linked": 0, "messages_copied": 0}
    if body.seed:
        try:
            seeded = await _seed_conversation(
                db, project_id, owner_id, str(conv.id), body.seed
            )
        except convs.ConversationNotFound:
            raise HTTPException(status_code=404, detail="Source chat not found")
    return {
        "conversation": _conversation_payload(conv, seeded["papers_linked"], False),
        **seeded,
    }


class RenameConversationRequest(BaseModel):
    title: str


@router.patch("/projects/{project_id}/research/conversations/{conversation_id}")
async def rename_conversation(
    project_id: str,
    conversation_id: str,
    body: RenameConversationRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_research_editor(db, project_id, user["id"])
    if not (body.title or "").strip():
        raise HTTPException(status_code=400, detail="Title can't be empty.")
    try:
        conv = await convs.resolve_conversation(db, project_id, conversation_id)
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    title = await convs.set_title(db, str(conv.id), body.title)
    return {"status": "renamed", "title": title}


@router.delete("/projects/{project_id}/research/conversations/{conversation_id}")
async def delete_conversation(
    project_id: str,
    conversation_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a chat, keeping papers worth keeping.

    Papers linked only to this chat are dropped UNLESS the user invested in them
    (manual add / pin / notes / PDF), in which case they move to the project's default
    chat — a stranded PDF would keep consuming the account-wide PDF cap while being
    invisible. Always leaves the project with at least one chat.
    """
    await _require_research_editor(db, project_id, user["id"])
    try:
        conv = await convs.resolve_conversation(db, project_id, conversation_id)
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")

    owner_id, _role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    next_id, relinked, deleted = await convs.delete_conversation(db, conv)

    # Drop the transcript. Best-effort: a stale blob is harmless (its conversation id
    # is gone), and failing the request after the DB commit would be worse.
    try:
        await adelete_object(_conv_chat_history_key(owner_id, project_id, str(conv.id)))
    except Exception as e:
        logger.warning("could not delete chat blob for conversation %s: %r", conversation_id, e)

    return {
        "status": "deleted",
        "next_conversation_id": next_id,
        "papers_deleted": deleted,
        "papers_relinked": relinked,
    }


@router.post("/projects/{project_id}/research/conversations/{conversation_id}/import")
async def import_conversation_papers(
    project_id: str,
    conversation_id: str,
    body: SeedSpec,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bring papers and/or another chat's transcript into an EXISTING chat.

    Same SeedSpec the create endpoint takes, so the dialog has one shape for both
    "new chat, seeded" and "add to this chat".
    """
    await _require_research_editor(db, project_id, user["id"])
    if body.papers_source not in ("project", "conversation", None):
        raise HTTPException(status_code=400, detail="papers_source must be 'project' or 'conversation'")
    owner_id, _role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    try:
        conv = await convs.resolve_conversation(db, project_id, conversation_id)
        seeded = await _seed_conversation(db, project_id, owner_id, str(conv.id), body)
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"status": "imported", **seeded}


# ─── Research Chat History (S3) ─────────────────────────────────────────────

def _chat_history_key(user_id: str, project_id: str) -> str:
    """LEGACY single-thread key. Still READ as a fallback for a project's oldest
    conversation (see `_load_chat_history`) so pre-conversations transcripts survive;
    never written again, and never deleted, so a rollback still finds it."""
    return f"research/{user_id}/{project_id}/chat_history.json"


def _conv_chat_history_key(user_id: str, project_id: str, conversation_id: str) -> str:
    return f"research/{user_id}/{project_id}/conversations/{conversation_id}/chat_history.json"


async def _load_chat_history(owner_id: str, project_id: str, conversation_id: str, is_default: bool) -> list[dict]:
    """Read a conversation's messages, lazily seeding the default chat from the
    legacy blob. No S3 work happened during the migration, so the first read after
    deploy is what surfaces a project's existing transcript."""
    try:
        data = json.loads(
            (await aget_object_bytes(_conv_chat_history_key(owner_id, project_id, conversation_id))).decode("utf-8")
        )
        return data.get("messages", [])
    except Exception:
        pass
    if not is_default:
        return []
    try:
        data = json.loads((await aget_object_bytes(_chat_history_key(owner_id, project_id))).decode("utf-8"))
        return data.get("messages", [])
    except Exception:
        return []


@router.get("/projects/{project_id}/research/chat/history")
async def get_chat_history(
    project_id: str,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return one chat thread. `conversation_id` omitted → the project's default chat,
    which keeps the pre-conversations client working unchanged.

    Research mode treats the chat as a communal log among owner + editors
    (different from writing/review chat, which is per-user private). All
    editors read and write against the OWNER's S3 key. Viewers are blocked
    — they can read the paper collection / notes but not the brainstorm.
    """
    owner_id, role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    if role not in ("owner", "editor"):
        # Viewers (and unauthorized users) don't see the brainstorm thread.
        # Return empty rather than 403 so the frontend doesn't have to
        # branch on status codes — it'll render an empty chat panel that
        # is already gated to read-only by useEntitlements.
        return {"messages": []}

    try:
        conv = await convs.resolve_conversation(db, project_id, conversation_id, created_by=user["id"])
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    default = await convs.get_default(db, project_id)
    is_default = bool(default and default.id == conv.id)

    messages = await _load_chat_history(owner_id, project_id, str(conv.id), is_default)
    return {"messages": messages, "conversation_id": str(conv.id)}


class SaveChatHistoryRequest(BaseModel):
    messages: list[dict]
    conversation_id: str | None = None


@router.put("/projects/{project_id}/research/chat/history")
async def save_chat_history(
    project_id: str,
    body: SaveChatHistoryRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Overwrite one chat thread's blob.

    Same write target as read: the owner's S3 key. Editors writing to the
    same key means a brainstorm conversation a collaborator starts shows
    up in the owner's view (and vice versa). Viewers are rejected — they
    can't author brainstorm messages.
    """
    owner_id, role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    if role not in ("owner", "editor"):
        raise HTTPException(status_code=403, detail="Viewers can't write to the research brainstorm.")

    try:
        conv = await convs.resolve_conversation(db, project_id, body.conversation_id, created_by=user["id"])
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")

    key = _conv_chat_history_key(owner_id, project_id, str(conv.id))
    await aput_object_bytes(key, json.dumps({"messages": body.messages}).encode("utf-8"), "application/json")
    # Keep the turn counter fresh so /api/stats can count conversations without
    # reading every blob.
    user_turns = sum(1 for m in body.messages if (m or {}).get("role") == "user")
    await convs.touch(db, str(conv.id), user_message_count=user_turns)
    return {"status": "saved", "conversation_id": str(conv.id)}


# ─── Research Notes (S3) ────────────────────────────────────────────────────

def _notes_key(user_id: str, project_id: str) -> str:
    return f"research/{user_id}/{project_id}/notes.json"


@router.get("/projects/{project_id}/research/notes")
async def get_notes(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Read the project's shared notes from the owner's S3 key."""
    await _require_research_access(db, project_id, user["id"])
    owner_id, _ = await _resolve_research_owner_and_role(db, project_id, user["id"])
    key = _notes_key(owner_id, project_id)
    try:
        data = json.loads((await aget_object_bytes(key)).decode("utf-8"))
        return {"notes": data.get("notes", []), "highlights": data.get("highlights", [])}
    except Exception:
        return {"notes": [], "highlights": []}


class SaveNotesRequest(BaseModel):
    notes: list[dict]
    highlights: list[dict] = []


@router.put("/projects/{project_id}/research/notes")
async def save_notes(
    project_id: str,
    body: SaveNotesRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save to the project's shared notes — owner + editors only."""
    owner_id, role = await _resolve_research_owner_and_role(db, project_id, user["id"])
    if role not in ("owner", "editor"):
        raise HTTPException(status_code=403, detail="Viewers can't edit research notes.")
    key = _notes_key(owner_id, project_id)
    await aput_object_bytes(
        key,
        json.dumps({"notes": body.notes, "highlights": body.highlights}).encode("utf-8"),
        "application/json",
    )
    return {"status": "saved"}


# ─── Ask with AI (RAG over PDF sections) ────────────────────────────────────

class AskPaperRequest(BaseModel):
    question: str
    selected_text: str | None = None
    page: int | None = None
    abstract: str | None = None  # used when no PDF — answer from abstract only
    model: str | None = None  # OpenRouter model id from top-bar dropdown; falls back to settings.meta_model


# Whitelist mirrors AVAILABLE_MODELS in frontend/src/lib/types.ts.
# Anything else falls back to settings.meta_model.
ALLOWED_ASK_MODELS: set[str] = {
    "anthropic/claude-sonnet-5",
    "deepseek/deepseek-v4-pro",
    "deepseek/deepseek-v4-flash",
    "openai/gpt-4.1-nano",
    "moonshotai/kimi-k2.6",
    "z-ai/glm-5.2",
    "google/gemini-3-flash-preview",
}


def _step(step: str, message: str, color: str = "var(--accent-2)") -> str:
    return f"data: {json.dumps({'type': 'step', 'step': step, 'message': message, 'color': color})}\n\n"


@router.post("/projects/{project_id}/research/papers/{paper_id}/ask")
async def ask_paper(
    project_id: str,
    paper_id: str,
    body: AskPaperRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from fastapi.responses import StreamingResponse
    from openai import AsyncOpenAI
    from app.services.paper_indexer import (
        get_or_build_sections, get_or_build_text_sections, retrieve_sections,
        rerank_chunks, _embed_texts, build_answer_sources,
    )

    await _require_research_access(db, project_id, user["id"])

    # Check quota before answering paper questions (RAG + LLM call below).
    # Pass project_id so the project owner is billed, and stash the billed
    # user id in the context var so record_usage attributes correctly.
    from app.services.usage_tracker import (
        check_quota,
        void_reservation,
        record_usage,
        usage_billed_user_id_ctx,
    )
    allowed, _, reason, reservation_id, billed_uid = await check_quota(
        user["id"], project_id=project_id
    )
    if not allowed:
        code = "out_of_credits"
        msg = (
            "You're out of credits. Redeem a coupon or pick a plan to keep using research."
            if reason == "no_coupon"
            else "No credits remaining. Top up or add a coupon to continue."
        )
        raise HTTPException(status_code=402, detail={"code": code, "reason": reason, "message": msg})
    usage_billed_user_id_ctx.set(billed_uid)

    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        await void_reservation(reservation_id)
        raise HTTPException(status_code=404, detail="Paper not found")

    # A patent has no PDF but does have scraped text — retrieve over that instead
    # of falling back to the abstract. Fetched as a scalar: full_text is deferred,
    # and a lazy load in async SQLAlchemy raises MissingGreenlet.
    stored_text: str | None = None
    if not paper.has_pdf and paper.full_text_source:
        stored_text = (await db.execute(
            select(ResearchPaper.full_text).where(ResearchPaper.id == paper.id)
        )).scalar()

    if not paper.has_pdf and not stored_text and not body.abstract:
        await void_reservation(reservation_id)
        raise HTTPException(status_code=400, detail="No PDF, text or abstract — cannot answer")

    async def stream_sse():
        # Estimation accumulators for partial billing when the SSE stream is
        # cancelled (browser tab closed) before OpenRouter emits final usage.
        prompt_chars = 0
        output_chars = 0
        # Set only on the RAG path; the abstract-only path has no passages to anchor to.
        chunks_by_n: dict[int, dict] = {}
        pdf_bytes: bytes | None = None

        # Section E2: honor top-bar dropdown via whitelist, else fall back.
        requested_model = (body.model or "").strip()
        model_used = requested_model if requested_model in ALLOWED_ASK_MODELS else settings.meta_model
        if requested_model and requested_model != model_used:
            logger.warning("[ASK] unknown model=%r → falling back to %s", requested_model, model_used)
        # Tier gate: downgrade if the caller's plan can't select this model
        # (Sonnet 5 = Pro-only, mid-tier = Plus+). Only the user-requested
        # model is gated — the meta_model fallback is internal and untouched.
        if requested_model:
            gated = entitlements.gate_model(user.get("plan", "free"), model_used)
            if gated != model_used:
                logger.info("[ASK] model %s not allowed for plan=%s → %s", model_used, user.get("plan"), gated)
                model_used = gated

        logger.info("=" * 80)
        logger.info("[ASK] paper_id=%s project_id=%s user=%s", paper_id, project_id, user.get("id"))
        logger.info("[ASK] question=%r", body.question)
        logger.info("[ASK] selected_text=%r", (body.selected_text or "")[:500])
        logger.info("[ASK] page=%s has_pdf=%s", body.page, paper.has_pdf)
        logger.info("[ASK] model_used=%s (requested=%r)", model_used, requested_model or "—")
        try:
            if not paper.has_pdf and not stored_text:
                # ── Abstract-only path ──────────────────────────────────────
                yield _step("Using abstract", "No PDF available — answering from abstract only…", "var(--accent-2)")
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are a research assistant helping a user understand a scientific paper. "
                            "You only have the abstract available. Answer based on it. "
                            "If the answer isn't covered by the abstract, say so clearly. "
                            "For math, use $...$ for inline and $$...$$ for display equations — never "
                            "use \\(...\\) or \\[...\\] (the chat renderer only parses dollar delimiters)."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Abstract:\n\n{body.abstract}\n\n"
                            + (f"Selected passage:\n\"{body.selected_text}\"\n\n" if body.selected_text else "")
                            + f"Question: {body.question}"
                        ),
                    },
                ]
            else:
                # ── Full RAG path ───────────────────────────────────────────
                # Body comes from the PDF, or from scraped text when there is no
                # PDF (patents). Identical payload shape → identical retrieval.
                needs_index = not paper.sections_json
                if paper.has_pdf:
                    if needs_index:
                        yield _step("Indexing PDF", "Extracting and embedding sections for the first time…", "var(--warn)")
                    pdf_bytes = await aget_object_bytes(_pdf_key(paper_id))
                    payload = await get_or_build_sections(paper, pdf_bytes, db)
                else:
                    if needs_index:
                        yield _step("Indexing text", "Chunking and embedding the stored text for the first time…", "var(--warn)")
                    payload = await get_or_build_text_sections(paper, stored_text, db)

                if needs_index:
                    yield _step("Indexed", f"{payload.get('chunk_count', 0)} chunks extracted and embedded", "var(--ok)")

                yield _step("Embedding question", "Computing semantic vector for your query…", "var(--accent-2)")
                query_text = f"{body.question} {body.selected_text or ''}".strip()
                question_vectors = await _embed_texts([body.question])
                question_vector = question_vectors[0] if question_vectors else []

                rerank_on = settings.rerank_enabled and bool(settings.rerank_api_key)
                candidate_k = settings.rerank_candidates if rerank_on else 3
                yield _step("Retrieving context", "Scoring passages with hybrid search (cosine + BM25)…", "var(--accent-2)")
                pinned, candidates = await asyncio.to_thread(
                    retrieve_sections, payload, question_vector, query_text, body.page, candidate_k
                )
                print(f"[ASK] path=ask-with-ai rerank_enabled={settings.rerank_enabled} key_set={bool(settings.rerank_api_key)} candidate_k={candidate_k} pinned={len(pinned)} candidates={len(candidates)}")
                if rerank_on and candidates:
                    yield _step("Reranking", f"Scoring {len(candidates)} passages with cross-encoder…", "var(--accent-2)")
                    try:
                        candidates = await rerank_chunks(query_text, candidates, settings.rerank_top_k)
                    except Exception as rr_err:
                        print(f"[ASK] rerank failed, using hybrid order: {rr_err}")
                        candidates = candidates[: settings.rerank_top_k]
                context_sections = pinned + candidates
                print(f"[ASK] final context chunks={len(context_sections)} (pinned={len(pinned)} + selected={len(candidates)})")

                # Dump full retrieved chunks to terminal for hallucination triage.
                logger.info("[ASK] === retrieved %d chunks ===", len(context_sections))
                for idx, sec in enumerate(context_sections):
                    logger.info(
                        "[ASK] --- chunk %d: name='%s' pages=%d-%d chars=%d ---",
                        idx + 1, sec["name"], sec["page_start"], sec["page_end"], len(sec["text"]),
                    )
                    logger.info("[ASK] %s", sec["text"])

                section_names = ", ".join(s["name"] for s in context_sections) or "none"
                yield _step("Context ready", f"Using: {section_names}", "var(--ok)")

                # Number the passages so the answer can cite them as [S1], [S2], … The
                # client turns each marker into a click that jumps to that passage in the
                # PDF and highlights it, so the numbering must match `chunks_by_n` below.
                chunks_by_n = {i: s for i, s in enumerate(context_sections, 1)}
                context_parts = [
                    f"[S{i} · {s['name'].upper()}]\n{s['text']}" for i, s in chunks_by_n.items()
                ]
                context_text = "\n\n---\n\n".join(context_parts)
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are a research assistant helping a user understand a scientific paper. "
                            "Answer using ONLY the provided paper context. "
                            "Each context passage is labelled [S1], [S2], … — cite the passage you drew "
                            "from by putting its marker inline right after the claim it supports, e.g. "
                            "\"the model was trained on 8 GPUs [S2].\" Cite every substantive claim, use "
                            "the marker EXACTLY as given (square brackets, no spaces), and place several "
                            "together as [S1][S3] when a sentence draws on more than one. Never invent a "
                            "marker number that isn't in the context. "
                            "If the answer isn't in the context, say so rather than guessing. "
                            "For math, use $...$ for inline and $$...$$ for display equations — never "
                            "use \\(...\\) or \\[...\\] (the chat renderer only parses dollar delimiters)."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Paper context:\n\n{context_text}\n\n"
                            + (f"Selected passage (p.{body.page}):\n\"{body.selected_text}\"\n\n" if body.selected_text else "")
                            + f"Question: {body.question}"
                        ),
                    },
                ]

            # Record prompt size for the estimation fallback if the client
            # disconnects before OpenRouter sends the final usage event.
            for m in messages:
                c = m.get("content", "") if isinstance(m, dict) else ""
                if isinstance(c, str):
                    prompt_chars += len(c)

            # Dump full prompt to terminal for hallucination triage.
            logger.info("[ASK] === final prompt to LLM (model=%s) ===", model_used)
            for m in messages:
                content = m.get("content", "")
                logger.info("[ASK] role=%s len=%d", m.get("role"), len(content) if isinstance(content, str) else 0)
                logger.info("[ASK] %s", content)
            logger.info("[ASK] === prompt total_chars=%d ===", prompt_chars)

            from app.services.openrouter_extras import openrouter_extra_body
            client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
            extras = openrouter_extra_body(model_used)
            create_kwargs: dict = {
                "model": model_used,
                "messages": messages,
                "stream": True,
                "max_tokens": settings.research_max_tokens,
                "stream_options": {"include_usage": True},
            }
            if extras:
                create_kwargs["extra_body"] = extras
            stream = await client.chat.completions.create(**create_kwargs)
            usage_obj = None
            full_output = ""
            async for chunk in stream:
                # OpenRouter emits a final chunk whose choices=[] and usage is set.
                if getattr(chunk, "usage", None) is not None:
                    usage_obj = chunk.usage
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    output_chars += len(delta)
                    full_output += delta
                    yield f"data: {json.dumps({'type': 'text', 'text': delta})}\n\n"

            logger.info("[ASK] === LLM output (chars=%d) ===", len(full_output))
            logger.info("[ASK] %s", full_output)

            # ── Citation anchors ────────────────────────────────────────────
            # Emitted AFTER the text: resolving an anchor needs the finished answer
            # (we match the answer sentence around each marker against the passage to
            # pick the sentence to highlight). Never fatal — a failure here just means
            # the markers render as plain text instead of links.
            if chunks_by_n and pdf_bytes:
                try:
                    sources = await asyncio.to_thread(
                        build_answer_sources, pdf_bytes, chunks_by_n, full_output
                    )
                    if sources:
                        yield f"data: {json.dumps({'type': 'sources', 'sources': sources})}\n\n"
                except Exception as anchor_err:
                    logger.warning("[ASK] anchor resolution failed: %r", anchor_err)

            if usage_obj is not None:
                input_tokens = getattr(usage_obj, "prompt_tokens", 0) or 0
                output_tokens = getattr(usage_obj, "completion_tokens", 0) or 0
                logger.info("[ASK] usage prompt=%d completion=%d", input_tokens, output_tokens)
                await record_usage(
                    user["id"], project_id, "research", "ask_paper",
                    model_used, input_tokens, output_tokens,
                )
                # Clear the accumulators so the finally block doesn't double-bill.
                prompt_chars = 0
                output_chars = 0
            logger.info("=" * 80)

        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("Meta-review SSE stream failed")
            yield f"data: {json.dumps({'type': 'error', 'text': 'Something went wrong. Please try again later.'})}\n\n"
        finally:
            # If the client cancelled mid-stream OR we never got the final usage event,
            # bill the partial work with a chars/4 estimate so the provider charge is
            # not absorbed silently.
            if prompt_chars > 0 or output_chars > 0:
                try:
                    est_input = max(1, prompt_chars // 4) if prompt_chars else 0
                    est_output = max(1, output_chars // 4) if output_chars else 0
                    if est_input or est_output:
                        await record_usage(
                            user["id"], project_id, "research", "ask_paper",
                            model_used, est_input, est_output,
                        )
                except Exception:
                    logger.warning("ask_paper SSE partial-bill failed", exc_info=True)
            await void_reservation(reservation_id)

        yield 'data: {"type":"done"}\n\n'

    return StreamingResponse(stream_sse(), media_type="text/event-stream")


# ─── Knowledge Graph ("Visualize papers") ────────────────────────────────────

async def _require_graph_feature(db: AsyncSession, project_id: str) -> None:
    """Gate the knowledge graph to paid plans (Plus+). Checks the OWNER's plan —
    the collection is owner-scoped, so editors inherit it — mirroring the
    frontend `hasFeature("research_graph")`. Raises 403."""
    project = await db.get(Project, project_id)
    owner = await db.get(User, project.user_id) if project else None
    owner_plan = owner.plan if owner else "free"
    if not entitlements.has_feature(owner_plan, "research_graph"):
        raise HTTPException(
            status_code=403,
            detail="The paper knowledge graph is a Plus feature. Upgrade to Plus or Pro to visualize your library.",
        )


async def _bill_graph_llm(user: dict, project_id: str, action: str, usage: dict) -> None:
    """Record usage for a graph LLM call (build/explain/outline). Best-effort —
    a billing hiccup must not fail the user-facing action."""
    if not usage or (not usage.get("input") and not usage.get("output")):
        return
    try:
        from app.services.usage_tracker import record_usage
        await record_usage(
            user["id"], project_id, "research", action,
            settings.light_model, usage.get("input", 0), usage.get("output", 0),
        )
    except Exception:
        logger.warning("graph %s billing failed", action, exc_info=True)


async def _graph_quota_gate(user: dict, project_id: str):
    """Reserve credits before a graph LLM action; raises 402 when out. Returns the
    reservation id so the caller can void it in a finally."""
    from app.services.usage_tracker import check_quota, usage_billed_user_id_ctx
    allowed, _, reason, reservation_id, billed_uid = await check_quota(user["id"], project_id=project_id)
    if not allowed:
        raise HTTPException(status_code=402, detail={
            "code": "out_of_credits", "reason": reason,
            "message": "You're out of credits. Redeem a coupon or pick a plan to keep using research.",
        })
    usage_billed_user_id_ctx.set(billed_uid)
    return reservation_id


async def _resolve_graph_conversation(db: AsyncSession, project_id: str, conversation_id: str | None, user_id: str) -> str:
    """Each chat has its own paper set, so each has its own graph. Omitted id →
    the project's default chat, keeping pre-conversations clients working."""
    try:
        conv = await convs.resolve_conversation(db, project_id, conversation_id, created_by=user_id)
    except convs.ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return str(conv.id)


@router.get("/projects/{project_id}/research/graph")
async def get_paper_graph(
    project_id: str,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the cached knowledge graph + a `stale` flag (True when papers were
    added/deleted since it was built). Does not build — cheap, no LLM."""
    await _require_research_access(db, project_id, user["id"])
    from app.services.graph_builder import get_cached_graph
    cid = await _resolve_graph_conversation(db, project_id, conversation_id, user["id"])
    return await get_cached_graph(db, project_id, cid)


@router.post("/projects/{project_id}/research/graph/build")
async def build_paper_graph(
    project_id: str,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Build/rebuild the graph: embed new papers, compute similarity + citation
    edges, cluster, and run ONE LLM call to label the clusters."""
    await _require_research_editor(db, project_id, user["id"])
    await _require_graph_feature(db, project_id)
    from app.services.graph_builder import build_graph
    from app.services.usage_tracker import void_reservation
    reservation_id = await _graph_quota_gate(user, project_id)
    try:
        cid = await _resolve_graph_conversation(db, project_id, conversation_id, user["id"])
        graph, usage = await build_graph(db, project_id, cid)
        await _bill_graph_llm(user, project_id, "graph_build", usage)
        return {"graph": graph}
    finally:
        await void_reservation(reservation_id)


class ExplainEdgeRequest(BaseModel):
    source_id: str
    target_id: str


@router.post("/projects/{project_id}/research/graph/edge-explain")
async def explain_graph_edge(
    project_id: str,
    body: ExplainEdgeRequest,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """On-demand: 1 LLM call explaining why two linked papers relate (cached)."""
    await _require_research_access(db, project_id, user["id"])
    await _require_graph_feature(db, project_id)
    from app.services.graph_builder import explain_edge
    from app.services.usage_tracker import void_reservation
    reservation_id = await _graph_quota_gate(user, project_id)
    try:
        try:
            cid = await _resolve_graph_conversation(db, project_id, conversation_id, user["id"])
            text, usage = await explain_edge(db, project_id, cid, body.source_id, body.target_id)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        await _bill_graph_llm(user, project_id, "graph_edge_explain", usage)
        return {"explanation": text}
    finally:
        await void_reservation(reservation_id)


@router.post("/projects/{project_id}/research/graph/outline")
async def build_graph_outline(
    project_id: str,
    conversation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """On-demand: 1 LLM call turning the graph's clusters into a lit-review outline."""
    await _require_research_editor(db, project_id, user["id"])
    await _require_graph_feature(db, project_id)
    from app.services.graph_builder import build_outline
    from app.services.usage_tracker import void_reservation
    reservation_id = await _graph_quota_gate(user, project_id)
    try:
        try:
            cid = await _resolve_graph_conversation(db, project_id, conversation_id, user["id"])
            text, usage = await build_outline(db, project_id, cid)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        await _bill_graph_llm(user, project_id, "graph_outline", usage)
        return {"outline": text}
    finally:
        await void_reservation(reservation_id)
