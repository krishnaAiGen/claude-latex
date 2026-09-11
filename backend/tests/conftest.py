"""Shared fixtures for backend tests.

The centerpiece is FakeS3Client — an in-memory stand-in for the boto3 S3
client that s3_store lazily creates. It implements exactly the surface this
codebase uses (get/put/delete/copy/head/list/paginate/download_file) with
S3-accurate ETags (quoted MD5, matching `_etag_for_bytes`), so the whole
file/compile pipeline can be exercised without network or moto.

Tests can also register `before_list` hooks on the fake to deterministically
reproduce interleavings (e.g. an upload landing mid-`sync_to_cache`) that a
real S3 could only produce by luck.
"""

import hashlib
import io
import os

import pytest

from app.config import settings
import app.services.s3_store as s3_store


class FakeClientError(Exception):
    def __init__(self, code: str, operation: str = "GetObject"):
        self.response = {"Error": {"Code": code}}
        self.operation_name = operation
        super().__init__(f"{operation}: {code}")


class FakeS3Client:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        # Hooks let a test inject a mutation at a precise point inside an
        # s3_store operation (e.g. mid-pagination) to reproduce races.
        self.before_list_hooks: list = []

    # ── helpers for tests ─────────────────────────────────────────────
    def etag(self, key: str) -> str:
        return '"' + hashlib.md5(self.objects[key]).hexdigest() + '"'

    def seed(self, key: str, data: bytes | str) -> None:
        self.objects[key] = data.encode() if isinstance(data, str) else data

    # ── boto3 surface ─────────────────────────────────────────────────
    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self._client_error("NoSuchKey", "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body=b"", **kwargs):
        self.objects[Key] = Body if isinstance(Body, bytes) else bytes(Body)
        return {"ETag": self.etag(Key)}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self._client_error("404", "HeadObject")
        return {"ETag": self.etag(Key), "ContentLength": len(self.objects[Key])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)
        return {}

    def delete_objects(self, Bucket, Delete):
        for obj in Delete.get("Objects", []):
            self.objects.pop(obj["Key"], None)
        return {}

    def copy_object(self, Bucket, CopySource, Key):
        src = CopySource["Key"]
        if src not in self.objects:
            raise self._client_error("NoSuchKey", "CopyObject")
        self.objects[Key] = self.objects[src]
        return {}

    def download_file(self, Bucket, Key, Filename):
        if Key not in self.objects:
            raise self._client_error("404", "DownloadFile")
        os.makedirs(os.path.dirname(Filename), exist_ok=True)
        with open(Filename, "wb") as f:
            f.write(self.objects[Key])

    def list_objects_v2(self, Bucket, Prefix="", MaxKeys=1000, **kwargs):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))[:MaxKeys]
        contents = [
            {"Key": k, "Size": len(self.objects[k]), "ETag": self.etag(k)}
            for k in keys
        ]
        return {"Contents": contents, "KeyCount": len(contents)}

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        client = self

        class _Paginator:
            def paginate(self, Bucket, Prefix=""):
                for hook in list(client.before_list_hooks):
                    hook()
                yield client.list_objects_v2(Bucket=Bucket, Prefix=Prefix)

        return _Paginator()

    @staticmethod
    def _client_error(code: str, operation: str):
        from botocore.exceptions import ClientError
        return ClientError({"Error": {"Code": code}}, operation)


@pytest.fixture
def fake_s3(monkeypatch):
    """Install a FakeS3Client as s3_store's lazily-created client."""
    client = FakeS3Client()
    monkeypatch.setattr(s3_store, "_client", client)
    monkeypatch.setattr(settings, "s3_bucket", "test-bucket", raising=False)
    yield client
    monkeypatch.setattr(s3_store, "_client", None)


@pytest.fixture
def tmp_storage(monkeypatch, tmp_path):
    """Point settings.storage_dir (and thus the compile cache) at tmp_path."""
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path), raising=False)
    return tmp_path


OWNER = "u1"
PROJECT = "p1"


def project_key(path: str, owner: str = OWNER, project: str = PROJECT) -> str:
    return f"users/{owner}/projects/{project}/{path}"


@pytest.fixture
def seeded_project(fake_s3, tmp_storage):
    """A minimal compilable project in the fake bucket: main.tex + an asset."""
    fake_s3.seed(
        project_key("main.tex"),
        "\\documentclass{article}\\begin{document}hello\\end{document}",
    )
    fake_s3.seed(project_key("figure.gif"), b"GIF89a-fake-bytes")
    return {"owner": OWNER, "project": PROJECT, "s3": fake_s3, "storage": tmp_storage}
