"""Looking at the compiled PDF — the artifact the reader actually gets.

Every other check in the pipeline reads the SOURCE. `citation_lint` reads the
.tex and .bib; `compile_check` reads what the engine said about them. A document
can pass both and still be visibly broken, and the failure that motivated this is
the reverse of the usual one: the tools reported problems the document did not
have, and had no way to look and see that.

The properties pinned here:

1. The EXACT layer is exact. "[?]" in the rendered text is not a heuristic — it
   is the unresolved citation the reader sees. These tests build real PDFs and
   assert on what comes back out of them.
2. The two layers stay LABELLED. A measurement and a vision model's impression
   must never be presented to the agent as the same kind of claim.
3. Staleness is declared. read_pdf reads whatever PDF is on disk, which may
   predate this turn's edits — inspecting last turn's page and "fixing" what it
   shows is worse than not looking at all.

Run:
    pytest backend/tests/test_read_pdf.py
"""
import unittest

import pymupdf

from app.services import pdf_inspect


def _make_pdf(pages: list[str], *, overflow: bool = False, draw: bool = False) -> bytes:
    """A real PDF with the given text per page (PyMuPDF, no LaTeX needed)."""
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 100), text, fontsize=11)
        if overflow:
            # Reproduce the geometry of an overfull line: a block that STARTS
            # inside the page and runs past its right edge. Large type near the
            # boundary is the only way to get a real overhang out of
            # insert_text, which clips whatever does not fit — and content
            # entirely outside the crop box is dropped by the extractor before
            # any detector could see it, so straddling is the honest fixture.
            page.insert_text((page.rect.x1 - 30, 200), "WWWW", fontsize=40)
        if draw:
            page.draw_rect(pymupdf.Rect(100, 300, 300, 400))
    out = doc.tobytes()
    doc.close()
    return out


class TestExactLayer(unittest.TestCase):
    def test_unresolved_citations_are_counted_as_printed(self):
        rep = pdf_inspect.analyze(_make_pdf(["Prior work [?] and later [?] show"]))
        self.assertEqual(rep.page_count, 1)
        self.assertEqual(rep.pages[0].unresolved_cites, 2)

    def test_unresolved_refs_are_counted(self):
        rep = pdf_inspect.analyze(_make_pdf(["See Figure ?? for the pipeline"]))
        self.assertEqual(rep.pages[0].unresolved_refs, 1)

    def test_a_clean_page_reports_nothing(self):
        rep = pdf_inspect.analyze(_make_pdf(["A perfectly ordinary paragraph of text."]))
        p = rep.pages[0]
        self.assertEqual((p.unresolved_cites, p.unresolved_refs), (0, 0))
        self.assertFalse(p.blank)
        self.assertFalse(p.overflowing)
        self.assertEqual(rep.problem_pages, [])

    def test_blank_pages_are_found(self):
        rep = pdf_inspect.analyze(_make_pdf(["Real content here, plenty of it to read.", ""]))
        self.assertFalse(rep.pages[0].blank)
        self.assertTrue(rep.pages[1].blank)
        self.assertEqual(rep.problem_pages, [2])

    def test_a_page_with_only_a_drawing_is_not_blank(self):
        """A full-page figure has almost no text — calling it blank would send
        the agent hunting for a problem that isn't there."""
        rep = pdf_inspect.analyze(_make_pdf([""], draw=True))
        self.assertFalse(rep.pages[0].blank)

    def test_content_crossing_the_page_edge_is_flagged(self):
        rep = pdf_inspect.analyze(_make_pdf(["This line runs off the paper"], overflow=True))
        self.assertTrue(rep.pages[0].overflowing)

    def test_ordinary_text_is_not_flagged_as_overflow(self):
        """The tolerance exists so glyph-extent noise doesn't manufacture a
        finding on every page."""
        rep = pdf_inspect.analyze(_make_pdf(["A normal line of body text, set well inside the margins."]))
        self.assertFalse(rep.pages[0].overflowing)

    def test_a_short_but_real_page_is_not_called_blank(self):
        rep = pdf_inspect.analyze(_make_pdf(["Chapter 3"]))
        self.assertFalse(rep.pages[0].blank)

    def test_a_page_carrying_only_a_running_head_and_folio_is_blank(self):
        """The case a character count gets backwards: the furniture is LONGER
        than the section opener above, yet this page is the empty one."""
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 30), "CHAPTER 3.  INTRODUCTION TO THE METHOD", fontsize=9)
        page.insert_text((300, page.rect.y1 - 30), "41", fontsize=9)
        pdf = doc.tobytes()
        doc.close()

        rep = pdf_inspect.analyze(pdf)
        self.assertTrue(rep.pages[0].blank)
        self.assertGreater(rep.pages[0].chars, rep.pages[0].body_chars)

    def test_page_count_is_the_readers_count(self):
        rep = pdf_inspect.analyze(_make_pdf(["one", "two", "three"]))
        self.assertEqual(rep.page_count, 3)
        self.assertEqual([p.number for p in rep.pages], [1, 2, 3])


class TestPageSelection(unittest.TestCase):
    def test_an_explicit_request_wins(self):
        rep = pdf_inspect.analyze(_make_pdf(["a", "b", "c", "d"]))
        self.assertEqual(pdf_inspect.select_pages(rep, [3, 2]), [3, 2])

    def test_out_of_range_pages_are_dropped(self):
        rep = pdf_inspect.analyze(_make_pdf(["a", "b"]))
        self.assertEqual(pdf_inspect.select_pages(rep, [2, 99, 0]), [2])

    def test_problem_pages_get_the_budget_first(self):
        pages = ["clean text here"] * 5
        pages[3] = "a citation [?] that never resolved"
        rep = pdf_inspect.analyze(_make_pdf(pages))
        self.assertIn(4, pdf_inspect.select_pages(rep, None))

    def test_selection_is_capped(self):
        rep = pdf_inspect.analyze(_make_pdf(["x"] * 20))
        self.assertEqual(len(pdf_inspect.select_pages(rep, None)), pdf_inspect.MAX_VISION_PAGES)


class TestRendering(unittest.TestCase):
    def test_pages_render_to_png_data_urls(self):
        pdf = _make_pdf(["one", "two"])
        urls = pdf_inspect.render_pages(pdf, [1, 2], dpi=50)
        self.assertEqual(len(urls), 2)
        for u in urls:
            self.assertTrue(u.startswith("data:image/png;base64,"))
            self.assertGreater(len(u), 200)

    def test_out_of_range_pages_are_skipped_not_fatal(self):
        self.assertEqual(pdf_inspect.render_pages(_make_pdf(["one"]), [5], dpi=50), [])


class TestReportShape(unittest.TestCase):
    """The report is read by a model that will act on it, so the line between
    'measured' and 'a model thought' has to survive into the text."""

    def test_exact_and_visual_findings_are_labelled_separately(self):
        rep = pdf_inspect.analyze(_make_pdf(["broken [?] citation"]))
        out = pdf_inspect.format_report(rep, [1], "Figure 1 overflows the column.")
        self.assertIn("EXACT", out)
        self.assertIn("VISUAL CHECK", out)
        self.assertLess(out.index("EXACT"), out.index("VISUAL CHECK"))

    def test_the_visual_half_is_marked_as_unverified(self):
        rep = pdf_inspect.analyze(_make_pdf(["text"]))
        out = pdf_inspect.format_report(rep, [1], "Something looks off.")
        self.assertIn("lead to verify, not a fact", out)

    def test_a_clean_document_says_so_plainly(self):
        rep = pdf_inspect.analyze(_make_pdf(["ordinary text"]))
        out = pdf_inspect.format_report(rep, [1], "")
        self.assertIn("No [?] citations", out)
        self.assertNotIn("VISUAL CHECK", out)

    def test_staleness_note_is_carried_into_the_report(self):
        rep = pdf_inspect.analyze(_make_pdf(["text"]))
        out = pdf_inspect.format_report(rep, [1], "", staleness_note="NOTE: stale PDF")
        self.assertIn("NOTE: stale PDF", out)

    def test_findings_point_at_the_page(self):
        rep = pdf_inspect.analyze(_make_pdf(["fine", "a [?] here"]))
        out = pdf_inspect.format_report(rep, [2], "")
        self.assertIn("p2", out)


class TestReadPdfTool(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.agent.tools import approval

        self.approval = approval
        approval._pdf_looks.clear()
        approval._compiled_this_turn.clear()
        approval.set_run_context("u1", "pp", "main.tex")

        self.pdf = _make_pdf(["a [?] citation on page one"])
        self._orig_load = approval._load_compiled_pdf
        self._orig_visual = pdf_inspect.visual_review

        async def fake_load(owner, project, active):
            return self.pdf

        async def fake_visual(images, page_numbers, question, model=None):
            self.visual_call = {"n": len(images), "pages": page_numbers, "q": question}
            return "Figure 1 sits outside the text block."

        approval._load_compiled_pdf = fake_load
        pdf_inspect.visual_review = fake_visual
        self.visual_call = None

    def tearDown(self):
        self.approval._load_compiled_pdf = self._orig_load
        pdf_inspect.visual_review = self._orig_visual
        self.approval._pdf_looks.clear()
        self.approval._compiled_this_turn.clear()

    async def _run(self, **kwargs):
        return await self.approval.read_pdf.ainvoke(kwargs)

    async def test_it_reports_both_layers(self):
        self.approval._compiled_this_turn.add("pp")
        out = await self._run()
        self.assertIn("EXACT", out)
        self.assertIn("literal [?]", out)
        self.assertIn("Figure 1 sits outside the text block.", out)

    async def test_a_pdf_from_an_earlier_turn_is_declared_stale(self):
        """Nothing compiled this turn, so the PDF cannot contain this turn's edits."""
        out = await self._run()
        self.assertIn("earlier compile", out)
        self.assertIn("does NOT include any edit made this turn", out)

    async def test_a_fresh_compile_clears_the_staleness_warning(self):
        self.approval._compiled_this_turn.add("pp")
        out = await self._run()
        self.assertNotIn("earlier compile", out)

    async def test_missing_pdf_sends_the_agent_to_compile_first(self):
        async def no_pdf(owner, project, active):
            return None

        self.approval._load_compiled_pdf = no_pdf
        out = await self._run()
        self.assertIn("no compiled PDF", out)
        self.assertIn("compile_check()", out)

    async def test_explicit_pages_reach_the_visual_pass(self):
        self.pdf = _make_pdf(["one", "two", "three"])
        await self._run(pages=[3])
        self.assertEqual(self.visual_call["pages"], [3])
        self.assertEqual(self.visual_call["n"], 1)

    async def test_the_question_is_forwarded(self):
        await self._run(question="does Figure 2 fit the column?")
        self.assertEqual(self.visual_call["q"], "does Figure 2 fit the column?")

    async def test_a_failing_visual_pass_still_returns_the_exact_findings(self):
        async def boom(*a, **k):
            raise RuntimeError("vision model down")

        pdf_inspect.visual_review = boom
        out = await self._run()
        self.assertIn("literal [?]", out)
        self.assertIn("vision model down", out)

    async def test_per_turn_cap_is_enforced(self):
        for _ in range(self.approval.READ_PDF_MAX_PER_TURN):
            await self._run()
        self.assertIn("limit reached", await self._run())

    async def test_turn_boundary_resets_the_budget(self):
        for _ in range(self.approval.READ_PDF_MAX_PER_TURN):
            await self._run()
        self.approval.clear_resolved("pp")
        self.assertNotIn("limit reached", await self._run())


class TestRegistration(unittest.TestCase):
    def test_read_pdf_is_bound_and_read_only(self):
        from app.agent.tools import approval

        names = [t.name for t in approval.FILE_TOOLS]
        self.assertIn("read_pdf", names)
        self.assertIn("read_pdf", approval.READ_ONLY_TOOLS)
        self.assertNotIn("read_pdf", approval.MUTATING_TOOLS)

    def test_it_is_available_in_plan_mode(self):
        """Planning a layout change without looking at the layout is guessing."""
        from app.agent.tools import approval

        self.assertIn("read_pdf", [t.name for t in approval.READ_ONLY_FILE_TOOLS])

    def test_the_answer_path_can_look_too(self):
        from app.agent import graph

        self.assertIn("read_pdf", [t.name for t in graph._answer_lookup_tools()])

    def test_the_editor_prompt_tells_the_loop_to_look_after_compiling(self):
        from app.agent.nodes import editor_agent

        for prompt in (editor_agent.EDITOR_SYSTEM, editor_agent.AUTONOMOUS_SYSTEM):
            self.assertIn("read_pdf", prompt)

    def test_the_prompt_bounds_repeated_fix_attempts(self):
        """An agent that cannot fix something must say so, not keep editing."""
        from app.agent.nodes import editor_agent

        for prompt in (editor_agent.EDITOR_SYSTEM, editor_agent.AUTONOMOUS_SYSTEM):
            self.assertIn("at most TWICE", prompt)


if __name__ == "__main__":
    unittest.main()
