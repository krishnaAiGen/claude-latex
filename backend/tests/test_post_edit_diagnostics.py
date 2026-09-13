"""S1.3 — an accepted edit reports what it left broken.

The tool result used to be exactly "Applied the accepted edit to main.tex.", so
the loop had no way to discover that the \\cite it had just written resolves to
nothing. Now the result carries the citation/reference problems, opencode-style,
and the prompt tells the agent to fix them rather than report success over them.

Silence on success is deliberate: a healthy edit must cost no extra tokens.
"""
import unittest

from pycrdt import Doc, Map, Text

from app.agent.tools import approval
from app.services import collab_session as cs

CLEAN_TEX = r"""\documentclass{article}
\begin{document}
\section{Intro}\label{sec:intro}
Transformers \cite{vaswani2017}. See Section~\ref{sec:intro}.
\bibliographystyle{plain}
\bibliography{references}
\end{document}
"""

BIB = "@article{vaswani2017,\n  title={Attention},\n  year={2017}\n}\n"


class DiagBase(unittest.IsolatedAsyncioTestCase):
    FILES = {"main.tex": CLEAN_TEX, "references.bib": BIB}

    def setUp(self):
        self.doc = Doc()
        fmap = self.doc.get("files", type=Map)
        for p, c in self.FILES.items():
            fmap[p] = Text(c)
        self.sess = cs.CollabSession(project_id="pd", owner_id="u1", ydoc=self.doc, kind="latex")
        cs._sessions[("pd", "latex")] = self.sess

        doc = self.doc

        class _Store:
            async def alist_files(self, o, p):
                # Derived from the live doc rather than a fixed list, so a file
                # created mid-test is listed — which is what production does
                # (create_file writes S3, so the next listing includes it).
                return [{"path": x} for x in doc.get("files", type=Map).keys()]

            async def aread_file(self, o, p, path):
                raise FileNotFoundError(path)

            async def awrite_file(self, o, p, path, content):
                return None

        self._orig = approval.file_store
        approval.file_store = _Store()
        approval.set_run_context("u1", "pd", "main.tex")
        # These tests call the mutating tools directly rather than through the
        # loop, so record the observation the read tools would have recorded.
        for _p, _c in self.FILES.items():
            approval._observe("pd", _p, _c)

    def tearDown(self):
        approval.file_store = self._orig
        cs._sessions.pop(("pd", "latex"), None)
        approval.clear_resolved("pd")

    def _live(self, path="main.tex"):
        return self.sess.ydoc.get("files", type=Map)[path]

    async def _diag(self, path="main.tex"):
        return await approval._post_edit_diagnostics("u1", "pd", path)


class TestSilentOnHealthyEdits(DiagBase):
    async def test_clean_project_yields_no_diagnostic(self):
        self.assertEqual(await self._diag(), "")

    async def test_non_tex_non_bib_edit_is_skipped_entirely(self):
        # Cheap short-circuit: editing a .sty or .cls can't change cite health.
        self._live().insert(0, "\\cite{broken}\n")
        self.assertEqual(await self._diag("styles/custom.sty"), "")

    async def test_unused_bib_entry_alone_is_not_reported(self):
        """An unused entry is an FYI, not a problem — it must not trigger a
        diagnostic block on every edit."""
        self._live("references.bib").insert(
            len(str(self._live("references.bib"))), "@article{unused1999, title={X}}\n"
        )
        self.assertEqual(await self._diag(), "")


class TestReportsRealProblems(DiagBase):
    async def test_new_cite_without_a_bib_entry_is_reported(self):
        self._live().insert(0, "Text \\cite{devlin2019}\n")
        out = await self._diag()
        self.assertIn("devlin2019", out)
        self.assertIn("no BibTeX entry", out)

    async def test_dangling_ref_is_reported(self):
        self._live().insert(0, "See~\\ref{fig:ghost}\n")
        out = await self._diag()
        self.assertIn("fig:ghost", out)

    async def test_removing_the_bibliography_is_reported(self):
        live = self._live()
        text = str(live)
        live.clear()
        live.insert(0, text.replace("\\bibliography{references}\n", ""))
        out = await self._diag()
        self.assertIn("never loads a bibliography", out)

    async def test_diagnostic_begins_with_a_blank_separation(self):
        self._live().insert(0, "Text \\cite{nope}\n")
        out = await self._diag()
        self.assertTrue(out.startswith("\n\n"), "must not run into the applied message")

    async def test_diagnostic_failure_never_breaks_the_edit(self):
        async def boom(o, p):
            raise RuntimeError("listing down")

        orig = approval._project_text_files
        approval._project_text_files = boom
        try:
            self.assertEqual(await self._diag(), "")
        finally:
            approval._project_text_files = orig


class TestWiredIntoEditTools(DiagBase):
    async def test_apply_patch_result_carries_the_diagnostic(self):
        """Full path: propose -> accept -> applied message + diagnostics."""
        udiff = (
            "--- main.tex\n+++ main.tex\n@@ @@\n"
            " \\section{Intro}\\label{sec:intro}\n"
            "-Transformers \\cite{vaswani2017}. See Section~\\ref{sec:intro}.\n"
            "+Transformers \\cite{vaswani2017} and BERT \\cite{devlin2019}. "
            "See Section~\\ref{sec:intro}.\n"
            " \\bibliographystyle{plain}\n"
        )
        captured = {}

        async def fake_gated(review, apply_fn):
            captured["result"] = await apply_fn()
            return captured["result"]

        orig = approval._gated
        approval._gated = fake_gated
        try:
            out = await approval.apply_patch.ainvoke({"path": "main.tex", "udiff": udiff})
        finally:
            approval._gated = orig

        self.assertIn("Applied the accepted edit to main.tex", out)
        self.assertIn("devlin2019", out)
        self.assertIn("no BibTeX entry", out)

    async def test_create_file_result_carries_the_diagnostic(self):
        captured = {}

        async def fake_gated(review, apply_fn):
            captured["result"] = await apply_fn()
            return captured["result"]

        async def fake_create(owner, project, path, content):
            self.sess.ydoc.get("files", type=Map)[path] = Text(content)

        orig_gated, orig_create = approval._gated, approval._create_file_live
        approval._gated = fake_gated
        approval._create_file_live = fake_create
        try:
            out = await approval.create_file.ainvoke({
                "path": "chapter2.tex",
                "content": "\\section{Two}\nClaim \\cite{missingkey}.\n",
            })
        finally:
            approval._gated, approval._create_file_live = orig_gated, orig_create

        self.assertIn("Created and accepted chapter2.tex", out)
        self.assertIn("missingkey", out)


class TestPromptTellsTheAgentToActOnIt(unittest.TestCase):
    def test_editor_prompt_requires_verification(self):
        from app.agent.nodes.editor_agent import AUTONOMOUS_SYSTEM, EDITOR_SYSTEM

        for prompt in (EDITOR_SYSTEM, AUTONOMOUS_SYSTEM):
            self.assertIn("check_references", prompt)
            self.assertIn("diagnostic", prompt.lower())

    def test_editor_prompt_forbids_reporting_success_over_a_problem(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("never report success over it", EDITOR_SYSTEM.lower())

    def test_citation_rule_names_all_three_conditions(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("grep('<bibkey>', '*.bib')", EDITOR_SYSTEM)
        self.assertIn("\\\\bibliography", EDITOR_SYSTEM)


if __name__ == "__main__":
    unittest.main()
