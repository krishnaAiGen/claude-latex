"""S1.2 — the agent can compile and read LaTeX's own verdict.

`\\cite` keys that do not resolve and `\\ref`s with no target are reported by the
LaTeX engine itself, which is authoritative in a way static analysis is not. The
page count comes from the same log line, which makes a stated page limit
checkable rather than merely remembered.
"""
import unittest

from app.services.compiler import parse_page_count, parse_undefined

LOG_OK = """This is pdfTeX, Version 3.141592653-2.6-1.40.25
(./main.tex
LaTeX Warning: Citation `devlin2019' on page 1 undefined on input line 12.
LaTeX Warning: Reference `fig:arch' on page 2 undefined on input line 20.
[1] [2] [3]
Output written on main.pdf (3 pages, 84213 bytes).
"""

LOG_MULTIPASS = """... first pass ...
Output written on main.pdf (6 pages, 1000 bytes).
... latexmk reruns to settle references ...
Output written on main.pdf (7 pages, 1200 bytes).
"""


class TestPageCount(unittest.TestCase):
    def test_page_count_is_parsed(self):
        self.assertEqual(parse_page_count(LOG_OK), 3)

    def test_last_pass_wins(self):
        """latexmk reruns pdflatex to settle references; only the final pass
        reflects the finished document."""
        self.assertEqual(parse_page_count(LOG_MULTIPASS), 7)

    def test_singular_page_is_handled(self):
        self.assertEqual(parse_page_count("Output written on a.pdf (1 page, 10 bytes)."), 1)

    def test_no_output_line_gives_none(self):
        self.assertIsNone(parse_page_count("! LaTeX Error: Emergency stop."))

    def test_empty_and_none_logs_are_safe(self):
        self.assertIsNone(parse_page_count(""))
        self.assertIsNone(parse_page_count(None))

    def test_subdirectory_output_path(self):
        log = "Output written on chapters/intro.pdf (12 pages, 1 bytes)."
        self.assertEqual(parse_page_count(log), 12)


class TestUndefinedParsing(unittest.TestCase):
    def test_undefined_citations_and_references_are_separated(self):
        cites, refs = parse_undefined(LOG_OK)
        self.assertEqual(cites, ["devlin2019"])
        self.assertEqual(refs, ["fig:arch"])

    def test_duplicates_are_collapsed(self):
        log = (
            "LaTeX Warning: Citation `a' on page 1 undefined on input line 1.\n"
            "LaTeX Warning: Citation `a' on page 4 undefined on input line 9.\n"
        )
        cites, _ = parse_undefined(log)
        self.assertEqual(cites, ["a"])

    def test_clean_log_yields_nothing(self):
        self.assertEqual(parse_undefined("Output written on main.pdf (2 pages, 1 bytes)."), ([], []))

    def test_empty_log_is_safe(self):
        self.assertEqual(parse_undefined(None), ([], []))

    def test_straight_quote_variant(self):
        log = "LaTeX Warning: Citation 'smith2020' on page 1 undefined."
        cites, _ = parse_undefined(log)
        self.assertEqual(cites, ["smith2020"])


class TestOnlyTheFinalPassCounts(unittest.TestCase):
    """A latexmk run is pdflatex → bibtex → pdflatex → bibtex → pdflatex, and the
    FIRST pass necessarily reports every citation undefined: bibtex has not run
    yet, so no .bbl exists to link against. Reading the whole log is how a fully
    resolved paper gets reported as "25 undefined citations" while its .bbl sits
    next to it holding all 25 entries — which is exactly what was shipped.
    """

    LOG = """Latexmk: applying rule 'pdflatex'...
Run number 1 of rule 'pdflatex'
LaTeX Warning: Citation `vaswani2017' on page 1 undefined on input line 8.
LaTeX Warning: Reference `fig:arch' on page 1 undefined on input line 9.
Output written on paper.pdf (1 page, 26662 bytes).
Latexmk: applying rule 'bibtex paper'...
Latexmk: applying rule 'pdflatex'...
Run number 2 of rule 'pdflatex'
LaTeX Warning: Citation `vaswani2017' on page 1 undefined on input line 8.
Output written on paper.pdf (1 page, 46511 bytes).
Latexmk: applying rule 'bibtex paper'...
Latexmk: applying rule 'pdflatex'...
Run number 3 of rule 'pdflatex'
Output written on paper.pdf (1 page, 36840 bytes).
"""

    def test_resolved_citations_are_not_reported(self):
        self.assertEqual(parse_undefined(self.LOG), ([], []))

    def test_a_genuinely_unresolved_key_still_surfaces(self):
        """The guard must not simply silence the check."""
        log = self.LOG + (
            "LaTeX Warning: Citation `ghost2024' on page 1 undefined on input line 8.\n"
        )
        cites, _ = parse_undefined(log)
        self.assertEqual(cites, ["ghost2024"])

    def test_single_pass_logs_are_read_whole(self):
        """The bare-pdflatex fallback has no latexmk pass markers."""
        cites, refs = parse_undefined(LOG_OK)
        self.assertEqual(cites, ["devlin2019"])
        self.assertEqual(refs, ["fig:arch"])

    def test_repeated_errors_are_reported_once(self):
        """A source error reproduces on every pass; three copies of the same four
        errors pushes the real ones past _COMPILE_MAX_ERRORS."""
        from app.services.compiler import parse_latex_log

        log = "\n".join([
            "! Undefined control sequence.",
            "main.tex:12: Missing $ inserted.",
            "LaTeX Warning: Something is off.",
        ] * 3)
        errors, warnings = parse_latex_log(log)
        self.assertEqual(len(errors), 2)
        self.assertEqual(len(warnings), 1)

    def test_distinct_errors_are_all_kept(self):
        from app.services.compiler import parse_latex_log

        log = "main.tex:12: Missing $ inserted.\nmain.tex:40: Missing $ inserted."
        errors, _ = parse_latex_log(log)
        self.assertEqual([e.line for e in errors], [12, 40])


class TestOverfullBoxes(unittest.TestCase):
    """The document compiles, and part of it is off the text block.

    This is how a paper reaches its reader visibly broken while passing every
    other check here — observed live: three tables whose last column had spilled
    out of the page, in a run where the compile was reported clean. Nothing else
    can see it. It is not an error, so it lands in `warnings`, which no caller
    reads; and it overflows the text MARGIN without crossing the paper EDGE, so
    pdf_inspect's geometric check misses it too. TeX measures it for us, in
    points, and that measurement was simply being discarded.
    """

    # Verbatim from a real latexmk run of a 6-column table in an 11pt article.
    REAL = (
        "Latexmk: applying rule 'pdflatex'...\n"
        "LaTeX Warning: Reference `eq:nonexistent' on page 1 undefined on input line 5.\n"
        "Overfull \\hbox (124.96762pt too wide) in paragraph at lines 9--17\n"
        "Output written on t.pdf (1 page, 1 bytes).\n"
    )

    def test_a_table_wider_than_the_page_is_reported_with_its_size(self):
        from app.services.compiler import parse_overfull

        found = parse_overfull(self.REAL)
        self.assertEqual(len(found), 1)
        pt, where = found[0]
        self.assertAlmostEqual(pt, 124.97, places=1)
        self.assertIn("9--17", where)

    def test_ordinary_typography_is_not_reported(self):
        """Every justified document has dozens of these; reporting them would
        bury the one that matters."""
        from app.services.compiler import parse_overfull

        noise = "\n".join(
            f"Overfull \\hbox ({pt}pt too wide) in paragraph at lines {i}--{i+1}"
            for i, pt in enumerate([1.2, 3.4, 7.9, 15.0])
        )
        self.assertEqual(parse_overfull(noise), [])

    def test_the_threshold_is_adjustable(self):
        from app.services.compiler import parse_overfull

        log = "Overfull \\hbox (9.0pt too wide) in paragraph at lines 1--2"
        self.assertEqual(parse_overfull(log), [])
        self.assertEqual(len(parse_overfull(log, min_pt=5)), 1)

    def test_widest_first(self):
        from app.services.compiler import parse_overfull

        log = (
            "Overfull \\hbox (30.0pt too wide) in paragraph at lines 1--2\n"
            "Overfull \\hbox (90.0pt too wide) in alignment at lines 5--9\n"
        )
        self.assertEqual([round(pt) for pt, _ in parse_overfull(log)], [90, 30])

    def test_duplicates_across_passes_are_collapsed(self):
        from app.services.compiler import parse_overfull

        one = "Overfull \\hbox (50.0pt too wide) in paragraph at lines 1--2"
        self.assertEqual(len(parse_overfull(one + "\n" + one)), 1)

    def test_empty_and_clean_logs_are_safe(self):
        from app.services.compiler import parse_overfull

        self.assertEqual(parse_overfull(""), [])
        self.assertEqual(parse_overfull(None), [])
        self.assertEqual(parse_overfull("Output written on main.pdf (3 pages, 1 bytes)."), [])


class _Result:
    def __init__(self, success=True, pages=3, errors=None, log=""):
        self.success = success
        self.pages = pages
        self.errors = errors or []
        self.log = log
        self.warnings = []


class _Err:
    def __init__(self, message, line=None, file=None):
        self.message = message
        self.line = line
        self.file = file


class CompileToolBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.agent.tools import approval

        self.approval = approval
        approval._compile_attempts.clear()
        approval.set_run_context("u1", "cc", "main.tex")

        async def _noflush(owner, project):
            return None

        self._orig_flush = approval._flush_live_text_to_s3
        approval._flush_live_text_to_s3 = _noflush

    def tearDown(self):
        self.approval._flush_live_text_to_s3 = self._orig_flush
        self.approval._compile_attempts.clear()

    def _patch_compile(self, result):
        import app.services.compiler as compiler

        self.compile_calls: list[dict] = []

        async def fake(owner, project, latex_content=None, file_path=None, clean=False):
            self.compile_calls.append({"file_path": file_path, "clean": clean})
            return result

        self._orig_compile = compiler.compile_latex
        compiler.compile_latex = fake
        self.addCleanup(lambda: setattr(compiler, "compile_latex", self._orig_compile))

    async def _run(self, **kwargs):
        return await self.approval.compile_check.ainvoke(kwargs)


class TestCompileCheckOutput(CompileToolBase):
    async def test_success_reports_page_count(self):
        self._patch_compile(_Result(pages=7, log="Output written on main.pdf (7 pages, 1 bytes)."))
        out = await self._run()
        self.assertIn("COMPILED OK", out)
        self.assertIn("7 page(s)", out)
        self.assertIn("No undefined citations or references", out)

    async def test_undefined_citation_is_surfaced_as_bracket_question(self):
        self._patch_compile(_Result(log=LOG_OK, pages=3))
        out = await self._run()
        self.assertIn("UNDEFINED CITATIONS", out)
        self.assertIn("devlin2019", out)
        self.assertIn("[?]", out)
        self.assertIn("check_references", out, "must point at the tool with the remedy")

    async def test_undefined_reference_is_surfaced(self):
        self._patch_compile(_Result(log=LOG_OK, pages=3))
        out = await self._run()
        self.assertIn("UNDEFINED REFERENCES", out)
        self.assertIn("fig:arch", out)
        self.assertIn("\\label", out)

    async def test_failure_lists_errors_with_location(self):
        self._patch_compile(_Result(
            success=False, pages=None,
            errors=[_Err("Undefined control sequence", line=42, file="main.tex")],
        ))
        out = await self._run()
        self.assertIn("COMPILE FAILED", out)
        self.assertIn("main.tex:42", out)
        self.assertIn("Undefined control sequence", out)
        self.assertIn("Fix the FIRST error", out)

    async def test_error_list_is_capped(self):
        errs = [_Err(f"error {i}", line=i, file="main.tex") for i in range(40)]
        self._patch_compile(_Result(success=False, pages=None, errors=errs))
        out = await self._run()
        self.assertIn("and 28 more error(s)", out)

    async def test_unknown_page_count_is_stated_not_faked(self):
        self._patch_compile(_Result(pages=None, log=""))
        out = await self._run()
        self.assertIn("page count unknown", out)

    async def test_compiler_exception_is_reported_as_unverified(self):
        import app.services.compiler as compiler

        async def boom(*a, **k):
            raise RuntimeError("latexmk missing")

        self._orig_compile = compiler.compile_latex
        compiler.compile_latex = boom
        self.addCleanup(lambda: setattr(compiler, "compile_latex", self._orig_compile))

        out = await self._run()
        self.assertIn("Could not run the compile", out)
        self.assertIn("unverified", out)


class TestCompileCheckReportsOverflow(CompileToolBase):
    async def test_a_clean_build_that_overflows_still_says_so(self):
        """"COMPILED OK" over a table sitting in the margin is a false all-clear."""
        self._patch_compile(_Result(
            pages=13,
            log="Overfull \\hbox (124.96762pt too wide) in paragraph at lines 9--17",
        ))
        out = await self._run()
        self.assertIn("COMPILED OK", out)
        self.assertIn("TOO WIDE FOR THE PAGE", out)
        self.assertIn("125pt", out)
        self.assertIn("table", out.lower(), "must name the usual cause")

    async def test_a_tidy_document_says_nothing_about_overflow(self):
        self._patch_compile(_Result(pages=3, log="Output written on m.pdf (3 pages, 1 bytes)."))
        out = await self._run()
        self.assertNotIn("TOO WIDE", out)


class TestHardCompile(CompileToolBase):
    """The escape hatch for a build whose staleness lives in the CACHE rather
    than in the source — an edit that never appears, a bibliography that will
    not update, a file reported missing that plainly exists. Recompiling does
    not fix any of those; discarding the cache does.
    """

    async def test_default_is_incremental(self):
        self._patch_compile(_Result(pages=2, log="Output written on m.pdf (2 pages, 1 bytes)."))
        await self._run()
        self.assertEqual(self.compile_calls[0]["clean"], False)

    async def test_clean_is_passed_through(self):
        self._patch_compile(_Result(pages=2, log="Output written on m.pdf (2 pages, 1 bytes)."))
        await self._run(clean=True)
        self.assertEqual(self.compile_calls[0]["clean"], True)

    async def test_a_hard_compile_costs_the_same_budget(self):
        """It is strictly more expensive than a normal compile, so it must not be
        a way around the per-turn cap."""
        self._patch_compile(_Result(pages=2, log="Output written on m.pdf (2 pages, 1 bytes)."))
        for _ in range(self.approval.COMPILE_MAX_PER_TURN):
            await self._run(clean=True)
        self.assertIn("Compile limit reached", await self._run())

    def test_the_tool_tells_the_model_when_to_use_it(self):
        # Normalized: the docstring is hard-wrapped, so phrases straddle newlines.
        doc = " ".join(self.approval.compile_check.description.split())
        self.assertIn("clean=true", doc)
        for symptom in ("not in the PDF", "reported missing", "will not update"):
            self.assertIn(symptom, doc, symptom)


class TestCompileBudget(CompileToolBase):
    async def test_per_turn_cap_is_enforced(self):
        self._patch_compile(_Result(pages=2, log="Output written on m.pdf (2 pages, 1 bytes)."))
        for _ in range(self.approval.COMPILE_MAX_PER_TURN):
            self.assertIn("COMPILED OK", await self._run())
        blocked = await self._run()
        self.assertIn("Compile limit reached", blocked)
        self.assertIn("check_references, which is free", blocked)

    async def test_turn_boundary_resets_the_budget(self):
        self._patch_compile(_Result(pages=2, log="Output written on m.pdf (2 pages, 1 bytes)."))
        for _ in range(self.approval.COMPILE_MAX_PER_TURN):
            await self._run()
        self.approval.clear_resolved("cc")
        self.assertIn("COMPILED OK", await self._run())


class TestRegistration(unittest.TestCase):
    def test_compile_check_is_bound_and_read_only(self):
        from app.agent.tools import approval

        self.assertIn("compile_check", [t.name for t in approval.FILE_TOOLS])
        self.assertIn("compile_check", approval.READ_ONLY_TOOLS)
        self.assertNotIn("compile_check", approval.MUTATING_TOOLS)

    def test_both_verification_tools_are_advertised(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("check_references", EDITOR_SYSTEM)
        self.assertIn("compile_check", EDITOR_SYSTEM)


if __name__ == "__main__":
    unittest.main()
