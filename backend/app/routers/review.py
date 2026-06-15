"""Review mode endpoints: start, poll, and live-stream a paper review."""
import asyncio
import json
import logging
from pathlib import Path
from uuid import uuid4

import re
import redis.asyncio as aioredis
from redis import exceptions as redis_exc
from io import BytesIO
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.review import Review
from app.models.user import Project, User
from app.review.pipeline import run_review_pipeline
from app.services import entitlements
from app.review.schemas import ReviewResult, DimensionScore, MetaRecommendation
from app.services.document_store import aread_document
from app.services.s3_store import write_file_text
from app.services.pdf_extract import extract_text_from_pdf

logger = logging.getLogger("review.router")

router = APIRouter()

# Track running review pipeline tasks so we can cancel them
_running_tasks: dict[str, asyncio.Task] = {}


class StartReviewRequest(BaseModel):
    venue: str
    topic: str
    mode: str  # "speed"|"depth"|"novelty"|"rebuttal"


# ── POST /api/reviews/upload — upload .tex or .pdf, create project ─────────

_ALLOWED_EXTENSIONS = {".tex", ".pdf"}


@router.post("/reviews/upload")
async def upload_for_review(
    file: UploadFile,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload a .tex or .pdf file, create a project from it, return project_id."""
    filename = file.filename or "upload.tex"
    ext = Path(filename).suffix.lower()

    if ext not in _ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext}. Only .tex and .pdf are allowed.")

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    # Extract content
    if ext == ".pdf":
        # PyMuPDF parsing is CPU-bound — run it off the event loop.
        content = await asyncio.to_thread(extract_text_from_pdf, raw_bytes)
        if not content.strip():
            raise HTTPException(status_code=400, detail="Could not extract text from PDF.")
    else:
        content = raw_bytes.decode("utf-8", errors="replace")

    # Create project
    project_name = Path(filename).stem
    project = Project(
        user_id=user["id"],
        name=project_name,
        description=f"Uploaded {ext} file for review",
        source="review",
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)

    # Write content as main.tex
    write_file_text(user["id"], str(project.id), "main.tex", content)

    logger.info("Created project %s from uploaded %s (%d bytes)", project.id, filename, len(raw_bytes))
    return {"project_id": str(project.id)}


# ── GET /api/review-projects — list review projects with aggregated info ──────

@router.get("/review-projects")
async def list_review_projects(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all projects with source='review', with review count and latest review info."""
    proj_result = await db.execute(
        select(Project)
        .where(Project.user_id == user["id"], Project.source == "review")
        .order_by(Project.updated_at.desc())
    )
    projects = proj_result.scalars().all()

    # Latest review + total count per project in ONE query (was an N+1: a
    # separate SELECT per project). A window function partitions reviews by
    # project; rn==1 picks each project's newest review, and cnt carries the
    # per-project total so we don't re-query for the count either.
    latest_by_pid: dict[str, object] = {}
    if projects:
        ids = [str(p.id) for p in projects]
        rn = func.row_number().over(
            partition_by=Review.project_id,
            order_by=Review.created_at.desc(),
        ).label("rn")
        cnt = func.count().over(partition_by=Review.project_id).label("cnt")
        subq = (
            select(
                Review.project_id.label("pid"),
                Review.status.label("status"),
                Review.venue.label("venue"),
                Review.meta_json.label("meta_json"),
                rn,
                cnt,
            )
            .where(Review.project_id.in_(ids))
            .subquery()
        )
        rows = await db.execute(
            select(
                subq.c.pid, subq.c.status, subq.c.venue, subq.c.meta_json, subq.c.cnt
            ).where(subq.c.rn == 1)
        )
        for row in rows:
            latest_by_pid[row.pid] = row

    items = []
    for p in projects:
        row = latest_by_pid.get(str(p.id))
        meta = json.loads(row.meta_json) if row and row.meta_json else None
        items.append({
            "id": str(p.id),
            "name": p.name,
            "description": p.description,
            "created_at": p.created_at.isoformat(),
            "review_count": row.cnt if row else 0,
            "latest_status": row.status if row else None,
            "latest_venue": row.venue if row else None,
            "latest_verdict": meta.get("verdict") if meta else None,
            "latest_overall": meta.get("overall") if meta else None,
        })
    return items


# ── GET /api/reviews — list all reviews for current user ────────────────────

@router.get("/reviews")
async def list_reviews(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Review, Project.name.label("project_name"))
        .join(Project, Review.project_id == Project.id)
        .where(Review.user_id == user["id"])
        .order_by(Review.created_at.desc())
    )
    rows = result.all()
    return [
        {
            "id": r.Review.id,
            "project_id": r.Review.project_id,
            "project_name": r.project_name,
            "venue": r.Review.venue,
            "topic": r.Review.topic,
            "mode": r.Review.mode,
            "status": r.Review.status,
            "progress_pct": r.Review.progress_pct,
            "created_at": r.Review.created_at.isoformat(),
            "completed_at": r.Review.completed_at.isoformat() if r.Review.completed_at else None,
            "meta_verdict": json.loads(r.Review.meta_json).get("verdict") if r.Review.meta_json else None,
            "meta_overall": json.loads(r.Review.meta_json).get("overall") if r.Review.meta_json else None,
        }
        for r in rows
    ]


# ── GET /api/projects/{project_id}/reviews — list reviews for a project ───────

@router.get("/projects/{project_id}/reviews")
async def list_project_reviews(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all reviews for a specific project, ordered by most recent first."""
    result = await db.execute(
        select(Review)
        .where(Review.project_id == project_id)
        .order_by(Review.created_at.desc())
    )
    reviews = result.scalars().all()
    return [
        {
            "id": r.id,
            "project_id": r.project_id,
            "venue": r.venue,
            "topic": r.topic,
            "mode": r.mode,
            "status": r.status,
            "progress_pct": r.progress_pct,
            "created_at": r.created_at.isoformat(),
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "meta_verdict": json.loads(r.meta_json).get("verdict") if r.meta_json else None,
            "meta_overall": json.loads(r.meta_json).get("overall") if r.meta_json else None,
            "finding_count": len(json.loads(r.findings_json or "[]")),
        }
        for r in reviews
    ]


# ── GET /api/projects/{project_id}/review-usage — monthly cap status ──────────

@router.get("/projects/{project_id}/review-usage")
async def get_review_usage(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Monthly Speed/Deep review usage for a project, so the client can disable
    the Start button before the user clicks. Mirrors the cap logic in
    start_review; the owner's plan sets the limit (project-owner-pays model)."""
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    owner = await db.get(User, project.user_id)
    owner_plan = owner.plan if owner else "free"
    limits = entitlements.limits_for(owner_plan)

    from datetime import datetime, timezone
    month_start = datetime.now(timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    # Count Speed and Deep separately, grouped in one query. Account-wide: across
    # all of the owner's projects, mirroring the per-account cap in start_review.
    owner_project_ids = select(Project.id).where(Project.user_id == project.user_id)
    used_row = await db.execute(
        select(Review.mode, func.count())
        .where(Review.project_id.in_(owner_project_ids))
        .where(Review.mode.in_(("speed", "depth")))
        .where(Review.created_at >= month_start)
        .group_by(Review.mode)
    )
    used = {mode: int(n) for mode, n in used_row.all()}
    return {
        "speed_used_this_month": used.get("speed", 0),
        "deep_used_this_month": used.get("depth", 0),
        "speed_reviews_per_month": limits.speed_reviews_per_month,  # None = unlimited
        "deep_reviews_per_month": limits.deep_reviews_per_month,    # None = unlimited
        "plan": owner_plan,
    }


# ── POST /api/projects/{project_id}/review ───────────────────────────────────

@router.post("/projects/{project_id}/review")
async def start_review(
    project_id: str,
    body: StartReviewRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Resolve project owner — caps and AI credits both apply to them, not the
    # caller. (Invited editors can't start reviews per spec; the frontend hides
    # the button, but the backend rejection below is the authoritative gate.)
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if str(project.user_id) != user["id"]:
        raise HTTPException(
            status_code=403,
            detail="Only the project owner can start a new review. Editors can chat with existing reviews.",
        )

    owner = await db.get(User, project.user_id)
    owner_plan = owner.plan if owner else "free"
    limits = entitlements.limits_for(owner_plan)

    # Deep Review is a paid feature (Plus+). Speed Review is available to any
    # plan with review budget — Free gets 1/month as a trial. `mode` values are
    # "speed" | "depth" | "novelty" | "rebuttal"; only speed/depth are capped.
    # Cheap gate — needs no lock or reservation, so do it first.
    if body.mode == "depth":
        if not entitlements.has_feature(owner_plan, "deep_review"):
            raise HTTPException(
                status_code=403,
                detail="Deep Review requires a paid plan. Upgrade to Plus or Pro to unlock venue-specific RAG reviews.",
            )

    # Check quota FIRST — bills against the project owner (caller == owner here).
    # Done BEFORE acquiring the review_start advisory lock below, so this request
    # never holds an advisory lock while check_quota opens a SECOND pool connection:
    # that "lock held across a second-connection acquire" pattern can exhaust the
    # 30-conn pool and deadlock under load. check_quota uses its own session + its
    # own lock, both fully released here before we take ours.
    from app.services.usage_tracker import check_quota, void_reservation
    allowed, remaining, reason, reservation_id, _billed_uid = await check_quota(
        user["id"], project_id=project_id
    )
    if not allowed:
        # 402 + machine-readable `code` lets the frontend redirect to /billing
        # (out_of_credits) or show a toast (owner_no_credits) without parsing
        # the human message. `reason` is kept for telemetry.
        if reason == "owner_not_paid":
            code = "owner_no_credits"
            msg = "Project owner is out of credits — top up to start a review."
        elif reason == "no_coupon":
            code = "out_of_credits"
            msg = "You're out of credits. Redeem a coupon or pick a plan to start a review."
        else:
            code = "out_of_credits"
            msg = "No credits remaining. Top up or add a coupon to continue."
        raise HTTPException(status_code=402, detail={"code": code, "reason": reason, "message": msg})

    # Serialize concurrent review starts for this owner so the count → insert below
    # is atomic (no TOCTOU where two simultaneous POSTs both pass the cap). Transaction-
    # scoped, released at the db.commit() that persists the Review. Uses a DISTINCT
    # 'review_start:' key namespace from check_quota's hashtext(uid) lock so the two
    # never contend (sharing the key self-deadlocks — see git history). check_quota
    # now also runs ABOVE this acquire, so we never hold this lock across it.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('review_start:' || :uid))").bindparams(
            uid=str(project.user_id)
        )
    )

    # Separate Speed and Deep monthly caps, per account. Counted from the 1st of
    # the current calendar month across ALL projects the owner owns — simple and
    # predictable for users, and prevents multiplying a trial by creating extra
    # projects. novelty/rebuttal are uncapped.
    if body.mode in ("speed", "depth"):
        if body.mode == "speed":
            monthly_cap, label = limits.speed_reviews_per_month, "Speed"
        else:
            monthly_cap, label = limits.deep_reviews_per_month, "Deep"
        if monthly_cap is not None:
            from datetime import datetime, timezone
            month_start = datetime.now(timezone.utc).replace(
                day=1, hour=0, minute=0, second=0, microsecond=0
            )
            # Count by the owner's projects (not Review.user_id) so the cap stays
            # account-wide even if editors are later allowed to start reviews.
            owner_project_ids = select(Project.id).where(Project.user_id == project.user_id)
            count_row = await db.execute(
                select(func.count())
                .select_from(Review)
                .where(Review.project_id.in_(owner_project_ids))
                .where(Review.mode == body.mode)
                .where(Review.created_at >= month_start)
            )
            used_this_month = int(count_row.scalar() or 0)
            if used_this_month >= monthly_cap:
                # Over the monthly cap — release the credits check_quota reserved above
                # (it ran before this gate) so a capped attempt leaves no dangling hold.
                await void_reservation(reservation_id)
                noun = "review" if monthly_cap == 1 else "reviews"
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"You've used your {monthly_cap} {label} {noun} for the month. "
                        f"The counter resets on the 1st."
                    ),
                )

    latex, _ = await aread_document(user["id"], project_id)

    review = Review(
        id=str(uuid4()),
        project_id=project_id,
        user_id=user["id"],
        venue=body.venue,
        topic=body.topic,
        mode=body.mode,
        status="pending",
        progress_pct=0,
    )
    db.add(review)
    await db.commit()

    logger.info("[review:%s] queued pipeline venue=%s topic=%s mode=%s", review.id, body.venue, body.topic, body.mode)

    if settings.review_use_queue:
        # Hand off to the arq worker process (restart-safe, off the web event loop).
        # job_id = review.id so cancel_review can abort it. Reservation cleanup falls
        # to the sweeper since this process won't see the job finish.
        from app.workers.arq_worker import get_arq_pool
        pool = await get_arq_pool()
        await pool.enqueue_job(
            "run_review_job",
            review.id, project_id, user["id"], latex, body.venue, body.topic, body.mode,
            _job_id=review.id,
        )
        return {"review_id": review.id}

    # In-process path (default): non-blocking after Phase-A; dies on web restart.
    task = asyncio.create_task(run_review_pipeline(
        review_id=review.id,
        project_id=project_id,
        user_id=user["id"],
        latex=latex,
        venue=body.venue,
        topic=body.topic,
        mode=body.mode,
    ))
    _running_tasks[review.id] = task

    def _on_review_done(_t, rid=reservation_id, review_id=review.id):
        _running_tasks.pop(review_id, None)
        # Void the reservation once the pipeline (which writes its own committed
        # usage rows in its finally) has settled. Scheduled, not awaited, so the
        # callback stays sync — the sweeper is the safety net if this dies.
        asyncio.create_task(void_reservation(rid))

    task.add_done_callback(_on_review_done)

    return {"review_id": review.id}


@router.post("/projects/{project_id}/review/{review_id}/cancel")
async def cancel_review(
    project_id: str,
    review_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a running review pipeline."""
    review = await db.get(Review, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    # Cancel the run — abort the arq job (cross-process) when queued, else cancel
    # the in-process task.
    if settings.review_use_queue:
        from app.workers.arq_worker import get_arq_pool
        from arq.jobs import Job
        try:
            pool = await get_arq_pool()
            await Job(review_id, redis=pool).abort()
            logger.info("[review:%s] arq job abort requested by user", review_id)
        except Exception as e:
            logger.warning("[review:%s] arq abort failed: %s", review_id, e)
    else:
        task = _running_tasks.pop(review_id, None)
        if task and not task.done():
            task.cancel()
            logger.info("[review:%s] pipeline cancelled by user", review_id)

    # Update DB status
    if review.status in ("pending", "running"):
        review.status = "cancelled"
        await db.commit()

    return {"status": "cancelled"}


# ── GET /api/projects/{project_id}/review/{review_id} ───────────────────────

@router.get("/projects/{project_id}/review/{review_id}", response_model=ReviewResult)
async def get_review(
    project_id: str,
    review_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    review = await db.get(Review, review_id)
    print(f"[get_review] review_id={review_id}, url_project_id={project_id} (type={type(project_id).__name__})")
    if review:
        print(f"[get_review] review.project_id={review.project_id} (type={type(review.project_id).__name__}), match={review.project_id == project_id}, str_match={str(review.project_id) == str(project_id)}")
    else:
        print(f"[get_review] review NOT FOUND in DB")
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    findings_raw = json.loads(review.findings_json or "[]")
    scores_raw = json.loads(review.scores_json or "{}")
    meta_raw = json.loads(review.meta_json) if review.meta_json else None

    dimension_scores = {
        k: DimensionScore(**v) for k, v in scores_raw.items()
    }

    meta = MetaRecommendation(**meta_raw) if meta_raw else None

    return ReviewResult(
        review_id=review.id,
        status=review.status,
        progress_pct=review.progress_pct,
        findings=findings_raw,
        strengths=json.loads(review.strengths_json or "[]"),
        dimension_scores=dimension_scores,
        meta=meta,
        benchmarks=json.loads(review.benchmarks_json or "[]"),
    )


# ── GET /api/projects/{project_id}/review/{review_id}/pdf ─────────────────

@router.get("/projects/{project_id}/review/{review_id}/pdf")
async def export_review_pdf(
    project_id: str,
    review_id: str,
    token: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
):
    """Export review as a downloadable PDF. Accepts token as query param since window.open() can't send headers."""
    from app.services.auth import decode_token, get_user_by_id

    # Auth via query param (window.open doesn't send headers)
    payload = decode_token(token) if token else None
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=401, detail="Invalid or missing token")
    user = await get_user_by_id(db, payload["sub"])
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    # Pro-only feature. Plus / free users see the in-app review but can't
    # download a PDF copy. Editors invited to the project follow the OWNER's
    # plan — if the owner is Pro, invited editors can download too (matches
    # the "owner unlocks features for collaborators" model used for AI).
    project = await db.get(Project, project_id)
    owner_plan = "free"
    if project is not None:
        owner = await db.get(User, project.user_id)
        owner_plan = owner.plan if owner else "free"
    if not entitlements.has_feature(owner_plan, "export_review_pdf"):
        raise HTTPException(
            status_code=403,
            detail="PDF export is a Pro feature. The project owner needs to upgrade to Pro to enable PDF export.",
        )

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.colors import HexColor
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable

    review = await db.get(Review, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    findings = json.loads(review.findings_json or "[]")
    strengths_raw = json.loads(review.strengths_json or "[]")
    scores = json.loads(review.scores_json or "{}")
    meta = json.loads(review.meta_json or "{}")
    benchmarks = json.loads(review.benchmarks_json or "[]")

    # Build reference map: paper ID → reference number
    ref_map = {}
    for i, b in enumerate(benchmarks, 1):
        ref_map[b.get("id", "")] = i

    def cite(text: str) -> str:
        """Replace [PL1], [PG3] etc. with [1], [2] reference numbers."""
        def _replace(m):
            pid = m.group(1)
            num = ref_map.get(pid)
            return f"[{num}]" if num else f"[{pid}]"
        return re.sub(r"\[((?:PL|PG|PM|NL|B|F|V)\d+)\]", _replace, text)

    # Build PDF
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=20*mm, bottomMargin=20*mm, leftMargin=20*mm, rightMargin=20*mm)
    styles = getSampleStyleSheet()

    # Custom styles
    styles.add(ParagraphStyle("Title2", parent=styles["Title"], fontSize=18, spaceAfter=6))
    styles.add(ParagraphStyle("Subtitle", parent=styles["Normal"], fontSize=11, textColor=HexColor("#666666"), spaceAfter=12))
    styles.add(ParagraphStyle("SectionHead", parent=styles["Heading2"], fontSize=14, spaceBefore=16, spaceAfter=6))
    styles.add(ParagraphStyle("SubHead", parent=styles["Heading3"], fontSize=12, spaceBefore=10, spaceAfter=4))
    styles.add(ParagraphStyle("Body", parent=styles["Normal"], fontSize=10, leading=14, spaceAfter=4))
    styles.add(ParagraphStyle("BulletItem", parent=styles["Normal"], fontSize=10, leading=14, leftIndent=16, spaceAfter=3))
    styles.add(ParagraphStyle("RefStyle", parent=styles["Normal"], fontSize=9, leading=12, leftIndent=20, spaceAfter=2, textColor=HexColor("#444444")))

    story = []

    # Header
    verdict_label = meta.get("verdict", "borderline").replace("_", " ").title()
    overall = meta.get("overall", 2.5)
    story.append(Paragraph("Paper Review Report", styles["Title2"]))
    story.append(Paragraph(f"Venue: {review.venue} &nbsp;|&nbsp; Mode: {review.mode} &nbsp;|&nbsp; Score: {overall:.1f}/5 — {verdict_label}", styles["Subtitle"]))
    story.append(HRFlowable(width="100%", thickness=1, color=HexColor("#CCCCCC"), spaceAfter=12))

    # Meta Summary
    story.append(Paragraph("Meta Review Summary", styles["SectionHead"]))
    story.append(Paragraph(cite(meta.get("summary", "")), styles["Body"]))

    # Acceptance Criteria
    criteria = meta.get("acceptance_criteria", [])
    if criteria:
        story.append(Paragraph("What's Needed to Get Accepted", styles["SectionHead"]))
        for i, c in enumerate(criteria, 1):
            story.append(Paragraph(f"<b>{i}.</b> {cite(c)}", styles["BulletItem"]))

    # Dimension Scores
    story.append(Paragraph("Dimension Scores", styles["SectionHead"]))
    for dim, s in scores.items():
        score_val = s.get("score", 0)
        of_val = s.get("of", 5)
        story.append(Paragraph(f"<b>{dim.capitalize()}</b>: {score_val:.1f}/{of_val}", styles["Body"]))

    # Strengths
    if strengths_raw:
        story.append(Paragraph(f"Strengths ({len(strengths_raw)})", styles["SectionHead"]))
        for sev in ["groundbreaking", "major", "minor"]:
            group = [s for s in strengths_raw if s.get("significance") == sev]
            if group:
                story.append(Paragraph(f"{sev.capitalize()}", styles["SubHead"]))
                for s in group:
                    story.append(Paragraph(f"<b>{s.get('title', '')}</b>", styles["Body"]))
                    story.append(Paragraph(cite(s.get("body", "")), styles["BulletItem"]))

    # Weaknesses
    if findings:
        story.append(Paragraph(f"Weaknesses ({len(findings)})", styles["SectionHead"]))
        for sev in ["critical", "major", "minor", "nit"]:
            group = [f for f in findings if f.get("severity") == sev]
            if group:
                story.append(Paragraph(f"{sev.capitalize()}", styles["SubHead"]))
                for f in group:
                    story.append(Paragraph(f"<b>{f.get('id', '')} — {f.get('title', '')}</b>", styles["Body"]))
                    story.append(Paragraph(cite(f.get("body", "")), styles["BulletItem"]))
                    if f.get("fix"):
                        story.append(Paragraph(f"<i>Fix: {cite(f.get('fix', ''))}</i>", styles["BulletItem"]))

    # By Section
    sections: dict[str, list] = {}
    for f in findings:
        sec = f.get("section", "Unknown")
        sections.setdefault(sec, []).append(f)
    if sections:
        story.append(Paragraph("By Section", styles["SectionHead"]))
        for sec, items in sorted(sections.items()):
            story.append(Paragraph(f"{sec} ({len(items)} findings)", styles["SubHead"]))
            for f in items:
                sev = f.get('severity', '').upper()
                fix_label = f.get('fixability', '')
                label = f"<b>[{sev}]</b>"
                if fix_label:
                    label += f" <i>({fix_label})</i>"
                story.append(Paragraph(f"{label} {f.get('title', '')}", styles["BulletItem"]))
                if f.get("body"):
                    story.append(Paragraph(cite(f["body"]), styles["Body"]))
                if f.get("fix"):
                    story.append(Paragraph(f"<i>Suggested fix: {cite(f['fix'])}</i>", styles["BulletItem"]))
                story.append(Spacer(1, 4))

    # Acceptance Criteria (repeated at end)
    if criteria:
        story.append(Spacer(1, 12))
        story.append(HRFlowable(width="100%", thickness=1, color=HexColor("#CCCCCC"), spaceAfter=12))
        story.append(Paragraph("Summary: What's Needed to Get Accepted", styles["SectionHead"]))
        for i, c in enumerate(criteria, 1):
            story.append(Paragraph(f"<b>{i}.</b> {cite(c)}", styles["BulletItem"]))

    # References
    story.append(Spacer(1, 12))
    story.append(HRFlowable(width="100%", thickness=1, color=HexColor("#CCCCCC"), spaceAfter=12))
    story.append(Paragraph("References", styles["SectionHead"]))
    for i, b in enumerate(benchmarks, 1):
        ref_text = f"[{i}] {b.get('title', '')}. {b.get('authors', '')}. {b.get('venue', '')} ({b.get('year', '')})."
        if b.get("link"):
            ref_text += f" <link href='{b['link']}'>{b['link']}</link>"
        story.append(Paragraph(ref_text, styles["RefStyle"]))

    doc.build(story)
    buf.seek(0)

    filename = f"review-{review.venue[:30]}-{review_id[:8]}.pdf"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── Review Chat Sessions (multiple chats per review) ──────────────────────────

async def resolve_or_create_default_session(
    db: AsyncSession, review_id: str, user_id: str, session_id: str | None = None
) -> str:
    """Return a valid session id for (review, user), creating the default "Main"
    session when none is supplied / found. Used so legacy callers and the
    resolve-on-save path always land in a real session."""
    from app.models.review import ReviewChatSession
    from uuid import uuid4

    if session_id:
        sess = await db.get(ReviewChatSession, session_id)
        if sess is not None and sess.review_id == review_id:
            return session_id
    existing = (
        await db.execute(
            select(ReviewChatSession)
            .where(ReviewChatSession.review_id == review_id)
            .where(ReviewChatSession.user_id == user_id)
            .order_by(ReviewChatSession.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing.id
    sess = ReviewChatSession(id=str(uuid4()), review_id=review_id, user_id=user_id, title="Main")
    db.add(sess)
    await db.commit()
    return sess.id


@router.get("/projects/{project_id}/review/{review_id}/chats")
async def list_review_sessions(
    project_id: str,
    review_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List the caller's chat sessions for a review (always at least one)."""
    from app.models.review import ReviewChatSession
    rows = (
        await db.execute(
            select(ReviewChatSession)
            .where(ReviewChatSession.review_id == review_id)
            .where(ReviewChatSession.user_id == user["id"])
            .order_by(
                ReviewChatSession.last_message_at.desc().nullslast(),
                ReviewChatSession.created_at.asc(),
            )
        )
    ).scalars().all()
    if not rows:
        sid = await resolve_or_create_default_session(db, review_id, str(user["id"]))
        return {"sessions": [{"id": sid, "title": "Main", "forked_from_session_id": None}]}
    return {
        "sessions": [
            {
                "id": s.id,
                "title": s.title,
                "forked_from_session_id": s.forked_from_session_id,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_message_at": s.last_message_at.isoformat() if s.last_message_at else None,
            }
            for s in rows
        ]
    }


class CreateReviewSessionRequest(BaseModel):
    title: str | None = None


@router.post("/projects/{project_id}/review/{review_id}/chats")
async def create_review_session(
    project_id: str,
    review_id: str,
    body: CreateReviewSessionRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Start a fresh chat session for a review. Review-aware by construction —
    the review agent always loads the review's findings/benchmarks."""
    from app.models.review import ReviewChatSession
    from uuid import uuid4
    sess = ReviewChatSession(
        id=str(uuid4()),
        review_id=review_id,
        user_id=user["id"],
        title=(body.title or "New chat").strip()[:255] or "New chat",
    )
    db.add(sess)
    await db.commit()
    return {"id": sess.id, "title": sess.title, "forked_from_session_id": None}


class ForkReviewSessionRequest(BaseModel):
    message_id: str


@router.post("/projects/{project_id}/review/{review_id}/chats/fork")
async def fork_review_session(
    project_id: str,
    review_id: str,
    body: ForkReviewSessionRequest,
    session_id: str = Query(...),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fork a review chat at a message into a new session, copying the history
    up to (and including) that message."""
    from app.models.review import ReviewChatSession, ReviewChatMessage
    from uuid import uuid4

    target = await db.get(ReviewChatMessage, body.message_id)
    new_sess = ReviewChatSession(
        id=str(uuid4()),
        review_id=review_id,
        user_id=user["id"],
        title="Fork",
        forked_from_session_id=session_id,
    )
    db.add(new_sess)
    await db.commit()

    if target is not None and target.session_id == session_id and target.user_id == str(user["id"]):
        rows = (
            await db.execute(
                select(ReviewChatMessage)
                .where(ReviewChatMessage.session_id == session_id)
                .where(ReviewChatMessage.user_id == user["id"])
                .where(ReviewChatMessage.created_at <= target.created_at)
                .order_by(ReviewChatMessage.created_at.asc())
            )
        ).scalars().all()
        for m in rows:
            db.add(
                ReviewChatMessage(
                    id=str(uuid4()),
                    review_id=review_id,
                    session_id=new_sess.id,
                    user_id=m.user_id,
                    role=m.role,
                    content=m.content,
                    context=m.context,
                    created_at=m.created_at,
                )
            )
        await db.commit()
    return {"id": new_sess.id, "title": new_sess.title, "forked_from_session_id": session_id}


# ── Review Chat Messages ──────────────────────────────────────────────────────

@router.get("/projects/{project_id}/review/{review_id}/chat")
async def list_review_chat(
    project_id: str,
    review_id: str,
    session_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List the CURRENT USER's chat messages for a review, optionally scoped to
    one session.

    Each collaborator has their own private AI conversation per review.
    Owners and other invited editors should never see each other's chats —
    a question to the review AI may include private notes about the paper.
    Filtering by `user_id` enforces that boundary at the data layer; the
    frontend already renders whatever it receives, so no UI change is needed.
    """
    from app.models.review import ReviewChatMessage
    stmt = (
        select(ReviewChatMessage)
        .where(ReviewChatMessage.review_id == review_id)
        .where(ReviewChatMessage.user_id == user["id"])
        .order_by(ReviewChatMessage.created_at.asc())
    )
    if session_id is not None:
        stmt = stmt.where(ReviewChatMessage.session_id == session_id)
    result = await db.execute(stmt)
    messages = result.scalars().all()
    return [
        {
            "id": m.id,
            "role": m.role,
            "content": m.content,
            "context": json.loads(m.context) if m.context else None,
            "created_at": m.created_at.isoformat(),
        }
        for m in messages
    ]


@router.post("/projects/{project_id}/review/{review_id}/chat")
async def save_review_chat_message(
    project_id: str,
    review_id: str,
    body: dict,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save a chat message for a review (resolving the session)."""
    from app.models.review import ReviewChatMessage
    from uuid import uuid4
    sid = await resolve_or_create_default_session(db, review_id, str(user["id"]), body.get("session_id"))
    msg = ReviewChatMessage(
        id=str(uuid4()),
        review_id=review_id,
        session_id=sid,
        user_id=user["id"],
        role=body.get("role", "user"),
        content=body.get("content", ""),
        context=json.dumps(body.get("context")) if body.get("context") else None,
    )
    db.add(msg)
    await db.commit()
    return {"id": msg.id}


@router.delete("/projects/{project_id}/review/{review_id}/chat")
async def clear_review_chat(
    project_id: str,
    review_id: str,
    session_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Clear the CURRENT USER's chat history for a review (optionally one session).

    Mirrors the privacy contract of the list endpoint: a user can only wipe
    their own conversation, never another collaborator's. Without the
    user_id filter, a malicious editor could erase the project owner's
    private notes against the review.
    """
    from app.models.review import ReviewChatMessage
    from sqlalchemy import delete
    stmt = (
        delete(ReviewChatMessage)
        .where(ReviewChatMessage.review_id == review_id)
        .where(ReviewChatMessage.user_id == user["id"])
    )
    if session_id is not None:
        stmt = stmt.where(ReviewChatMessage.session_id == session_id)
    await db.execute(stmt)
    await db.commit()
    return {"cleared": True}


# ── WS /api/reviews/{review_id}/stream ──────────────────────────────────────

@router.websocket("/reviews/{review_id}/stream")
async def review_stream(websocket: WebSocket, review_id: str):
    print(f"[review-ws] Stream WebSocket connecting for review {review_id}")
    await websocket.accept()
    print(f"[review-ws] Stream WebSocket ACCEPTED for review {review_id}")
    r = await aioredis.from_url(
        settings.redis_url,
        socket_keepalive=True,       # detect dead TCP connections
        health_check_interval=30,    # periodic PING keeps the idle pub/sub alive
    )
    try:
        async with r.pubsub() as pubsub:
            await pubsub.subscribe(f"review:{review_id}")
            while True:
                try:
                    msg = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=15
                    )
                except (redis_exc.TimeoutError, redis_exc.ConnectionError):
                    # Idle gap or transient Redis blip — keep the stream open.
                    continue
                if msg is None:
                    continue  # no event this poll window
                data_bytes = msg["data"]
                text = data_bytes if isinstance(data_bytes, str) else data_bytes.decode()
                try:
                    await websocket.send_text(text)
                except Exception:
                    # Client disconnected — stop streaming
                    break
                parsed = json.loads(text)
                if parsed.get("stage") in ("done", "error"):
                    break
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
        await r.aclose()
