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

        async def fake(owner, project, latex_content=None, file_path=None):
            return result

        self._orig_compile = compiler.compile_latex
        compiler.compile_latex = fake
        self.addCleanup(lambda: setattr(compiler, "compile_latex", self._orig_compile))

    async def _run(self):
        return await self.approval.compile_check.ainvoke({})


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
