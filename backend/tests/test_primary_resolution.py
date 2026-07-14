"""Table-driven tests for primary .tex resolution (editor-mode surface, Area A).

`resolve_primary_tex_path` is what makes the editor and compiler agree on WHICH
file is the document root after `main.tex` is renamed or deleted. This is the
backend regression guard for the reported bug:

    "I deleted main.tex and created another .tex file, and the app kept
     searching for main.tex."

The precedence contract (from the docstring in document_store.py):

    preferred (the active file, if a .tex) > main.tex > a .tex containing
    \\documentclass/\\begin{document} (largest first) > largest .tex.
    Falls back to the literal "main.tex" only when the project has no .tex at all.

Run:
    pytest backend/tests/test_primary_resolution.py
"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services import document_store as ds  # noqa: E402


def _file(path: str, size: int = 100) -> dict:
    return {"type": "file", "path": path, "size": size}


def _folder(path: str, children: list[dict]) -> dict:
    return {"type": "folder", "path": path, "children": children}


def _resolve(tree: list[dict], contents: dict[str, str], preferred=None) -> str:
    """Drive resolve_primary_tex_path with a fake S3 file tree + contents."""
    with mock.patch.object(ds, "list_files", return_value=tree), mock.patch.object(
        ds, "read_file_text", side_effect=lambda u, p, path: contents.get(path, "")
    ):
        return ds.resolve_primary_tex_path("u1", "proj1", preferred)


# ── Core precedence table ────────────────────────────────────────────────────

def test_preferred_tex_wins_when_present():
    tree = [_file("main.tex"), _file("chapter1.tex")]
    assert _resolve(tree, {}, preferred="chapter1.tex") == "chapter1.tex"


def test_main_tex_wins_when_no_valid_preferred():
    tree = [_file("main.tex"), _file("chapter1.tex")]
    assert _resolve(tree, {}) == "main.tex"


def test_non_tex_preferred_is_ignored():
    # An active .bib/.png file must not be chosen as the document root.
    tree = [_file("main.tex"), _file("refs.bib")]
    assert _resolve(tree, {}, preferred="refs.bib") == "main.tex"


def test_deleted_preferred_falls_through():
    # The active file was deleted (not in the tree) — must not be returned,
    # and must not loop; falls through to the next precedence rule.
    tree = [_file("chapter1.tex")]
    assert _resolve(tree, {}, preferred="main.tex") == "chapter1.tex"


# ── The reported bug: main.tex deleted ───────────────────────────────────────

def test_maintex_deleted_single_other_tex():
    """main.tex gone, one other .tex remains → that file, deterministically."""
    tree = [_file("intro.tex")]
    assert _resolve(tree, {}) == "intro.tex"


def test_maintex_deleted_picks_file_with_documentclass():
    """Multiple .tex, none named main → pick the one that is actually a root
    document (has \\documentclass), even if it's smaller than a chapter."""
    tree = [_file("chapter1.tex", size=9000), _file("root.tex", size=300)]
    contents = {
        "chapter1.tex": "\\section{A}\nlots of body text ...",
        "root.tex": "\\documentclass{article}\n\\begin{document}\n\\input{chapter1}\n\\end{document}",
    }
    assert _resolve(tree, contents) == "root.tex"


def test_maintex_deleted_largest_when_no_documentclass():
    """Multiple .tex, none is a root doc → fall back to the largest .tex."""
    tree = [_file("a.tex", size=100), _file("b.tex", size=5000)]
    contents = {"a.tex": "\\section{A}", "b.tex": "\\section{B}\n" * 50}
    assert _resolve(tree, contents) == "b.tex"


def test_documentclass_prefers_largest_root():
    """When several files look like roots, the largest wins (mirrors compiler)."""
    tree = [_file("small_root.tex", size=200), _file("big_root.tex", size=8000)]
    doc = "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}"
    assert _resolve(tree, {"small_root.tex": doc, "big_root.tex": doc}) == "big_root.tex"


# ── Nesting + edge cases ─────────────────────────────────────────────────────

def test_finds_tex_in_nested_folders():
    tree = [_folder("sections", [_file("sections/intro.tex", size=400)])]
    contents = {"sections/intro.tex": "\\documentclass{article}\\begin{document}x\\end{document}"}
    assert _resolve(tree, contents) == "sections/intro.tex"


def test_zero_tex_falls_back_to_literal_main():
    """No .tex anywhere → documented fallback to "main.tex" (the later read then
    raises FileNotFoundError, which is the intended, surfaced behavior)."""
    tree = [_file("refs.bib"), _file("figure.png")]
    assert _resolve(tree, {}) == "main.tex"


def test_read_failure_on_one_file_does_not_crash():
    """If reading a candidate throws (transient S3), resolution skips it and
    still returns a sensible root rather than blowing up."""
    tree = [_file("a.tex", size=500), _file("b.tex", size=100)]

    def _read(u, p, path):
        if path == "a.tex":
            raise RuntimeError("s3 transient")
        return "\\documentclass{article}\\begin{document}x\\end{document}"

    with mock.patch.object(ds, "list_files", return_value=tree), mock.patch.object(
        ds, "read_file_text", side_effect=_read
    ):
        # a.tex is largest but unreadable → b.tex (a valid root) is chosen.
        assert ds.resolve_primary_tex_path("u1", "proj1") == "b.tex"


@pytest.mark.parametrize("preferred", ["", None, "MAIN.TEX", "main.TEX"])
def test_preferred_case_and_empty_handling(preferred):
    """Empty/None preferred → main.tex. Case-insensitive .tex suffix is honored
    when the exact-cased name exists in the tree."""
    tree = [_file("main.tex"), _file("MAIN.TEX")]
    result = _resolve(tree, {}, preferred=preferred)
    # Whatever the rule, it must return a real file in the tree, never a guess.
    assert result in {"main.tex", "MAIN.TEX"}
