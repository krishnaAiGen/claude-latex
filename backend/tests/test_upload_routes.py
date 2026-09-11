"""HTTP-level tests for the upload/delete surface of the files router (Bug 2).

Mounts ONLY the files router in a bare FastAPI app (importing app.main drags
in the whole agent stack) with auth/db dependencies overridden and the fake
S3 installed, so these run hermetically.

Locks in:
- single upload → S3 + compile cache + manifest all consistent
- ZIP extraction paths (root and parent_path)
- the SMART pre-delete of the boilerplate main.tex (the old code called a
  nonexistent function and swallowed the AttributeError, so the boilerplate
  always survived and won compile-target resolution over the ZIP's document)
- upload refreshing a live collab Y.Text (stale-buffer overwrite fix)
- zip-bomb guards still rejecting
"""

import io
import json
import os
import zipfile

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import app.routers.files as files_router
from app.db import get_db
from app.middleware.auth import get_current_user
from app.services.collab_session import CollabSession, _sessions
from app.services.compiler import _resolve_compile_target, get_cache_dir
from pycrdt import Doc
from tests.conftest import OWNER, PROJECT, project_key


def _register_live_session(monkeypatch) -> CollabSession:
    """Build an in-memory latex session and register it, with DB-touching
    snapshot persistence stubbed out (these tests must never reach Postgres).
    get_or_create_session returns registry hits without querying the DB, so
    the routes under test exercise their real code paths."""
    session = CollabSession(project_id=PROJECT, owner_id=OWNER, ydoc=Doc())

    async def _no_snapshot(self):
        return None

    monkeypatch.setattr(CollabSession, "snapshot_now", _no_snapshot)
    _sessions[(PROJECT, "latex")] = session
    return session

DEFAULT_MAIN = "\\documentclass{article}\\begin{document}boilerplate\\end{document}"


@pytest.fixture
async def client(fake_s3, tmp_storage, monkeypatch):
    test_app = FastAPI()
    test_app.include_router(files_router.router, prefix="/api")

    async def fake_owner(db, project_id, user_id):
        return OWNER

    monkeypatch.setattr(files_router, "_get_owner_id", fake_owner)
    test_app.dependency_overrides[get_current_user] = lambda: {"id": OWNER}

    async def no_db():
        yield None

    test_app.dependency_overrides[get_db] = no_db

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    _sessions.clear()


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _upload(name: str, data: bytes, parent: str = ""):
    return {
        "files": {"file": (name, data)},
        "data": {"parent_path": parent},
    }


class TestSingleUpload:
    async def test_writes_s3_cache_and_manifest(self, client, fake_s3, tmp_storage):
        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload",
            **_upload("figure.gif", b"GIF89a-data"),
        )
        assert res.status_code == 200
        assert fake_s3.objects[project_key("figure.gif")] == b"GIF89a-data"

        cache = get_cache_dir(OWNER, PROJECT)
        with open(os.path.join(cache, "figure.gif"), "rb") as f:
            assert f.read() == b"GIF89a-data"
        with open(os.path.join(cache, ".manifest.json")) as f:
            manifest = json.load(f)
        assert manifest["figure.gif"] == fake_s3.etag(project_key("figure.gif"))

    async def test_oversized_upload_rejected(self, client):
        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload",
            **_upload("big.bin", b"x" * (files_router.MAX_UPLOAD_BYTES + 1)),
        )
        assert res.status_code == 413


class TestZipUpload:
    async def test_extracts_to_root_and_parent(self, client, fake_s3):
        z = _zip_bytes({"paper.tex": b"\\documentclass{article}", "figs/plot.png": b"png"})
        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("proj.zip", z)
        )
        assert res.status_code == 200
        assert res.json()["extracted"] == 2
        assert project_key("paper.tex") in fake_s3.objects
        assert project_key("figs/plot.png") in fake_s3.objects

        z2 = _zip_bytes({"refs.bib": b"@article{}"})
        res2 = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("refs.zip", z2, parent="sub")
        )
        assert res2.status_code == 200
        assert project_key("sub/refs.bib") in fake_s3.objects

    async def test_predelete_boilerplate_maintex(self, client, fake_s3, tmp_storage):
        """ZIP with its own \\documentclass entry point, no main.tex, at root
        → the boilerplate main.tex is deleted and the ZIP's document wins
        compile-target resolution."""
        fake_s3.seed(project_key("main.tex"), DEFAULT_MAIN)
        z = _zip_bytes({
            "paper.tex": b"\\documentclass{article}\\begin{document}real\\end{document}",
            "figure.gif": b"GIF89a",
        })

        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("proj.zip", z)
        )

        assert res.status_code == 200
        assert project_key("main.tex") not in fake_s3.objects
        cache = get_cache_dir(OWNER, PROJECT)
        target = _resolve_compile_target(cache, None)
        assert target.endswith("paper.tex")

    async def test_no_predelete_when_zip_has_maintex(self, client, fake_s3):
        fake_s3.seed(project_key("main.tex"), DEFAULT_MAIN)
        z = _zip_bytes({"main.tex": b"\\documentclass{article}zip version"})

        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("proj.zip", z)
        )

        assert res.status_code == 200
        # Overwritten by extraction, not deleted.
        assert fake_s3.objects[project_key("main.tex")] == b"\\documentclass{article}zip version"

    async def test_no_predelete_for_assets_only_zip(self, client, fake_s3):
        """An images/bib ZIP must NEVER delete the user's document."""
        fake_s3.seed(project_key("main.tex"), DEFAULT_MAIN)
        z = _zip_bytes({"plot.png": b"png", "refs.bib": b"@book{}"})

        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("assets.zip", z)
        )

        assert res.status_code == 200
        assert fake_s3.objects[project_key("main.tex")].decode() == DEFAULT_MAIN

    async def test_no_predelete_when_uploading_into_subfolder(self, client, fake_s3):
        fake_s3.seed(project_key("main.tex"), DEFAULT_MAIN)
        z = _zip_bytes({"paper.tex": b"\\documentclass{article}"})

        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("proj.zip", z, parent="archive")
        )

        assert res.status_code == 200
        assert project_key("main.tex") in fake_s3.objects
        assert project_key("archive/paper.tex") in fake_s3.objects

    async def test_zip_bomb_guards_still_reject(self, client):
        many = {f"f{i}.txt": b"x" for i in range(files_router.MAX_FILE_COUNT + 1)}
        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("bomb.zip", _zip_bytes(many))
        )
        assert res.status_code == 400

    async def test_traversal_entry_rejected(self, client):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../evil.tex", "x")
        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload", **_upload("evil.zip", buf.getvalue())
        )
        assert res.status_code == 400


class TestCollabRefresh:
    async def test_upload_refreshes_live_ytext(self, client, fake_s3, monkeypatch):
        """A live Y.Text holding stale content must converge on the uploaded
        bytes — otherwise the next compile ships the stale buffer and
        overwrites the upload in S3."""
        session = _register_live_session(monkeypatch)
        session.replace_file_text("main.tex", "stale editor buffer")

        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload",
            **_upload("main.tex", b"\\documentclass{article}uploaded"),
        )

        assert res.status_code == 200
        assert session.materialize_file_text("main.tex") == "\\documentclass{article}uploaded"

    async def test_upload_does_not_create_ytext_for_unopened_file(self, client, fake_s3, monkeypatch):
        session = _register_live_session(monkeypatch)
        res = await client.post(
            f"/api/projects/{PROJECT}/files/upload",
            **_upload("never-opened.tex", b"content"),
        )
        assert res.status_code == 200
        assert not session.has_file("never-opened.tex")


class TestDeleteRoute:
    async def test_delete_purges_all_stores_and_returns_primary(self, client, fake_s3, tmp_storage, monkeypatch):
        fake_s3.seed(project_key("main.tex"), DEFAULT_MAIN)
        fake_s3.seed(project_key("chapter1.tex"), "\\documentclass{article}\\begin{document}ch1\\end{document}")
        session = _register_live_session(monkeypatch)
        session.replace_file_text("main.tex", DEFAULT_MAIN)

        res = await client.delete(f"/api/projects/{PROJECT}/files/main.tex")

        assert res.status_code == 200
        body = res.json()
        assert body["deleted"] == "main.tex"
        assert body["primary_tex"] == "chapter1.tex"
        assert project_key("main.tex") not in fake_s3.objects
        assert not session.has_file("main.tex")

    async def test_delete_last_tex_returns_none_primary(self, client, fake_s3, monkeypatch):
        _register_live_session(monkeypatch)
        fake_s3.seed(project_key("main.tex"), DEFAULT_MAIN)
        res = await client.delete(f"/api/projects/{PROJECT}/files/main.tex")
        assert res.status_code == 200
        assert res.json()["primary_tex"] is None
