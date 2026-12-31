import asyncio
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from dataclasses import asdict
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

from fastapi import APIRouter, HTTPException, Depends, Body, Query, BackgroundTasks
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db, AsyncSessionLocal
from app.models.document import DocumentContent
from app.models.user import Project
from app.models.collaboration import ProjectMember
from app.models.collab import CompileJob
from app.services.compiler import compile_latex, get_cache_dir, _find_main_tex, _run_pdflatex
from app.services.s3_store import (
    write_file_text as s3_write,
    upload_from_dir as s3_upload,
    set_manifest_entry as s3_set_manifest_entry,
    _etag_for_bytes as s3_etag_for_bytes,
    head_etag as s3_head_etag,
)
from app.services.collab_session import get_session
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


def _bg_sync_to_s3(
    owner_id: str,
    project_id: str,
    cache_dir: str,
    latex_content: str | None,
    tex_rel_path: str | None,
    s3_etag_before: str | None = None,
    source_rel_path: str | None = None,
):
    """Background task: sync the compiled .tex source and its .pdf back to S3.

    `tex_rel_path` is the project-relative path of the file the compiler
    ACTUALLY compiled (CompilationResult.tex_rel_path) — never re-resolved
    here. Re-resolving after the fact used to default to main.tex and
    silently resurrect it after a delete.

    `s3_etag_before` is the target's S3 ETag as observed at compile start.
    If the object's ETag has moved since (a concurrent autosave or upload
    won the race with newer bytes), we skip the source write instead of
    clobbering it — last-writer-wins was silently rolling back saves.
    """
    if not tex_rel_path:
        return
    # The PDF belongs to the compiled document, the source to the file being
    # edited. They differ when a chapter was open (see CompilationResult).
    source_rel = source_rel_path or tex_rel_path
    try:
        pdf_rel = os.path.splitext(tex_rel_path)[0] + ".pdf"
        if latex_content:
            current_etag = s3_head_etag(owner_id, project_id, source_rel)
            if current_etag != s3_etag_before:
                logger.warning(
                    "[compile-sync] skipping S3 write of %s for project %s: "
                    "object changed during compile (etag %s -> %s)",
                    source_rel, project_id, s3_etag_before, current_etag,
                )
            else:
                s3_write(owner_id, project_id, source_rel, latex_content)
                # Stamp the cache manifest with the bytes we just uploaded so
                # the next sync_to_cache sees "hash matched" and skips this
                # file. s3_upload below already does the same for the PDF.
                s3_set_manifest_entry(
                    cache_dir, source_rel, s3_etag_for_bytes(latex_content.encode("utf-8"))
                )
        s3_upload(owner_id, project_id, cache_dir, pdf_rel)
    except Exception:
        logger.warning(
            "[compile-sync] S3 writeback failed for project %s (%s)",
            project_id, tex_rel_path, exc_info=True,
        )


# ─── Compile serialization ───────────────────────────────────────────────────
# One asyncio.Lock per project so only one pdflatex touches a project's shared
# cache dir at a time — regardless of whether the compile arrived via WS (warm
# or cold session) or the REST endpoint. Previously the cold WS path used a
# throwaway lock and the REST path took none, so concurrent compiles could
# trample each other's working files. In-process only (single-worker deploy).
_compile_locks: dict[str, asyncio.Lock] = {}


def _get_compile_lock(project_id: str) -> asyncio.Lock:
    lock = _compile_locks.get(project_id)
    if lock is None:
        lock = _compile_locks[project_id] = asyncio.Lock()
    return lock


# ─── Collaborative compile (WS-triggered, broadcast result to all clients) ───

async def run_collab_compile(
    project_id: str,
    owner_id: str,
    triggered_by: str,
    triggered_by_name: str,
    file_path: str | None = None,
    client_content: str | None = None,
    clean: bool = False,
) -> None:
    """Materialize the live Y.Doc text for `file_path` and run pdflatex, then
    broadcast the result to every collaborator on this project.

    `file_path` is the file the triggering client is currently editing. It
    selects which entry in the latex Y.Map gets materialized and which file
    on disk receives the live text before pdflatex runs. When omitted
    (legacy clients, S3-fallback path), the project's main.tex is used.

    `clean` is the hard compile — see `compile_latex`. It throws the build cache
    away first, so it is both slower and the only thing that fixes a build whose
    staleness lives in the cache rather than in the source.

    Compiles are serialized per-project via `_get_compile_lock`. If a
    second compile arrives while one is already running, the queued one
    supersedes any older queued job — only the latest produces a PDF, and the
    losers are sent `compile_status: superseded` so the UI swallows them
    silently.

    Called as `asyncio.create_task(...)` from the WS handler — so this
    function owns its own DB sessions and never raises out to the caller.
    """
    # Imported lazily here to break the circular import (ws.py imports from
    # compile.py and vice versa via the WS handler entry point).
    from app.routers.ws import broadcast_to_project

    # Normalize: an empty string is the same as "not provided" for our purposes.
    if not file_path:
        file_path = None

    from app.services.s3_store import read_file_text as s3_read_text

    target_file = file_path or "main.tex"
    session = get_session(project_id)
    if client_content:
        # The triggering client sent its live editor buffer. That buffer is the
        # only copy guaranteed correct in every failure mode — pre-sync editing
        # (Yjs handshake not done), an orphan Y.Text, or a write that reached S3
        # but not the Y.Doc. In all of those the server Y.Doc can be
        # stale-but-non-empty, so materialize_file_text below would silently
        # compile the wrong text. Use the buffer verbatim as the compile source;
        # the Y.Doc is reconciled to match inside the compile lock (see below).
        latex_content = client_content
    elif session is None:
        # No active CRDT session — fall back to reading from S3. Without an
        # active session we don't have per-file CRDT state to consult, so
        # honor the requested file_path by reading it directly from S3.
        try:
            latex_content = s3_read_text(owner_id, project_id, target_file)
        except Exception:
            latex_content = ""
    else:
        latex_content = session.materialize_file_text(target_file)
        # Cold-start fallback: when the active client just opened this file
        # the per-file Y.Text exists in the Y.Map but may still be empty —
        # its seed-from-S3 update hasn't synced to the server yet. Read S3
        # directly so the very first compile has real content instead of
        # blanking main.tex with an empty string.
        if not latex_content:
            try:
                latex_content = s3_read_text(owner_id, project_id, target_file)
            except Exception:
                latex_content = ""

    job_id = str(uuid.uuid4())

    # Supersede any older queued/running jobs for this project. The lock below
    # actually serializes execution; this DB mark is just for audit/observability.
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(CompileJob)
            .where(CompileJob.project_id == project_id, CompileJob.status.in_(("queued", "running")))
            .values(status="superseded", finished_at=datetime.now(timezone.utc))
        )
        db.add(CompileJob(
            id=uuid.UUID(job_id),
            project_id=project_id,
            triggered_by=triggered_by,
            status="queued",
        ))
        await db.commit()

    # Acquire the per-project compile lock so only one pdflatex runs at a time.
    # Module-level registry: covers warm sessions, cold WS compiles, and the
    # REST endpoint with the same lock (the old per-session lock left the cold
    # and REST paths unserialized).
    async with _get_compile_lock(project_id):
        # Mark running + announce
        async with AsyncSessionLocal() as db:
            await db.execute(
                update(CompileJob)
                .where(CompileJob.id == job_id)
                .values(status="running", started_at=datetime.now(timezone.utc))
            )
            await db.commit()
        await broadcast_to_project(project_id, {
            "type": "compile_status",
            "status": "running",
            "triggered_by": triggered_by,
            "triggered_by_name": triggered_by_name,
            "job_id": job_id,
        })

        # Reconcile the triggering client's buffer into the live Y.Doc so the
        # doc — and everything that reads it (the AI agent, search, the next
        # compile, the S3 sync below) — converges with what we're about to
        # compile. Gated to the sole-collaborator case: replace_file_text does a
        # whole-document delete+insert, which would clobber a concurrent peer's
        # edits if anyone else were connected. With >1 client we still compiled
        # the correct buffer above and leave normal CRDT convergence to heal the
        # doc. No-ops when the Y.Doc already matches (returns None). Inside the
        # lock so it's serialized with other compiles. Never fails the compile.
        if client_content and session is not None and len(session.clients) <= 1:
            try:
                update_bytes = session.replace_file_text(target_file, client_content)
                if update_bytes:
                    await session.broadcast_update(update_bytes, exclude_ws=None)
                    session.schedule_snapshot()
            except Exception as e:
                print(f"[COMPILE-SYNC] Y.Doc reconcile failed: {e!r}")

        # Persist the live text to S3 first so the compiler reads the right thing.
        # compile_latex() writes the target .tex into the local cache_dir itself.
        result = await compile_latex(
            owner_id, project_id, latex_content, file_path=file_path, clean=clean
        )
        # NOTE: the S3 sync used to run inline here, blocking the event loop (and
        # every other request) on synchronous boto3 uploads. It now runs detached
        # AFTER the broadcast — see below. The compiled PDF is already in the local
        # cache that get_pdf serves, so the preview never has to wait on S3.

        # PDF URL — built from the target the compiler ACTUALLY compiled
        # (result.tex_rel_path), not the requested file_path: the two differ
        # when target resolution fell back (media file active, path outside
        # cache, no explicit path). GET /pdf serves main.pdf without a
        # file_path param, so main.tex needs none.
        pdf_url = _pdf_url_for(project_id, result.tex_rel_path) if result.success else None
        new_status = "success" if result.success else "error"

        async with AsyncSessionLocal() as db:
            await db.execute(
                update(CompileJob)
                .where(CompileJob.id == job_id)
                .values(
                    status=new_status,
                    pdf_url=pdf_url,
                    log=(result.log or "")[-8000:],
                    finished_at=datetime.now(timezone.utc),
                )
            )
            await db.commit()

        # Broadcast the final state to everyone (including the triggering user).
        await broadcast_to_project(project_id, {
            "type": "compile_status",
            "status": new_status,
            "triggered_by": triggered_by,
            "triggered_by_name": triggered_by_name,
            "job_id": job_id,
            "pdf_url": pdf_url,
            "errors": [asdict(e) for e in result.errors],
            "warnings": result.warnings,
        })

        # Sync the source + PDF back to S3 AFTER broadcasting, detached and on a
        # worker thread — so the synchronous boto3 upload never blocks the event
        # loop and the result reaches clients immediately. _bg_sync_to_s3 swallows
        # its own errors, so this fire-and-forget task can't raise unhandled.
        if result.success:
            asyncio.create_task(asyncio.to_thread(
                _bg_sync_to_s3,
                owner_id, project_id,
                get_cache_dir(owner_id, project_id),
                latex_content, result.tex_rel_path, result.s3_etag_before,
                result.content_rel_path,
            ))


def _pdf_url_for(project_id: str, tex_rel_path: str | None) -> str:
    """PDF endpoint URL for a compiled target. The FE appends `&t=<ts>` /
    `?t=<ts>` for cache-busting, so the URL must be well-formed either way."""
    if tex_rel_path and tex_rel_path != "main.tex":
        from urllib.parse import quote
        return f"/api/projects/{project_id}/pdf?file_path={quote(tex_rel_path, safe='')}"
    return f"/api/projects/{project_id}/pdf"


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
    file_path = body.file_path if body else None
    clean = bool(body.clean) if body else False

    # Same per-project lock as the WS path — REST compiles used to run
    # unserialized against WS compiles in the shared cache dir. The lock matters
    # more for a hard compile: it deletes the shared cache dir out from under
    # anything else that might be reading it.
    async with _get_compile_lock(project_id):
        result = await compile_latex(
            owner_id, project_id, latex_content, file_path=file_path, clean=clean
        )

    if result.success:
        cache_dir = get_cache_dir(owner_id, project_id)
        background_tasks.add_task(
            _bg_sync_to_s3, owner_id, project_id, cache_dir,
            latex_content, result.tex_rel_path, result.s3_etag_before,
            result.content_rel_path,
        )

    pdf_url = _pdf_url_for(project_id, result.tex_rel_path) if result.success else None

    return {
        "success": result.success,
        "pdf_url": pdf_url,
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
        # Disk write/read are blocking — run them off the event loop.
        await asyncio.to_thread(Path(tex_path).write_text, body.latex_content, "utf-8")

        returncode, log = await _run_pdflatex(tmp, tex_path)
        pdf_path = os.path.join(tmp, "main.pdf")

        if returncode != 0 or not os.path.exists(pdf_path):
            raise HTTPException(status_code=422, detail=f"Compilation failed:\n{log[-2000:]}")

        pdf_bytes = await asyncio.to_thread(Path(pdf_path).read_bytes)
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
    # _find_main_tex walks the dir and reads .tex files — run it off the loop.
    tex_path = await asyncio.to_thread(_find_main_tex, cache_dir)
    # Outputs live NEXT TO the .tex (latexmk runs in its directory), so derive the
    # PDF/synctex from tex_path itself rather than flattening onto cache_dir — for
    # a document in a subfolder those are different places, and the flat one is
    # where nothing has been written since the compiler started using the source's
    # own directory. Fall back to the flat pair for pre-existing artifacts.
    stem_path = os.path.splitext(tex_path)[0]
    pdf_path = f"{stem_path}.pdf"
    synctex_path = f"{stem_path}.synctex.gz"
    if not os.path.exists(pdf_path):
        flat_stem = os.path.join(cache_dir, os.path.basename(stem_path))
        if os.path.exists(f"{flat_stem}.pdf"):
            pdf_path = f"{flat_stem}.pdf"
            synctex_path = f"{flat_stem}.synctex.gz"

    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="PDF not found. Compile first.")
    if not os.path.exists(synctex_path):
        raise HTTPException(status_code=409, detail="Recompile to enable click-to-source navigation.")

    synctex_bin = shutil.which("synctex")
    if not synctex_bin:
        logger.error("synctex binary not found in PATH")
        raise HTTPException(status_code=503, detail="synctex not available on server.")

    try:
        # Async subprocess so the synctex lookup doesn't block the event loop.
        proc = await asyncio.create_subprocess_exec(
            synctex_bin, "edit", "-o", f"{page}:{x}:{y}:{pdf_path}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            stdout_b = b""
        stdout = stdout_b.decode(errors="replace")
        logger.debug("synctex returncode: %s stdout: %s", proc.returncode, stdout[:300])
        result_line = None
        result_col = None
        for ln in stdout.splitlines():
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
    file_path: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Serve PDF from local cache, falling back to S3 on cache miss (e.g. after server restart).

    `file_path` selects which compiled PDF to serve (e.g. chapters/intro.tex → chapters/intro.pdf).
    Without it we serve main.pdf — the legacy behavior.

    Auth moved off the URL (audit C4): clients send `Authorization: Bearer <jwt>`
    via the standard middleware. The previous `?token=…` query param leaked the JWT
    into browser history, Referer, proxy logs, and Sentry breadcrumbs. The frontend's
    react-pdf <Document> passes the same JWT via httpHeaders.
    """
    from app.services.s3_store import read_file as s3_read_file

    user_id = user["id"]
    owner_id = await _get_owner_id(db, project_id, user_id)
    cache_dir = get_cache_dir(owner_id, project_id)

    # Resolve which PDF to serve. Path-traversal guard: candidate must live
    # under the project's cache directory.
    abs_cache = os.path.abspath(cache_dir)
    if file_path and file_path.lower().endswith(".tex"):
        candidate = os.path.abspath(os.path.join(abs_cache, os.path.splitext(file_path)[0] + ".pdf"))
        if not (candidate == abs_cache or candidate.startswith(abs_cache + os.sep)):
            raise HTTPException(status_code=400, detail="Invalid file_path")
        pdf_path = candidate
        # S3 key uses the same relative layout as the cache.
        s3_key = os.path.relpath(candidate, abs_cache)
    else:
        pdf_path = os.path.join(abs_cache, "main.pdf")
        s3_key = "main.pdf"

    if not os.path.exists(pdf_path):
        # Cache miss — try S3 (covers server restarts, new replicas, etc.).
        # boto3 is synchronous — run it off the event loop so a cache-miss read
        # doesn't stall every other request.
        try:
            pdf_bytes = await asyncio.to_thread(s3_read_file, owner_id, project_id, s3_key)
            os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
            with open(pdf_path, "wb") as f:
                f.write(pdf_bytes)
        except Exception:
            raise HTTPException(status_code=404, detail="PDF not found. Compile first.")

    return FileResponse(
        pdf_path,
        media_type="application/pdf",
        headers={"Cache-Control": "no-cache"},
    )
