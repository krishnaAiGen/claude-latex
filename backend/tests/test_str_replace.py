"""S3.1 — the ported replacer cascade.

Python port of opencode's 9-strategy `oldString -> newString` matcher. The point
is to absorb model sloppiness in the MATCHER rather than demand perfect diff
syntax: the existing udiff path needs a five-tier matcher plus a Sonnet
escalation, which is evidence enough that the format is the hard part.

Tests are organised per strategy, plus the invariants that matter most:
uniqueness, the disproportionate-match guard (which prevents silent deletion),
and the three distinct error types.
"""
import unittest

from app.services import str_replace as sr
from app.services.str_replace import (
    DisproportionateMatchError,
    MultipleMatchesError,
    NotFoundError,
    ReplaceError,
    replace,
)

DOC = """\\documentclass{article}
\\begin{document}
\\section{Introduction}
Transformers changed NLP.
\\section{Method}
    We use a pipeline.
\\end{document}
"""


class TestExactAndUnique(unittest.TestCase):
    def test_exact_single_match(self):
        out, strat = replace(DOC, "Transformers changed NLP.", "BERT changed NLP.")
        self.assertIn("BERT changed NLP.", out)
        self.assertEqual(strat, "simple")

    def test_multi_line_exact(self):
        out, _ = replace(
            DOC, "\\section{Method}\n    We use a pipeline.",
            "\\section{Method}\n    We use two pipelines.",
        )
        self.assertIn("two pipelines", out)

    def test_ambiguous_match_is_refused(self):
        doc = "alpha\nSAME\nbeta\nSAME\ngamma\n"
        with self.assertRaises(MultipleMatchesError) as cm:
            replace(doc, "SAME", "X")
        self.assertIn("MULTIPLE matches", str(cm.exception))
        self.assertIn("replace_all", str(cm.exception))

    def test_replace_all_changes_every_occurrence(self):
        doc = "alpha\nSAME\nbeta\nSAME\n"
        out, _ = replace(doc, "SAME", "X", replace_all=True)
        self.assertEqual(out.count("X"), 2)
        self.assertNotIn("SAME", out)

    def test_not_found_message_is_actionable(self):
        with self.assertRaises(NotFoundError) as cm:
            replace(DOC, "this text is nowhere", "X")
        msg = str(cm.exception)
        self.assertIn("Could not find", msg)
        self.assertIn("line-number prefix", msg, "must warn about the read prefix")

    def test_identical_strings_rejected(self):
        with self.assertRaises(ReplaceError):
            replace(DOC, "same", "same")

    def test_empty_old_string_rejected(self):
        with self.assertRaises(ReplaceError) as cm:
            replace(DOC, "", "X")
        self.assertIn("create_file", str(cm.exception))


class TestLineTrimmed(unittest.TestCase):
    """Strategy-level tests go through the generator. Asserting the strategy NAME
    from `replace()` is wrong for anything an earlier, stricter strategy can also
    match — and that is the cascade working as intended (exact beats fuzzy)."""

    def test_generator_matches_across_indent_difference(self):
        cands = list(sr.line_trimmed(DOC, "We use a pipeline."))
        self.assertEqual(cands, ["    We use a pipeline."])

    def test_generator_matches_a_multi_line_block(self):
        find = "\\section{Method}\nWe use a pipeline."
        cands = list(sr.line_trimmed(DOC, find))
        self.assertEqual(cands, ["\\section{Method}\n    We use a pipeline."])

    def test_indent_difference_is_absorbed_end_to_end(self):
        out, _ = replace(DOC, "We use a pipeline.", "We use two pipelines.")
        self.assertIn("We use two pipelines.", out)

    def test_trailing_whitespace_difference(self):
        out, _ = replace(DOC, "Transformers changed NLP.   ", "Changed.")
        self.assertIn("Changed.", out)


class TestBlockAnchor(unittest.TestCase):
    DOC = """\\begin{figure}
  \\centering
  \\includegraphics{a.png}
  \\caption{Old caption}
\\end{figure}
"""

    def test_drifted_middle_lines_still_anchor(self):
        find = (
            "\\begin{figure}\n"
            "  \\centering\n"
            "  \\includegraphics{a.png}\n"
            "  \\caption{Slightly different caption}\n"
            "\\end{figure}"
        )
        out, strat = replace(self.DOC, find, "\\begin{figure}\\end{figure}")
        self.assertIn("\\begin{figure}\\end{figure}", out)
        self.assertIn(strat, ("block_anchor", "context_aware"))

    def test_requires_at_least_three_lines(self):
        gen = list(sr.block_anchor(self.DOC, "\\begin{figure}\n\\end{figure}"))
        self.assertEqual(gen, [])

    def test_wildly_different_middle_is_rejected(self):
        find = (
            "\\begin{figure}\n"
            "  completely unrelated content here\n"
            "  nothing like the original at all\n"
            "  more unrelated text entirely\n"
            "\\end{figure}"
        )
        with self.assertRaises(ReplaceError):
            replace(self.DOC, find, "X")


class TestWhitespaceNormalized(unittest.TestCase):
    def test_collapsed_spaces_match(self):
        doc = "The   quick    brown fox\n"
        out, strat = replace(doc, "The quick brown fox", "A dog")
        self.assertIn("A dog", out)
        self.assertEqual(strat, "whitespace_normalized")

    def test_substring_match_recovers_the_real_span(self):
        doc = "prefix The   quick brown fox suffix\n"
        out, _ = replace(doc, "The quick brown fox", "X")
        self.assertIn("prefix X suffix", out)


class TestIndentationFlexible(unittest.TestCase):
    def test_generator_matches_a_reindented_block(self):
        doc = "\\begin{itemize}\n        \\item one\n        \\item two\n\\end{itemize}\n"
        find = "  \\item one\n  \\item two"
        cands = list(sr.indentation_flexible(doc, find))
        self.assertEqual(cands, ["        \\item one\n        \\item two"])

    def test_reindented_block_is_replaced_end_to_end(self):
        doc = "\\begin{itemize}\n        \\item one\n        \\item two\n\\end{itemize}\n"
        out, _ = replace(doc, "  \\item one\n  \\item two", "  \\item only")
        self.assertIn("only", out)
        self.assertNotIn("\\item two", out)

    def test_common_indent_helper(self):
        self.assertEqual(sr._strip_common_indent("    a\n    b"), "a\nb")
        self.assertEqual(sr._strip_common_indent("  a\n      b"), "a\n    b")
        self.assertEqual(sr._strip_common_indent("\n\n"), "\n\n")


class TestEscapeNormalized(unittest.TestCase):
    def test_literal_backslash_n_matches_a_real_newline(self):
        doc = "line one\nline two\n"
        out, strat = replace(doc, "line one\\nline two", "merged")
        self.assertIn("merged", out)
        self.assertEqual(strat, "escape_normalized")

    def test_latex_double_backslash_is_not_unescaped(self):
        """`\\\\` is a real LaTeX line break — collapsing it would corrupt
        tabular and align environments."""
        self.assertEqual(sr._unescape("a \\\\ b"), "a \\\\ b")

    def test_dollar_escape_is_unescaped(self):
        self.assertEqual(sr._unescape("\\$5"), "$5")


class TestTrimmedBoundary(unittest.TestCase):
    def test_generator_yields_the_trimmed_form(self):
        self.assertIn("TARGET", list(sr.trimmed_boundary("alpha\nTARGET\nbeta\n", "\n  TARGET  \n")))

    def test_stray_surrounding_whitespace_is_absorbed_end_to_end(self):
        out, _ = replace("alpha\nTARGET\nbeta\n", "\n  TARGET  \n", "X")
        self.assertIn("X", out)
        self.assertNotIn("TARGET", out)

    def test_already_trimmed_input_is_skipped_by_this_strategy(self):
        self.assertEqual(list(sr.trimmed_boundary("abc", "abc")), [])


class TestContextAware(unittest.TestCase):
    def test_half_matching_middle_is_accepted(self):
        doc = "START\nkeep this\nchanged line\nEND\n"
        find = "START\nkeep this\ndifferent text\nEND"
        out, _ = replace(doc, find, "REPLACED")
        self.assertIn("REPLACED", out)

    def test_needs_three_lines(self):
        self.assertEqual(list(sr.context_aware("a\nb\n", "a\nb")), [])


class TestDisproportionateGuard(unittest.TestCase):
    """A fuzzy strategy anchoring on lines that recur could swallow a whole
    section — the edit would 'succeed' and silently delete content.

    With the current strategy set this is defence in depth rather than a live
    path: `block_anchor`'s maxLineDelta (25% of the block) and
    `context_aware`'s exact-line-count requirement already bound how much a
    match can over-reach, so a huge span never reaches the check. It is kept —
    and its predicate tested directly — because the bound is a property of
    today's strategies, not of the design, and a future strategy could break it.
    """

    def test_oversized_anchor_block_is_rejected_before_the_guard(self):
        doc = "ANCHOR\n" + "\n".join(f"body line {i}" for i in range(60)) + "\nANCHOR\n"
        find = "ANCHOR\nbody line 0\nANCHOR"
        # block_anchor declines outright (|62 - 3| exceeds maxLineDelta of 1),
        # so nothing matches at all rather than matching too much.
        self.assertEqual(list(sr.block_anchor(doc, find)), [])
        with self.assertRaises(NotFoundError):
            replace(doc, find, "X")

    def test_guard_fires_when_a_strategy_does_over_match(self):
        """Drive the predicate through `replace()` via a stub strategy, so the
        wiring is covered and not just the arithmetic."""
        doc = "HEAD\n" + "\n".join(f"line {i}" for i in range(20)) + "\nTAIL\n"

        def greedy(content, find):
            yield content.strip()  # deliberately returns the whole document

        original = sr.STRATEGIES
        sr.STRATEGIES = (("greedy", greedy),)
        try:
            with self.assertRaises(DisproportionateMatchError) as cm:
                replace(doc, "HEAD\nline 0", "X")
            self.assertIn("delete content", str(cm.exception))
        finally:
            sr.STRATEGIES = original

    def test_line_count_rule(self):
        self.assertTrue(sr._is_disproportionate("a\nb\nc\nd\ne", "a\nb"))
        self.assertFalse(sr._is_disproportionate("a\nb\nc", "a\nb"))

    def test_single_line_old_string_is_exempt_from_the_length_rule(self):
        self.assertFalse(sr._is_disproportionate("x" * 5000, "y"))

    def test_proportionate_match_is_allowed(self):
        out, _ = replace(DOC, "Transformers changed NLP.", "Short.")
        self.assertIn("Short.", out)


class TestStrategyOrdering(unittest.TestCase):
    def test_exact_wins_over_fuzzy(self):
        """An exact match must never be beaten by a fuzzy one, or a precise edit
        could land in the wrong place."""
        doc = "  indented target\nindented target\n"
        out, strat = replace(doc, "indented target", "X", replace_all=True)
        self.assertEqual(strat, "simple")

    def test_cascade_order_is_the_ported_order(self):
        self.assertEqual(
            [n for n, _ in sr.STRATEGIES],
            [
                "simple", "line_trimmed", "block_anchor", "whitespace_normalized",
                "indentation_flexible", "escape_normalized", "trimmed_boundary",
                "context_aware", "multi_occurrence",
            ],
        )


class TestLevenshtein(unittest.TestCase):
    def test_known_distances(self):
        self.assertEqual(levenshtein_cases := sr.levenshtein("kitten", "sitting"), 3)
        self.assertEqual(sr.levenshtein("", "abc"), 3)
        self.assertEqual(sr.levenshtein("abc", ""), 3)
        self.assertEqual(sr.levenshtein("same", "same"), 0)

    def test_symmetric(self):
        self.assertEqual(sr.levenshtein("abcd", "abxd"), sr.levenshtein("abxd", "abcd"))


class TestLatexRealism(unittest.TestCase):
    """LaTeX-specific content the matcher has to survive."""

    def test_math_with_braces_and_backslashes(self):
        doc = "Then $\\frac{a}{b} \\leq \\sum_{i=1}^{n} x_i$ holds.\n"
        out, _ = replace(doc, "\\frac{a}{b}", "\\frac{c}{d}")
        self.assertIn("\\frac{c}{d}", out)

    def test_cite_key_replacement(self):
        doc = "Text \\cite{old2020} more.\n"
        out, _ = replace(doc, "\\cite{old2020}", "\\cite{new2021}")
        self.assertIn("\\cite{new2021}", out)

    def test_tabular_row_with_double_backslash(self):
        doc = "\\begin{tabular}{ll}\na & b \\\\\nc & d \\\\\n\\end{tabular}\n"
        out, _ = replace(doc, "a & b \\\\", "a & z \\\\")
        self.assertIn("a & z \\\\", out)
        self.assertIn("c & d \\\\", out)

    def test_percent_comment_is_literal(self):
        doc = "text % a comment\n"
        out, _ = replace(doc, "% a comment", "% edited")
        self.assertIn("% edited", out)

    def test_unicode_content(self):
        doc = "Müller and Gödel showed café results.\n"
        out, _ = replace(doc, "café", "restaurant")
        self.assertIn("restaurant", out)
        self.assertIn("Müller", out)


if __name__ == "__main__":
    unittest.main()
