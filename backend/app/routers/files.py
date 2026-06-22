import asyncio
import io
import logging
import os
import re
import shutil
import zipfile

import sentry_sdk
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Depends
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models.files import CreateFileRequest, RenameRequest, FileContentUpdate
from app.models.user import Project
from app.models.collaboration import ProjectMember
from app.services import file_store
from app.services.compiler import get_cache_dir
from app.middleware.auth import get_current_user

logger = logging.getLogger(__name__)
router = APIRouter()


# ─── Upload hardening ────────────────────────────────────────────────────────
# Tune to actual workload. LaTeX projects + figures + bib are typically <10 MB.
MAX_UPLOAD_BYTES       = 50 * 1024 * 1024      # 50 MB raw upload
MAX_TOTAL_UNCOMPRESSED = 200 * 1024 * 1024     # 200 MB after decompression
MAX_FILE_COUNT         = 1000                   # entries per archive
MAX_PER_FILE_BYTES     = 50 * 1024 * 1024      # any single member ≤ 50 MB
MAX_COMPRESSION_RATIO  = 100                    # uncompressed/compressed ratio per entry


def _invalid_file_op(e: Exception, op: str) -> HTTPException:
    sentry_sdk.capture_exception(e)
    logger.warning("file_store %s failed: %r", op, e)
    return HTTPException(status_code=400, detail="Invalid file operation")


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


def _read_zip_entry(zf: "zipfile.ZipFile", entry: "zipfile.ZipInfo", cap: int) -> bytes:
    """Pure blocking decompression read of a single ZIP entry (capped). Offloaded via to_thread.
    Safe because the upload loop reads entries sequentially (no concurrent zf access)."""
    with zf.open(entry, "r") as src:
        return src.read(cap)


def _sync_to_cache(owner_id: str, project_id: str, rel_path: str, data: bytes):
    """Write a file to local cache so it's available for compilation, and
    stamp the cache manifest with the same bytes' ETag so the next
    sync_to_cache sees "hash matched" instead of re-pulling bytes we
    already have on disk."""
    from app.services.s3_store import set_manifest_entry, _etag_for_bytes
    cache_dir = get_cache_dir(owner_id, project_id)
    local_path = os.path.join(cache_dir, rel_path)
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    with open(local_path, "wb") as f:
        f.write(data)
    set_manifest_entry(cache_dir, rel_path, _etag_for_bytes(data))


def _delete_from_cache(owner_id: str, project_id: str, rel_path: str):
    """Remove a file/folder from local cache."""
    cache_dir = get_cache_dir(owner_id, project_id)
    local_path = os.path.join(cache_dir, rel_path)
    if os.path.isdir(local_path):
        shutil.rmtree(local_path, ignore_errors=True)
    elif os.path.exists(local_path):
        os.remove(local_path)


# Strip anything that isn't filename-safe so the project name can be used as the
# downloaded archive's filename without breaking the Content-Disposition header.
_ZIP_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _build_zip(files: list[tuple[str, bytes]]) -> bytes:
    """Pack ``(relative_path, bytes)`` pairs into an in-memory ZIP. Blocking
    (CPU-bound compression) — call via ``asyncio.to_thread`` from async code."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel_path, data in files:
            zf.writestr(rel_path, data)
    return buf.getvalue()


@router.get("/projects/{project_id}/files")
async def list_files(project_id: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    return {"files": await file_store.alist_files(owner_id, project_id)}


@router.post("/projects/{project_id}/files")
async def create_file_or_folder(project_id: str, body: CreateFileRequest, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        if body.type == "folder":
            path = await file_store.acreate_folder(owner_id, project_id, body.name, body.parent_path)
        else:
            path = await file_store.acreate_file(owner_id, project_id, body.name, body.parent_path)
            await asyncio.to_thread(_sync_to_cache, owner_id, project_id, path, b"")
        return {"path": path}
    except ValueError as e:
        raise _invalid_file_op(e, "create")


@router.get("/projects/{project_id}/files/{file_path:path}")
async def read_file(project_id: str, file_path: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        text_extensions = {".tex", ".bib", ".cls", ".sty", ".txt", ".md", ".csv", ".bst"}
        ext = "." + file_path.rsplit(".", 1)[-1] if "." in file_path else ""

        if ext.lower() in text_extensions:
            content = await file_store.aread_file(owner_id, project_id, file_path)
            print(f"[READ FILE] {file_path} for project {project_id}: {len(content)} chars, first 80: {content[:80]}")
            return {"content": content, "path": file_path}
        else:
            data = await file_store.aread_file_bytes(owner_id, project_id, file_path)
            # Map common asset extensions to real MIME types so the frontend
            # can pass the bytes straight to <img> / <iframe> via a blob URL
            # instead of having to introspect a generic octet-stream.
            binary_media_types = {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".gif": "image/gif",
                ".webp": "image/webp",
                ".svg": "image/svg+xml",
                ".bmp": "image/bmp",
                ".ico": "image/x-icon",
                ".pdf": "application/pdf",
            }
            media_type = binary_media_types.get(ext.lower(), "application/octet-stream")
            return Response(content=data, media_type=media_type)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except ValueError as e:
        raise _invalid_file_op(e, "read")


@router.put("/projects/{project_id}/files/{file_path:path}")
async def update_file(project_id: str, file_path: str, body: FileContentUpdate, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        await file_store.awrite_file(owner_id, project_id, file_path, body.content)
        await asyncio.to_thread(_sync_to_cache, owner_id, project_id, file_path, body.content.encode("utf-8"))
        return {"path": file_path}
    except ValueError as e:
        raise _invalid_file_op(e, "update")


@router.delete("/projects/{project_id}/files/{file_path:path}")
async def delete_file(project_id: str, file_path: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        await file_store.adelete_path(owner_id, project_id, file_path)
        await asyncio.to_thread(_delete_from_cache, owner_id, project_id, file_path)
        return {"deleted": file_path}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except ValueError as e:
        raise _invalid_file_op(e, "delete")


@router.post("/projects/{project_id}/files/upload")
async def upload_files(
    project_id: str,
    file: UploadFile = File(...),
    parent_path: str = Form(default=""),
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        data = await file.read()
        filename = file.filename or "upload"

        # Cap raw upload size before doing any further work. Catches both giant
        # legitimate uploads and the outer envelope of a zip-bomb.
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Upload too large")

        if filename.lower().endswith(".zip"):
            paths = []
            print(f"[ZIP UPLOAD] Extracting {filename} for project {project_id}, owner {owner_id}")

            # Delete existing main.tex before extracting ZIP to prevent old content persisting
            try:
                file_store.delete_file(owner_id, project_id, "main.tex")
                _delete_from_cache(owner_id, project_id, "main.tex")
                print("[ZIP UPLOAD] Deleted existing main.tex")
            except (FileNotFoundError, Exception):
                pass  # No existing main.tex — fine

            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()

                # Reject pathological archive shapes up front, before we touch
                # decompression. A zip-bomb's danger isn't in opening the metadata;
                # it's in expanding the members.
                if len(infos) > MAX_FILE_COUNT:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Archive has too many entries ({len(infos)} > {MAX_FILE_COUNT})",
                    )
                total_uncompressed = sum(i.file_size for i in infos)
                if total_uncompressed > MAX_TOTAL_UNCOMPRESSED:
                    raise HTTPException(
                        status_code=400,
                        detail="Archive decompresses to too much data",
                    )

                for entry in infos:
                    # Skip directory entries and macOS metadata
                    if entry.filename.endswith("/") or "__MACOSX" in entry.filename:
                        continue
                    # Skip hidden files
                    if os.path.basename(entry.filename).startswith("."):
                        continue

                    # Zip-slip: reject any entry whose normalized path tries to escape
                    # the project tree. `os.path.normpath` collapses `..` segments but
                    # leaves them in place if they'd land above the root — that's what
                    # the .startswith("..") check catches.
                    clean = os.path.normpath(entry.filename).lstrip("/")
                    if (
                        clean.startswith("..")
                        or os.path.isabs(entry.filename)
                        or "\\" in entry.filename
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Refusing path-traversal entry: {entry.filename}",
                        )

                    # Per-entry size cap.
                    if entry.file_size > MAX_PER_FILE_BYTES:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Entry too large: {entry.filename}",
                        )

                    # Per-entry compression-ratio cap — the 42.zip pattern (tiny
                    # compressed, gigantic declared file_size). Catches members that
                    # individually slip under the total-size guard but have absurd
                    # expansion ratios.
                    if (
                        entry.compress_size > 0
                        and entry.file_size / entry.compress_size > MAX_COMPRESSION_RATIO
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail=f"Suspicious compression ratio: {entry.filename}",
                        )

                    # Stream-read with a hard byte cap — defense-in-depth against
                    # archives that lie in their file_size header. Even if the header
                    # said "1 KB", the stream stops at MAX_PER_FILE_BYTES + 1.
                    # Decompression is CPU-bound — read each entry off the loop.
                    entry_data = await asyncio.to_thread(
                        _read_zip_entry, zf, entry, MAX_PER_FILE_BYTES + 1
                    )
                    if len(entry_data) > MAX_PER_FILE_BYTES:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Entry exceeded declared size: {entry.filename}",
                        )

                    zip_dir = os.path.dirname(clean)
                    zip_base = os.path.basename(clean)
                    if parent_path and zip_dir:
                        entry_parent = f"{parent_path}/{zip_dir}"
                    elif parent_path:
                        entry_parent = parent_path
                    else:
                        entry_parent = zip_dir
                    path = await file_store.asave_upload(owner_id, project_id, zip_base, entry_parent, entry_data)
                    await asyncio.to_thread(_sync_to_cache, owner_id, project_id, path, entry_data)
                    paths.append(path)
                    if zip_base == "main.tex":
                        print(f"[ZIP UPLOAD] main.tex extracted: {len(entry_data)} bytes, first 100 chars: {entry_data[:100]}")
            print(f"[ZIP UPLOAD] Extracted {len(paths)} files: {paths}")
            return {"path": parent_path or "", "extracted": len(paths)}

        path = await file_store.asave_upload(owner_id, project_id, filename, parent_path, data)
        await asyncio.to_thread(_sync_to_cache, owner_id, project_id, path, data)
        return {"path": path}

    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="Invalid or corrupted ZIP file")
    except ValueError as e:
        raise _invalid_file_op(e, "upload")


@router.post("/projects/{project_id}/files/rename")
async def rename_file(project_id: str, body: RenameRequest, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        await file_store.arename_path(owner_id, project_id, body.old_path, body.new_path)
        # Update local cache
        cache_dir = get_cache_dir(owner_id, project_id)
        old_local = os.path.join(cache_dir, body.old_path)
        new_local = os.path.join(cache_dir, body.new_path)
        if os.path.exists(old_local):
            os.makedirs(os.path.dirname(new_local), exist_ok=True)
            os.rename(old_local, new_local)
        # Notify collaborators so their file tree refreshes and anyone with the old
        # path open follows it to the new path (mirrors the file_created broadcast).
        from app.services.collab_session import get_session
        sess = get_session(project_id)
        if sess is not None:
            await sess.broadcast_json({
                "type": "file_renamed", "old_path": body.old_path, "new_path": body.new_path,
            })
        return {"path": body.new_path}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except ValueError as e:
        raise _invalid_file_op(e, "rename")


@router.get("/projects/{project_id}/export/zip")
async def export_project_zip(project_id: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Bundle the whole project (every file shown in the tree, minus build
    artifacts) into a single .zip the user can download. Any project member may
    export; the heavy listing/compression runs off the event loop."""
    owner_id = await _get_owner_id(db, project_id, user["id"])

    # Project name drives the downloaded filename (sanitized below).
    name_result = await db.execute(select(Project.name).where(Project.id == project_id))
    raw_name = name_result.scalar_one_or_none() or "project"
    safe_name = _ZIP_NAME_UNSAFE.sub("_", raw_name).strip("._") or "project"

    files = await file_store.aiter_project_files(owner_id, project_id)
    if not files:
        raise HTTPException(status_code=404, detail="Project has no files to export")

    data = await asyncio.to_thread(_build_zip, files)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}.zip"'},
    )
