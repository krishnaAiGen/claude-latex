"""S1.1 — cross-file citation linting.

These are the failures that are invisible in the editor and show up only as [?]
or ?? in the compiled PDF, which is why the agent kept declaring success on
broken citations: nothing ever told it otherwise.
"""
import unittest

from app.services.citation_lint import analyze, format_report

GOOD_TEX = r"""\documentclass{article}
\begin{document}
\section{Intro}\label{sec:intro}
Transformers \cite{vaswani2017}. See Section~\ref{sec:intro}.
\bibliographystyle{plain}
\bibliography{references}
\end{document}
"""

GOOD_BIB = """@article{vaswani2017,
  title={Attention Is All You Need},
  author={Vaswani, Ashish},
  year={2017}
}
"""


class TestHealthyProject(unittest.TestCase):
    def test_clean_project_passes(self):
        rep = analyze({"main.tex": GOOD_TEX, "references.bib": GOOD_BIB})
        self.assertTrue(rep.ok)
        self.assertTrue(format_report(rep).startswith("PASS"))

    def test_empty_project_passes(self):
        rep = analyze({"main.tex": "\\documentclass{article}\n\\begin{document}\nhi\n\\end{document}\n"})
        self.assertTrue(rep.ok)
        self.assertIn("nothing cited", format_report(rep))


class TestMissingBibEntry(unittest.TestCase):
    def test_cite_without_entry_is_reported_with_its_location(self):
        tex = GOOD_TEX.replace("\\cite{vaswani2017}", "\\cite{vaswani2017}\\cite{devlin2019}")
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertEqual(rep.missing_entries, ["devlin2019"])
        out = format_report(rep)
        self.assertIn("devlin2019 (cited at main.tex:4)", out)
        self.assertIn("APPEND via edit_file", out)
        self.assertIn("never re-create", out)

    def test_multi_key_cite_is_split(self):
        tex = GOOD_TEX.replace("\\cite{vaswani2017}", "\\cite{vaswani2017, devlin2019,brown2020}")
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertEqual(rep.missing_entries, ["brown2020", "devlin2019"])

    def test_entry_in_any_bib_file_counts(self):
        rep = analyze({
            "main.tex": GOOD_TEX,
            "other.bib": GOOD_BIB,
            "references.bib": "",
        })
        self.assertEqual(rep.missing_entries, [])


class TestBibliographyLoading(unittest.TestCase):
    def test_citing_without_any_bibliography_is_flagged_loudly(self):
        tex = GOOD_TEX.replace("\\bibliography{references}\n", "").replace(
            "\\bibliographystyle{plain}\n", ""
        )
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertFalse(rep.has_bibliography_cmd)
        out = format_report(rep)
        self.assertIn("EVERY \\cite renders as [?]", out)
        self.assertIn("\\bibliography{references}", out)

    def test_bibliography_naming_a_missing_file(self):
        rep = analyze({"main.tex": GOOD_TEX, "other.bib": GOOD_BIB})
        self.assertEqual(rep.bibliography_missing_files, ["references.bib"])
        out = format_report(rep)
        self.assertIn("does not exist", out)
        self.assertIn("other.bib", out, "must say which bib files DO exist")

    def test_biblatex_addbibresource_is_recognised(self):
        tex = GOOD_TEX.replace(
            "\\bibliographystyle{plain}\n\\bibliography{references}",
            "\\addbibresource{references.bib}",
        )
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertTrue(rep.has_bibliography_cmd)
        self.assertTrue(rep.uses_biblatex)
        self.assertEqual(rep.bibliography_missing_files, [])
        self.assertTrue(rep.ok)

    def test_missing_bibstyle_is_a_note_not_a_failure(self):
        tex = GOOD_TEX.replace("\\bibliographystyle{plain}\n", "")
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertTrue(rep.ok)
        self.assertIn("bibliographystyle", format_report(rep))

    def test_bib_in_a_subdirectory_resolves_by_basename(self):
        rep = analyze({"main.tex": GOOD_TEX, "bib/references.bib": GOOD_BIB})
        self.assertEqual(rep.bibliography_missing_files, [])


class TestCrossReferences(unittest.TestCase):
    def test_dangling_ref_is_reported(self):
        tex = GOOD_TEX.replace("\\ref{sec:intro}", "\\ref{fig:nope}")
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertIn("fig:nope", rep.dangling_refs)
        self.assertIn("render as ??", format_report(rep))

    def test_duplicate_label_is_reported_with_both_sites(self):
        tex = GOOD_TEX.replace(
            "\\section{Intro}\\label{sec:intro}",
            "\\section{Intro}\\label{sec:intro}\n\\section{Two}\\label{sec:intro}",
        )
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertIn("sec:intro", rep.duplicate_labels)
        self.assertEqual(len(rep.duplicate_labels["sec:intro"]), 2)

    def test_labels_and_refs_span_files(self):
        main = "\\begin{document}\n\\input{ch1}\nSee~\\ref{sec:ch1}\n\\end{document}\n"
        ch1 = "\\section{Ch1}\\label{sec:ch1}\n"
        rep = analyze({"main.tex": main, "ch1.tex": ch1})
        self.assertEqual(rep.dangling_refs, {})

    def test_eqref_and_autoref_variants_count(self):
        tex = "\\begin{document}\n\\eqref{eq:a}\\autoref{fig:b}\n\\end{document}\n"
        rep = analyze({"main.tex": tex})
        self.assertEqual(set(rep.dangling_refs), {"eq:a", "fig:b"})


class TestParsingEdgeCases(unittest.TestCase):
    def test_commented_out_cite_is_ignored(self):
        tex = GOOD_TEX.replace(
            "Transformers \\cite{vaswani2017}.",
            "Transformers \\cite{vaswani2017}.\n% old: \\cite{ghost2001}",
        )
        rep = analyze({"main.tex": tex, "references.bib": GOOD_BIB})
        self.assertNotIn("ghost2001", rep.cited)

    def test_escaped_percent_does_not_start_a_comment(self):
        tex = "\\begin{document}\n95\\% agree \\cite{real2020}\n\\end{document}\n"
        rep = analyze({"main.tex": tex})
        self.assertIn("real2020", rep.cited)

    def test_bibtex_string_and_comment_blocks_are_not_entries(self):
        bib = (
            "@string{acl = {ACL}}\n@comment{ignore me}\n@preamble{\"x\"}\n"
            "@inproceedings{real2020, title={T}}\n"
        )
        rep = analyze({"main.tex": "", "references.bib": bib})
        self.assertEqual(set(rep.bib_keys), {"real2020"})

    def test_citep_citet_and_biblatex_commands_all_collect(self):
        tex = (
            "\\begin{document}\n"
            "\\citep{a}\\citet{b}\\parencite{c}\\textcite{d}\\autocite{e}\n"
            "\\citeauthor{f}\\citeyear{g}\n"
            "\\end{document}\n"
        )
        rep = analyze({"main.tex": tex})
        self.assertEqual(set(rep.cited), set("abcdefg"))

    def test_cite_with_optional_page_argument(self):
        tex = "\\begin{document}\n\\cite[p.~5]{smith2020}\n\\end{document}\n"
        rep = analyze({"main.tex": tex})
        self.assertIn("smith2020", rep.cited)

    def test_whitespace_in_bib_entry_header(self):
        rep = analyze({"main.tex": "", "r.bib": "@article  {  spaced2020 ,\n title={T}}\n"})
        self.assertIn("spaced2020", rep.bib_keys)

    def test_non_tex_non_bib_files_are_ignored(self):
        rep = analyze({"notes.md": "\\cite{fake}", "main.tex": ""})
        self.assertEqual(rep.cited, {})

    def test_unused_bib_entries_are_fyi_only(self):
        bib = GOOD_BIB + "@article{unused1999, title={Old}}\n"
        rep = analyze({"main.tex": GOOD_TEX, "references.bib": bib})
        self.assertTrue(rep.ok)
        self.assertIn("unused1999", format_report(rep))
        self.assertIn("not an error", format_report(rep))


class TestReportShape(unittest.TestCase):
    def test_problems_are_numbered_and_headed_with_a_count(self):
        tex = "\\begin{document}\n\\cite{a}\\ref{b}\n\\end{document}\n"
        out = format_report(analyze({"main.tex": tex}))
        self.assertIn("problem(s) found:", out)
        self.assertIn("1.", out)
        self.assertIn("2.", out)

    def test_long_lists_are_capped(self):
        many = " ".join(f"\\cite{{k{i}}}" for i in range(100))
        tex = f"\\begin{{document}}\n{many}\n\\bibliography{{r}}\n\\end{{document}}\n"
        out = format_report(analyze({"main.tex": tex, "r.bib": ""}))
        self.assertIn("more)", out)
        self.assertLess(len(out), 4000)

    def test_verbose_false_keeps_pass_to_one_line(self):
        bib = GOOD_BIB + "@article{unused1999, title={Old}}\n"
        out = format_report(analyze({"main.tex": GOOD_TEX, "references.bib": bib}), verbose=False)
        self.assertEqual(len(out.splitlines()), 1)


class TestTool(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from pycrdt import Doc, Map, Text

        from app.agent.tools import approval
        from app.services import collab_session as cs

        self.approval = approval
        self.cs = cs
        doc = Doc()
        files = doc.get("files", type=Map)
        files["main.tex"] = Text(GOOD_TEX)
        files["references.bib"] = Text(GOOD_BIB)
        self.sess = cs.CollabSession(project_id="cl", owner_id="u1", ydoc=doc, kind="latex")
        cs._sessions[("cl", "latex")] = self.sess

        class _Store:
            async def alist_files(self, o, p):
                return [{"path": "main.tex"}, {"path": "references.bib"}, {"path": "fig.png"}]

            async def aread_file(self, o, p, path):
                raise FileNotFoundError(path)

        self._orig = approval.file_store
        approval.file_store = _Store()
        approval.set_run_context("u1", "cl", "main.tex")

    def tearDown(self):
        self.approval.file_store = self._orig
        self.cs._sessions.pop(("cl", "latex"), None)

    async def test_tool_passes_on_a_healthy_project(self):
        out = await self.approval.check_references.ainvoke({})
        self.assertTrue(out.startswith("PASS"))

    async def test_tool_sees_live_unsaved_edits(self):
        from pycrdt import Map

        live = self.sess.ydoc.get("files", type=Map)["main.tex"]
        live.insert(0, "\\cite{notinbib}\n")
        out = await self.approval.check_references.ainvoke({})
        self.assertIn("notinbib", out)

    async def test_tool_is_registered_read_only(self):
        self.assertIn("check_references", [t.name for t in self.approval.FILE_TOOLS])
        self.assertNotIn("check_references", self.approval.MUTATING_TOOLS)


if __name__ == "__main__":
    unittest.main()
