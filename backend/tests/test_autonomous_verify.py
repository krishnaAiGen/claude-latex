"""The compile nobody else is there to run.

Autonomous mode's prompt already asks the loop to compile and fix before it
finishes. Asking is not enough — for the same reason plan mode binds no edit tool
instead of requesting restraint. A verification step that depends on the model
choosing to run it is not a verification step, and it is least likely to happen
in exactly the cases that need it most: a turn that ran long, or one cut off at
the step ceiling with its edits already applied.

So it is mechanical, and it runs whatever the model did. What these tests pin:

1. It is autonomous-ONLY. In manual the user approved every edit and has a
   Compile button; a forced compile there is cost with no information.
2. A broken document gets ONE repair pass, then an honest report. Never a summary
   that reads "done" over a document that will not build — with nobody having
   reviewed the edits either, that is the worst outcome available.
3. The cycle cannot spin. Two ways it could: a repair that edits nothing (leaving
   applied_files empty) and a repair that leaves it broken. Both are covered.
4. The turn's original summary survives the repair pass, which writes its own.

Run:
    pytest backend/tests/test_autonomous_verify.py
"""
import unittest
from unittest.mock import patch

from langgraph.graph import END

from app.agent import graph as g
from app.agent.nodes import editor_agent as ea


class _Err:
    def __init__(self, message, line=None, file=None):
        self.message = message
        self.line = line
        self.file = file


class _Result:
    def __init__(self, success=True, pages=4, errors=None, log=""):
        self.success = success
        self.pages = pages
        self.errors = errors or []
        self.log = log
        self.warnings = []
        self.tex_rel_path = "main.tex"
        self.s3_etag_before = None


class TestRouting(unittest.TestCase):
    def test_autonomous_goes_on_to_verify(self):
        self.assertEqual(g.route_after_editor({"edit_mode": "autonomous"}), "autonomous_verify")

    def test_manual_ends(self):
        """The user reviewed every edit and can press Compile."""
        self.assertEqual(g.route_after_editor({"edit_mode": "manual"}), END)
        self.assertEqual(g.route_after_editor({}), END)

    def test_a_broken_document_returns_to_the_loop(self):
        self.assertEqual(g.route_after_verify({"verify_feedback": "COMPILE FAILED..."}), "editor_agent")

    def test_a_clean_verification_ends(self):
        self.assertEqual(g.route_after_verify({"verify_feedback": None}), END)
        self.assertEqual(g.route_after_verify({}), END)

    def test_the_node_is_wired_into_the_graph(self):
        compiled = g.build_graph().compile()
        self.assertIn("autonomous_verify", compiled.get_graph().nodes)


class VerifyBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.emitted: list[tuple] = []
        self.broadcasts: list[dict] = []
        self.compiled_with: list[dict] = []

        async def fake_emit(step, message, color="x"):
            self.emitted.append((step, message))

        async def fake_flush(owner, project):
            return None

        async def fake_files(owner, project):
            return {"main.tex": "\\documentclass{article}\\begin{document}hi\\end{document}"}

        async def fake_broadcast(project_id, payload):
            self.broadcasts.append(payload)

        from app.agent.tools import approval

        for target, name, fn in (
            (approval, "_emit_status", fake_emit),
            (approval, "_flush_live_text_to_s3", fake_flush),
            (approval, "_project_text_files", fake_files),
        ):
            p = patch.object(target, name, fn)
            p.start()
            self.addCleanup(p.stop)

        p = patch("app.routers.ws.broadcast_to_project", fake_broadcast)
        p.start()
        self.addCleanup(p.stop)

    def _patch_compile(self, *results):
        """Each call returns the next result, the last one repeating."""
        seq = list(results)

        async def fake_compile(owner, project, latex_content=None, file_path=None, clean=False):
            self.compiled_with.append({"file_path": file_path})
            return seq.pop(0) if len(seq) > 1 else seq[0]

        p = patch("app.services.compiler.compile_latex", fake_compile)
        p.start()
        self.addCleanup(p.stop)

    def _state(self, **over):
        base = {
            "user_id": "u1", "project_id": "p1",
            "active_file_path": "main.tex",
            "applied_files": ["main.tex"],
            "response_message": "Added a related work section.",
            "edit_mode": "autonomous",
        }
        base.update(over)
        return base


class TestCleanDocument(VerifyBase):
    async def test_it_confirms_the_document_builds(self):
        self._patch_compile(_Result(pages=4))
        out = await ea.autonomous_verify(self._state())
        self.assertIn("Added a related work section.", out["response_message"])
        self.assertIn("compiles (4 page(s))", out["response_message"])
        self.assertIsNone(out["verify_feedback"])

    async def test_it_compiles_the_active_file(self):
        self._patch_compile(_Result())
        await ea.autonomous_verify(self._state(active_file_path="chapters/intro.tex"))
        self.assertEqual(self.compiled_with[0]["file_path"], "chapters/intro.tex")

    async def test_it_refreshes_the_preview(self):
        """Edits applied, a compile run, and a PDF pane still showing the old
        version reads as 'it didn't do anything'."""
        self._patch_compile(_Result())
        await ea.autonomous_verify(self._state())
        frame = self.broadcasts[-1]
        self.assertEqual(frame["type"], "compile_status")
        self.assertEqual(frame["status"], "success")
        self.assertTrue(frame["auto"], "must be marked agent-initiated so every reader refreshes")
        self.assertTrue(frame["pdf_url"])


class TestOverflowIsReportedNotRepaired(VerifyBase):
    """A table in the margin is a real defect the user must hear about — but the
    turn gets exactly ONE repair pass, and it belongs to a document that does not
    build or prints [?]. Spending it on typography is the wrong trade."""

    OVERFULL = "Overfull \\hbox (124.96762pt too wide) in paragraph at lines 9--17"

    async def test_a_building_document_that_overflows_is_reported(self):
        self._patch_compile(_Result(pages=13, log=self.OVERFULL))
        out = await ea.autonomous_verify(self._state())
        msg = out["response_message"]
        self.assertIn("compiles (13 page(s))", msg)
        self.assertIn("check the layout", msg)
        self.assertIn("125pt", msg)

    async def test_it_does_not_spend_the_repair_pass(self):
        self._patch_compile(_Result(pages=13, log=self.OVERFULL))
        out = await ea.autonomous_verify(self._state())
        self.assertIsNone(out["verify_feedback"])
        self.assertNotIn("verify_attempts", out)

    async def test_but_it_rides_along_when_the_document_IS_broken(self):
        """If a repair is happening anyway, the loop may as well see it."""
        self._patch_compile(_Result(
            success=False, errors=[_Err("Undefined control sequence", 23, "main.tex")],
            log=self.OVERFULL,
        ))
        out = await ea.autonomous_verify(self._state())
        self.assertIn("overflow the text block", out["verify_feedback"])
        self.assertIn("Undefined control sequence", out["verify_feedback"])

    async def test_a_tidy_document_gets_a_plain_verdict(self):
        self._patch_compile(_Result(pages=4))
        out = await ea.autonomous_verify(self._state())
        self.assertNotIn("check the layout", out["response_message"])


class TestNothingApplied(VerifyBase):
    async def test_a_turn_that_changed_nothing_is_not_compiled(self):
        """A question or a refusal — no bytes changed, so a compile buys nothing."""
        self._patch_compile(_Result())
        out = await ea.autonomous_verify(self._state(applied_files=None))
        self.assertEqual(self.compiled_with, [])
        self.assertIsNone(out["verify_feedback"])
        self.assertNotIn("response_message", out)

    async def test_but_a_repair_that_edited_nothing_is_still_verified(self):
        """Otherwise the turn ends silently on a document already known broken."""
        self._patch_compile(_Result(success=False, errors=[_Err("Missing $ inserted", 12, "main.tex")]))
        out = await ea.autonomous_verify(self._state(applied_files=None, verify_attempts=1))
        self.assertEqual(len(self.compiled_with), 1)
        self.assertIn("does NOT build", out["response_message"])


class TestBrokenDocument(VerifyBase):
    async def test_the_first_failure_buys_one_repair_pass(self):
        self._patch_compile(_Result(success=False, pages=None, errors=[_Err("Undefined control sequence", 12, "main.tex")]))
        out = await ea.autonomous_verify(self._state())
        self.assertEqual(out["verify_attempts"], 1)
        self.assertIn("COMPILE FAILED", out["verify_feedback"])
        self.assertIn("main.tex:12", out["verify_feedback"])
        self.assertIn("ALREADY APPLIED", out["verify_feedback"])

    async def test_the_repair_instruction_is_narrow(self):
        """A repair pass that starts improving prose is how a broken document
        becomes a differently broken document."""
        self._patch_compile(_Result(success=False, errors=[_Err("boom")]))
        out = await ea.autonomous_verify(self._state())
        fb = out["verify_feedback"]
        self.assertIn("Do not start new work", fb)
        self.assertIn("ONE repair pass", fb)

    async def test_the_original_summary_is_preserved_for_the_final_report(self):
        self._patch_compile(_Result(success=False, errors=[_Err("boom")]))
        out = await ea.autonomous_verify(self._state())
        self.assertEqual(out["pre_repair_summary"], "Added a related work section.")

    async def test_a_second_failure_is_reported_not_retried(self):
        self._patch_compile(_Result(success=False, errors=[_Err("still broken", 3, "main.tex")]))
        out = await ea.autonomous_verify(self._state(
            verify_attempts=1,
            response_message="Removed the stray brace.",
            pre_repair_summary="Added a related work section.",
        ))
        self.assertIsNone(out["verify_feedback"], "must not bounce again")
        msg = out["response_message"]
        self.assertIn("Added a related work section.", msg)   # the real work
        self.assertIn("Removed the stray brace.", msg)         # the repair attempt
        self.assertIn("does NOT build", msg)
        self.assertIn("Rewind", msg)

    async def test_undefined_citations_count_as_broken(self):
        """A document that compiles but prints [?] is not a finished document."""
        self._patch_compile(_Result(
            success=True,
            log="LaTeX Warning: Citation `ghost2024' on page 1 undefined on input line 4.",
        ))
        out = await ea.autonomous_verify(self._state())
        self.assertIn("UNDEFINED CITATIONS", out["verify_feedback"])
        self.assertIn("ghost2024", out["verify_feedback"])

    async def test_a_compile_that_cannot_run_is_reported_not_swallowed(self):
        async def boom(*a, **k):
            raise RuntimeError("latexmk missing")

        p = patch("app.services.compiler.compile_latex", boom)
        p.start()
        self.addCleanup(p.stop)

        out = await ea.autonomous_verify(self._state())
        self.assertIn("could not run the verification compile", out["response_message"])
        self.assertIn("unverified", out["response_message"])
        self.assertIsNone(out["verify_feedback"])


class TestRepairFeedbackReachesTheLoop(unittest.TestCase):
    def test_the_human_message_carries_it_after_the_instruction(self):
        """It supersedes the original request: the turn's job is now to make the
        document build."""
        msg = ea._build_human_message(
            {"user_instruction": "add a related work section",
             "verify_feedback": "YOUR EDITS ARE ALREADY APPLIED AND THE DOCUMENT IS BROKEN. ..."},
            "", "main.tex",
        )
        self.assertIn("add a related work section", msg)
        self.assertIn("ALREADY APPLIED", msg)
        self.assertGreater(msg.index("ALREADY APPLIED"), msg.index("add a related work section"))

    def test_a_normal_turn_carries_nothing_extra(self):
        msg = ea._build_human_message({"user_instruction": "hi"}, "", "main.tex")
        self.assertNotIn("ALREADY APPLIED", msg)


class TestAppliedFilesThreading(unittest.TestCase):
    def test_the_node_reads_the_record_before_clearing_it(self):
        import inspect

        src = inspect.getsource(ea.editor_agent)
        tail = src[src.index("logger.info(\"editor_agent done"):]
        self.assertLess(
            tail.index("approval.applied_paths(project_id)"),
            tail.index("approval.clear_resolved(project_id)"),
        )
        self.assertIn('"applied_files": applied or None', tail)

    def test_state_declares_the_verification_fields(self):
        from app.agent.state import AgentState

        for field in ("applied_files", "verify_feedback", "verify_attempts", "pre_repair_summary"):
            self.assertIn(field, AgentState.__annotations__, field)


if __name__ == "__main__":
    unittest.main()
