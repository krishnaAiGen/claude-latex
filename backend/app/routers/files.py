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


# Text files whose upload must refresh any live collab Y.Text (matches the
# read endpoint's text_extensions).
_COLLAB_TEXT_EXTS = {".tex", ".bib", ".cls", ".sty", ".txt", ".md", ".csv", ".bst"}


async def _refresh_collab_file(project_id: str, path: str, data: bytes) -> None:
    """After an upload replaces a file's bytes in S3+cache, push the new text
    into the live Y.Text (if one exists) so connected editors converge on the
    uploaded content.

    Without this, an editor whose buffer held the OLD text kept it in the
    Y.Doc, and the next compile shipped that stale buffer as client_content —
    overwriting the freshly uploaded file. Upload semantically replaces the
    file, so a whole-document replace is the correct CRDT operation (peers
    watch the uploaded content appear, like Overleaf).

    Only refreshes entries that already exist in the Y.Map: files nobody has
    opened this session are lazily seeded from S3 — which now holds the new
    bytes — so creating entries here would only bloat the doc.
    """
    from app.services.collab_session import get_session
    sess = get_session(project_id)
    if sess is None or not sess.has_file(path):
        return
    if os.path.splitext(path)[1].lower() not in _COLLAB_TEXT_EXTS:
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return
    try:
        update = sess.replace_file_text(path, text)
        if update:
            await sess.broadcast_update(update)
            sess.schedule_snapshot()
    except Exception:
        logger.warning(
            "collab refresh after upload failed for %s in project %s",
            path, project_id, exc_info=True,
        )


async def _broadcast_files_changed(project_id: str, path: str) -> None:
    """Tell connected collaborators the file tree changed (uploads). Reuses
    the file_created frame the FE already maps to a tree refresh."""
    from app.services.collab_session import get_session
    sess = get_session(project_id)
    if sess is not None:
        await sess.broadcast_json({"type": "file_created", "path": path})


def _zip_smart_predelete_wanted(
    entries: list[tuple[str, "zipfile.ZipInfo"]],
    zf: "zipfile.ZipFile",
    parent_path: str,
) -> bool:
    """Smart-delete rule for the default main.tex on ZIP upload.

    Delete the existing root main.tex ONLY when all three hold:
      (a) the ZIP is being extracted at the project root — a ZIP dropped
          into a subfolder must never touch the root document;
      (b) the ZIP does NOT itself contain a root main.tex — if it does,
          extraction overwrites the old one anyway;
      (c) the ZIP contains a .tex with a \\documentclass — i.e. it brings
          its own document entry point. An assets-only ZIP (figures, .bib)
          must never delete the user's document.

    Rationale: without the delete, a leftover boilerplate main.tex wins
    compile-target resolution unconditionally and the ZIP's real document
    (e.g. paper.tex) never compiles.
    """
    if parent_path:
        return False
    if any(clean == "main.tex" for clean, _ in entries):
        return False
    for clean, entry in entries:
        if not clean.lower().endswith(".tex"):
            continue
        if entry.file_size > MAX_PER_FILE_BYTES:
            continue
        try:
            head = zf.open(entry, "r").read(65536)
        except Exception:
            continue
        if b"\\documentclass" in head:
            return True
    return False


def _sync_to_cache(owner_id: str, project_id: str, rel_path: str, data: bytes):
    """Write a file to local cache so it's available for compilation, and
    stamp the cache manifest with the same bytes' ETag so the next
    sync_to_cache sees "hash matched" instead of re-pulling bytes we
    already have on disk."""
    from app.services.s3_store import set_manifest_entry, _etag_for_bytes, cache_lock
    cache_dir = get_cache_dir(owner_id, project_id)
    local_path = os.path.join(cache_dir, rel_path)
    # Under the per-project cache lock so a concurrent compile's
    # sync_to_cache can never observe a half-written file or a
    # bytes/manifest mismatch (the lock is reentrant).
    with cache_lock(cache_dir):
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, "wb") as f:
            f.write(data)
        set_manifest_entry(cache_dir, rel_path, _etag_for_bytes(data))


def _delete_from_cache(owner_id: str, project_id: str, rel_path: str):
    """Remove a file/folder from local cache."""
    from app.services.s3_store import cache_lock
    cache_dir = get_cache_dir(owner_id, project_id)
    local_path = os.path.join(cache_dir, rel_path)
    with cache_lock(cache_dir):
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


async def _purge_from_collab(project_id: str, owner_id: str, file_path: str) -> None:
    """Remove a deleted file from the live Y.Doc AND its Postgres snapshot.

    Deliberately hydrates a cold session: the CRDT snapshot in Postgres is a
    third copy of the file, and if we only cleaned S3 + cache the snapshot
    would re-materialize the file's text on the next session hydration (and
    the next compile would write it straight back to S3). The eviction timer
    reaps the hydrated session if nobody is connected. Failures are logged,
    never fatal — S3 is already consistent at this point.
    """
    from app.services.collab_session import get_or_create_session
    try:
        session = await get_or_create_session(project_id, owner_id)
        update = session.remove_file(file_path)
        if update:
            await session.broadcast_update(update)
            await session.snapshot_now()
    except Exception:
        logger.warning(
            "collab purge failed for %s in project %s", file_path, project_id,
            exc_info=True,
        )


@router.delete("/projects/{project_id}/files/{file_path:path}")
async def delete_file(project_id: str, file_path: str, user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    owner_id = await _get_owner_id(db, project_id, user["id"])
    try:
        await file_store.adelete_path(owner_id, project_id, file_path)
        await asyncio.to_thread(_delete_from_cache, owner_id, project_id, file_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except ValueError as e:
        raise _invalid_file_op(e, "delete")

    await _purge_from_collab(project_id, owner_id, file_path)

    # Surviving primary .tex (None if the project now has no .tex at all) so
    # clients pointing at the deleted path can retarget without guessing.
    from app.services.document_store import resolve_primary_tex_path_or_none
    primary_tex = await asyncio.to_thread(
        resolve_primary_tex_path_or_none, owner_id, project_id
    )

    # Tell every connected collaborator (mirrors file_renamed) — their file
    # trees refresh and anyone with the deleted file open retargets.
    from app.services.collab_session import get_session
    sess = get_session(project_id)
    if sess is not None:
        await sess.broadcast_json({
            "type": "file_deleted", "path": file_path, "primary_tex": primary_tex,
        })

    return {"deleted": file_path, "primary_tex": primary_tex}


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

                # Normalize + validate paths in one pre-pass so the smart
                # pre-delete decision below sees the whole archive.
                entries: list[tuple[str, zipfile.ZipInfo]] = []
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
                    entries.append((clean, entry))

                # Decide (while the zip is open) whether the boilerplate root
                # main.tex should be replaced by this archive's own document —
                # see the helper docstring. The actual delete runs AFTER
                # extraction so the surviving primary .tex can be resolved
                # from the archive's freshly uploaded files.
                smart_delete_maintex = await asyncio.to_thread(
                    _zip_smart_predelete_wanted, entries, zf, parent_path
                )

                for clean, entry in entries:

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
                    await _refresh_collab_file(project_id, path, entry_data)
                    paths.append(path)
                    if zip_base == "main.tex":
                        print(f"[ZIP UPLOAD] main.tex extracted: {len(entry_data)} bytes, first 100 chars: {entry_data[:100]}")
            print(f"[ZIP UPLOAD] Extracted {len(paths)} files: {paths}")

            # Smart delete of the superseded boilerplate main.tex — the same
            # authoritative path as DELETE /files (S3 + cache + live Y.Doc +
            # snapshot + file_deleted broadcast). The broadcast retargets any
            # client whose editor still has main.tex open; without it that
            # client's next compile would ship its stale buffer under
            # file_path=main.tex and resurrect the boilerplate.
            if smart_delete_maintex:
                try:
                    await file_store.adelete_path(owner_id, project_id, "main.tex")
                    await asyncio.to_thread(_delete_from_cache, owner_id, project_id, "main.tex")
                    print("[ZIP UPLOAD] Deleted existing main.tex (superseded by archive document)")
                except FileNotFoundError:
                    pass  # No existing main.tex — fine
                await _purge_from_collab(project_id, owner_id, "main.tex")
                from app.services.document_store import resolve_primary_tex_path_or_none
                primary_tex = await asyncio.to_thread(
                    resolve_primary_tex_path_or_none, owner_id, project_id
                )
                from app.services.collab_session import get_session
                sess = get_session(project_id)
                if sess is not None:
                    await sess.broadcast_json({
                        "type": "file_deleted", "path": "main.tex", "primary_tex": primary_tex,
                    })

            await _broadcast_files_changed(project_id, parent_path or "")
            return {"path": parent_path or "", "extracted": len(paths)}

        path = await file_store.asave_upload(owner_id, project_id, filename, parent_path, data)
        await asyncio.to_thread(_sync_to_cache, owner_id, project_id, path, data)
        await _refresh_collab_file(project_id, path, data)
        await _broadcast_files_changed(project_id, path)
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
