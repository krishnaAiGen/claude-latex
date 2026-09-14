"""How much room a turn gets, and what happens when it runs out.

LangGraph counts SUPER-STEPS, and one ReAct cycle (model call + tool execution)
is two of them — so `recursion_limit` divided by two is roughly the number of
tool-calling turns available.

Manual mode pauses at every mutating tool, so a long task is naturally split
across segments and 50 (≈25 turns) is ample. Autonomous never pauses: reads,
every edit, the verification pass and the fixes that follow all have to fit in
ONE run. The same 50 meant a genuinely large request could die mid-way with its
edits already applied.

The ceiling is RAISED, not removed. Unlimited is the wrong answer for a mode that
spends the user's credits with nobody watching — a stuck loop with no ceiling is
an open-ended bill. What actually paces a turn is loop_guard's wind-down, and
what makes the ceiling survivable is that hitting it now reports what changed
instead of a generic failure.

Run:
    pytest backend/tests/test_loop_budget.py
"""
import inspect
import unittest

from app.agent.tools import loop_guard
from app.config import settings


class TestCeilings(unittest.TestCase):
    def test_autonomous_gets_more_room_than_manual(self):
        self.assertGreater(
            settings.editor_recursion_limit_autonomous,
            settings.editor_recursion_limit,
            "autonomous fits an entire task into one run; manual is split by approvals",
        )

    def test_manual_is_unchanged(self):
        """Manual behaviour was not the complaint — don't move it."""
        self.assertEqual(settings.editor_recursion_limit, 50)

    def test_the_node_selects_by_mode(self):
        from app.agent.nodes import editor_agent

        src = " ".join(inspect.getsource(editor_agent.editor_agent).split())
        self.assertIn(
            "recursion_limit = ( settings.editor_recursion_limit_autonomous if autonomous "
            "else settings.editor_recursion_limit )",
            src,
        )
        self.assertIn('config={"recursion_limit": recursion_limit}', src)

    def test_there_is_still_a_ceiling(self):
        """Deliberate: unsupervised auto-apply with no bound is an unbounded bill."""
        self.assertIsNotNone(settings.editor_recursion_limit_autonomous)
        self.assertLess(settings.editor_recursion_limit_autonomous, 1000)


class TestWindDown(unittest.TestCase):
    def setUp(self):
        loop_guard.clear("p")

    def tearDown(self):
        loop_guard.clear("p")

    def _call_until(self, n, project="p"):
        notes = []
        for _ in range(n):
            notes.append(loop_guard.note_call(project, "grep", {"q": _}))
        return notes

    def test_the_notice_tracks_the_run_ceiling(self):
        """A warning pinned at 30 while the real limit is 80 has the model winding
        down with two thirds of its budget unspent."""
        loop_guard.set_ceiling("p", 160)
        notes = self._call_until(80)
        fired = [i for i, n in enumerate(notes, 1) if "BUDGET NOTICE" in n]
        self.assertEqual(fired, [60], "160 steps ≈ 80 calls; 75% of that is 60")

    def test_the_default_matches_the_manual_ceiling(self):
        notes = self._call_until(35)
        fired = [i for i, n in enumerate(notes, 1) if "BUDGET NOTICE" in n]
        self.assertEqual(fired, [loop_guard.SOFT_CALL_CEILING])

    def test_a_final_notice_follows_if_the_first_is_ignored(self):
        loop_guard.set_ceiling("p", 100)  # → 37 calls
        notes = self._call_until(60)
        self.assertTrue(any("FINAL NOTICE" in n for n in notes))
        first = next(i for i, n in enumerate(notes, 1) if "BUDGET NOTICE" in n)
        final = next(i for i, n in enumerate(notes, 1) if "FINAL NOTICE" in n)
        self.assertGreater(final, first)

    def test_the_final_notice_says_what_is_lost(self):
        loop_guard.set_ceiling("p", 40)
        notes = self._call_until(40)
        text = " ".join(notes)
        self.assertIn("applied edits and no account of them", text)

    def test_a_healthy_turn_pays_nothing(self):
        loop_guard.set_ceiling("p", 160)
        self.assertEqual(self._call_until(10), [""] * 10)

    def test_the_ceiling_is_cleared_at_the_turn_boundary(self):
        loop_guard.set_ceiling("p", 160)
        loop_guard.clear("p")
        notes = self._call_until(35)
        fired = [i for i, n in enumerate(notes, 1) if "BUDGET NOTICE" in n]
        self.assertEqual(fired, [loop_guard.SOFT_CALL_CEILING], "should fall back to the default")

    def test_the_node_sets_the_ceiling(self):
        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn("loop_guard.set_ceiling(project_id, recursion_limit)", src)


class TestHittingTheCeiling(unittest.TestCase):
    """The cliff kills the run holding the summary the model was about to write.
    In autonomous mode the edits are ALREADY APPLIED, so a generic failure leaves
    the user with a changed document and no account of it."""

    def test_the_ceiling_error_is_handled_separately(self):
        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn("except GraphRecursionError:", src)
        self.assertIn("GraphRecursionError", src.split("import")[1][:200] + src)

    def test_it_reports_the_files_that_actually_changed(self):
        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn("approval.applied_paths(project_id)", src)
        self.assertIn("These files were changed before it stopped", src)

    def test_the_record_is_read_before_it_is_cleared(self):
        """clear_resolved drops it; reading after would always report nothing."""
        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        tail = src[src.index("except GraphRecursionError:"):]
        self.assertLess(
            tail.index("applied_paths(project_id)"),
            tail.index("clear_resolved(project_id)"),
        )

    def test_it_does_not_claim_the_work_is_done(self):
        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        tail = src[src.index("except GraphRecursionError:"):]
        self.assertIn("The work is not complete", tail)


class TestAppliedPathRecord(unittest.TestCase):
    """Recorded at the live-apply choke points, not from the model's account of
    itself — the run can end without the model getting to speak."""

    def setUp(self):
        from app.agent.tools import approval

        self.approval = approval
        approval._applied_paths.clear()

    def tearDown(self):
        self.approval._applied_paths.clear()

    def test_paths_are_recorded_and_deduplicated(self):
        self.approval._note_applied("p", "main.tex")
        self.approval._note_applied("p", "main.tex")
        self.approval._note_applied("p", "refs.bib")
        self.assertEqual(self.approval.applied_paths("p"), {"main.tex", "refs.bib"})

    def test_projects_do_not_bleed_into_each_other(self):
        self.approval._note_applied("a", "a.tex")
        self.approval._note_applied("b", "b.tex")
        self.assertEqual(self.approval.applied_paths("a"), {"a.tex"})

    def test_the_caller_cannot_mutate_the_record(self):
        self.approval._note_applied("p", "main.tex")
        self.approval.applied_paths("p").add("ghost.tex")
        self.assertEqual(self.approval.applied_paths("p"), {"main.tex"})

    def test_every_live_apply_path_records(self):
        """edit/replace/create/binary-create are the four ways bytes land."""
        src = inspect.getsource(self.approval)
        for fn in ("_apply_edit_live", "_replace_file_live",
                   "_create_file_live", "_create_binary_file_live"):
            body = src[src.index(f"async def {fn}("):]
            body = body[:body.index("\n\nasync def ") if "\n\nasync def " in body else 1200]
            self.assertIn("_note_applied(project_id, path)", body, fn)

    def test_it_is_cleared_at_the_turn_boundary(self):
        src = inspect.getsource(self.approval.clear_resolved)
        self.assertIn("_applied_paths.pop(project_id, None)", src)


if __name__ == "__main__":
    unittest.main()
