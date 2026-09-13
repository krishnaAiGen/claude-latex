"""S0.6 — reads are numbered and capped, and the diff applier survives it.

Numbering gives the model positions (it could previously neither say "line 212"
nor tell whether a truncated read was cut). The cap stops one read_file on a
thesis from evicting the conversation history.

The cost of numbering is that a model sometimes copies the `  12: ` prefix into a
unified diff. That is covered two ways: warnings in the tool descriptions and
system prompt, and udiff's last-resort `denumbered` tier.
"""
import unittest

from app.agent.tools.approval import (
    READ_MAX_CHARS,
    READ_MAX_LINES,
    number_lines,
    shape_read,
)
from app.services.udiff import apply_udiff, parse_udiff

DOC = "\\section{Intro}\nTransformers are good.\nBERT too.\n\\section{Method}\n"


class TestNumbering(unittest.TestCase):
    def test_lines_are_numbered_from_one(self):
        out = number_lines("a\nb\nc")
        self.assertEqual(
            out.split("\n"),
            ["     1: a", "     2: b", "     3: c"],
        )

    def test_start_offset_reflects_real_file_position(self):
        out = number_lines("x\ny", start=41)
        self.assertTrue(out.startswith("    41: x"))
        self.assertIn("    42: y", out)

    def test_content_after_the_colon_is_byte_exact(self):
        # Leading whitespace in the source must survive — LaTeX indentation is
        # meaningful to the diff matcher.
        out = number_lines("    \\item deep")
        self.assertTrue(out.endswith(": " + "    \\item deep"))

    def test_empty_lines_are_numbered_too(self):
        self.assertEqual(len(number_lines("a\n\nb").split("\n")), 3)


class TestCap(unittest.TestCase):
    def test_short_file_is_not_truncated_and_has_no_notice(self):
        out = shape_read(DOC, "main.tex")
        self.assertNotIn("TRUNCATED", out)
        self.assertIn("Transformers are good.", out)

    def test_line_cap_truncates_and_says_so(self):
        big = "\n".join(f"line {i}" for i in range(READ_MAX_LINES + 500))
        out = shape_read(big, "big.tex")
        self.assertIn("[TRUNCATED]", out)
        self.assertIn(f"of {READ_MAX_LINES + 500}", out)
        self.assertIn("grep", out, "must point at the tool that finds the rest")

    def test_char_cap_truncates_on_few_very_long_lines(self):
        wide = "\n".join("x" * 5000 for _ in range(40))  # 40 lines, 200k chars
        out = shape_read(wide, "wide.tex")
        self.assertIn("[TRUNCATED]", out)

    def test_truncation_never_emits_a_partial_line(self):
        wide = "\n".join("y" * 4000 for _ in range(40))
        body = shape_read(wide, "w.tex").split("\n\n[TRUNCATED]")[0]
        for line in body.split("\n"):
            content = line.split(": ", 1)[1]
            self.assertEqual(len(content), 4000, "a half line would corrupt a diff")

    def test_reported_range_is_contiguous_and_correct(self):
        big = "\n".join(f"line {i}" for i in range(READ_MAX_LINES + 10))
        out = shape_read(big, "b.tex")
        body = out.split("\n\n[TRUNCATED]")[0]
        self.assertIn(f"Showed lines 1-{len(body.splitlines())} of", out)

    def test_cap_respects_a_section_start_offset(self):
        big = "\n".join(f"line {i}" for i in range(READ_MAX_LINES + 10))
        out = shape_read(big, "b.tex", start=100)
        self.assertIn("Showed lines 100-", out)

    def test_limits_are_the_documented_ones(self):
        self.assertEqual((READ_MAX_LINES, READ_MAX_CHARS), (2000, 50_000))


class TestDenumberedDiffTier(unittest.TestCase):
    """The model copies the read prefix into a hunk. Before this tier that hunk
    silently produced no change and burned a round trip."""

    def _apply(self, udiff, doc=DOC):
        return apply_udiff(doc, parse_udiff(udiff))

    def test_hunk_with_copied_line_numbers_still_applies(self):
        numbered = (
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            "      1: \\section{Intro}\n"
            "-     2: Transformers are good.\n"
            "+     2: Transformers are excellent.\n"
            "      3: BERT too.\n"
        )
        res = self._apply(numbered)
        self.assertEqual(res.failed, [], "denumbered tier should rescue this")
        self.assertIn("Transformers are excellent.", res.document)
        self.assertNotIn("2: Transformers", res.document)

    def test_rescue_is_recorded_as_the_denumbered_tier(self):
        numbered = (
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            "      1: \\section{Intro}\n"
            "-     2: Transformers are good.\n"
            "+     2: Transformers are fine.\n"
        )
        res = self._apply(numbered)
        self.assertEqual(res.tier_counts.get("denumbered"), 1)

    def test_clean_hunk_still_matches_at_tier_one(self):
        clean = (
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            " \\section{Intro}\n"
            "-Transformers are good.\n"
            "+Transformers are great.\n"
            " BERT too.\n"
        )
        res = self._apply(clean)
        self.assertEqual(res.tier_counts.get("exact"), 1)
        self.assertNotIn("denumbered", res.tier_counts)

    def test_real_content_starting_with_digits_and_colon_is_untouched(self):
        """The whole reason the tier runs last: this line legitimately looks like
        a numbered read and must anchor exactly, not get stripped."""
        doc = "\\begin{tabular}{ll}\n12: a real row\n99: another row\n\\end{tabular}\n"
        clean = (
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            " \\begin{tabular}{ll}\n"
            "-12: a real row\n"
            "+12: an edited row\n"
            " 99: another row\n"
        )
        res = apply_udiff(doc, parse_udiff(clean))
        self.assertEqual(res.tier_counts.get("exact"), 1)
        self.assertIn("12: an edited row", res.document)

    def test_genuinely_unanchorable_hunk_still_fails(self):
        bogus = (
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            "   1: this text is nowhere in the document at all\n"
            "-  2: neither is this one honestly\n"
            "+  2: replacement\n"
        )
        res = self._apply(bogus)
        self.assertEqual(len(res.failed), 1, "the tier must not invent a match")


if __name__ == "__main__":
    unittest.main()
