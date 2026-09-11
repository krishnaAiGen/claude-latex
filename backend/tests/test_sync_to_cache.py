"""sync_to_cache manifest semantics, delete safety, and atomicity (Bug 2).

The upload-during-sync test reproduces the exact interleaving that used to
delete freshly uploaded assets from the compile working dir: the S3 listing
predated the upload while the manifest stamp did not.
"""

import json
import os
import threading

from app.services.s3_store import (
    _MANIFEST,
    _etag_for_bytes,
    set_manifest_entry,
    sync_to_cache,
)
from tests.conftest import OWNER, PROJECT, project_key


def _cache(tmp_path):
    d = os.path.join(str(tmp_path), "cache", OWNER, PROJECT)
    os.makedirs(d, exist_ok=True)
    return d


def _manifest(cache_dir):
    with open(os.path.join(cache_dir, _MANIFEST)) as f:
        return json.load(f)


class TestSync:
    def test_first_sync_downloads_all(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        state = sync_to_cache(OWNER, PROJECT, cache)

        assert os.path.exists(os.path.join(cache, "main.tex"))
        assert os.path.exists(os.path.join(cache, "figure.gif"))
        assert set(state) == {"main.tex", "figure.gif"}
        assert _manifest(cache) == state

    def test_etag_match_skips_download(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        sync_to_cache(OWNER, PROJECT, cache)
        # Locally modify the file, keep the manifest entry — a matching ETag
        # must mean "trust local bytes" (this is how the just-compiled
        # client_content survives).
        with open(os.path.join(cache, "main.tex"), "w") as f:
            f.write("locally newer")
        sync_to_cache(OWNER, PROJECT, cache)
        with open(os.path.join(cache, "main.tex")) as f:
            assert f.read() == "locally newer"

    def test_s3_delete_removes_local(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        sync_to_cache(OWNER, PROJECT, cache)
        del seeded_project["s3"].objects[project_key("figure.gif")]

        sync_to_cache(OWNER, PROJECT, cache)

        assert not os.path.exists(os.path.join(cache, "figure.gif"))
        assert "figure.gif" not in _manifest(cache)

    def test_upload_during_sync_not_deleted(self, seeded_project):
        """A file uploaded after the sync's manifest read but around its S3
        listing must survive: it can never be in old_manifest (manifest is
        read first, under the lock), so step 4 cannot delete it."""
        cache = _cache(seeded_project["storage"])
        sync_to_cache(OWNER, PROJECT, cache)

        s3 = seeded_project["s3"]

        def mid_listing_upload():
            # Simulates the upload handler: S3 put + cache write + manifest
            # stamp. Runs from the paginator hook — i.e. *during* the sync's
            # S3 listing, after its manifest read. set_manifest_entry would
            # deadlock on the non-reentrant path if the lock weren't an RLock
            # held by this same thread — which is exactly the point: in the
            # locked world this interleaving can only happen same-thread.
            data = b"fresh-upload"
            s3.seed(project_key("new-figure.png"), data)
            with open(os.path.join(cache, "new-figure.png"), "wb") as f:
                f.write(data)
            set_manifest_entry(cache, "new-figure.png", _etag_for_bytes(data))

        s3.before_list_hooks.append(mid_listing_upload)
        try:
            sync_to_cache(OWNER, PROJECT, cache)
        finally:
            s3.before_list_hooks.clear()

        assert os.path.exists(os.path.join(cache, "new-figure.png"))
        # And a follow-up sync (fresh manifest vs fresh listing) keeps it too.
        sync_to_cache(OWNER, PROJECT, cache)
        assert os.path.exists(os.path.join(cache, "new-figure.png"))

    def test_compile_artifacts_survive_sync(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        sync_to_cache(OWNER, PROJECT, cache)
        with open(os.path.join(cache, "main.pdf"), "wb") as f:
            f.write(b"%PDF")
        sync_to_cache(OWNER, PROJECT, cache)
        assert os.path.exists(os.path.join(cache, "main.pdf"))


class TestManifestAtomicity:
    def test_manifest_never_truncated(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        sync_to_cache(OWNER, PROJECT, cache)
        manifest_path = os.path.join(cache, _MANIFEST)
        # os.replace is atomic: at any observable moment the manifest parses.
        raw = open(manifest_path).read()
        json.loads(raw)

    def test_concurrent_set_manifest_entry_keeps_both(self, seeded_project):
        cache = _cache(seeded_project["storage"])
        sync_to_cache(OWNER, PROJECT, cache)

        errors = []

        def stamp(name):
            try:
                for i in range(50):
                    set_manifest_entry(cache, name, f'"etag-{i}"')
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=stamp, args=(f"file{n}.tex",)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        manifest = _manifest(cache)
        for n in range(4):
            assert manifest.get(f"file{n}.tex") == '"etag-49"'
        # Pre-existing entries from the sync must not have been discarded.
        assert "main.tex" in manifest
