"""The stored copies that let a code project move between cloud and computer.

Two archives per project, next to its other files in S3:

    mirror  the computer's files, refreshed whenever they change. Shown while
            the computer is off, and put into the sandbox on the way back.
    cloud   the sandbox's files as they were when the computer was connected.
            Tells, on the way back, which sandbox files are safe to replace.

Sandboxes are reached only with calls every existing one already supports, so
nothing needs rebuilding.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import shlex
import time
import uuid
import zipfile
import zlib
from pathlib import Path

from botocore.exceptions import ClientError

from app.config import settings
from app.connector import files
from app.services import s3_store
from app.services.sandbox_client import SandboxUnavailable

MIRROR, CLOUD = "mirror", "cloud"

_MAX_READ = 2 * 1024 * 1024  # same as the sandbox's own file viewer
_INBOX = ".sagitra-sync"  # inside the workspace; both sides ignore it
_SCRIPT = base64.b64encode(zlib.compress(Path(files.__file__).read_bytes(), 9)).decode()


def _key(user_id: str, project_id: str, kind: str) -> str:
    return f"{s3_store._prefix(user_id, project_id)}.code-sync/{kind}.tar.gz"


async def save(user_id: str, project_id: str, kind: str, data: bytes) -> None:
    await asyncio.to_thread(files.manifest, data)  # never replace a good copy with a broken one
    await s3_store.aput_object_bytes(_key(user_id, project_id, kind), data, "application/gzip")


async def load(user_id: str, project_id: str, kind: str) -> bytes | None:
    if not settings.s3_bucket:
        return None
    try:
        return await s3_store.aget_object_bytes(_key(user_id, project_id, kind))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise


async def forget(user_id: str, project_id: str) -> None:
    for kind in (MIRROR, CLOUD):
        await s3_store.adelete_object(_key(user_id, project_id, kind))


# ── looking at the copy while the computer is off ────────────────────────────
def listing(data: bytes) -> dict:
    found, folders = [], set()
    for path, _, mtime, content in files.entries(data):
        if path == files.NOTE:
            continue
        found.append({"path": path, "size": len(content), "mtime": int(mtime)})
        parts = path.split("/")[:-1]
        folders.update("/".join(parts[:i + 1]) for i in range(len(parts)))
    return {"files": sorted(found, key=lambda f: f["path"]), "dirs": sorted(folders)}


def read(data: bytes, wanted: str) -> tuple[str | None, str | None]:
    """(content, None) or (None, why not)."""
    for path, _, _, content in files.entries(data):
        if path == wanted and path != files.NOTE:
            if len(content) > _MAX_READ:
                return None, "file too large"
            if b"\0" in content[:8000]:
                return None, "binary file"
            return content.decode("utf-8", "replace"), None
    return None, "not found"


def read_raw(data: bytes, wanted: str) -> bytes | None:
    return next((content for path, _, _, content in files.entries(data)
                 if path == wanted and path != files.NOTE), None)


# ── moving files in and out of a sandbox ─────────────────────────────────────
async def _run(client, sandbox_id: str, body: str) -> str:
    """Run Python in the sandbox, with `files` available to it."""
    program = (f"import zlib,base64,types;files=types.ModuleType('files');"
               f"exec(zlib.decompress(base64.b64decode('{_SCRIPT}')),files.__dict__)\n{body}")
    result = await client.exec(sandbox_id, f"python3 -c {shlex.quote(program)}", timeout=120)
    if result.get("exit_code") != 0:
        raise SandboxUnavailable(f"copy failed: {(result.get('stderr') or '').strip()[-300:]}")
    return result.get("stdout") or ""


async def capture(client, sandbox_id: str, user_id: str, project_id: str) -> bytes:
    """Copy the sandbox's files out, and remember them."""
    data = await fetch(client, sandbox_id)
    await save(user_id, project_id, CLOUD, data)
    return data


async def fetch(client, sandbox_id: str) -> bytes:
    """The sandbox's files, as an archive."""
    staged = f"/var/tmp/.sagitra-{uuid.uuid4().hex}.tgz"  # two can be made at once
    size = int(await _run(client, sandbox_id, (
        f"data,_=files.archive('.')\nopen('{staged}','wb').write(data)\nprint(len(data))")))
    step, parts = 600_000, []  # a command's output is cut at 1 MB
    for start in range(0, size, step):
        parts.append(base64.b64decode(await _run(client, sandbox_id, (
            f"f=open('{staged}','rb')\nf.seek({start})\nprint(base64.b64encode(f.read({step})).decode())"))))
    await _run(client, sandbox_id, f"import os\nos.remove('{staged}')")
    data = b"".join(parts)
    if len(data) != size:
        raise SandboxUnavailable("copy failed: the files arrived incomplete")
    return data


def to_zip(data: bytes, folder: str) -> tuple[bytes, list[str]]:
    """(a zip with everything inside `folder`, paths that were left out)."""
    out, left_out = io.BytesIO(), []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path, mode, mtime, content in files.entries(data):
            if path == files.NOTE:
                left_out = json.loads(content)
                continue
            # Zip can't hold dates before 1980.
            info = zipfile.ZipInfo(f"{folder}/{path}", time.gmtime(max(mtime, 315532800))[:6])
            info.external_attr = (0o100000 | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(info, content)
    return out.getvalue(), left_out


async def restore(client, sandbox_id: str, user_id: str, project_id: str) -> None:
    """Put a computer's files back into the sandbox, if any are waiting."""
    mirror = await load(user_id, project_id, MIRROR)
    if not mirror:
        return
    before = await load(user_id, project_id, CLOUD)
    last = await asyncio.to_thread(files.manifest, before) if before else {}
    encoded = base64.b64encode(mirror).decode()
    step = 4 * 1024 * 1024
    pieces = [encoded[i:i + step] for i in range(0, len(encoded), step)]
    for number, text in [*enumerate(pieces), ("last", json.dumps(last))]:
        resp = await client.call(sandbox_id, "supervisor", "fs/write", method="POST",
                                 json_body={"path": f"{_INBOX}/{number}", "content": text})
        if resp.status_code >= 400:
            raise SandboxUnavailable("copy failed: the sandbox refused the files")
    out = await _run(client, sandbox_id, (
        "import json,shutil\n"
        f"data=base64.b64decode(''.join(open('{_INBOX}/%d'%i).read() for i in range({len(pieces)})))\n"
        f"last=json.load(open('{_INBOX}/last'))\n"
        "report=files.apply('.',data,last,False)\n"
        f"shutil.rmtree('{_INBOX}')\n"
        "print({k:len(v) for k,v in report.items()})"))
    print(f"[code_sync] {sandbox_id} took back a computer's files: {out.strip()}")
    await forget(user_id, project_id)
