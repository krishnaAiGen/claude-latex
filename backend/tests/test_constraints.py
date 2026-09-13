"""S3.4 / S3.5 — durable project constraints.

"Keep the paper under six pages, IEEE style" is a property of the PROJECT, not
of a conversation. S0.3 widened the history window so it survives longer, but a
wider window is not permanence: it should outlive the conversation entirely,
including a new chat tomorrow.

Stored as `CONSTRAINTS.md` at the project root — a normal project file, so the
user can see and edit exactly what the agent believes the rules are. Injected
into the system prompt AND restated immediately before the instruction, because
a rule stated once in a long prefix is the rule most likely to be ignored.
"""
import unittest

from app.agent.nodes.editor_agent import _build_human_message
from app.services import constraints as c


class _Store:
    """file_store double with in-memory content."""

    def __init__(self, files=None):
        self.files = dict(files or {})

    async def aread_file(self, owner, project, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    async def awrite_file(self, owner, project, path, content):
        self.files[path] = content


class ConstraintsBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.services import file_store

        self.store = _Store()
        self._orig = {
            k: getattr(file_store, k) for k in ("aread_file", "awrite_file")
        }
        file_store.aread_file = self.store.aread_file
        file_store.awrite_file = self.store.awrite_file
        self.file_store = file_store

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(self.file_store, k, v)


class TestParsing(unittest.TestCase):
    def test_entries_strips_header_and_bullets(self):
        text = c._HEADER + "\n- Keep under 6 pages\n- Use IEEE style\n"
        self.assertEqual(c.entries(text), ["Keep under 6 pages", "Use IEEE style"])

    def test_entries_on_empty(self):
        self.assertEqual(c.entries(""), [])
        self.assertEqual(c.entries(None), [])

    def test_entries_ignores_blank_lines_and_comments(self):
        self.assertEqual(c.entries("# title\n\n- one\n\n"), ["one"])

    def test_entries_accepts_plain_lines_without_bullets(self):
        self.assertEqual(c.entries("Keep it short"), ["Keep it short"])

    def test_format_block_is_empty_when_there_are_none(self):
        self.assertEqual(c.format_block(""), "")
        self.assertEqual(c.format_block(c._HEADER), "")

    def test_format_block_states_they_are_binding(self):
        block = c.format_block("- Keep under 6 pages")
        self.assertIn("PROJECT CONSTRAINTS", block)
        self.assertIn("every edit", block)
        self.assertIn("outrank", block)
        self.assertIn("Keep under 6 pages", block)

    def test_format_block_caps_the_list(self):
        many = "\n".join(f"- rule {i}" for i in range(200))
        block = c.format_block(many)
        self.assertLessEqual(block.count("\n- "), c.MAX_ENTRIES)


class TestAppend(ConstraintsBase):
    async def test_first_constraint_creates_the_file_with_a_header(self):
        changed, msg = await c.append("u", "p", "Keep the paper under 6 pages")
        self.assertTrue(changed)
        self.assertIn("CONSTRAINTS.md", msg)
        self.assertIn("future chats", msg)
        text = self.store.files[c.CONSTRAINTS_PATH]
        self.assertIn("# Project constraints", text)
        self.assertIn("- Keep the paper under 6 pages", text)

    async def test_second_constraint_appends(self):
        await c.append("u", "p", "Keep under 6 pages")
        await c.append("u", "p", "Use IEEE style")
        self.assertEqual(
            c.entries(self.store.files[c.CONSTRAINTS_PATH]),
            ["Keep under 6 pages", "Use IEEE style"],
        )

    async def test_exact_duplicate_is_not_appended(self):
        await c.append("u", "p", "Keep under 6 pages")
        changed, msg = await c.append("u", "p", "keep under 6 pages.")
        self.assertFalse(changed)
        self.assertIn("Already recorded", msg)
        self.assertEqual(len(c.entries(self.store.files[c.CONSTRAINTS_PATH])), 1)

    async def test_whitespace_is_normalised(self):
        await c.append("u", "p", "  Keep   under\n  6 pages  ")
        self.assertEqual(
            c.entries(self.store.files[c.CONSTRAINTS_PATH]), ["Keep under 6 pages"]
        )

    async def test_empty_constraint_is_rejected(self):
        changed, msg = await c.append("u", "p", "   ")
        self.assertFalse(changed)
        self.assertIn("empty", msg)

    async def test_entry_cap_is_enforced(self):
        for i in range(c.MAX_ENTRIES):
            await c.append("u", "p", f"rule number {i}")
        changed, msg = await c.append("u", "p", "one too many")
        self.assertFalse(changed)
        self.assertIn("cap", msg)

    async def test_write_failure_is_reported_not_raised(self):
        async def boom(*a, **k):
            raise RuntimeError("s3 down")

        self.file_store.awrite_file = boom
        changed, msg = await c.append("u", "p", "Keep under 6 pages")
        self.assertFalse(changed)
        self.assertIn("Could not save", msg)

    async def test_load_returns_empty_when_absent(self):
        self.assertEqual(await c.load("u", "p"), "")

    async def test_load_round_trips(self):
        await c.append("u", "p", "Use IEEE style")
        self.assertIn("IEEE", await c.load("u", "p"))


class TestTool(ConstraintsBase):
    def setUp(self):
        super().setUp()
        from app.agent.tools import approval

        self.approval = approval
        approval.set_run_context("u", "p", "main.tex")

    async def test_tool_records_and_confirms(self):
        out = await self.approval.remember_constraint.ainvoke(
            {"constraint": "Keep the paper under 6 pages"}
        )
        self.assertIn("Recorded", out)
        self.assertIn("Keep the paper under 6 pages", self.store.files[c.CONSTRAINTS_PATH])

    async def test_tool_is_read_only_classified(self):
        """It writes a meta file, not the document — no approval card, and it must
        not be treated as a document mutation."""
        self.assertIn("remember_constraint", self.approval.READ_ONLY_TOOLS)
        self.assertNotIn("remember_constraint", self.approval.MUTATING_TOOLS)

    async def test_tool_is_bound(self):
        self.assertIn("remember_constraint", [t.name for t in self.approval.FILE_TOOLS])

    async def test_duplicate_via_tool_is_reported(self):
        await self.approval.remember_constraint.ainvoke({"constraint": "Use IEEE style"})
        out = await self.approval.remember_constraint.ainvoke({"constraint": "Use IEEE style"})
        self.assertIn("Already recorded", out)


class TestRecencyInjection(unittest.TestCase):
    """S3.5 — the constraints must appear immediately BEFORE the instruction,
    not only at the top of the system prompt."""

    def _state(self):
        return {
            "messages": [],
            "user_instruction": "expand the related work",
            "skeleton": "Document class: article",
        }

    def test_constraints_precede_the_instruction(self):
        block = c.format_block("- Keep under 6 pages")
        msg = _build_human_message(self._state(), "", "main.tex", block)
        self.assertIn("PROJECT CONSTRAINTS", msg)
        self.assertLess(
            msg.index("PROJECT CONSTRAINTS"),
            msg.index("Instruction:"),
            "recency: the rules must be the last thing before the ask",
        )

    def test_no_constraints_means_no_block(self):
        msg = _build_human_message(self._state(), "", "main.tex", "")
        self.assertNotIn("PROJECT CONSTRAINTS", msg)
        self.assertIn("Instruction:", msg)

    def test_default_argument_keeps_prior_behaviour(self):
        msg = _build_human_message(self._state(), "", "main.tex")
        self.assertNotIn("PROJECT CONSTRAINTS", msg)


class TestPromptAdvertisesTheTool(unittest.TestCase):
    def test_editor_prompt_mentions_remember_constraint(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("remember_constraint", EDITOR_SYSTEM)
        self.assertIn("one-off", EDITOR_SYSTEM, "must warn against over-recording")


if __name__ == "__main__":
    unittest.main()
