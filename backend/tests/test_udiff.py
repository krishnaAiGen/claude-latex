"""Unit tests for the tolerant udiff parser and 4-tier cascade applier.

Each tier of the cascade has a happy-path test and a drift test that exercises
the exact whitespace / indent / fuzzy condition that tier is responsible for.

Run as:
    python -m unittest backend/tests/test_udiff.py
or:
    pytest backend/tests/test_udiff.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.udiff import (  # noqa: E402
    Hunk,
    apply_udiff,
    minimal_char_edits,
    parse_udiff,
    render_hunks,
)


def _apply_char_edits(old: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply (start, end, replacement) edits the way CollabSession does: in
    reverse order so earlier offsets stay valid."""
    s = old
    for start, end, repl in sorted(edits, reverse=True):
        s = s[:start] + repl + s[end:]
    return s


DOC = """\
\\documentclass{article}
\\begin{document}

\\section{Introduction}
Recent advances in transformer architectures have shown promise.
However, scaling remains an open challenge.

\\section{Related Work}
Prior work has explored several directions.

\\end{document}
"""


class TestParser(unittest.TestCase):
    def test_parse_single_hunk(self):
        diff = """--- main.tex
+++ main.tex
@@ ... @@
 \\section{Introduction}
-Recent advances in transformer architectures have shown promise.
+Recent advances in transformers have shown remarkable promise.
 However, scaling remains an open challenge.
"""
        hunks = parse_udiff(diff)
        self.assertEqual(len(hunks), 1)
        self.assertEqual(hunks[0].file, "main.tex")
        self.assertEqual(
            hunks[0].pre_lines,
            [
                "\\section{Introduction}",
                "Recent advances in transformer architectures have shown promise.",
                "However, scaling remains an open challenge.",
            ],
        )
        self.assertEqual(
            hunks[0].post_lines,
            [
                "\\section{Introduction}",
                "Recent advances in transformers have shown remarkable promise.",
                "However, scaling remains an open challenge.",
            ],
        )

    def test_parse_strips_a_b_prefixes(self):
        diff = """--- a/main.tex
+++ b/main.tex
@@ ... @@
 line1
"""
        hunks = parse_udiff(diff)
        self.assertEqual(hunks[0].file, "main.tex")

    def test_parse_ignores_line_numbers_in_header(self):
        diff = """--- main.tex
+++ main.tex
@@ -42,5 +42,7 @@
 context
-old
+new
"""
        hunks = parse_udiff(diff)
        self.assertEqual(len(hunks), 1)
        self.assertEqual(hunks[0].pre_lines, ["context", "old"])
        self.assertEqual(hunks[0].post_lines, ["context", "new"])

    def test_parse_strips_markdown_fence(self):
        diff = """```diff
--- main.tex
+++ main.tex
@@ ... @@
 context
-old
+new
```"""
        hunks = parse_udiff(diff)
        self.assertEqual(len(hunks), 1)
        self.assertEqual(hunks[0].pre_lines, ["context", "old"])

    def test_parse_multiple_hunks(self):
        diff = """--- main.tex
+++ main.tex
@@ ... @@
 first
-a
+b
@@ ... @@
 second
-c
+d
"""
        hunks = parse_udiff(diff)
        self.assertEqual(len(hunks), 2)
        self.assertEqual(hunks[0].pre_lines, ["first", "a"])
        self.assertEqual(hunks[1].pre_lines, ["second", "c"])

    def test_parse_empty_input(self):
        self.assertEqual(parse_udiff(""), [])
        self.assertEqual(parse_udiff("no diff content here"), [])


class TestTierExact(unittest.TestCase):
    def test_exact_match_applies(self):
        diff = """--- main.tex
+++ main.tex
@@ ... @@
 \\section{Introduction}
-Recent advances in transformer architectures have shown promise.
+Recent advances in transformers have shown remarkable promise.
 However, scaling remains an open challenge.
"""
        hunks = parse_udiff(diff)
        result = apply_udiff(DOC, hunks)
        self.assertEqual(len(result.applied), 1)
        self.assertEqual(result.applied[0][1], "exact")
        self.assertIn("transformers have shown remarkable promise", result.document)
        self.assertNotIn("transformer architectures have shown promise", result.document)


class TestTierWsNormalized(unittest.TestCase):
    def test_extra_internal_spaces_in_context_line(self):
        # Hunk context line has different spacing than the doc.
        diff = """--- main.tex
+++ main.tex
@@ ... @@
 \\section{Introduction}
-Recent  advances  in  transformer  architectures  have shown promise.
+Recent advances in transformers have shown remarkable promise.
 However, scaling remains an open challenge.
"""
        hunks = parse_udiff(diff)
        result = apply_udiff(DOC, hunks)
        self.assertEqual(len(result.applied), 1)
        self.assertEqual(result.applied[0][1], "ws_normalized")
        self.assertIn("remarkable promise", result.document)


class TestTierIndentFlexible(unittest.TestCase):
    def test_zero_indent_in_hunk_doc_has_indent(self):
        # Doc has 4-space indent inside itemize; model emitted hunk at column 0.
        doc = """\\begin{itemize}
    \\item First point about $\\alpha$
    \\item Second point
\\end{itemize}
"""
        diff = """--- main.tex
+++ main.tex
@@ ... @@
\\item First point about $\\alpha$
\\item Second point
"""
        # Note: parse_udiff requires lines to start with space/+/-; this hunk
        # has unprefixed lines so they're treated as context. Then indent_flexible
        # should still match against the indented doc.
        hunks = parse_udiff(diff)
        # Force a tweak so there's something to change
        hunks = [
            Hunk(
                file="main.tex",
                pre_lines=[
                    "\\item First point about $\\alpha$",
                    "\\item Second point",
                ],
                post_lines=[
                    "\\item First point about $\\alpha$ and $\\beta$",
                    "\\item Second point",
                ],
                raw="",
            )
        ]
        result = apply_udiff(doc, hunks)
        self.assertEqual(len(result.applied), 1)
        self.assertEqual(result.applied[0][1], "indent_flexible")
        # Re-indentation: post lines should pick up the doc's 4-space indent
        self.assertIn("    \\item First point about $\\alpha$ and $\\beta$", result.document)
        self.assertIn("    \\item Second point", result.document)


class TestTierFuzzy(unittest.TestCase):
    def test_minor_textual_drift_in_context(self):
        # Doc has extra trailing words on the context line.
        doc = """\\section{Introduction}
The function $f(x)=x^2$ is continuous everywhere on the reals.
We will use this fact.
"""
        # Model dropped " everywhere on the reals." from context line.
        hunks = [
            Hunk(
                file=None,
                pre_lines=[
                    "\\section{Introduction}",
                    "The function $f(x) = x^2$ is continuous.",
                    "We will use this fact.",
                ],
                post_lines=[
                    "\\section{Introduction}",
                    "The function $f(x) = x^2$ is uniformly continuous.",
                    "We will use this fact.",
                ],
                raw="",
            )
        ]
        result = apply_udiff(doc, hunks)
        self.assertEqual(len(result.applied), 1)
        self.assertEqual(result.applied[0][1], "fuzzy")
        self.assertIn("uniformly continuous", result.document)

    def test_below_threshold_refused(self):
        doc = "completely unrelated content goes here"
        hunks = [
            Hunk(
                file=None,
                pre_lines=["wildly different anchor"],
                post_lines=["replacement"],
                raw="",
            )
        ]
        result = apply_udiff(doc, hunks)
        self.assertEqual(len(result.applied), 0)
        self.assertEqual(len(result.failed), 1)


class TestAmbiguityGuard(unittest.TestCase):
    def test_two_similar_regions_refuses_fuzzy(self):
        # Two near-identical paragraphs; fuzzy should refuse rather than guess.
        doc = """First paragraph mentions the algorithm briefly.

Second paragraph mentions the algorithm briefly.
"""
        hunks = [
            Hunk(
                file=None,
                pre_lines=["paragraph mentions the algorithm brefly."],  # typo
                post_lines=["paragraph mentions the new algorithm briefly."],
                raw="",
            )
        ]
        result = apply_udiff(doc, hunks)
        # Either it falls into ws/indent tiers (unlikely with typo) or fuzzy
        # refuses due to ambiguity. Both outcomes are acceptable; what we don't
        # want is a wrong guess being silently applied.
        if result.applied:
            # If it matched, it should be exact/ws because the typo is in pre only
            self.assertNotEqual(result.applied[0][1], "fuzzy")


class TestMultiHunk(unittest.TestCase):
    def test_three_hunks_applied_left_to_right(self):
        doc = """alpha
beta
gamma
delta
epsilon
"""
        hunks = [
            Hunk(file=None, pre_lines=["alpha"], post_lines=["ALPHA"], raw=""),
            Hunk(file=None, pre_lines=["gamma"], post_lines=["GAMMA"], raw=""),
            Hunk(file=None, pre_lines=["epsilon"], post_lines=["EPSILON"], raw=""),
        ]
        result = apply_udiff(doc, hunks)
        self.assertEqual(len(result.applied), 3)
        self.assertEqual(len(result.failed), 0)
        self.assertIn("ALPHA", result.document)
        self.assertIn("GAMMA", result.document)
        self.assertIn("EPSILON", result.document)
        # Beta and delta unchanged
        self.assertIn("beta", result.document)
        self.assertIn("delta", result.document)


class TestFailedHunk(unittest.TestCase):
    def test_failed_hunk_appears_in_failed_list(self):
        doc = "real document content"
        hunks = [
            Hunk(file=None, pre_lines=["real document content"], post_lines=["new content"], raw=""),
            Hunk(file=None, pre_lines=["nonexistent anchor xyz"], post_lines=["replacement"], raw=""),
        ]
        result = apply_udiff(doc, hunks)
        self.assertEqual(len(result.applied), 1)
        self.assertEqual(len(result.failed), 1)
        self.assertEqual(result.failed[0].pre_lines, ["nonexistent anchor xyz"])

    def test_empty_pre_lines_fails(self):
        # Pure-addition hunk with no anchor — caller should escalate to Sonnet.
        hunks = [Hunk(file=None, pre_lines=[], post_lines=["new line"], raw="")]
        result = apply_udiff("doc", hunks)
        self.assertEqual(len(result.applied), 0)
        self.assertEqual(len(result.failed), 1)


class TestEmbeddedDiffInNarrativeResponse(unittest.TestCase):
    """Tool-agent returns full narrative + diff in a ``` fence + BibTeX block.
    parse_udiff must stop at the closing fence and not swallow BibTeX content."""

    def test_diff_embedded_in_prose_with_bibtex(self):
        response = (
            "Found 6 relevant papers.\n"
            "Here is the diff:\n\n"
            "```\n"
            "--- main.tex\n"
            "+++ main.tex\n"
            "@@ ... @@\n"
            " \\section{Related Work}\n"
            "-Old sentence about prior work.\n"
            "+New sentence with \\cite{lewis2020}.\n"
            " \\section{Main Content}\n"
            "```\n\n"
            "## BibTeX\n\n"
            "```bibtex\n"
            "@inproceedings{lewis2020,\n"
            "  author = {Lewis et al.},\n"
            "}\n"
            "```\n"
        )
        hunks = parse_udiff(response)
        self.assertEqual(len(hunks), 1, "Should parse exactly one hunk, not swallow BibTeX")
        h = hunks[0]
        self.assertEqual(h.pre_lines, [
            "\\section{Related Work}",
            "Old sentence about prior work.",
            "\\section{Main Content}",
        ])
        self.assertEqual(h.post_lines, [
            "\\section{Related Work}",
            "New sentence with \\cite{lewis2020}.",
            "\\section{Main Content}",
        ])

    def test_bibtex_at_sign_not_mistaken_for_hunk_header(self):
        # @inproceedings should not trigger @@ parsing (it's not @@)
        response = (
            "--- main.tex\n"
            "+++ main.tex\n"
            "@@ ... @@\n"
            " context\n"
            "-old\n"
            "+new\n"
            "```\n"
            "@inproceedings{x,}\n"
        )
        hunks = parse_udiff(response)
        self.assertEqual(len(hunks), 1)
        self.assertNotIn("@inproceedings{x,}", hunks[0].pre_lines)


class TestRenderHunks(unittest.TestCase):
    def test_round_trip_renders_valid_diff(self):
        # render_hunks output should re-parse into the same logical hunks.
        original = [
            Hunk(
                file="main.tex",
                pre_lines=["context", "old"],
                post_lines=["context", "new"],
                raw="",
            )
        ]
        rendered = render_hunks(original)
        reparsed = parse_udiff(rendered)
        self.assertEqual(len(reparsed), 1)
        self.assertEqual(reparsed[0].pre_lines, ["context", "old"])
        self.assertEqual(reparsed[0].post_lines, ["context", "new"])


class TestMinimalCharEdits(unittest.TestCase):
    """minimal_char_edits powers the CRDT-safe live apply: it must reconstruct
    `new` exactly, keep edits non-overlapping/ascending, and stay LOCALIZED so
    concurrent edits in untouched regions aren't clobbered."""

    def _check(self, old, new):
        edits = minimal_char_edits(old, new)
        # Non-overlapping and ascending (apply-in-reverse correctness depends on it).
        for a, b in zip(edits, edits[1:]):
            self.assertLessEqual(a[1], b[0], f"overlap in {edits}")
        # Reconstructs new exactly.
        self.assertEqual(_apply_char_edits(old, edits), new)
        return edits

    def test_identical_is_noop(self):
        self.assertEqual(minimal_char_edits("a\nb\nc", "a\nb\nc"), [])

    def test_single_word_insert(self):
        edits = self._check("hello world", "hello brave world")
        self.assertEqual(len(edits), 1)

    def test_single_line_change(self):
        self._check("line1\nline2\nline3\n", "line1\nLINE2\nline3\n")

    def test_full_replace(self):
        self._check("abc", "xyz")

    def test_empty_to_content_and_back(self):
        self._check("", "new content")
        self._check("remove me", "")

    def test_two_far_apart_edits_stay_local(self):
        # The whole point: two separated changes → two small splices, NOT one
        # giant replace that would swallow the untouched "keep" region between.
        old = "keep\nA\nkeep\nB\nkeep"
        new = "keep\nA2\nkeep\nB2\nkeep"
        edits = self._check(old, new)
        self.assertEqual(len(edits), 2)
        # Neither edit spans the middle "keep" line.
        mid = old.index("keep", 5)
        self.assertFalse(any(start <= mid < end for start, end, _ in edits))

    def test_consistent_with_cascade_output(self):
        # Apply a udiff via the cascade, then confirm minimal_char_edits(old, applied)
        # round-trips to the same document the cascade produced.
        hunks = parse_udiff(
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            " \\section{Introduction}\n"
            "-Recent advances in transformer architectures have shown promise.\n"
            "+Recent advances in transformers have shown great promise \\cite{a}.\n"
            " However, scaling remains an open challenge.\n"
        )
        applied = apply_udiff(DOC, hunks).document
        self.assertNotEqual(applied, DOC)
        self.assertEqual(_apply_char_edits(DOC, minimal_char_edits(DOC, applied)), applied)


if __name__ == "__main__":
    unittest.main()
