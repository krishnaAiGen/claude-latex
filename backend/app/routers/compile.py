import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import asdict

logger = logging.getLogger(__name__)

from fastapi import APIRouter, HTTPException, Depends, Body, Query, BackgroundTasks
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.document import DocumentContent
from app.models.user import Project
from app.models.collaboration import ProjectMember
from app.services.compiler import compile_latex, get_cache_dir, _find_main_tex, _run_pdflatex
from app.services.s3_store import write_file_text as s3_write, upload_from_dir as s3_upload
from app.middleware.auth import get_current_user

router = APIRouter()


async def _get_owner_id(db: AsyncSession, project_id: str, user_id: str) -> str:
    """Return the project owner's user_id; verify the requesting user has access."""
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if str(project.user_id) != user_id:
        member_result = await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        if not member_result.scalar_one_or_none():
            raise HTTPException(status_code=403, detail="Access denied")
    return str(project.user_id)


async def _assert_can_compile(db: AsyncSession, project_id: str, user_id: str) -> str:
    """Return owner_id; raise 403 if the user is a commenter or viewer."""
    result = await db.execute(select(Project).where(Project.id == project_id))
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Owner always has compile access
    if str(project.user_id) == user_id:
        return str(project.user_id)

    member_result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
        )
    )
    member = member_result.scalar_one_or_none()
    if not member:
        raise HTTPException(status_code=403, detail="Access denied")
    if member.role in ("commenter", "viewer"):
        raise HTTPException(status_code=403, detail="Commenters and viewers cannot compile")
    return str(project.user_id)


def _bg_sync_to_s3(owner_id: str, project_id: str, cache_dir: str, latex_content: str | None):
    """Background task: sync tex and pdf to S3."""
    try:
        tex_path = _find_main_tex(cache_dir)
        tex_name = os.path.basename(tex_path)
        pdf_name = os.path.splitext(tex_name)[0] + ".pdf"
        if latex_content:
            s3_write(owner_id, project_id, tex_name, latex_content)
        s3_upload(owner_id, project_id, cache_dir, pdf_name)
    except Exception:
        pass  # S3 sync failure shouldn't break anything


@router.post("/projects/{project_id}/compile")
async def compile_document(
    project_id: str,
    background_tasks: BackgroundTasks,
    body: DocumentContent | None = Body(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    owner_id = await _assert_can_compile(db, project_id, user["id"])
    latex_content = body.latex_content if body else None

    result = await compile_latex(owner_id, project_id, latex_content)

    if result.success:
        cache_dir = get_cache_dir(owner_id, project_id)
        background_tasks.add_task(_bg_sync_to_s3, owner_id, project_id, cache_dir, latex_content)

    return {
        "success": result.success,
        "pdf_url": f"/api/projects/{project_id}/pdf" if result.success else None,
        "log": result.log,
        "errors": [asdict(e) for e in result.errors],
        "warnings": result.warnings,
    }


@router.post("/projects/{project_id}/compile-version")
async def compile_version(
    project_id: str,
    body: DocumentContent,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Compile arbitrary LaTeX content and stream the PDF back directly.
    Uses a throwaway temp directory — never touches the project cache or S3."""
    from fastapi.responses import Response

    await _get_owner_id(db, project_id, user["id"])  # auth check only

    tmp = tempfile.mkdtemp()
    try:
        tex_path = os.path.join(tmp, "main.tex")
        with open(tex_path, "w", encoding="utf-8") as f:
            f.write(body.latex_content)

        returncode, log = await _run_pdflatex(tmp, tex_path)
        pdf_path = os.path.join(tmp, "main.pdf")

        if returncode != 0 or not os.path.exists(pdf_path):
            raise HTTPException(status_code=422, detail=f"Compilation failed:\n{log[-2000:]}")

        pdf_bytes = open(pdf_path, "rb").read()
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="version.pdf"'},
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.get("/projects/{project_id}/synctex")
async def synctex_lookup(
    project_id: str,
    page: int = Query(...),
    x: float = Query(...),
    y: float = Query(...),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Inverse SyncTeX: map a PDF coordinate (page, x, y in PDF points) to a source line."""
    owner_id = await _get_owner_id(db, project_id, user["id"])
    cache_dir = get_cache_dir(owner_id, project_id)
    tex_path = _find_main_tex(cache_dir)
    stem = os.path.splitext(os.path.basename(tex_path))[0]
    pdf_path = os.path.join(cache_dir, f"{stem}.pdf")
    synctex_path = os.path.join(cache_dir, f"{stem}.synctex.gz")

    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="PDF not found. Compile first.")
    if not os.path.exists(synctex_path):
        raise HTTPException(status_code=409, detail="Recompile to enable click-to-source navigation.")

    synctex_bin = shutil.which("synctex")
    if not synctex_bin:
        logger.error("synctex binary not found in PATH")
        raise HTTPException(status_code=503, detail="synctex not available on server.")

    try:
        result = subprocess.run(
            [synctex_bin, "edit", "-o", f"{page}:{x}:{y}:{pdf_path}"],
            capture_output=True, text=True, timeout=5,
        )
        logger.debug("synctex returncode: %d stdout: %s", result.returncode, result.stdout[:300])
        result_line = None
        result_col = None
        for ln in result.stdout.splitlines():
            if ln.startswith("Line:"):
                try:
                    result_line = int(ln[5:])
                except ValueError:
                    pass
            elif ln.startswith("Column:"):
                try:
                    v = int(ln[7:])
                    result_col = v if v >= 0 else None
                except ValueError:
                    pass
        if result_line is not None:
            return {"line": result_line, "column": result_col}
    except Exception as e:
        logger.error("synctex error: %s", e)
    raise HTTPException(status_code=404, detail="No source mapping found")


@router.get("/projects/{project_id}/pdf")
async def get_pdf(
    project_id: str,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Serve PDF from local cache, falling back to S3 on cache miss (e.g. after server restart).

    Auth moved off the URL (audit C4): clients now send `Authorization: Bearer <jwt>`
    via the standard middleware. The previous `?token=…` query param leaked the JWT
    into browser history, Referer, proxy logs, and Sentry breadcrumbs. The frontend's
    react-pdf <Document> passes the same JWT via httpHeaders.
    """
    from app.services.s3_store import read_file as s3_read_file

    user_id = user["id"]
    owner_id = await _get_owner_id(db, project_id, user_id)
    cache_dir = get_cache_dir(owner_id, project_id)
    pdf_path = os.path.join(cache_dir, "main.pdf")

    if not os.path.exists(pdf_path):
        # Cache miss — try S3 (covers server restarts, new replicas, etc.)
        try:
            pdf_bytes = s3_read_file(owner_id, project_id, "main.pdf")
            with open(pdf_path, "wb") as f:
                f.write(pdf_bytes)
        except Exception:
            raise HTTPException(status_code=404, detail="PDF not found. Compile first.")

    return FileResponse(
        pdf_path,
        media_type="application/pdf",
        headers={"Cache-Control": "no-cache"},
    )
