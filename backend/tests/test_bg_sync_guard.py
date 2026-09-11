"""_bg_sync_to_s3 compare-and-swap + target-exactness (Bugs 1e and 3c).

The writeback must (a) never re-resolve the compile target — that used to
resurrect deleted main.tex — and (b) skip its S3 write when the object
changed during the compile, instead of last-writer-wins clobbering a save.
"""

import os

from app.routers.compile import _bg_sync_to_s3
from app.services.s3_store import read_file_text, sync_to_cache
from tests.conftest import OWNER, PROJECT, project_key


def _cache(tmp_path):
    d = os.path.join(str(tmp_path), "cache", OWNER, PROJECT)
    os.makedirs(d, exist_ok=True)
    return d


class TestBgSyncGuard:
    def test_writeback_writes_when_etag_unchanged(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        state = sync_to_cache(OWNER, PROJECT, cache)

        _bg_sync_to_s3(
            OWNER, PROJECT, cache,
            "compiled content", "main.tex", state["main.tex"],
        )

        assert read_file_text(OWNER, PROJECT, "main.tex") == "compiled content"

    def test_writeback_skipped_when_s3_etag_moved(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        state = sync_to_cache(OWNER, PROJECT, cache)
        # A concurrent autosave lands DURING the compile.
        seeded_project["s3"].seed(project_key("main.tex"), "newer save wins")

        _bg_sync_to_s3(
            OWNER, PROJECT, cache,
            "stale compile-time content", "main.tex", state["main.tex"],
        )

        assert read_file_text(OWNER, PROJECT, "main.tex") == "newer save wins"

    def test_writeback_skipped_when_object_created_mid_compile(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        # Target absent at compile start (etag_before None), created during.
        seeded_project["s3"].seed(project_key("new.tex"), "peer created this")

        _bg_sync_to_s3(OWNER, PROJECT, cache, "compile copy", "new.tex", None)

        assert read_file_text(OWNER, PROJECT, "new.tex") == "peer created this"

    def test_writeback_uses_compiled_target_not_reresolved(self, seeded_project):
        """Delete main.tex from S3, compile chapter1.tex with file_path=None
        semantics (resolution already happened in the compiler and produced
        chapter1.tex). The writeback must touch ONLY chapter1.tex."""
        s3 = seeded_project["s3"]
        cache = _cache(seeded_project["storage"])
        s3.seed(project_key("chapter1.tex"), "\\begin{document}old")
        state = sync_to_cache(OWNER, PROJECT, cache)
        del s3.objects[project_key("main.tex")]

        _bg_sync_to_s3(
            OWNER, PROJECT, cache,
            "\\begin{document}compiled", "chapter1.tex", state["chapter1.tex"],
        )

        assert project_key("main.tex") not in s3.objects, "main.tex resurrected!"
        assert read_file_text(OWNER, PROJECT, "chapter1.tex") == "\\begin{document}compiled"

    def test_no_target_is_noop(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        before = dict(seeded_project["s3"].objects)
        _bg_sync_to_s3(OWNER, PROJECT, cache, "content", None, None)
        assert seeded_project["s3"].objects == before

    def test_pdf_synced_for_subdir_target(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        state = sync_to_cache(OWNER, PROJECT, cache)
        pdf_local = os.path.join(cache, "chapters", "intro.pdf")
        os.makedirs(os.path.dirname(pdf_local), exist_ok=True)
        with open(pdf_local, "wb") as f:
            f.write(b"%PDF-sub")
        seeded_project["s3"].seed(project_key("chapters/intro.tex"), "old")
        state = sync_to_cache(OWNER, PROJECT, cache)

        _bg_sync_to_s3(
            OWNER, PROJECT, cache,
            "new text", "chapters/intro.tex", state["chapters/intro.tex"],
        )

        assert seeded_project["s3"].objects[project_key("chapters/intro.pdf")] == b"%PDF-sub"

    def test_errors_do_not_raise(self, seeded_project, monkeypatch):
        import app.routers.compile as compile_mod
        cache = _cache(seeded_project["storage"])

        def boom(*a, **k):
            raise RuntimeError("s3 down")

        monkeypatch.setattr(compile_mod, "s3_head_etag", boom)
        # Must swallow (logged), not raise.
        _bg_sync_to_s3(OWNER, PROJECT, cache, "content", "main.tex", '"x"')
