"""CollabSession.remove_file — the Y.Doc half of an authoritative delete
(Bug 3: deleted main.tex resurrecting from the CRDT).
"""

from pycrdt import Doc, Map, Text

from app.services.collab_session import (
    LATEX_FILES_KEY,
    LATEX_ROOT_KEY,
    CollabSession,
)


def _session(**files: str) -> CollabSession:
    ydoc = Doc()
    fmap = ydoc.get(LATEX_FILES_KEY, type=Map)
    with ydoc.transaction():
        for path, text in files.items():
            fmap[path] = Text(text)
    return CollabSession(project_id="p1", owner_id="u1", ydoc=ydoc)


class TestRemoveFile:
    def test_removes_entry_and_returns_update(self):
        s = _session(**{"main.tex": "hello", "chapter1.tex": "ch1"})

        update = s.remove_file("main.tex")

        assert update
        assert s.materialize_file_text("main.tex") == ""
        assert s.materialize_file_text("chapter1.tex") == "ch1"
        assert "main.tex" not in s.ydoc.get(LATEX_FILES_KEY, type=Map)

    def test_folder_removes_children(self):
        s = _session(**{
            "chapters/intro.tex": "i",
            "chapters/end.tex": "e",
            "main.tex": "m",
        })

        update = s.remove_file("chapters")

        assert update
        fmap = s.ydoc.get(LATEX_FILES_KEY, type=Map)
        assert "chapters/intro.tex" not in fmap
        assert "chapters/end.tex" not in fmap
        assert "main.tex" in fmap

    def test_missing_path_is_noop(self):
        s = _session(**{"main.tex": "m"})
        assert s.remove_file("nope.tex") is None
        assert s.remove_file("") is None

    def test_prefix_does_not_overmatch(self):
        # Deleting "chap" must not remove "chapters/intro.tex" or "chap.tex.bak".
        s = _session(**{"chapters/intro.tex": "i", "chapx.tex": "x"})
        assert s.remove_file("chap") is None

    def test_update_purges_peer_docs(self):
        """The broadcast update must delete the file on peers' replicas too."""
        s = _session(**{"main.tex": "hello"})
        peer = Doc()
        peer.apply_update(s.ydoc.get_update(b"\x00"))
        assert str(peer.get(LATEX_FILES_KEY, type=Map)["main.tex"]) == "hello"

        update = s.remove_file("main.tex")
        peer.apply_update(update)

        assert "main.tex" not in peer.get(LATEX_FILES_KEY, type=Map)

    def test_cold_snapshot_rehydration_stays_deleted(self):
        """Simulate: delete main.tex → snapshot state → server restart →
        hydration. The ghost must not come back."""
        s = _session(**{"main.tex": "hello", "chapter1.tex": "ch1"})
        s.remove_file("main.tex")
        snapshot = s.ydoc.get_update(b"\x00")

        rehydrated = Doc()
        rehydrated.apply_update(snapshot)
        fmap = rehydrated.get(LATEX_FILES_KEY, type=Map)
        assert "main.tex" not in fmap
        assert str(fmap["chapter1.tex"]) == "ch1"

    def test_legacy_source_text_cleared_for_maintex(self):
        """Pre-per-file snapshots hold main.tex under the legacy "source"
        Y.Text; get_or_create_session migrates it back into files["main.tex"]
        on every cold hydration, so remove_file must clear it too."""
        ydoc = Doc()
        legacy = ydoc.get(LATEX_ROOT_KEY, type=Text)
        with ydoc.transaction():
            legacy += "legacy main.tex body"
        s = CollabSession(project_id="p1", owner_id="u1", ydoc=ydoc)

        update = s.remove_file("main.tex")

        assert update
        assert str(s.ydoc.get(LATEX_ROOT_KEY, type=Text)) == ""

    def test_bumps_pending_updates(self):
        s = _session(**{"main.tex": "m"})
        before = s.pending_updates
        s.remove_file("main.tex")
        assert s.pending_updates == before + 1
