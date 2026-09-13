"""S3.2 / S3.3 — the str-replace edit tool and the read-before-edit policy.

`edit_file` is now `old_string -> new_string` (the default), `apply_patch` keeps
the unified-diff path for batches. Both are gated by an observation policy that
is MECHANICAL rather than a prompt request: this is a live CRDT document with
other people editing it.
"""
import unittest

from pycrdt import Doc, Map, Text

from app.agent.tools import approval
from app.services import collab_session as cs

MAIN = """\\documentclass{article}
\\begin{document}
\\section{Introduction}
Transformers changed NLP.
\\section{Method}
We use a standard pipeline.
\\end{document}
"""


class EditBase(unittest.IsolatedAsyncioTestCase):
    PROJECT = "pe"

    def setUp(self):
        self.doc = Doc()
        files = self.doc.get("files", type=Map)
        files["main.tex"] = Text(MAIN)
        self.sess = cs.CollabSession(
            project_id=self.PROJECT, owner_id="u1", ydoc=self.doc, kind="latex"
        )
        cs._sessions[(self.PROJECT, "latex")] = self.sess

        doc = self.doc

        class _Store:
            async def alist_files(self, o, p):
                return [{"path": x} for x in doc.get("files", type=Map).keys()]

            async def aread_file(self, o, p, path):
                raise FileNotFoundError(path)

            async def awrite_file(self, o, p, path, content):
                return None

        self._orig_store = approval.file_store
        approval.file_store = _Store()
        approval.set_run_context("u1", self.PROJECT, "main.tex")
        approval.clear_resolved(self.PROJECT)

        # Bypass the approval gate: these tests are about the tool's matching and
        # policy, not the interrupt mechanics (covered in test_editor_agent).
        self._orig_gated = approval._gated

        async def _auto(review, apply_fn):
            self.last_review = review
            return await apply_fn()

        approval._gated = _auto
        self.last_review = None

    def tearDown(self):
        approval._gated = self._orig_gated
        approval.file_store = self._orig_store
        cs._sessions.pop((self.PROJECT, "latex"), None)
        approval.clear_resolved(self.PROJECT)

    def _text(self, path="main.tex"):
        return str(self.doc.get("files", type=Map)[path])

    async def _read(self, path="main.tex"):
        return await approval.read_file.ainvoke({"path": path})

    async def _edit(self, **kw):
        kw.setdefault("path", "main.tex")
        return await approval.edit_file.ainvoke(kw)


class TestObservationPolicy(EditBase):
    async def test_edit_without_reading_is_refused(self):
        out = await self._edit(old_string="Transformers changed NLP.", new_string="X")
        self.assertIn("FS_NOT_OBSERVED", out)
        self.assertIn("read_section", out, "must say how to fix it")
        self.assertIn("Transformers changed NLP.", self._text(), "file untouched")

    async def test_edit_after_read_file_is_allowed(self):
        await self._read()
        out = await self._edit(old_string="Transformers changed NLP.", new_string="BERT did.")
        self.assertIn("Applied the accepted edit", out)
        self.assertIn("BERT did.", self._text())

    async def test_read_section_also_observes_the_whole_file(self):
        """Requiring a full read to edit one section would defeat read_section."""
        await approval.read_section.ainvoke({"path": "main.tex", "section_title": "Method"})
        out = await self._edit(
            old_string="Transformers changed NLP.", new_string="Changed."
        )
        self.assertIn("Applied the accepted edit", out)

    async def test_external_change_between_read_and_edit_is_refused(self):
        await self._read()
        # A collaborator types before the agent proposes.
        live = self.doc.get("files", type=Map)["main.tex"]
        live.insert(0, "% someone else was here\n")
        out = await self._edit(old_string="Transformers changed NLP.", new_string="X")
        self.assertIn("FS_STALE_VERSION", out)
        self.assertIn("Re-read", out)

    async def test_re_reading_clears_staleness(self):
        await self._read()
        live = self.doc.get("files", type=Map)["main.tex"]
        live.insert(0, "% someone else\n")
        await self._read()  # re-read picks up the new state
        out = await self._edit(old_string="Transformers changed NLP.", new_string="X")
        self.assertIn("Applied the accepted edit", out)

    async def test_agents_own_accepted_edit_does_not_trip_staleness(self):
        """Two sequential edits in one turn must both work — the apply
        re-observes, so the agent is not punished for its own change."""
        await self._read()
        out1 = await self._edit(old_string="Transformers changed NLP.", new_string="First.")
        self.assertIn("Applied", out1)
        out2 = await self._edit(
            old_string="We use a standard pipeline.", new_string="Second."
        )
        self.assertIn("Applied", out2)
        self.assertIn("First.", self._text())
        self.assertIn("Second.", self._text())

    async def test_observations_are_cleared_at_the_turn_boundary(self):
        await self._read()
        approval.clear_resolved(self.PROJECT)
        out = await self._edit(old_string="Transformers changed NLP.", new_string="X")
        self.assertIn("FS_NOT_OBSERVED", out)

    def test_hash_is_content_sensitive(self):
        self.assertNotEqual(approval._content_hash("a"), approval._content_hash("b"))
        self.assertEqual(approval._content_hash("a"), approval._content_hash("a"))


class TestEditFileTool(EditBase):
    async def asyncSetUp(self):
        await self._read()

    async def test_simple_replacement(self):
        out = await self._edit(old_string="Transformers changed NLP.", new_string="BERT did.")
        self.assertIn("Applied", out)
        self.assertIn("BERT did.", self._text())
        self.assertNotIn("Transformers changed NLP.", self._text())

    async def test_deletion_via_empty_new_string(self):
        await self._edit(old_string="Transformers changed NLP.\n", new_string="")
        self.assertNotIn("Transformers changed NLP.", self._text())

    async def test_insertion_by_repeating_the_anchor(self):
        out = await self._edit(
            old_string="\\section{Method}",
            new_string="\\section{Related Work}\nPrior art.\n\n\\section{Method}",
        )
        self.assertIn("Applied", out)
        text = self._text()
        self.assertIn("Related Work", text)
        self.assertLess(text.index("Related Work"), text.index("\\section{Method}"))

    async def test_not_found_is_distinct_and_actionable(self):
        out = await self._edit(old_string="text that is not present", new_string="X")
        self.assertIn("Could not find old_string", out)
        self.assertIn("line-number prefix", out)
        self.assertNotIn("FS_", out)

    async def test_multiple_matches_is_distinct(self):
        live = self.doc.get("files", type=Map)["main.tex"]
        live.insert(len(str(live)), "\\section{Method}\n")
        await self._read()
        out = await self._edit(old_string="\\section{Method}", new_string="\\section{M2}")
        self.assertIn("MULTIPLE matches", out)
        self.assertIn("replace_all", out)

    async def test_replace_all_changes_every_occurrence(self):
        live = self.doc.get("files", type=Map)["main.tex"]
        live.insert(len(str(live)), "\\section{Method}\n")
        await self._read()
        out = await self._edit(
            old_string="\\section{Method}", new_string="\\section{Approach}",
            replace_all=True,
        )
        self.assertIn("Applied", out)
        self.assertEqual(self._text().count("\\section{Approach}"), 2)

    async def test_fuzzy_match_is_disclosed(self):
        """A non-exact match means the model's idea of the file has drifted; the
        result says so rather than pretending it was precise."""
        out = await self._edit(
            old_string="Transformers   changed   NLP.", new_string="Changed."
        )
        self.assertIn("Applied", out)
        self.assertIn("matched by", out)

    async def test_exact_match_carries_no_drift_note(self):
        out = await self._edit(old_string="Transformers changed NLP.", new_string="X")
        self.assertNotIn("matched by", out)

    async def test_identical_strings_rejected(self):
        out = await self._edit(old_string="Transformers changed NLP.",
                               new_string="Transformers changed NLP.")
        self.assertIn("identical", out)

    async def test_missing_file_suggests_create(self):
        out = await self._edit(path="nope.tex", old_string="x", new_string="y")
        self.assertTrue("FS_NOT_OBSERVED" in out or "create_file" in out)

    async def test_review_payload_shape(self):
        await self._edit(old_string="Transformers changed NLP.", new_string="X")
        r = self.last_review
        self.assertEqual(r["tool"], "edit_file")
        self.assertEqual(r["file_path"], "main.tex")
        self.assertFalse(r["is_new"])
        self.assertIsNone(r["udiff"], "str-replace edits have no udiff")
        self.assertIn("X", r["proposed"])
        self.assertIn("Transformers changed NLP.", r["original"])

    async def test_concurrent_edit_elsewhere_survives_the_apply(self):
        """CRDT locality: the splice must not clobber an untouched region."""
        live = self.doc.get("files", type=Map)["main.tex"]
        live.insert(len(str(live)), "Human note.\n")
        await self._read()
        await self._edit(old_string="Transformers changed NLP.", new_string="Edited.")
        text = self._text()
        self.assertIn("Edited.", text)
        self.assertIn("Human note.", text)

    async def test_diagnostics_are_appended(self):
        out = await self._edit(
            old_string="Transformers changed NLP.",
            new_string="Transformers changed NLP \\cite{ghost2020}.",
        )
        self.assertIn("ghost2020", out, "post-edit citation lint should fire")


class TestRegistration(unittest.TestCase):
    def test_both_edit_tools_are_bound(self):
        names = [t.name for t in approval.FILE_TOOLS]
        self.assertIn("edit_file", names)
        self.assertIn("apply_patch", names)

    def test_both_are_classified_mutating(self):
        self.assertIn("edit_file", approval.MUTATING_TOOLS)
        self.assertIn("apply_patch", approval.MUTATING_TOOLS)
        self.assertNotIn("edit_file", approval.READ_ONLY_TOOLS)
        self.assertNotIn("apply_patch", approval.READ_ONLY_TOOLS)

    def test_edit_file_schema_is_str_replace_not_udiff(self):
        fields = set(approval.edit_file.args_schema.model_fields)
        self.assertEqual(fields, {"path", "old_string", "new_string", "replace_all"})

    def test_apply_patch_schema_is_udiff(self):
        fields = set(approval.apply_patch.args_schema.model_fields)
        self.assertEqual(fields, {"path", "udiff"})

    def test_prompt_makes_edit_file_the_default(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("DEFAULT way to edit", EDITOR_SYSTEM)
        self.assertIn("apply_patch", EDITOR_SYSTEM)
        self.assertIn("FS_NOT_OBSERVED", EDITOR_SYSTEM)


if __name__ == "__main__":
    unittest.main()
