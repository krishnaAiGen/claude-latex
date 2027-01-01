"""Workspace durability: S3 is the source of truth, the Docker volume is cache.

Same split the LaTeX side already uses (S3 authoritative, local dir materialized).
A sandbox can be reaped at any time; anything not snapshotted is gone, so the
snapshot path is the one that must never silently do nothing.

Cost control matters here: a `node_modules` tree is both enormous and perfectly
reproducible from a lockfile, so it is excluded. We tar *inside* the container
with the excludes applied, then pull only the resulting archive out — the junk
never crosses the Docker socket at all.
"""
from __future__ import annotations

import asyncio
import gzip
import io
import os
import tarfile
from functools import partial
from pathlib import Path

from app.config import settings
from app.docker_api import DockerClient, DockerError
from app.docker_runtime import HOME_PATH, WORKSPACE_PATH, container_name_for, sandbox_id_for

# Regenerable from lockfiles, or pure build output. Excluded from snapshots.
SNAPSHOT_EXCLUDES = [
    "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache",
    ".pytest_cache", ".next", "dist", "build", ".ruff_cache", ".turbo",
    ".cache", "target", ".gradle", "vendor",
]

# Staged on the container's writable layer, NOT in /tmp.
#
# /tmp is a tmpfs mount, and Docker's archive endpoint cannot read from a mount
# point — `GET /containers/{id}/archive` answers "Could not find the file" for a
# path that plainly exists inside the container. Staging there made every
# snapshot fail silently, which meant a reaped sandbox lost all of its work.
# /var/tmp is on the overlay, so the archive endpoint can read it.
_SNAPSHOT_TMP = "/var/tmp/.sagittra-snapshot.tgz"


def _s3_key(user_id: str, project_id: str) -> str:
    return f"{settings.s3_prefix}/{user_id}/{project_id}/workspace.tar.gz"


def _local_snapshot(sandbox_id: str) -> Path | None:
    """Where the snapshot lives when it is kept in a folder instead of S3."""
    return Path(settings.snapshot_dir) / f"{sandbox_id}.tar.gz" if settings.snapshot_dir else None


def _write_whole(target: Path, payload: bytes) -> None:
    """Replace the file in one step, so a crash never leaves half a snapshot."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial_file = target.with_suffix(".partial")
    partial_file.write_bytes(payload)
    os.replace(partial_file, target)


async def forget_snapshot(sandbox_id: str) -> None:
    if target := _local_snapshot(sandbox_id):
        target.unlink(missing_ok=True)
        _chats_file(target).unlink(missing_ok=True)


# The agent's conversations live in the sandbox's home, not its workspace. S3 never
# had them; a local backup without them would lose every chat.
_CHATS_PATH = f"{HOME_PATH}/.local/share/opencode"


def _chats_file(snapshot: Path) -> Path:
    return snapshot.with_name(snapshot.name.replace(".tar.gz", ".chats.tar.gz"))


async def save_chats(docker: DockerClient, sandbox_id: str) -> None:
    if not (target := _local_snapshot(sandbox_id)):
        return
    try:
        raw = await docker.get_archive(container_name_for(sandbox_id), _CHATS_PATH, settings.max_snapshot_mb << 20)
        await _to_thread(_write_whole, _chats_file(target), await _to_thread(gzip.compress, raw, 6))
    except (DockerError, OSError) as exc:
        print(f"[workspace] could not save the chats of {sandbox_id}: {exc!r}")


async def restore_chats(docker: DockerClient, container_id: str, sandbox_id: str) -> None:
    """Before the first start of a container whose home volume is new."""
    target = _local_snapshot(sandbox_id)
    if not target or not _chats_file(target).exists():
        return
    try:
        await docker.get_archive(container_id, f"{_CHATS_PATH}/opencode.db", settings.max_snapshot_mb << 20)
        return  # it has its own, and they are newer
    except DockerError as exc:
        if exc.status != 404:
            return
    try:
        raw = gzip.decompress(await _to_thread(_chats_file(target).read_bytes))
        await docker.put_archive(container_id, str(Path(_CHATS_PATH).parent), raw)
    except (DockerError, OSError) as exc:
        print(f"[workspace] could not restore the chats of {sandbox_id}: {exc!r}")


def _s3_client():
    import boto3
    return boto3.client("s3", region_name=settings.aws_region)


async def _to_thread(fn, *args, **kw):
    return await asyncio.get_running_loop().run_in_executor(None, partial(fn, *args, **kw))


# ── S3 ──────────────────────────────────────────────────────────────────────
async def s3_download(user_id: str, project_id: str) -> bytes | None:
    if target := _local_snapshot(sandbox_id_for(user_id, project_id)):
        return await _to_thread(target.read_bytes) if target.exists() else None
    if not settings.s3_bucket:
        return None

    def _get() -> bytes | None:
        client = _s3_client()
        try:
            resp = client.get_object(Bucket=settings.s3_bucket, Key=_s3_key(user_id, project_id))
            return resp["Body"].read()
        except client.exceptions.NoSuchKey:
            return None
        except Exception:  # noqa: BLE001 - a missing snapshot is not fatal
            return None

    return await _to_thread(_get)


async def s3_upload(user_id: str, project_id: str, payload: bytes) -> bool:
    if target := _local_snapshot(sandbox_id_for(user_id, project_id)):
        try:
            await _to_thread(_write_whole, target, payload)
            return True
        except OSError as exc:
            print(f"[workspace] could not write the snapshot of {project_id}: {exc!r}")
            return False
    if not settings.s3_bucket:
        return False

    def _put() -> bool:
        client = _s3_client()
        client.put_object(
            Bucket=settings.s3_bucket,
            Key=_s3_key(user_id, project_id),
            Body=payload,
            ContentType="application/gzip",
            # Workspaces are user source code; never leave them unencrypted.
            ServerSideEncryption="AES256",
        )
        return True

    try:
        return await _to_thread(_put)
    except Exception as exc:  # noqa: BLE001
        print(f"[workspace] S3 upload failed for {user_id}/{project_id}: {exc!r}")
        return False


# ── container <-> archive ───────────────────────────────────────────────────
async def snapshot_to_s3(docker: DockerClient, sandbox_id: str, user_id: str, project_id: str) -> bool:
    """Tar the workspace inside the container, pull it out, push it to S3."""
    name = container_name_for(sandbox_id)
    excludes = " ".join(f"--exclude={e!r}".replace("'", "") for e in SNAPSHOT_EXCLUDES)
    # --exclude patterns must come before the source for BSD/GNU tar agreement.
    cmd = f"rm -f {_SNAPSHOT_TMP}; tar czf {_SNAPSHOT_TMP} {excludes} -C {WORKSPACE_PATH} . 2>/dev/null; echo $?"

    try:
        code, out = await docker.exec_run(name, ["/bin/bash", "-lc", cmd])
    except DockerError as exc:
        print(f"[workspace] snapshot exec failed for {sandbox_id}: {exc!r}")
        return False
    # tar exits 1 on "file changed as we read it", which is routine with a live
    # sandbox and still produces a usable archive. Only a hard failure aborts.
    if code not in (0, 1):
        print(f"[workspace] snapshot tar failed for {sandbox_id}: exit={code} out={out[:200]}")
        return False

    max_bytes = settings.max_snapshot_mb * 1024 * 1024
    try:
        wrapper = await docker.get_archive(name, _SNAPSHOT_TMP, max_bytes)
    except DockerError as exc:
        if exc.status == 413:
            print(f"[workspace] snapshot for {sandbox_id} exceeds {settings.max_snapshot_mb}MB — skipped")
        else:
            print(f"[workspace] snapshot fetch failed for {sandbox_id}: {exc!r}")
        return False

    # get_archive always returns a tar; ours holds exactly one member, the .tgz.
    payload = _unwrap_single_member(wrapper)
    if payload is None:
        print(f"[workspace] snapshot archive for {sandbox_id} was empty")
        return False

    await docker.exec_run(name, ["/bin/bash", "-lc", f"rm -f {_SNAPSHOT_TMP}"])
    return await s3_upload(user_id, project_id, payload)


async def hydrate_from_s3(docker: DockerClient, container_id: str, user_id: str, project_id: str) -> bool:
    """Restore a previously snapshotted workspace into a fresh container."""
    payload = await s3_download(user_id, project_id)
    if not payload:
        return False
    try:
        raw_tar = gzip.decompress(payload)
    except OSError as exc:
        print(f"[workspace] snapshot for {user_id}/{project_id} is not valid gzip: {exc!r}")
        return False
    try:
        await docker.put_archive(container_id, WORKSPACE_PATH, raw_tar)
        return True
    except DockerError as exc:
        print(f"[workspace] hydrate failed for {user_id}/{project_id}: {exc!r}")
        return False


async def workspace_is_empty(docker: DockerClient, sandbox_id: str) -> bool:
    """True when the volume holds nothing but the git scaffolding."""
    try:
        _, out = await docker.exec_run(
            container_name_for(sandbox_id),
            ["/bin/bash", "-lc", f"ls -A {WORKSPACE_PATH} | grep -v '^.git$' | head -1"],
        )
        return not out.strip()
    except DockerError:
        return False


def _unwrap_single_member(tar_bytes: bytes) -> bytes | None:
    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r") as tar:
            for member in tar.getmembers():
                if member.isfile():
                    handle = tar.extractfile(member)
                    if handle:
                        return handle.read()
    except tarfile.TarError:
        return None
    return None


def seed_tar(files: dict[str, str]) -> bytes:
    """Build a tar for seeding a brand-new workspace from a template."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for path, content in files.items():
            payload = content.encode()
            info = tarfile.TarInfo(path.lstrip("/"))
            info.size = len(payload)
            info.mode = 0o644
            info.uid = 10001
            info.gid = 10001
            tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()
