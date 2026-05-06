"""Research mode endpoints — paper collection CRUD + content storage."""

import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.research import ResearchPaper
from app.services.s3_store import get_s3
from app.config import settings

router = APIRouter()


# ─── Paper Collection ────────────────────────────────────────────────────────

@router.get("/projects/{project_id}/research/papers")
async def list_papers(
    project_id: str,
    q: str = Query(default="", description="Search within titles/abstracts"),
    limit: int = Query(default=200, le=500),
    offset: int = Query(default=0, ge=0),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(ResearchPaper).where(ResearchPaper.project_id == project_id)
    if q:
        pattern = f"%{q}%"
        query = query.where(
            ResearchPaper.title.ilike(pattern) | ResearchPaper.abstract.ilike(pattern)
        )
    query = query.order_by(ResearchPaper.created_at.desc()).offset(offset).limit(limit)

    result = await db.execute(query)
    papers = result.scalars().all()

    # Count total
    count_q = select(func.count()).select_from(ResearchPaper).where(ResearchPaper.project_id == project_id)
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
                "doi": p.doi,
                "citations": p.citations,
                "source": p.source,
                "tags": p.tags or [],
                "pinned": p.pinned,
                "has_pdf": p.has_pdf,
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
    doi: str | None = None
    citations: int = 0


@router.post("/projects/{project_id}/research/papers")
async def add_paper(
    project_id: str,
    body: AddPaperRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check for duplicate (same title + project)
    existing = await db.execute(
        select(ResearchPaper).where(
            ResearchPaper.project_id == project_id,
            ResearchPaper.title == body.title,
        )
    )
    if existing.scalar_one_or_none():
        return {"status": "duplicate", "message": "Paper already in collection"}

    paper = ResearchPaper(
        id=uuid4(),
        project_id=project_id,
        title=body.title,
        authors=body.authors,
        year=body.year,
        venue=body.venue,
        abstract=body.abstract,
        abstract_source=body.abstract_source,
        link=body.link,
        doi=body.doi,
        citations=body.citations,
        added_by="manual",
    )
    db.add(paper)
    await db.commit()
    return {"status": "added", "paper_id": str(paper.id)}


@router.delete("/projects/{project_id}/research/papers/{paper_id}")
async def delete_paper(
    project_id: str,
    paper_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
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
    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    s3 = get_s3()
    s3.put_object(
        Bucket=settings.s3_bucket,
        Key=_pdf_key(paper_id),
        Body=data,
        ContentType="application/pdf",
    )

    paper.has_pdf = True
    await db.commit()
    return {"status": "uploaded", "has_pdf": True}


@router.get("/projects/{project_id}/research/papers/{paper_id}/pdf")
async def stream_paper_pdf(
    project_id: str,
    paper_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from fastapi.responses import StreamingResponse

    paper = await db.get(ResearchPaper, paper_id)
    if not paper or str(paper.project_id) != project_id:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not paper.has_pdf:
        raise HTTPException(status_code=404, detail="No PDF uploaded for this paper")

    s3 = get_s3()
    obj = s3.get_object(Bucket=settings.s3_bucket, Key=_pdf_key(paper_id))
    body = obj["Body"]

    def _iter():
        while chunk := body.read(65536):
            yield chunk

    return StreamingResponse(
        _iter(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{paper_id}.pdf"'},
    )


# ─── Editor Content (S3) ────────────────────────────────────────────────────

def _content_key(user_id: str, project_id: str) -> str:
    return f"research/{user_id}/{project_id}/content.json"


@router.get("/projects/{project_id}/research/content")
async def get_content(
    project_id: str,
    user: dict = Depends(get_current_user),
):
    s3 = get_s3()
    key = _content_key(user["id"], project_id)
    try:
        obj = s3.get_object(Bucket=settings.s3_bucket, Key=key)
        content = obj["Body"].read().decode("utf-8")
        return {"content": json.loads(content)}
    except s3.exceptions.NoSuchKey:
        return {"content": None}
    except Exception:
        return {"content": None}


class SaveContentRequest(BaseModel):
    content: dict  # TipTap JSON content


@router.put("/projects/{project_id}/research/content")
async def save_content(
    project_id: str,
    body: SaveContentRequest,
    user: dict = Depends(get_current_user),
):
    s3 = get_s3()
    key = _content_key(user["id"], project_id)
    s3.put_object(
        Bucket=settings.s3_bucket,
        Key=key,
        Body=json.dumps(body.content).encode("utf-8"),
        ContentType="application/json",
    )
    return {"status": "saved"}


# ─── Research Chat History (S3) ─────────────────────────────────────────────

def _chat_history_key(user_id: str, project_id: str) -> str:
    return f"research/{user_id}/{project_id}/chat_history.json"


@router.get("/projects/{project_id}/research/chat/history")
async def get_chat_history(
    project_id: str,
    user: dict = Depends(get_current_user),
):
    s3 = get_s3()
    key = _chat_history_key(user["id"], project_id)
    try:
        obj = s3.get_object(Bucket=settings.s3_bucket, Key=key)
        data = json.loads(obj["Body"].read().decode("utf-8"))
        return {"messages": data.get("messages", [])}
    except s3.exceptions.NoSuchKey:
        return {"messages": []}
    except Exception:
        return {"messages": []}


class SaveChatHistoryRequest(BaseModel):
    messages: list[dict]


@router.put("/projects/{project_id}/research/chat/history")
async def save_chat_history(
    project_id: str,
    body: SaveChatHistoryRequest,
    user: dict = Depends(get_current_user),
):
    s3 = get_s3()
    key = _chat_history_key(user["id"], project_id)
    s3.put_object(
        Bucket=settings.s3_bucket,
        Key=key,
        Body=json.dumps({"messages": body.messages}).encode("utf-8"),
        ContentType="application/json",
    )
    return {"status": "saved"}


# ─── Research Notes (S3) ────────────────────────────────────────────────────

def _notes_key(user_id: str, project_id: str) -> str:
    return f"research/{user_id}/{project_id}/notes.json"


@router.get("/projects/{project_id}/research/notes")
async def get_notes(
    project_id: str,
    user: dict = Depends(get_current_user),
):
    s3 = get_s3()
    key = _notes_key(user["id"], project_id)
    try:
        obj = s3.get_object(Bucket=settings.s3_bucket, Key=key)
        data = json.loads(obj["Body"].read().decode("utf-8"))
        return {"notes": data.get("notes", [])}
    except s3.exceptions.NoSuchKey:
        return {"notes": []}
    except Exception:
        return {"notes": []}


class SaveNotesRequest(BaseModel):
    notes: list[dict]


@router.put("/projects/{project_id}/research/notes")
async def save_notes(
    project_id: str,
    body: SaveNotesRequest,
    user: dict = Depends(get_current_user),
):
    s3 = get_s3()
    key = _notes_key(user["id"], project_id)
    s3.put_object(
        Bucket=settings.s3_bucket,
        Key=key,
        Body=json.dumps({"notes": body.notes}).encode("utf-8"),
        ContentType="application/json",
    )
    return {"status": "saved"}
