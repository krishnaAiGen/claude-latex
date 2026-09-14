"""Diagrams as TikZ, compile-checked before they are proposed.

Writing mode already had a figure tool — `generate_figure`, the image model that
research mode's `generate_illustration` also calls. That is the right tool for
illustrative artwork and the wrong one for a paper's architecture figure: raster
output beside vector type, labels the model misspells, nothing the author can
edit afterwards, and barred outright from anything with data in it.

TikZ fixes all of that and introduces one problem that matters more here than
anywhere else: TikZ that does not compile takes the whole document down, and in
autonomous mode it lands unreviewed. So the unit of work is not "generate TikZ",
it is "generate TikZ AND PROVE IT BUILDS" — which is what these tests pin.

The sharpest one is `test_a_produced_pdf_is_not_proof_of_success`. `_run_pdflatex`
runs latexmk with -f and nonstopmode, so a tikzpicture referencing an undefined
node still emits a page. Checked live: a 1KB image, a clean exit, and
"! Package pgf Error: No shape named `nonexistent'" sitting in the log. Trusting
the PDF's existence would have shipped broken diagrams that looked validated.

Run:
    pytest backend/tests/test_create_diagram.py
"""
import unittest
from unittest.mock import patch

from app.services import tikz

GOOD = r"""\usetikzlibrary{arrows.meta,positioning}
\begin{tikzpicture}[box/.style={draw, rounded corners, minimum width=2cm}]
\node[box] (a) {Input};
\node[box, right=of a] (b) {Encoder};
\draw[->] (a) -- (b);
\end{tikzpicture}"""

# References a node that was never defined — the most common way generated TikZ
# fails, and one that still produces a PDF.
BROKEN = r"""\begin{tikzpicture}
\node (a) {Input};
\draw[->] (a) -- (nonexistent);
\end{tikzpicture}"""


class TestStandaloneDocument(unittest.TestCase):
    def test_body_is_wrapped_not_rewritten(self):
        doc = tikz.standalone_document(GOOD)
        self.assertIn(GOOD.strip(), doc)
        self.assertIn(r"\documentclass[border=4pt]{standalone}", doc)
        self.assertIn(r"\usepackage{tikz}", doc)

    def test_standalone_crops_to_the_drawing(self):
        """Otherwise the preview is a small diagram marooned on an A4 page."""
        self.assertIn("standalone", tikz.standalone_document(GOOD))


class TestPreambleRequirements(unittest.TestCase):
    def test_declared_libraries_are_reported(self):
        need = tikz.preamble_requirements(GOOD)
        self.assertIn(r"\usepackage{tikz}", need)
        self.assertIn(r"\usetikzlibrary{arrows.meta}", need)
        self.assertIn(r"\usetikzlibrary{positioning}", need)

    def test_libraries_used_but_not_declared_are_recovered(self):
        """A missing declaration is exactly the failure this prevents, so infer it
        from the drawing rather than trusting the generator to have said so."""
        body = r"\begin{tikzpicture}\node (a) {A}; \node[right=of a] (b) {B}; \draw[->] (a)--(b);\end{tikzpicture}"
        need = tikz.preamble_requirements(body)
        self.assertIn(r"\usetikzlibrary{positioning}", need)
        self.assertIn(r"\usetikzlibrary{arrows.meta}", need)

    def test_unused_libraries_are_not_dumped_into_someone_elses_preamble(self):
        body = r"\begin{tikzpicture}\node (a) {A};\end{tikzpicture}"
        need = tikz.preamble_requirements(body)
        self.assertEqual(need, [r"\usepackage{tikz}"])


class TestRenderValidation(unittest.IsolatedAsyncioTestCase):
    """These compile real LaTeX. Skipped where latexmk is absent."""

    @classmethod
    def setUpClass(cls):
        import shutil

        if not (shutil.which("latexmk") or shutil.which("pdflatex")):
            raise unittest.SkipTest("no LaTeX toolchain available")

    async def test_valid_tikz_compiles_and_renders(self):
        out = await tikz.render(GOOD, dpi=60)
        self.assertTrue(out.ok, out.first_error)
        self.assertTrue(out.png)
        self.assertEqual(out.errors, [])

    async def test_a_produced_pdf_is_not_proof_of_success(self):
        """latexmk -f emits a page for a broken picture. The LOG is the verdict."""
        out = await tikz.render(BROKEN, dpi=60)
        self.assertFalse(out.ok)
        self.assertTrue(out.errors)
        self.assertIn("nonexistent", " ".join(out.errors).lower() + out.log.lower())

    async def test_failure_carries_the_engines_own_words(self):
        """The repair prompt is only as good as the error fed into it."""
        out = await tikz.render(BROKEN, dpi=60)
        self.assertTrue(out.first_error)
        self.assertNotEqual(out.first_error, "the diagram did not produce a page")


class _Resp:
    def __init__(self, content):
        self.content = content
        self.usage_metadata = {"input_tokens": 10, "output_tokens": 50}


class TestCreateDiagramTool(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.agent.tools import approval

        self.approval = approval
        approval._resolved_edits.clear()
        approval._rendered_diagrams.clear()
        approval._diagram_attempts.clear()
        approval._applied_paths.clear()
        approval.set_run_context("u1", "dg", "main.tex", model="test-model")

        self.generated: list[str] = []
        self.prompts: list[str] = []

    def _patch(self, replies, render_results):
        """Fake the LLM and the compile, keeping the tool's own logic real."""
        import app.agent.tools.approval as approval

        class _LLM:
            def __init__(_self, outer):
                _self.outer = outer

            async def ainvoke(_self, messages):
                _self.outer.prompts.append(messages[-1].content)
                reply = replies[len(_self.outer.generated)]
                _self.outer.generated.append(reply)
                return _Resp(reply)

        # Renders are counted SEPARATELY from generations: a reply that isn't a
        # tikzpicture never reaches the compiler, so keying off the generation
        # count would misalign the two lists.
        self.renders = 0

        async def fake_render(body, dpi=150, data_files=None):
            result = render_results[self.renders]
            self.renders += 1
            return tikz.TikzRender(
                ok=result[0], body=body, png=b"PNGBYTES" if result[0] else None,
                errors=[] if result[0] else [result[1]],
            )

        async def fake_track(*a, **k):
            return None

        p1 = patch("app.agent.nodes.modify_latex._build_llm", lambda m, **k: _LLM(self))
        p2 = patch.object(tikz, "render", fake_render)
        p3 = patch("app.services.usage_tracker.track_llm_response", fake_track)
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

        # Auto-accept the interrupt so the whole path runs in one call.
        p4 = patch.object(approval, "interrupt", lambda review: {"decision": "accept"})
        p4.start()
        self.addCleanup(p4.stop)

    async def _run(self, **kwargs):
        args = {"spec": "encoder then decoder", "path": "figures/arch.tex"}
        args.update(kwargs)
        return await self.approval.create_diagram.ainvoke(args)

    async def test_a_valid_diagram_is_saved_as_tex(self):
        self._patch([GOOD], [(True, "")])
        with patch.object(self.approval, "_create_file_live") as created:
            out = await self._run()
        self.assertTrue(created.called)
        saved_path, saved_body = created.call_args[0][2], created.call_args[0][3]
        self.assertEqual(saved_path, "figures/arch.tex")
        self.assertIn(r"\begin{tikzpicture}", saved_body)
        self.assertIn("figures/arch.tex", out)

    async def test_the_result_tells_the_model_how_to_place_it(self):
        self._patch([GOOD], [(True, "")])
        with patch.object(self.approval, "_create_file_live"):
            out = await self._run()
        self.assertIn(r"\input{figures/arch.tex}", out)
        self.assertIn(r"\begin{figure}", out)
        self.assertIn(r"\usepackage{tikz}", out)

    async def test_a_broken_diagram_is_repaired_from_the_real_error(self):
        self._patch([BROKEN, GOOD], [(False, "No shape named `nonexistent'"), (True, "")])
        with patch.object(self.approval, "_create_file_live"):
            await self._run()
        self.assertEqual(len(self.generated), 2, "should retry once")
        self.assertIn("nonexistent", self.prompts[1], "the engine's error must reach the repair")

    async def test_a_diagram_that_never_compiles_writes_nothing(self):
        """The whole point: a broken figure must not reach the document, least of
        all in autonomous mode where nothing is reviewed."""
        self._patch([BROKEN, BROKEN], [(False, "No shape named `nonexistent'")] * 2)
        with patch.object(self.approval, "_create_file_live") as created:
            out = await self._run()
        self.assertFalse(created.called)
        self.assertIn("could not produce a diagram that compiles", out)
        self.assertIn("document is untouched", out)
        self.assertIn("nonexistent", out)

    async def test_a_non_tikz_reply_is_rejected_not_saved(self):
        self._patch(["Sure! Here is a diagram of your architecture.", GOOD], [(True, "")])
        with patch.object(self.approval, "_create_file_live") as created:
            await self._run()
        self.assertTrue(created.called)
        self.assertIn("not a tikzpicture", self.prompts[1])

    async def test_the_preview_is_the_rendered_picture(self):
        """The card shows what the TikZ DRAWS — source in a diff would make the
        user compile it in their head to review it."""
        seen = {}
        self._patch([GOOD], [(True, "")])
        with patch.object(self.approval, "interrupt", lambda r: seen.update(r) or {"decision": "accept"}), \
             patch.object(self.approval, "_create_file_live"):
            await self._run()
        self.assertTrue(seen["preview_image"].startswith("data:image/png;base64,"))
        self.assertEqual(seen["tool"], "create_diagram")
        self.assertIn(r"\begin{tikzpicture}", seen["proposed"])

    async def test_reject_writes_nothing(self):
        self._patch([GOOD], [(True, "")])
        with patch.object(self.approval, "interrupt", lambda r: {"decision": "reject"}), \
             patch.object(self.approval, "_create_file_live") as created:
            out = await self._run()
        self.assertFalse(created.called)
        self.assertIn("REJECTED", out)

    async def test_generation_is_cached_across_resumes(self):
        """The node re-runs from the top on every interrupt resume. Regenerating
        would pay for another LLM call AND show the user different TikZ than the
        one they are looking at."""
        self._patch([GOOD, GOOD], [(True, ""), (True, "")])
        with patch.object(self.approval, "_create_file_live"):
            await self._run()
            self.approval._resolved_edits.clear()  # simulate a fresh segment
            await self._run()
        self.assertEqual(len(self.generated), 1, "second pass must reuse the cached diagram")

    async def test_per_turn_cap_is_enforced(self):
        self._patch([GOOD] * 10, [(True, "")] * 10)
        with patch.object(self.approval, "_create_file_live"):
            for i in range(self.approval.DIAGRAM_MAX_PER_TURN):
                await self._run(path=f"figures/d{i}.tex")
            out = await self._run(path="figures/over.tex")
        self.assertIn("Diagram limit reached", out)

    async def test_paths_are_normalized_to_tex_under_figures(self):
        self._patch([GOOD], [(True, "")])
        with patch.object(self.approval, "_create_file_live") as created:
            await self._run(path="architecture.png")
        self.assertEqual(created.call_args[0][2], "figures/architecture.tex")

    async def test_traversal_is_stripped(self):
        self._patch([GOOD], [(True, "")])
        with patch.object(self.approval, "_create_file_live") as created:
            await self._run(path="../../etc/evil")
        self.assertEqual(created.call_args[0][2], "etc/evil.tex")


CHART = r"""\begin{tikzpicture}
\begin{axis}[xlabel={Round}, ylabel={Accuracy}, grid=major]
\addplot[mark=*] table[x=round, y=acc, col sep=comma] {data/results.csv};
\end{axis}
\end{tikzpicture}"""

CSV = "round,acc\n1,0.61\n2,0.70\n3,0.77\n"


class TestChartData(unittest.IsolatedAsyncioTestCase):
    """A chart is EVIDENCE. A reader treats a plotted line as a measurement, so
    the numbers have to come from a file they can open — checked mechanically,
    because this is the one property of a chart that cannot be walked back.
    """

    def setUp(self):
        from app.agent.tools import approval

        self.approval = approval
        approval._resolved_edits.clear()
        approval._rendered_diagrams.clear()
        approval._diagram_attempts.clear()
        approval.set_run_context("u1", "dg", "main.tex", model="test-model")
        self.rendered_with: list[dict] = []
        self.system_prompts: list[str] = []

    def _patch(self, *, data: str | None = CSV, reply=CHART, ok=True):
        class _LLM:
            def __init__(_s, outer):
                _s.outer = outer

            async def ainvoke(_s, messages):
                _s.outer.system_prompts.append(messages[0].content)
                _s.outer.ask = messages[-1].content
                return _Resp(reply)

        async def fake_render(body, dpi=150, data_files=None):
            self.rendered_with.append(data_files or {})
            return tikz.TikzRender(
                ok=ok, body=body, png=b"PNG" if ok else None,
                errors=[] if ok else ["Sorry, could not retrieve column 'ghost'"],
            )

        async def fake_read(owner, project, path):
            if data is None:
                raise FileNotFoundError(path)
            return data

        async def fake_track(*a, **k):
            return None

        for p in (
            patch("app.agent.nodes.modify_latex._build_llm", lambda m, **k: _LLM(self)),
            patch.object(tikz, "render", fake_render),
            patch("app.services.file_store.aread_file", fake_read),
            patch("app.services.usage_tracker.track_llm_response", fake_track),
            patch.object(self.approval, "interrupt", lambda r: {"decision": "accept"}),
        ):
            p.start()
            self.addCleanup(p.stop)

    async def _run(self, **kw):
        args = {"spec": "accuracy per round", "path": "figures/acc.tex", "kind": "chart"}
        args.update(kw)
        return await self.approval.create_diagram.ainvoke(args)

    async def test_a_chart_without_a_data_file_is_refused(self):
        self._patch()
        out = await self._run(data_path="")
        self.assertIn("needs its numbers to come from a file", out)
        self.assertIn("create_file", out, "must say how to fix it")
        self.assertEqual(self.rendered_with, [], "nothing should be generated")

    async def test_a_missing_data_file_is_refused(self):
        self._patch(data=None)
        out = await self._run(data_path="data/nope.csv")
        self.assertIn("does not exist", out)
        self.assertEqual(self.rendered_with, [])

    async def test_an_empty_data_file_is_refused(self):
        self._patch(data="   \n")
        out = await self._run(data_path="data/empty.csv")
        self.assertIn("nothing to plot", out)

    async def test_a_non_data_file_is_refused(self):
        self._patch()
        out = await self._run(data_path="main.tex")
        self.assertIn("not a data file", out)
        self.assertEqual(self.rendered_with, [])

    async def test_the_real_columns_are_shown_to_the_model(self):
        """It cannot use the right column names without seeing them, and a guessed
        column is the most common way a chart fails."""
        self._patch()
        with patch.object(self.approval, "_create_file_live"):
            await self._run(data_path="data/results.csv")
        self.assertIn("round,acc", self.ask)
        self.assertIn("data/results.csv", self.ask)

    async def test_it_validates_against_the_real_file_at_the_real_path(self):
        """A chart validated against a stand-in is not validated."""
        self._patch()
        with patch.object(self.approval, "_create_file_live"):
            await self._run(data_path="data/results.csv")
        self.assertEqual(self.rendered_with[0], {"data/results.csv": CSV})

    async def test_a_chart_uses_the_chart_prompt(self):
        self._patch()
        with patch.object(self.approval, "_create_file_live"):
            await self._run(data_path="data/results.csv")
        self.assertIn("THE DATA IS GIVEN TO YOU", self.system_prompts[0])
        self.assertIn("NEVER type numeric values", self.system_prompts[0])

    async def test_a_diagram_still_uses_the_diagram_prompt(self):
        self._patch(reply=GOOD)
        with patch.object(self.approval, "_create_file_live"):
            await self._run(kind="architecture", path="figures/arch.tex")
        self.assertIn("You write TikZ figures", self.system_prompts[0])

    async def test_the_result_warns_about_the_data_path(self):
        self._patch()
        with patch.object(self.approval, "_create_file_live"):
            out = await self._run(data_path="data/results.csv")
        self.assertIn("data/results.csv", out)
        self.assertIn("relative to the main document", out)

    async def test_a_bad_column_fails_validation_and_writes_nothing(self):
        """pgfplots refuses a column that isn't in the file — which is exactly
        why the chart is compiled against the real data before it is proposed."""
        self._patch(ok=False)
        with patch.object(self.approval, "_create_file_live") as created:
            out = await self._run(data_path="data/results.csv")
        self.assertFalse(created.called)
        self.assertIn("could not produce a chart that compiles", out)
        self.assertIn("could not retrieve column", out)


class TestChartPreamble(unittest.TestCase):
    def test_a_chart_asks_for_pgfplots_and_a_pinned_compat(self):
        need = tikz.preamble_requirements(CHART)
        self.assertIn(r"\usepackage{pgfplots}", need)
        self.assertIn(r"\pgfplotsset{compat=1.18}", need)

    def test_a_plain_diagram_does_not_drag_pgfplots_in(self):
        self.assertNotIn(r"\usepackage{pgfplots}", tikz.preamble_requirements(GOOD))


class TestRegistration(unittest.TestCase):
    def test_it_is_bound_and_treated_as_mutating(self):
        from app.agent.tools import approval

        self.assertIn("create_diagram", [t.name for t in approval.FILE_TOOLS])
        self.assertIn("create_diagram", approval.MUTATING_TOOLS)
        self.assertNotIn("create_diagram", approval.READ_ONLY_TOOLS)

    def test_it_is_not_bound_in_plan_mode(self):
        """Plan mode binds no mutating tool; a diagram writes a file."""
        from app.agent.tools import approval

        self.assertNotIn("create_diagram", [t.name for t in approval.READ_ONLY_FILE_TOOLS])

    def test_it_is_not_gated_on_the_image_generation_plan(self):
        """It calls a text model and LaTeX, not the image model — a paper's
        architecture figure should not be a paid add-on."""
        from app.agent.tools import approval

        self.assertNotIn("create_diagram", [t.name for t in approval.IMAGE_TOOLS])

    def test_the_prompt_prefers_it_over_the_image_model(self):
        from app.agent.nodes import editor_agent

        self.assertIn("create_diagram", editor_agent.EDITOR_SYSTEM)
        self.assertIn("create_diagram", editor_agent.AUTONOMOUS_SYSTEM)
        self.assertIn("DEFAULT TO create_diagram", editor_agent._FIGURE_NOTE)


if __name__ == "__main__":
    unittest.main()
