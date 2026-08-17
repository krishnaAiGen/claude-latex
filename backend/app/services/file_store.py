"""File store - delegates to S3 with user+project scoped paths."""

import asyncio
import os

from app.services import s3_store


def _validate_segment(value: str, label: str) -> str:
    """Reject path segments that try to escape the project root.

    Called on filename / parent_path before any concatenation happens. Catches:
      - absolute paths (`/etc/passwd`, `C:\\…`)
      - parent-directory traversal (`..`, `foo/../bar`)
      - Windows-style backslash separators
      - NUL bytes (some filesystems / S3 misbehave)
    Allows ordinary slash-separated subpaths so callers can still write into
    nested folders like `chapters/intro.tex`.
    """
    if value is None:
        return ""
    if "\x00" in value or "\\" in value:
        raise ValueError(f"Invalid {label}: unsupported character")
    if value.startswith("/"):
        raise ValueError(f"Invalid {label}: absolute paths not allowed")
    # normpath collapses '..' segments but preserves leading ones if they'd
    # escape — that's the signal we want to reject.
    normalized = os.path.normpath(value) if value else ""
    if normalized == ".." or normalized.startswith("../") or "/../" in normalized:
        raise ValueError(f"Invalid {label}: path traversal not allowed")
    return normalized


def list_files(user_id: str, project_id: str) -> list[dict]:
    return s3_store.list_files(user_id, project_id)


def read_file(user_id: str, project_id: str, path: str) -> str:
    return s3_store.read_file_text(user_id, project_id, path)


def read_file_bytes(user_id: str, project_id: str, path: str) -> bytes:
    return s3_store.read_file(user_id, project_id, path)


def iter_project_files(user_id: str, project_id: str) -> list[tuple[str, bytes]]:
    return s3_store.iter_project_files(user_id, project_id)


def write_file(user_id: str, project_id: str, path: str, content: str) -> None:
    s3_store.write_file_text(user_id, project_id, path, content)


def write_file_bytes(user_id: str, project_id: str, path: str, data: bytes) -> str:
    """Write raw bytes to a full relative path (e.g. 'figures/diagram.png').

    The binary counterpart of `write_file`, which is str-only and would mangle a
    PNG through UTF-8. `save_upload` already writes bytes but forces a
    filename/parent split; agent tools have one whole path in hand, so this takes
    it directly and runs the same traversal validation. Returns the normalized path.
    """
    safe = _validate_segment(path, "path")
    if not safe or safe.endswith("/"):
        raise ValueError("Invalid path")
    s3_store.write_file(user_id, project_id, safe, data)
    return safe


def create_file(user_id: str, project_id: str, name: str, parent_path: str = "") -> str:
    rel = f"{parent_path}/{name}".lstrip("/") if parent_path else name
    s3_store.write_file_text(user_id, project_id, rel, "")
    return rel


def create_folder(user_id: str, project_id: str, name: str, parent_path: str = "") -> str:
    rel = f"{parent_path}/{name}".lstrip("/") if parent_path else name
    s3_store.create_folder(user_id, project_id, rel)
    return rel


def delete_path(user_id: str, project_id: str, path: str) -> None:
    s3_store.delete_file(user_id, project_id, path)


def rename_path(user_id: str, project_id: str, old_path: str, new_path: str) -> None:
    """Move a file or folder. Both paths are validated against traversal/escape
    before any S3 work; s3_store.rename_path handles the file-vs-folder split."""
    old_norm = _validate_segment(old_path, "old_path")
    new_norm = _validate_segment(new_path, "new_path")
    if not old_norm or not new_norm or new_norm.endswith("/"):
        raise ValueError("Invalid rename path")
    s3_store.rename_path(user_id, project_id, old_norm, new_norm)


def save_upload(user_id: str, project_id: str, filename: str, parent_path: str, data: bytes) -> str:
    # The zip-upload router does its own per-entry validation, but this is the
    # last common chokepoint for every upload path — defense in depth.
    safe_filename = _validate_segment(filename, "filename")
    safe_parent = _validate_segment(parent_path, "parent_path")
    if not safe_filename or safe_filename.endswith("/"):
        raise ValueError("Invalid filename")
    rel = f"{safe_parent}/{safe_filename}".lstrip("/") if safe_parent else safe_filename
    s3_store.upload_file(user_id, project_id, rel, data)
    return rel


# ── Async wrappers ────────────────────────────────────────────────────────────
# boto3 is synchronous; these run the blocking call on a worker thread so callers
# in `async def` code (HTTP routers, the WS handler, the editor agent's async
# tools) don't freeze the event loop — keeping the server able to serve other
# requests concurrently while S3 I/O is in flight. boto3 Clients are thread-safe.

async def alist_files(user_id: str, project_id: str) -> list[dict]:
    return await asyncio.to_thread(list_files, user_id, project_id)


async def aread_file(user_id: str, project_id: str, path: str) -> str:
    return await asyncio.to_thread(read_file, user_id, project_id, path)


async def aread_file_bytes(user_id: str, project_id: str, path: str) -> bytes:
    return await asyncio.to_thread(read_file_bytes, user_id, project_id, path)


async def aiter_project_files(user_id: str, project_id: str) -> list[tuple[str, bytes]]:
    return await asyncio.to_thread(iter_project_files, user_id, project_id)


async def awrite_file(user_id: str, project_id: str, path: str, content: str) -> None:
    await asyncio.to_thread(write_file, user_id, project_id, path, content)


async def awrite_file_bytes(user_id: str, project_id: str, path: str, data: bytes) -> str:
    return await asyncio.to_thread(write_file_bytes, user_id, project_id, path, data)


async def acreate_file(user_id: str, project_id: str, name: str, parent_path: str = "") -> str:
    return await asyncio.to_thread(create_file, user_id, project_id, name, parent_path)


async def acreate_folder(user_id: str, project_id: str, name: str, parent_path: str = "") -> str:
    return await asyncio.to_thread(create_folder, user_id, project_id, name, parent_path)


async def adelete_path(user_id: str, project_id: str, path: str) -> None:
    await asyncio.to_thread(delete_path, user_id, project_id, path)


async def arename_path(user_id: str, project_id: str, old_path: str, new_path: str) -> None:
    await asyncio.to_thread(rename_path, user_id, project_id, old_path, new_path)


async def asave_upload(user_id: str, project_id: str, filename: str, parent_path: str, data: bytes) -> str:
    return await asyncio.to_thread(save_upload, user_id, project_id, filename, parent_path, data)
