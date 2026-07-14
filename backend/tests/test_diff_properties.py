"""Property-based + targeted tests for the diff/CRDT apply path (editor-mode Area D).

This is the net for the reported bug and its unseen siblings:

    "AI writes the right thing, but deleting that and adding in its place
     becomes a problem."

That flow exercises three pieces that must agree:
  * `apply_udiff`         — anchors a hunk against the CURRENT doc (4-tier cascade)
  * `minimal_char_edits`  — turns (old -> new) into localized character splices
  * CollabSession splice  — applies those splices to a live pycrdt Y.Text

Rather than a handful of hand-picked cases, we assert INVARIANTS over randomized
inputs (hypothesis). A single counterexample is a real bug, not a style nit.

Run:
    pytest backend/tests/test_diff_properties.py
"""
import os
import sys

import pytest
from hypothesis import given, settings, strategies as st
from pycrdt import Doc, Map, Text

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.services.collab_session as cs  # noqa: E402
from app.services.udiff import (  # noqa: E402
    apply_udiff,
    minimal_char_edits,
    parse_udiff,
)


def _apply_char_edits(old: str, edits):
    """Apply (start, end, repl) edits exactly as CollabSession does: high offset
    first, so earlier offsets stay valid."""
    s = old
    for start, end, repl in sorted(edits, reverse=True):
        s = s[:start] + repl + s[end:]
    return s


# Text that mimics LaTeX source: newlines, backslashes, braces, unicode, dups.
_LATEX_CHARS = st.text(
    alphabet=st.sampled_from(list("abcXYZ \n\t\\{}%$_^&#áβ→")), max_size=120
)


# ── INVARIANT 1: minimal_char_edits is exact (the CRDT-safety core) ───────────
# If this ever fails, the "splice into live Y.Text" path corrupts documents.

@settings(max_examples=400)
@given(old=_LATEX_CHARS, new=_LATEX_CHARS)
def test_char_edits_roundtrip(old, new):
    edits = minimal_char_edits(old, new)
    assert _apply_char_edits(old, edits) == new


@settings(max_examples=400)
@given(old=_LATEX_CHARS, new=_LATEX_CHARS)
def test_char_edits_ranges_are_wellformed(old, new):
    """Ranges must be in OLD coordinates, ascending, non-overlapping — the
    precondition for applying them in reverse without clobbering neighbors."""
    edits = sorted(minimal_char_edits(old, new))
    prev_end = -1
    for start, end, _repl in edits:
        assert 0 <= start <= end <= len(old)
        assert start >= prev_end  # non-overlapping, ascending
        prev_end = end


@settings(max_examples=200)
@given(text=_LATEX_CHARS)
def test_char_edits_noop_is_empty(text):
    assert minimal_char_edits(text, text) == []


# ── INVARIANT 2: the two apply paths never diverge ───────────────────────────
# apply_udiff produces `result.document`; the CRDT path derives splices from
# (current -> result.document). They MUST land on the same text, or peers and
# the compiler see different documents.

_DOC = """\
\\documentclass{article}
\\begin{document}
\\section{Introduction}
Recent advances in transformers have shown promise.
However, scaling remains an open challenge.
\\section{Related Work}
Prior work explored several directions.
\\end{document}
"""

_UDIFFS = [
    # plain replace
    "@@ @@\n Recent advances in transformers have shown promise.\n-However, scaling remains an open challenge.\n+However, scaling to long contexts remains open.",
    # pure insertion (no deletion)
    "@@ @@\n \\section{Introduction}\n+New opening sentence.\n Recent advances in transformers have shown promise.",
    # pure deletion
    "@@ @@\n-Prior work explored several directions.\n \\end{document}",
]


@pytest.mark.parametrize("udiff", _UDIFFS)
def test_udiff_and_splice_paths_agree(udiff):
    hunks = parse_udiff(udiff)
    expected = apply_udiff(_DOC, hunks).document
    splices = minimal_char_edits(_DOC, expected)
    assert _apply_char_edits(_DOC, splices) == expected


# ── The reported bug, at the CRDT layer: delete-then-replace-in-place ─────────

class _Sess:
    """Build a real pycrdt-backed CollabSession with one file open."""

    def __init__(self, path: str, text: str):
        self.doc = Doc()
        files = self.doc.get(cs.LATEX_FILES_KEY, type=Map)
        files[path] = Text(text)
        self.sess = cs.CollabSession(
            project_id="p", owner_id="u", ydoc=self.doc, kind="latex"
        )
        self.path = path

    def text(self) -> str:
        return self.sess.materialize_file_text(self.path)


def test_replace_ai_inserted_block_in_place():
    """AI previously inserted a paragraph; now a diff deletes that paragraph and
    inserts a different one at the same spot. The replacement must land and
    nothing must be left orphaned."""
    doc = (
        "\\section{Method}\n"
        "AI DRAFT: we use a simple baseline.\n"
        "\\section{Results}\n"
    )
    s = _Sess("main.tex", doc)
    udiff = (
        "@@ @@\n"
        " \\section{Method}\n"
        "-AI DRAFT: we use a simple baseline.\n"
        "+We adopt a contrastive objective with hard negatives.\n"
        " \\section{Results}\n"
    )
    update, result = s.sess.apply_udiff_to_file("main.tex", udiff, fallback_text=doc)
    assert result.failed == [], "hunk should anchor cleanly"
    assert "AI DRAFT" not in s.text()
    assert "contrastive objective" in s.text()
    assert s.text() == (
        "\\section{Method}\n"
        "We adopt a contrastive objective with hard negatives.\n"
        "\\section{Results}\n"
    )


def test_delete_block_then_type_replacement_survives_concurrent_edit():
    """The multiplayer version: while the AI's replace is anchored, a human is
    editing a DIFFERENT, untouched region. The human's edit must survive (this
    is the whole reason splices are localized rather than a full replace)."""
    doc = (
        "\\section{Intro}\n"
        "Human owns this line.\n"
        "\\section{Body}\n"
        "AI PLACEHOLDER text here.\n"
        "\\section{End}\n"
    )
    s = _Sess("main.tex", doc)
    ytext = s.doc.get(cs.LATEX_FILES_KEY, type=Map)["main.tex"]

    # Human appends to their own line (untouched by the AI hunk) concurrently.
    human_pos = doc.index("Human owns this line.") + len("Human owns this line.")
    ytext.insert(human_pos, " [edited]")

    udiff = (
        "@@ @@\n"
        " \\section{Body}\n"
        "-AI PLACEHOLDER text here.\n"
        "+Real content now.\n"
        " \\section{End}\n"
    )
    _u, result = s.sess.apply_udiff_to_file("main.tex", udiff, fallback_text=doc)
    assert result.failed == []
    final = s.text()
    assert "Human owns this line. [edited]" in final  # concurrent edit preserved
    assert "AI PLACEHOLDER" not in final
    assert "Real content now." in final


def test_duplicate_context_anchors_to_the_right_occurrence():
    """A subtle failure mode: the same placeholder line appears under two
    sections. A well-formed hunk with section context must edit the intended
    occurrence, not blindly replace the first match."""
    doc = (
        "\\section{Alpha}\n"
        "Placeholder.\n"
        "\\section{Beta}\n"
        "Placeholder.\n"
    )
    s = _Sess("main.tex", doc)
    udiff = (
        "@@ @@\n"
        " \\section{Beta}\n"
        "-Placeholder.\n"
        "+Beta is now written.\n"
    )
    _u, result = s.sess.apply_udiff_to_file("main.tex", udiff, fallback_text=doc)
    assert result.failed == []
    assert s.text() == (
        "\\section{Alpha}\n"
        "Placeholder.\n"          # Alpha's placeholder untouched
        "\\section{Beta}\n"
        "Beta is now written.\n"  # only Beta's changed
    )


def test_reapplying_same_udiff_is_idempotent_noop():
    """Accept the same edit twice (e.g. a resume/re-run): the second apply must
    be a no-op, not a double application or a spurious failure."""
    doc = "\\section{X}\nold line\n"
    s = _Sess("main.tex", doc)
    udiff = "@@ @@\n \\section{X}\n-old line\n+new line\n"
    s.sess.apply_udiff_to_file("main.tex", udiff, fallback_text=doc)
    first = s.text()
    update2, result2 = s.sess.apply_udiff_to_file("main.tex", udiff, fallback_text=first)
    assert update2 is None          # no-op: nothing to broadcast
    assert s.text() == first        # unchanged
