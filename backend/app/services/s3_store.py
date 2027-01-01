import asyncio
import hashlib
import json
import logging
import os
import tempfile
import threading

import boto3
from botocore.exceptions import ClientError

from app.config import settings

logger = logging.getLogger("s3_store")
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())

_client = None


def get_s3():
    global _client
    if _client is None and settings.local_mode:
        from app.services.local_store import LocalStore

        _client = LocalStore(settings.local_files_dir)
    if _client is None:
        _client = boto3.client(
            "s3",
            region_name=settings.s3_region,
            aws_access_key_id=settings.aws_access_key_id,
            aws_secret_access_key=settings.aws_secret_access_key,
        )
    return _client


def _prefix(user_id: str, project_id: str) -> str:
    return f"users/{user_id}/projects/{project_id}/"


def _skip_file(name: str) -> bool:
    skip_exts = {".aux", ".log", ".out", ".toc", ".fls", ".fdb_latexmk", ".synctex.gz"}
    ext = os.path.splitext(name)[1]
    return name.startswith(".") or ext in skip_exts


def list_files(user_id: str, project_id: str) -> list[dict]:
    """List all files for a user as a nested tree."""
    s3 = get_s3()
    prefix = _prefix(user_id, project_id)

    paginator = s3.get_paginator("list_objects_v2")
    all_keys = []
    for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            rel = obj["Key"][len(prefix):]
            if rel and not _skip_file(os.path.basename(rel)):
                all_keys.append({"key": rel, "size": obj["Size"]})

    # Build tree from flat keys
    return _build_tree(all_keys)


def _build_tree(keys: list[dict]) -> list[dict]:
    """Convert flat S3 keys to nested tree structure."""
    root: dict = {}

    for item in keys:
        parts = item["key"].split("/")
        current = root
        for i, part in enumerate(parts):
            if part not in current:
                current[part] = {} if i < len(parts) - 1 else {"__size__": item["size"]}
            current = current[part]

    def to_list(node: dict, parent_path: str = "") -> list[dict]:
        result = []
        for name, value in sorted(node.items(), key=lambda x: (not isinstance(x[1], dict) or "__size__" in x[1], x[0].lower())):
            path = f"{parent_path}/{name}".lstrip("/")
            if "__size__" in value:
                result.append({"name": name, "path": path, "type": "file", "size": value["__size__"]})
            else:
                children = to_list(value, path)
                result.append({"name": name, "path": path, "type": "folder", "children": children})
        return result

    return to_list(root)


def read_file(user_id: str, project_id: str, path: str) -> bytes:
    s3 = get_s3()
    key = _prefix(user_id, project_id) + path
    try:
        response = s3.get_object(Bucket=settings.s3_bucket, Key=key)
        return response["Body"].read()
    except ClientError as e:
        if e.response["Error"]["Code"] == "NoSuchKey":
            raise FileNotFoundError(f"File not found: {path}")
        raise


def read_file_text(user_id: str, project_id: str, path: str) -> str:
    return unix_newlines(read_file(user_id, project_id, path).decode("utf-8"))


def unix_newlines(text: str) -> str:
    """The browser editor counts a Windows line ending as one character and the shared
    document counts two, so whatever was typed landed one further off on every line."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def write_file(user_id: str, project_id: str, path: str, data: bytes) -> None:
    s3 = get_s3()
    key = _prefix(user_id, project_id) + path
    s3.put_object(Bucket=settings.s3_bucket, Key=key, Body=data)


def write_file_text(user_id: str, project_id: str, path: str, content: str) -> None:
    write_file(user_id, project_id, path, content.encode("utf-8"))


# ── Raw-key object helpers (full S3 key, no user/project prefix) ──────────────
# For callers that manage their own key layout (e.g. research papers/notes). The
# `a*` variants run the synchronous boto3 call on a worker thread so async
# handlers don't block the event loop. NoSuchKey etc. raise ClientError as usual.

def get_object_bytes(key: str) -> bytes:
    return get_s3().get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()


def put_object_bytes(key: str, data: bytes, content_type: str | None = None) -> None:
    extra = {"ContentType": content_type} if content_type else {}
    get_s3().put_object(Bucket=settings.s3_bucket, Key=key, Body=data, **extra)


async def aget_object_bytes(key: str) -> bytes:
    return await asyncio.to_thread(get_object_bytes, key)


async def aput_object_bytes(key: str, data: bytes, content_type: str | None = None) -> None:
    await asyncio.to_thread(put_object_bytes, key, data, content_type)


def delete_object(key: str) -> None:
    """Delete ONE object by absolute key. Unlike `delete_file` this takes no
    user/project prefix and does no folder expansion — for keys outside the project
    file tree (research chat-history blobs, PDFs). S3 delete is idempotent, so a
    missing key is not an error."""
    get_s3().delete_object(Bucket=settings.s3_bucket, Key=key)


async def adelete_object(key: str) -> None:
    await asyncio.to_thread(delete_object, key)


def delete_file(user_id: str, project_id: str, path: str) -> None:
    s3 = get_s3()
    prefix = _prefix(user_id, project_id) + path

    # Check if it's a "folder" (prefix with multiple objects)
    response = s3.list_objects_v2(Bucket=settings.s3_bucket, Prefix=prefix + "/", MaxKeys=1)
    if response.get("KeyCount", 0) > 0:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix + "/"):
            objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if objects:
                s3.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": objects})
    else:
        s3.delete_object(Bucket=settings.s3_bucket, Key=prefix)


def rename_path(user_id: str, project_id: str, old_path: str, new_path: str) -> None:
    """Move a file OR a folder within the project. S3 has no native rename, so we
    server-side copy then delete. A folder is a key-prefix: every object beneath
    `old_path/` (including the zero-byte folder marker) is moved to `new_path/`."""
    s3 = get_s3()
    base = _prefix(user_id, project_id)
    old_key = base + old_path
    new_key = base + new_path

    # Folder if anything lives under `old_path/` (mirrors delete_file's detection).
    resp = s3.list_objects_v2(Bucket=settings.s3_bucket, Prefix=old_key + "/", MaxKeys=1)
    if resp.get("KeyCount", 0) > 0:
        old_pfx, new_pfx = old_key + "/", new_key + "/"
        paginator = s3.get_paginator("list_objects_v2")
        # Copy every object to the new prefix, then delete the originals.
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=old_pfx):
            for obj in page.get("Contents", []):
                src = obj["Key"]
                dst = new_pfx + src[len(old_pfx):]
                s3.copy_object(
                    Bucket=settings.s3_bucket,
                    CopySource={"Bucket": settings.s3_bucket, "Key": src},
                    Key=dst,
                )
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=old_pfx):
            objects = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objects:
                s3.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": objects})
        return

    # Single file: copy then delete (404 → FileNotFoundError, like read_file).
    try:
        s3.copy_object(
            Bucket=settings.s3_bucket,
            CopySource={"Bucket": settings.s3_bucket, "Key": old_key},
            Key=new_key,
        )
    except ClientError as e:
        if e.response["Error"]["Code"] in ("NoSuchKey", "404", "NoSuchObject"):
            raise FileNotFoundError(f"File not found: {old_path}")
        raise
    s3.delete_object(Bucket=settings.s3_bucket, Key=old_key)


def delete_project_files(user_id: str, project_id: str) -> None:
    """Delete ALL files for a project from S3."""
    s3 = get_s3()
    prefix = _prefix(user_id, project_id)
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
        objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
        if objects:
            s3.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": objects})


def upload_file(user_id: str, project_id: str, path: str, data: bytes) -> None:
    write_file(user_id, project_id, path, data)


def create_folder(user_id: str, project_id: str, path: str) -> None:
    """S3 doesn't have real folders — create a zero-byte marker."""
    s3 = get_s3()
    key = _prefix(user_id, project_id) + path.rstrip("/") + "/"
    s3.put_object(Bucket=settings.s3_bucket, Key=key, Body=b"")


def iter_project_files(user_id: str, project_id: str) -> list[tuple[str, bytes]]:
    """Return every project file as ``(relative_path, bytes)``.

    Skips folder markers and the same build-artifact / dotfile noise that
    ``list_files`` hides, so the result matches exactly what the user sees in
    the file tree — used to package a project for an export-as-zip download.
    """
    s3 = get_s3()
    prefix = _prefix(user_id, project_id)

    paginator = s3.get_paginator("list_objects_v2")
    out: list[tuple[str, bytes]] = []
    for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            rel = obj["Key"][len(prefix):]
            if not rel or rel.endswith("/") or _skip_file(os.path.basename(rel)):
                continue
            body = s3.get_object(Bucket=settings.s3_bucket, Key=obj["Key"])["Body"].read()
            out.append((rel, body))
    return out


def download_all_to_dir(user_id: str, project_id: str, local_dir: str) -> None:
    """Download all project files from S3 to a local directory (for compilation)."""
    s3 = get_s3()
    prefix = _prefix(user_id, project_id)

    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            rel = obj["Key"][len(prefix):]
            if not rel or rel.endswith("/"):
                continue
            local_path = os.path.join(local_dir, rel)
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            s3.download_file(settings.s3_bucket, obj["Key"], local_path)


_MANIFEST = ".manifest.json"
_COMPILE_ARTIFACTS = {".aux", ".log", ".out", ".toc", ".fls", ".fdb_latexmk", ".synctex.gz", ".pdf", ".bbl", ".blg"}

# One lock per cache directory serializes every mutator of that dir (sync,
# manifest stamps, upload/delete cache writes) so a compile's sync can never
# interleave with an in-flight upload and delete its files. In-process only:
# a multi-worker deployment would need a cross-process lock (flock) or
# S3-conditional writes — the current deployment runs a single uvicorn process.
_cache_locks: dict[str, threading.RLock] = {}
_cache_locks_guard = threading.Lock()


def cache_lock(local_dir: str) -> threading.RLock:
    """Reentrant so a caller holding the lock around a cache write can still
    call set_manifest_entry (which locks internally) without deadlocking."""
    key = os.path.abspath(local_dir)
    with _cache_locks_guard:
        lock = _cache_locks.get(key)
        if lock is None:
            lock = _cache_locks[key] = threading.RLock()
        return lock


def _write_manifest_atomic(manifest_path: str, data: dict[str, str]) -> None:
    """Write the manifest via tempfile + os.replace so readers never see a
    truncated JSON file (a concurrent reader either gets the old or the new
    manifest, never half of one)."""
    directory = os.path.dirname(manifest_path)
    fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".manifest-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp_path, manifest_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def head_etag(user_id: str, project_id: str, path: str) -> str | None:
    """Current S3 ETag for a project file, or None if the object is absent.
    Used as a compare-and-swap check by the post-compile S3 writeback."""
    s3 = get_s3()
    key = _prefix(user_id, project_id) + path
    try:
        return s3.head_object(Bucket=settings.s3_bucket, Key=key)["ETag"]
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def _etag_for_bytes(data: bytes) -> str:
    """Compute the S3 ETag for a single-part `put_object` upload — MD5 hex
    wrapped in double quotes. Every write path in this module uses
    `put_object` (no multipart upload), so this matches what S3 itself
    would hand back, and we don't need a HEAD round-trip after the upload.
    """
    return '"' + hashlib.md5(data).hexdigest() + '"'


def set_manifest_entry(local_dir: str, rel_path: str, etag: str) -> None:
    """Patch one entry in the cache's `.manifest.json` so the next
    `sync_to_cache` sees our local file's hash match S3 and skips the
    download. Without this, every upload leaves the manifest stale and
    `sync_to_cache` redundantly re-pulls bytes we just put in S3.

    Safe to call before the manifest file exists (creates it). No-ops if
    `local_dir` doesn't exist yet — that's the very-first-compile case,
    where the next `sync_to_cache` writes a fresh full manifest anyway.
    """
    if not os.path.isdir(local_dir):
        return
    manifest_path = os.path.join(local_dir, _MANIFEST)
    with cache_lock(local_dir):
        current: dict[str, str] = {}
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, "r") as f:
                    current = json.load(f)
            except (json.JSONDecodeError, OSError):
                current = {}
        current[rel_path] = etag
        _write_manifest_atomic(manifest_path, current)


def sync_to_cache(user_id: str, project_id: str, local_dir: str) -> dict[str, str]:
    """Manifest-based sync: only download changed/new files from S3.

    1. Read .manifest.json from cache (if exists)
    2. List S3 objects → {rel_path: etag}
    3. Download files where etag differs or file is new
    4. Delete local files removed from S3 (except compiler artifacts)
    5. Write updated .manifest.json

    The manifest is read BEFORE the S3 listing and the whole operation runs
    under the per-cache-dir lock: an upload that lands concurrently either
    completes before we start (its manifest entry and bytes are both
    visible) or waits until we finish — it can never be half-visible, which
    previously let step 4 delete freshly uploaded files whose manifest entry
    existed but whose object post-dated our S3 listing.

    Returns the S3 state {rel_path: etag} observed by this sync, so callers
    (the compiler) can capture pre-compile ETags for compare-and-swap
    writebacks.
    """
    s3 = get_s3()
    prefix = _prefix(user_id, project_id)
    manifest_path = os.path.join(local_dir, _MANIFEST)

    with cache_lock(local_dir):
        # 1. Read existing manifest (before listing S3 — see docstring)
        old_manifest: dict[str, str] = {}
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, "r") as f:
                    old_manifest = json.load(f)
                logger.info("[sync] Manifest loaded: %s", list(old_manifest.keys()))
            except (json.JSONDecodeError, OSError):
                old_manifest = {}
                logger.warning("[sync] Manifest exists but failed to parse — treating as empty")
        else:
            logger.info("[sync] No manifest found — first sync, will download all")

        # 2. Get S3 state: {relative_path: etag}
        s3_files: dict[str, str] = {}
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                rel = obj["Key"][len(prefix):]
                if not rel or rel.endswith("/"):
                    continue
                s3_files[rel] = obj["ETag"]

        logger.info("[sync] S3 files found: %s", list(s3_files.keys()))

        # 3. Download changed/new files
        downloaded = 0
        skipped = 0
        for rel, etag in s3_files.items():
            if old_manifest.get(rel) == etag:
                skipped += 1
                continue
            reason = "NEW" if rel not in old_manifest else "CHANGED"
            logger.info("[sync] Downloading (%s): %s", reason, rel)
            local_path = os.path.join(local_dir, rel)
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            s3.download_file(settings.s3_bucket, prefix + rel, local_path)
            downloaded += 1

        # 4. Delete local files that were removed from S3 (keep compiler artifacts)
        for rel in list(old_manifest.keys()):
            if rel not in s3_files:
                logger.info("[sync] Deleting (removed from S3): %s", rel)
                local_path = os.path.join(local_dir, rel)
                if os.path.exists(local_path):
                    os.remove(local_path)

        # 5. Write updated manifest
        _write_manifest_atomic(manifest_path, s3_files)

    logger.info("[sync] Done: %d downloaded, %d skipped (hash matched)", downloaded, skipped)

    cache_files = [f for f in os.listdir(local_dir) if f != _MANIFEST and not f.startswith(".")]
    logger.info("[sync] Cache contents: %s", cache_files)
    return s3_files


def upload_from_dir(user_id: str, project_id: str, local_dir: str, filename: str) -> None:
    """Upload a specific file from local dir back to S3, and stamp the
    cache manifest with the new ETag so the next sync doesn't re-download
    the bytes we just pushed up."""
    local_path = os.path.join(local_dir, filename)
    if os.path.exists(local_path):
        with open(local_path, "rb") as f:
            data = f.read()
        write_file(user_id, project_id, filename, data)
        set_manifest_entry(local_dir, filename, _etag_for_bytes(data))


def ensure_default_tex(user_id: str, project_id: str, default_content: str) -> None:
    """Create main.tex for a new project if it doesn't exist."""
    try:
        read_file(user_id, project_id, "main.tex")
    except FileNotFoundError:
        write_file_text(user_id, project_id, "main.tex", default_content)
