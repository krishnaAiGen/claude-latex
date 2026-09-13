"""S0.7 — the project has a search tool.

Before this the toolbox was list / read-whole-file / read-one-section, so every
"is smith2020 already in the bib", "where is \\bibliography", "which \\ref has no
\\label" question meant pulling entire files into context. Those are exactly the
questions a citation task is made of.

Two properties matter most and both have a dedicated test below:
  * a LaTeX pattern like `\\cite{` is INVALID Python regex ("bad escape \\c"), so
    it must fall back to literal matching instead of erroring;
  * results must come from the live Y.Doc, not the S3 copy, or grep reports
    lines that edit_file will not find.
"""
import unittest

from pycrdt import Doc, Map, Text

from app.agent.tools import approval
from app.services import collab_session as cs

MAIN = """\\documentclass{article}
\\begin{document}
\\section{Intro}\\label{sec:intro}
Transformers \\cite{vaswani2017} changed things.
BERT \\cite{devlin2019} followed.
\\end{document}
"""

BIB = """@article{vaswani2017,
  title={Attention Is All You Need},
  year={2017}
}
"""


class _StubStore:
    """file_store double: alist_files only. Content comes from the live session,
    which is what _read_current_text prefers anyway."""

    def __init__(self, paths):
        self._paths = paths

    async def alist_files(self, owner_id, project_id):
        return [{"path": p, "size_bytes": 10} for p in self._paths]

    async def aread_file(self, owner_id, project_id, path):
        raise FileNotFoundError(path)


class GrepTestBase(unittest.IsolatedAsyncioTestCase):
    PATHS = ["main.tex", "references.bib", "figures/diagram.png"]

    def setUp(self):
        self.doc = Doc()
        files = self.doc.get("files", type=Map)
        files["main.tex"] = Text(MAIN)
        files["references.bib"] = Text(BIB)
        self.sess = cs.CollabSession(
            project_id="gp", owner_id="u1", ydoc=self.doc, kind="latex"
        )
        cs._sessions[("gp", "latex")] = self.sess

        self._orig_store = approval.file_store
        approval.file_store = _StubStore(self.PATHS)
        approval.set_run_context("u1", "gp", "main.tex")

    def tearDown(self):
        approval.file_store = self._orig_store
        cs._sessions.pop(("gp", "latex"), None)

    async def _grep(self, **kw):
        return await approval.grep.ainvoke(kw)


class TestMatching(GrepTestBase):
    async def test_latex_pattern_with_backslash_falls_back_to_literal(self):
        """`\\cite{` raises re.error; without the fallback the agent's single most
        useful query would always fail."""
        out = await self._grep(pattern="\\cite{")
        self.assertIn("matched as literal", out)
        self.assertIn("main.tex:4:", out)
        self.assertIn("main.tex:5:", out)

    async def test_valid_regex_is_used_as_regex(self):
        out = await self._grep(pattern="cite\\{(vaswani|devlin)")
        self.assertNotIn("literal", out)
        self.assertIn("main.tex:4:", out)

    async def test_results_carry_path_line_and_content(self):
        out = await self._grep(pattern="vaswani2017", path_glob="main.tex")
        self.assertIn("main.tex:4: Transformers \\cite{vaswani2017} changed things.", out)

    async def test_case_insensitive_by_default(self):
        self.assertIn("main.tex:3:", await self._grep(pattern="INTRO"))

    async def test_case_sensitive_when_requested(self):
        out = await self._grep(pattern="INTRO", case_sensitive=True)
        self.assertIn("No match", out)

    async def test_no_match_states_it_plainly(self):
        out = await self._grep(pattern="knuth1984")
        self.assertIn("No match", out)
        self.assertIn("do not assume otherwise", out)


class TestGlobFiltering(GrepTestBase):
    async def test_glob_restricts_to_one_file(self):
        out = await self._grep(pattern="vaswani2017", path_glob="*.bib")
        self.assertIn("references.bib:1:", out)
        self.assertNotIn("main.tex", out)

    async def test_default_glob_searches_everything(self):
        out = await self._grep(pattern="vaswani2017")
        self.assertIn("main.tex", out)
        self.assertIn("references.bib", out)

    async def test_binary_files_are_never_searched(self):
        out = await self._grep(pattern="vaswani2017")
        self.assertNotIn("diagram.png", out)

    async def test_unmatched_glob_is_a_clear_error(self):
        out = await self._grep(pattern="x", path_glob="*.rs")
        self.assertIn("No text files matched", out)
        self.assertIn("list_project_files", out)

    async def test_basename_glob_matches_a_nested_path(self):
        self.PATHS.append("chapters/intro.tex")
        approval.file_store = _StubStore(self.PATHS)
        self.sess.ydoc.get("files", type=Map)["chapters/intro.tex"] = Text(
            "nested \\cite{brown2020}\n"
        )
        out = await self._grep(pattern="brown2020", path_glob="*.tex")
        self.assertIn("chapters/intro.tex:1:", out)


class TestLiveDocAccuracy(GrepTestBase):
    async def test_grep_sees_unsaved_live_edits(self):
        """The whole point of reading the Y.Doc: a collaborator's or the agent's
        just-applied text must be findable, or grep and edit_file disagree."""
        # Mutate the Y.Text in place (an in-place CRDT splice, the way
        # apply_udiff_to_file does it) rather than reassigning the map entry.
        live = self.sess.ydoc.get("files", type=Map)["main.tex"]
        live.insert(len(str(live)), "Extra \\cite{brand2026}\n")
        out = await self._grep(pattern="brand2026")
        self.assertIn("main.tex:", out)

    async def test_line_numbers_match_the_live_text(self):
        out = await self._grep(pattern="\\label{sec:intro}", path_glob="main.tex")
        self.assertIn("main.tex:3:", out)


class TestLimits(GrepTestBase):
    async def test_result_cap_truncates_with_a_hint(self):
        many = "\n".join(f"line {i} \\cite{{k}}" for i in range(200))
        self.sess.ydoc.get("files", type=Map)["main.tex"] = Text(many)
        out = await self._grep(pattern="cite", max_results=10)
        self.assertIn("[TRUNCATED at 10 matches]", out)
        self.assertEqual(out.count("main.tex:"), 10)

    async def test_very_long_matching_line_is_shortened(self):
        self.sess.ydoc.get("files", type=Map)["main.tex"] = Text("\\cite{k}" + "z" * 5000)
        out = await self._grep(pattern="cite")
        self.assertIn("…", out)
        self.assertLess(len(out), 2000)


class TestRegistration(unittest.TestCase):
    def test_grep_is_bound_in_the_editor_toolset(self):
        names = [t.name for t in approval.FILE_TOOLS]
        self.assertIn("grep", names)

    def test_grep_is_classified_read_only(self):
        self.assertIn("grep", approval.READ_ONLY_TOOLS)
        self.assertNotIn("grep", approval.MUTATING_TOOLS)

    def test_system_prompts_advertise_grep(self):
        """An unbound-but-advertised tool is worse than none; the inverse — bound
        but unmentioned — just never gets used."""
        from app.agent.nodes.editor_agent import AUTONOMOUS_SYSTEM, EDITOR_SYSTEM

        self.assertIn("grep", EDITOR_SYSTEM)
        self.assertIn("grep", AUTONOMOUS_SYSTEM)


class TestOverEscapedPatterns(GrepTestBase):
    """From a live run: the model wrote `\\cite\\{` — regex-escaping habit — and
    the literal search hunted for a backslash before the brace that no document
    contains. grep said "not there", the model distrusted it, and the turn
    degraded into reading every file individually."""

    async def test_over_escaped_latex_pattern_still_matches(self):
        out = await self._grep(pattern="\\cite\\{")
        self.assertIn("main.tex:4:", out)
        self.assertIn("redundant escapes removed", out)

    async def test_over_escaped_brace_pair(self):
        out = await self._grep(pattern="\\cite\\{vaswani2017\\}")
        self.assertIn("main.tex:4:", out)

    async def test_genuine_absence_still_reports_absence(self):
        """De-escaping must not invent matches."""
        out = await self._grep(pattern="\\cite\\{nobody2099\\}")
        self.assertIn("No match", out)
        self.assertIn("do not fall back to reading every file", out)

    async def test_no_match_lists_what_was_tried(self):
        out = await self._grep(pattern="\\zzz\\{")
        self.assertIn("Tried:", out)

    def test_latex_command_letters_are_never_deescaped(self):
        """Stripping `\\c` from `\\cite` would corrupt the pattern outright."""
        from app.agent.tools.approval import _grep_candidates

        sources = [c.pattern for c, _ in _grep_candidates("\\cite\\{", False)]
        self.assertTrue(all("cite" in s for s in sources), sources)

    def test_valid_regex_is_preferred_over_literal(self):
        from app.agent.tools.approval import _grep_candidates

        modes = [m for _, m in _grep_candidates("sec:[a-z]+", False)]
        self.assertEqual(modes[0], "regex")


class TestMatcherUnit(unittest.TestCase):
    def test_invalid_regex_reports_literal_mode(self):
        _, mode = approval._grep_matcher("\\cite{", False)
        self.assertEqual(mode, "literal")

    def test_valid_regex_reports_regex_mode(self):
        _, mode = approval._grep_matcher("sec:[a-z]+", False)
        self.assertEqual(mode, "regex")

    def test_literal_fallback_matches_the_raw_text(self):
        m, _ = approval._grep_matcher("\\cite{", False)
        self.assertTrue(m.search("a \\cite{x} b"))


if __name__ == "__main__":
    unittest.main()
