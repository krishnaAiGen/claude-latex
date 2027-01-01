"""Papers in code mode: pick one, and the agent can read it.

A paper becomes an ordinary file under `papers/`. The agent opens it with the
tools it already has, and it works the same in the sandbox and on a connected
computer. Which papers a message is about is written in the message itself.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.collaboration import ProjectMember
from app.models.research import ResearchPaper
from app.models.user import Project
from app.middleware.auth import get_current_user, require_project_role
from app.routers.code import (
    _audit,
    _ensure_sandbox,
    _owner_only_on_a_computer,
    _project_or_404,
    _require_enabled,
    _supervisor,
)
from app.services import paper_source
from app.services.deep_read import pdf_key
from app.services.executors import run_cpu
from app.services.paper_source import PaperFile, PaperInfo, PaperUnavailable
from app.services.s3_store import aget_object_bytes

router = APIRouter(prefix="/code", tags=["code"], dependencies=[Depends(_owner_only_on_a_computer)])

_MAX_PDF = 50 * 1024 * 1024


class AddPaperBody(BaseModel):
    """One of: a paper from the library, an arXiv link, or a search result."""
    paper_id: uuid.UUID | None = None
    arxiv: str | None = Field(default=None, max_length=300)
    title: str | None = Field(default=None, max_length=1000)
    authors: str = Field(default="", max_length=5000)
    year: int | None = None
    doi: str | None = Field(default=None, max_length=255)
    link: str | None = Field(default=None, max_length=2000)
    pdf_url: str | None = Field(default=None, max_length=2000)


def _readable_by(user_id: str):
    """Papers are for a project's owner and editors, as in research mode."""
    editing = select(ProjectMember.project_id).where(
        ProjectMember.user_id == user_id, ProjectMember.role.in_(("owner", "editor")))
    return or_(Project.user_id == user_id, Project.id.in_(editing))


async def _save(project: Project, user_id: str, paper: PaperFile) -> dict:
    try:
        await _supervisor(project, "fs/write", method="POST",
                          json_body={"path": paper.path, "content": paper.content, "create": True})
    except HTTPException as exc:
        if exc.status_code != 409:  # there already, maybe with the user's notes in it
            raise
    await _audit(user_id, str(project.id), "file.write", paper.path)
    return {"path": paper.path, "title": paper.title, "lines": paper.lines, "format": paper.format}


@router.get("/projects/{project_id}/papers")
async def library(
    project_id: str,
    q: str = Query(default="", max_length=200),
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """The user's papers from all their projects, newest first."""
    _require_enabled()
    found = (
        select(ResearchPaper.id, ResearchPaper.title, ResearchPaper.authors, ResearchPaper.year,
               ResearchPaper.has_pdf, ResearchPaper.full_text_source, Project.name)
        .join(Project, Project.id == ResearchPaper.project_id)
        .where(_readable_by(user["id"]))
    )
    for word in q.split()[:8]:
        like = "%" + word.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_") + "%"
        found = found.where(or_(ResearchPaper.title.ilike(like), ResearchPaper.authors.ilike(like)))
    papers: dict[str, dict] = {}
    for row in await db.execute(found.order_by(ResearchPaper.created_at.desc()).limit(120)):
        key = " ".join(row.title.lower().split())
        entry = {"id": str(row.id), "title": row.title, "authors": row.authors, "year": row.year,
                 "project": row.name, "has_text": bool(row.has_pdf or row.full_text_source)}
        # The same paper is often in several projects: show the copy we hold.
        if key not in papers or (entry["has_text"] and not papers[key]["has_text"]):
            papers[key] = entry
    return {"papers": list(papers.values())[:40]}


@router.post("/projects/{project_id}/papers")
async def add_paper(
    project_id: str,
    body: AddPaperBody,
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    project = await _project_or_404(db, project_id)
    info, pdf, text = None, None, None
    if body.paper_id:
        row = (await db.execute(
            select(ResearchPaper.id, ResearchPaper.title, ResearchPaper.authors, ResearchPaper.year,
                   ResearchPaper.abstract, ResearchPaper.link, ResearchPaper.pdf_url, ResearchPaper.doi,
                   ResearchPaper.has_pdf, ResearchPaper.full_text)
            .join(Project, Project.id == ResearchPaper.project_id)
            .where(ResearchPaper.id == body.paper_id, _readable_by(user["id"]))
        )).first()
        if row is None:
            raise HTTPException(status_code=404, detail="Paper not found")
        info = PaperInfo(title=row.title, authors=row.authors or "", year=row.year, doi=row.doi or "",
                         link=_best_link(row.link, row.pdf_url))
        text = row.full_text
    elif body.arxiv:
        found = paper_source.arxiv_id(body.arxiv, typed=True)
        if not found:
            raise HTTPException(status_code=400, detail="That isn't an arXiv link.")
    elif body.title:
        info = PaperInfo(title=body.title, authors=body.authors, year=body.year, doi=body.doi or "",
                         link=_best_link(body.link, body.pdf_url))
    else:
        raise HTTPException(status_code=400, detail="Choose a paper.")
    # Fetching takes seconds: hold no database connection meanwhile.
    await db.commit()

    await _ensure_sandbox(project)
    if body.paper_id and row.has_pdf:
        try:
            pdf = await aget_object_bytes(pdf_key(str(row.id)))
        except Exception as exc:  # noqa: BLE001 - there may still be a free copy
            print(f"[code] stored PDF of paper {row.id} not readable: {exc!r}")
    if info is None:
        info = await paper_source.arxiv_info(found)
        if info is None:
            raise HTTPException(status_code=404, detail="arXiv has no paper with that number, or isn't answering.")
    try:
        paper = await paper_source.collect(info, pdf=pdf, text=text)
    except PaperUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return await _save(project, user["id"], paper)


def _best_link(link: str | None, pdf_url: str | None) -> str:
    return next((u for u in (link, pdf_url) if paper_source.arxiv_id(u)), None) or link or pdf_url or ""


@router.post("/projects/{project_id}/papers/upload")
async def upload_paper(
    project_id: str,
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
    _role: str = Depends(require_project_role("editor")),
    db: AsyncSession = Depends(get_db),
):
    """Use a PDF from the user's computer. Only its text is kept."""
    _require_enabled()
    project = await _project_or_404(db, project_id)
    await db.commit()
    data = await file.read(_MAX_PDF + 1)
    if len(data) > _MAX_PDF:
        raise HTTPException(status_code=413, detail="That PDF is larger than 50 MB.")
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(status_code=400, detail="That file isn't a PDF.")
    await _ensure_sandbox(project)
    try:
        text, title = await run_cpu(paper_source.text_from_pdf, data)
    except PaperUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    name = (file.filename or "Paper").rsplit("/", 1)[-1].removesuffix(".pdf").removesuffix(".PDF")
    # Word processors put things like "Microsoft Word - draft3.doc" there.
    if len(title) < 8 or title.lower().startswith("microsoft word") or " " not in title:
        title = name.replace("_", " ")
    return await _save(project, user["id"], paper_source.make_file(PaperInfo(title=title), text, "text"))
