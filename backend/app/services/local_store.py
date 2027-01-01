"""Project files on local disk, behind the part of the boto3 S3 API we use.

The local edition has no S3. Rather than give every caller a second code path,
`s3_store.get_s3()` returns this object, which answers the same calls with the
same response shapes and the same ClientError codes.

Keys map onto a directory tree, so `users/<id>/projects/<id>/main.tex` is a real
file a person can find and copy. Two kinds of key need care:
  * a folder marker ("figures/") is stored as a small hidden file in the folder;
  * path segments that mean something to the filesystem ("..", "", ".") are
    escaped, so no key can reach outside the root.

One limit S3 does not have: `a` and `a/b` cannot both exist. A write that would
need both fails with KeyConflict.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
from pathlib import Path

from botocore.exceptions import ClientError

_FOLDER_MARKER = "%folder"
_SPECIAL = {"": "%empty", ".": "%dot", "..": "%dotdot"}
_SPECIAL_BACK = {v: k for k, v in _SPECIAL.items()}


def _error(code: str, operation: str, key: str = "") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": f"{code}: {key}"}}, operation)


def _escape(segment: str) -> str:
    return _SPECIAL.get(segment) or segment.replace("%", "%25").replace("\0", "%00")


def _unescape(name: str) -> str:
    if name in _SPECIAL_BACK:
        return _SPECIAL_BACK[name]
    return name.replace("%00", "\0").replace("%25", "%")


class LocalStore:
    def __init__(self, root: str | os.PathLike):
        self._root = Path(root)
        self._objects = self._root / "objects"
        # Uploads are written here and moved into place, so a listing or a crash
        # never sees half a file. Same filesystem, or the move is not atomic.
        self._incoming = self._root / "incoming"
        self._objects.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(self._incoming, ignore_errors=True)
        self._incoming.mkdir(parents=True)
        # Removing an emptied folder must not race a write creating a file in it.
        self._lock = threading.RLock()
        self._etags: dict[str, tuple[tuple[int, int, int], str]] = {}

    # ── keys ↔ paths ──────────────────────────────────────────────────────
    def _path(self, key: str) -> Path:
        *folders, name = key.split("/")
        # Only a TRAILING empty segment marks a folder.
        leaf = _FOLDER_MARKER if name == "" and folders else _escape(name)
        return self._objects.joinpath(*(_escape(f) for f in folders), leaf)

    def _key(self, path: str) -> str:
        *folders, name = os.path.relpath(path, self._objects).split(os.sep)
        leaf = "" if name == _FOLDER_MARKER else _unescape(name)
        return "/".join([*(_unescape(f) for f in folders), leaf])

    def _etag(self, path: str) -> str:
        """Quoted MD5, as S3 gives a single-part upload. sync_to_cache compares it."""
        st = os.stat(path)
        stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        known = self._etags.get(path)
        if known and known[0] == stamp:
            return known[1]
        with open(path, "rb") as f:
            etag = f'"{hashlib.file_digest(f, "md5").hexdigest()}"'
        self._etags[path] = (stamp, etag)
        return etag

    def _objects_under(self, prefix: str) -> list[tuple[str, str]]:
        """(key, path) for every object whose key starts with `prefix`, in key order."""
        folder = prefix.rpartition("/")[0]
        start = self._objects.joinpath(*(_escape(s) for s in folder.split("/"))) if folder else self._objects
        found = []
        for base, _, names in os.walk(start):
            for name in names:
                path = os.path.join(base, name)
                key = self._key(path)
                if key.startswith(prefix):
                    found.append((key, path))
        return sorted(found)

    # ── the boto3 surface ─────────────────────────────────────────────────
    def get_object(self, Bucket: str, Key: str) -> dict:
        try:
            body = open(self._path(Key), "rb")
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise _error("NoSuchKey", "GetObject", Key) from None
        return {"Body": body, "ContentLength": os.fstat(body.fileno()).st_size}

    def put_object(self, Bucket: str, Key: str, Body=b"", **_) -> dict:
        data = Body.read() if hasattr(Body, "read") else bytes(Body)
        fd, tmp = tempfile.mkstemp(dir=self._incoming)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            self._move_in(tmp, Key, "PutObject")
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return {"ETag": f'"{hashlib.md5(data).hexdigest()}"'}

    def _move_in(self, tmp: str, key: str, operation: str) -> None:
        path = self._path(key)
        with self._lock:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, path)
            except (FileExistsError, NotADirectoryError, IsADirectoryError):
                raise _error("KeyConflict", operation, key) from None

    def head_object(self, Bucket: str, Key: str) -> dict:
        path = self._path(Key)
        if not path.is_file():
            raise _error("404", "HeadObject", Key)
        return {"ETag": self._etag(str(path)), "ContentLength": path.stat().st_size}

    def delete_object(self, Bucket: str, Key: str) -> dict:
        path = self._path(Key)
        with self._lock:
            if path.is_file():
                path.unlink()
                self._etags.pop(str(path), None)
                for folder in path.parents:
                    if folder == self._objects:
                        break
                    try:
                        folder.rmdir()  # refuses unless empty
                    except OSError:
                        break
        return {}

    def delete_objects(self, Bucket: str, Delete: dict) -> dict:
        for obj in Delete.get("Objects", []):
            self.delete_object(Bucket, obj["Key"])
        return {}

    def copy_object(self, Bucket: str, CopySource: dict, Key: str) -> dict:
        source = self._path(CopySource["Key"])
        if not source.is_file():
            raise _error("NoSuchKey", "CopyObject", CopySource["Key"])
        fd, tmp = tempfile.mkstemp(dir=self._incoming)
        os.close(fd)
        try:
            shutil.copyfile(source, tmp)
            self._move_in(tmp, Key, "CopyObject")
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return {}

    def download_file(self, Bucket: str, Key: str, Filename: str) -> None:
        source = self._path(Key)
        if not source.is_file():
            raise _error("404", "HeadObject", Key)
        shutil.copyfile(source, Filename)

    def list_objects_v2(self, Bucket: str, Prefix: str = "", MaxKeys: int | None = None) -> dict:
        contents = []
        for key, path in self._objects_under(Prefix)[:MaxKeys]:
            try:
                contents.append({"Key": key, "Size": os.path.getsize(path), "ETag": self._etag(path)})
            except FileNotFoundError:
                continue  # deleted while listing
        return {"KeyCount": len(contents), **({"Contents": contents} if contents else {})}

    def get_paginator(self, operation: str) -> "_OnePage":
        if operation != "list_objects_v2":
            raise NotImplementedError(operation)
        return _OnePage(self)


class _OnePage:
    def __init__(self, store: LocalStore):
        self._store = store

    def paginate(self, Bucket: str, Prefix: str = ""):
        yield self._store.list_objects_v2(Bucket, Prefix)
