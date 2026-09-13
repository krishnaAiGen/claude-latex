"""S4.2 / S4.4 / S4.5 — loop hygiene: todos, repeat guard, in-turn compaction.

Each replaces a cliff with a gradient. Before these the loop's only ceiling was
`recursion_limit: 50`: nothing told the model it was repeating itself, nothing
gave the user visibility into a 60-second multi-step turn, and a turn that read
too much simply died instead of shedding the cheapest context.
"""
import unittest

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.tools import compaction, loop_guard, todo


# ── S4.4 repeat guard ────────────────────────────────────────────────────────


class TestRepeatGuard(unittest.TestCase):
    def setUp(self):
        loop_guard.clear("p")

    def tearDown(self):
        loop_guard.clear("p")

    def test_first_calls_are_silent(self):
        for _ in range(2):
            self.assertEqual(loop_guard.note_call("p", "grep", {"pattern": "x"}), "")

    def test_reminder_at_three(self):
        note = ""
        for _ in range(3):
            note = loop_guard.note_call("p", "grep", {"pattern": "x"})
        self.assertIn("LOOP NOTICE", note)
        self.assertIn("3 times", note)
        self.assertIn("change your approach", note)

    def test_reminders_only_at_the_configured_counts(self):
        fired = []
        for i in range(1, 11):
            if loop_guard.note_call("p", "grep", {"pattern": "x"}):
                fired.append(i)
        self.assertEqual(fired, list(loop_guard.REMINDER_AT))

    def test_different_arguments_are_a_different_call(self):
        for i in range(5):
            note = loop_guard.note_call("p", "grep", {"pattern": f"x{i}"})
            self.assertEqual(note, "", "distinct queries are legitimate progress")

    def test_argument_order_does_not_split_the_count(self):
        loop_guard.note_call("p", "grep", {"a": 1, "b": 2})
        loop_guard.note_call("p", "grep", {"b": 2, "a": 1})
        note = loop_guard.note_call("p", "grep", {"a": 1, "b": 2})
        self.assertIn("LOOP NOTICE", note)

    def test_mutating_tools_are_exempt(self):
        """They re-execute by design on an interrupt resume; a reminder there
        would be noise about the harness's own mechanics."""
        for _ in range(9):
            self.assertEqual(
                loop_guard.note_call("p", "edit_file", {"path": "m.tex"}), ""
            )

    def test_guard_is_advisory_not_blocking(self):
        """It returns a note; it never raises or refuses. A legitimate repeat
        (re-reading a file after an edit) must still work."""
        for _ in range(20):
            loop_guard.note_call("p", "read_file", {"path": "m.tex"})
        self.assertEqual(loop_guard.stats("p")["max_repeat"], 20)

    def test_soft_budget_notice_fires_once(self):
        notes = [
            loop_guard.note_call("p", "grep", {"pattern": f"q{i}"})
            for i in range(loop_guard.SOFT_CALL_CEILING + 5)
        ]
        budget = [n for n in notes if "BUDGET NOTICE" in n]
        self.assertEqual(len(budget), 1)
        self.assertIn("wrapping", budget[0])

    def test_no_project_is_safe(self):
        self.assertEqual(loop_guard.note_call(None, "grep", {}), "")

    def test_clear_resets(self):
        for _ in range(3):
            loop_guard.note_call("p", "grep", {"pattern": "x"})
        loop_guard.clear("p")
        self.assertEqual(loop_guard.note_call("p", "grep", {"pattern": "x"}), "")


class TestGuardWrapping(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        loop_guard.clear("pw")

    def tearDown(self):
        loop_guard.clear("pw")

    async def test_wrapper_preserves_the_model_facing_contract(self):
        """Name, description and schema are what the model sees; they must be
        identical or the wrap changes behaviour."""
        from app.agent.tools import approval

        original = [approval.grep, approval.read_file]
        wrapped = loop_guard.wrap(original, lambda: "pw")
        for o, w in zip(original, wrapped):
            self.assertEqual(o.name, w.name)
            self.assertEqual(o.description, w.description)
            self.assertEqual(
                set(o.args_schema.model_fields), set(w.args_schema.model_fields)
            )

    async def test_wrapper_appends_the_note(self):
        from langchain_core.tools import tool

        @tool
        async def probe(x: str) -> str:
            """Probe."""
            return "RESULT"

        wrapped = loop_guard.wrap([probe], lambda: "pw")[0]
        for _ in range(2):
            self.assertEqual(await wrapped.ainvoke({"x": "a"}), "RESULT")
        third = await wrapped.ainvoke({"x": "a"})
        self.assertTrue(third.startswith("RESULT"))
        self.assertIn("LOOP NOTICE", third)

    async def test_guard_failure_never_breaks_a_tool(self):
        from langchain_core.tools import tool

        @tool
        async def probe(x: str) -> str:
            """Probe."""
            return "RESULT"

        def boom():
            raise RuntimeError("no project")

        wrapped = loop_guard.wrap([probe], boom)[0]
        self.assertEqual(await wrapped.ainvoke({"x": "a"}), "RESULT")


# ── S4.2 todo tool ───────────────────────────────────────────────────────────


class TestTodo(unittest.TestCase):
    def setUp(self):
        todo.clear("p")

    def tearDown(self):
        todo.clear("p")

    def test_set_and_render(self):
        items, err = todo.set_items("p", [
            {"task": "Add related work", "status": "in_progress"},
            {"task": "Cite three papers"},
            {"task": "Fix the bibliography", "status": "completed"},
        ])
        self.assertEqual(err, "")
        self.assertEqual([i["status"] for i in items],
                         ["in_progress", "pending", "completed"])
        rendered = todo.render(items)
        self.assertIn("[~] 1. Add related work", rendered)
        self.assertIn("[ ] 2. Cite three papers", rendered)
        self.assertIn("[x] 3. Fix the bibliography", rendered)

    def test_plain_strings_are_accepted(self):
        items, err = todo.set_items("p", ["one", "two"])
        self.assertEqual(err, "")
        self.assertEqual([i["task"] for i in items], ["one", "two"])

    def test_only_one_in_progress(self):
        _, err = todo.set_items("p", [
            {"task": "a", "status": "in_progress"},
            {"task": "b", "status": "in_progress"},
        ])
        self.assertIn("ONE todo", err)

    def test_invalid_status_is_rejected(self):
        _, err = todo.set_items("p", [{"task": "a", "status": "maybe"}])
        self.assertIn("must be one of", err)

    def test_empty_task_is_rejected(self):
        _, err = todo.set_items("p", [{"task": "   "}])
        self.assertIn("empty", err)

    def test_item_cap(self):
        _, err = todo.set_items("p", [f"t{i}" for i in range(todo.MAX_ITEMS + 1)])
        self.assertIn("Too many", err)

    def test_replace_semantics(self):
        """Resending the whole list is the contract — it avoids any question of
        what happens to an item the model forgot to mention."""
        todo.set_items("p", ["a", "b", "c"])
        items, _ = todo.set_items("p", ["a"])
        self.assertEqual(len(items), 1)
        self.assertEqual(len(todo.get("p")), 1)

    def test_render_empty(self):
        self.assertEqual(todo.render([]), "(no todos)")

    def test_clear_is_per_turn(self):
        todo.set_items("p", ["a"])
        todo.clear("p")
        self.assertEqual(todo.get("p"), [])

    def test_no_project_is_safe(self):
        items, err = todo.set_items(None, ["a"])
        self.assertEqual(items, [])
        self.assertIn("unavailable", err)


class TestTodoTool(unittest.IsolatedAsyncioTestCase):
    async def test_tool_reports_progress_count(self):
        from app.agent.tools import approval

        approval.set_run_context("u", "pt", "main.tex")
        todo.clear("pt")
        out = await approval.todo_write.ainvoke({"todos": [
            {"task": "a", "status": "completed"},
            {"task": "b", "status": "in_progress"},
        ]})
        self.assertIn("1/2 complete", out)
        self.assertIn("[x] 1. a", out)
        todo.clear("pt")

    async def test_tool_reports_validation_errors(self):
        from app.agent.tools import approval

        approval.set_run_context("u", "pt", "main.tex")
        out = await approval.todo_write.ainvoke({"todos": [
            {"task": "a", "status": "in_progress"},
            {"task": "b", "status": "in_progress"},
        ]})
        self.assertIn("Could not update", out)
        todo.clear("pt")

    def test_tool_is_bound_and_read_only(self):
        from app.agent.tools import approval

        self.assertIn("todo_write", [t.name for t in approval.FILE_TOOLS])
        self.assertIn("todo_write", approval.READ_ONLY_TOOLS)
        self.assertNotIn("todo_write", approval.MUTATING_TOOLS)

    def test_prompt_tells_the_loop_when_to_use_it(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM

        self.assertIn("todo_write", EDITOR_SYSTEM)
        self.assertIn("THREE OR MORE", EDITOR_SYSTEM)


class TestToolSchemasAreUsable(unittest.TestCase):
    """A tool whose schema the model cannot interpret is not a tool.

    `todo_write(todos: list)` produced `{"items": {}}` — an array with no item
    schema. Both deepseek-v4-flash AND claude-sonnet-5 silently declined to call
    it, which looked exactly like a model-capability problem and was not. An
    untyped collection parameter is unusable, not lenient.
    """

    def _array_props(self, tool):
        schema = tool.args_schema.model_json_schema()
        return [
            (name, spec)
            for name, spec in (schema.get("properties") or {}).items()
            if spec.get("type") == "array"
        ]

    def test_no_array_parameter_is_untyped(self):
        from app.agent.tools import approval

        bad = []
        for t in approval.FILE_TOOLS + approval.IMAGE_TOOLS:
            for name, spec in self._array_props(t):
                items = spec.get("items")
                if not items:  # {} or missing
                    bad.append(f"{t.name}.{name}")
        self.assertEqual(bad, [], f"untyped array params: {bad}")

    def test_todo_write_items_reference_a_typed_model(self):
        from app.agent.tools import approval

        props = dict(self._array_props(approval.todo_write))
        self.assertIn("$ref", props["todos"]["items"])

    def test_todo_item_declares_its_statuses(self):
        from app.agent.tools.approval import TodoItem

        field = TodoItem.model_json_schema()["properties"]["status"]
        blob = str(field)
        for st in ("pending", "in_progress", "completed"):
            self.assertIn(st, blob)


class TestEveryBoundToolIsAdvertised(unittest.TestCase):
    """The durable fix for a real live failure.

    `todo_write` and `remember_constraint` were bound in BOTH modes but listed
    only in EDITOR_SYSTEM. AUTONOMOUS_SYSTEM keeps its own tool list, so in
    autonomous mode the model never learned they existed and never called them —
    two live probes failed on exactly that. A tool that is bound but unmentioned
    is a tool that does not exist in practice, so assert the two stay in sync
    rather than relying on remembering to edit both lists.
    """

    # Bound conditionally, so absence from a prompt is not a bug.
    CONDITIONAL = {"generate_figure", "paper_search", "collection_search",
                   "get_papers", "collection_bibtex", "deep_read"}

    def _missing(self, prompt: str, tools) -> list[str]:
        return [
            t.name for t in tools
            if t.name not in self.CONDITIONAL and t.name not in prompt
        ]

    def test_editor_prompt_advertises_every_bound_tool(self):
        from app.agent.nodes.editor_agent import EDITOR_SYSTEM
        from app.agent.tools import approval

        self.assertEqual(self._missing(EDITOR_SYSTEM, approval.FILE_TOOLS), [])

    def test_autonomous_prompt_advertises_every_bound_tool(self):
        from app.agent.nodes.editor_agent import AUTONOMOUS_SYSTEM
        from app.agent.tools import approval

        self.assertEqual(self._missing(AUTONOMOUS_SYSTEM, approval.FILE_TOOLS), [])

    def test_plan_prompt_advertises_its_read_only_tools(self):
        """todo_write is excluded from plan mode's binding on purpose — the plan
        is the deliverable, so a parallel checklist competes with it."""
        from app.agent.nodes.editor_agent import _PLAN_MODE_SYSTEM
        from app.agent.tools import approval

        bound = [t for t in approval.READ_ONLY_FILE_TOOLS if t.name != "todo_write"]
        self.assertEqual(self._missing(_PLAN_MODE_SYSTEM, bound), [])

    def test_plan_mode_does_not_bind_todo_write(self):
        import inspect

        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn('t.name != "todo_write"', src)

    def test_no_prompt_advertises_an_unbound_edit_tool(self):
        """The inverse failure: advertising a tool that is not bound makes the
        model call it and get a hard error."""
        from app.agent.nodes.editor_agent import _PLAN_MODE_SYSTEM

        for mutating in ("edit_file(", "apply_patch(", "create_file("):
            self.assertNotIn(mutating, _PLAN_MODE_SYSTEM, mutating)


# ── S4.5 in-turn compaction ──────────────────────────────────────────────────


def _tool_msg(name: str, size: int, idx: int) -> ToolMessage:
    return ToolMessage(content="x" * size, tool_call_id=f"c{idx}", name=name)


class TestCompaction(unittest.TestCase):
    def test_small_list_is_untouched(self):
        msgs = [HumanMessage(content="hi"), AIMessage(content="ok")]
        out, saved = compaction.compact(msgs)
        self.assertEqual(saved, 0)
        self.assertEqual([m.content for m in out], ["hi", "ok"])

    def test_oversized_tool_results_are_pruned(self):
        msgs = [HumanMessage(content="do it")]
        for i in range(12):
            msgs.append(AIMessage(content=f"step {i}"))
            msgs.append(_tool_msg("read_file", 20_000, i))
        before = compaction.total_chars(msgs)
        out, saved = compaction.compact(msgs, budget=60_000)

        # It prunes everything it is allowed to, but KEEP_RECENT is a HARD floor:
        # the protected tail alone (4 x 20k) exceeds this budget, so the result
        # is "as small as the protections permit", not "under budget". Asserting
        # the budget outright would be asserting that protections can be
        # violated.
        self.assertGreater(saved, 0)
        self.assertLess(compaction.total_chars(out), before // 2)
        floor = compaction.KEEP_RECENT * 20_000
        self.assertLess(compaction.total_chars(out), floor + 5_000)

    def test_budget_is_met_when_protections_allow_it(self):
        msgs = [HumanMessage(content="do it")]
        for i in range(12):
            msgs.append(_tool_msg("read_file", 20_000, i))
        out, _ = compaction.compact(msgs, budget=120_000)
        self.assertLessEqual(compaction.total_chars(out), 120_000)

    def test_user_messages_are_never_pruned(self):
        """The asymmetry that matters: a tool result is recoverable, an
        instruction is not. The earlier bug in this codebase was a window that
        dropped user messages."""
        msgs = [HumanMessage(content="IRON RULE: keep it to six pages. " * 500)]
        for i in range(12):
            msgs.append(_tool_msg("read_file", 20_000, i))
        out, _ = compaction.compact(msgs, budget=30_000)
        self.assertIn("IRON RULE", out[0].content)
        self.assertIn("six pages", out[0].content)

    def test_mutating_tool_results_are_protected(self):
        """A record of what happened to the document must survive — the model
        must not lose track of an edit it already made."""
        msgs = [HumanMessage(content="go")]
        msgs.append(_tool_msg("edit_file", 30_000, 0))
        for i in range(1, 12):
            msgs.append(_tool_msg("read_file", 20_000, i))
        out, _ = compaction.compact(msgs, budget=30_000)
        edits = [m for m in out if getattr(m, "name", "") == "edit_file"]
        self.assertEqual(len(edits[0].content), 30_000, "edit record was pruned")

    def test_recent_results_are_protected(self):
        msgs = [HumanMessage(content="go")]
        for i in range(12):
            msgs.append(_tool_msg("read_file", 20_000, i))
        out, _ = compaction.compact(msgs, budget=20_000)
        tail = [m for m in out if getattr(m, "type", "") == "tool"][-compaction.KEEP_RECENT:]
        for m in tail:
            self.assertNotIn("PRUNED", m.content)

    def test_pruned_result_is_replaced_not_removed(self):
        """An orphaned tool_call with no matching result is rejected by most
        providers, so the message must stay in place."""
        msgs = [HumanMessage(content="go")]
        for i in range(12):
            msgs.append(_tool_msg("read_file", 20_000, i))
        out, _ = compaction.compact(msgs, budget=20_000)
        self.assertEqual(len(out), len(msgs))
        pruned = [m for m in out if "PRUNED" in str(m.content)]
        self.assertTrue(pruned)
        self.assertIn("call the tool again", pruned[0].content)
        self.assertIn("not assume it was empty", pruned[0].content)

    def test_small_results_are_left_alone(self):
        msgs = [HumanMessage(content="x" * 200_000)]
        for i in range(5):
            msgs.append(_tool_msg("read_file", 100, i))
        out, saved = compaction.compact(msgs, budget=1_000)
        self.assertEqual(saved, 0, "stub would not pay for a 100-char result")

    def test_inputs_are_not_mutated(self):
        msgs = [HumanMessage(content="go")]
        for i in range(12):
            msgs.append(_tool_msg("read_file", 20_000, i))
        before = [m.content for m in msgs]
        compaction.compact(msgs, budget=20_000)
        self.assertEqual([m.content for m in msgs], before)

    def test_hook_returns_nothing_when_under_budget(self):
        state = {"messages": [HumanMessage(content="hi")]}
        self.assertEqual(compaction.pre_model_hook(state), {})

    def test_hook_returns_messages_when_pruning(self):
        msgs = [HumanMessage(content="go")]
        for i in range(30):
            msgs.append(_tool_msg("read_file", 20_000, i))
        out = compaction.pre_model_hook({"messages": msgs})
        self.assertIn("messages", out)
        self.assertEqual(len(out["messages"]), len(msgs))

    def test_hook_handles_empty_state(self):
        self.assertEqual(compaction.pre_model_hook({}), {})


class TestSteering(unittest.TestCase):
    """S4.1 — a message typed mid-run is QUEUED, not refused, and delivered at
    the next tool boundary. Refusing it was the whole "no mid-run steering" gap:
    the only way to redirect a turn was Stop and retype."""

    def setUp(self):
        from app.agent.tools import steering

        self.steering = steering
        steering.clear("ps")

    def tearDown(self):
        self.steering.clear("ps")

    def test_queue_and_drain(self):
        ok, reply = self.steering.queue("ps", "actually use the Method section")
        self.assertTrue(ok)
        self.assertIn("next step", reply)
        self.assertEqual(self.steering.pending("ps"), 1)
        self.assertEqual(self.steering.drain("ps"), ["actually use the Method section"])
        self.assertEqual(self.steering.pending("ps"), 0)

    def test_drain_is_destructive(self):
        self.steering.queue("ps", "one")
        self.steering.drain("ps")
        self.assertEqual(self.steering.drain("ps"), [])

    def test_empty_message_rejected(self):
        ok, reply = self.steering.queue("ps", "   ")
        self.assertFalse(ok)
        self.assertIn("Nothing", reply)

    def test_oversized_message_rejected_with_advice(self):
        ok, reply = self.steering.queue("ps", "x" * (self.steering.MAX_MESSAGE_CHARS + 1))
        self.assertFalse(ok)
        self.assertIn("Stop", reply)

    def test_queue_depth_is_bounded(self):
        for i in range(self.steering.MAX_QUEUED):
            self.assertTrue(self.steering.queue("ps", f"m{i}")[0])
        ok, reply = self.steering.queue("ps", "one too many")
        self.assertFalse(ok)
        self.assertIn("already several", reply)

    def test_no_project_is_safe(self):
        self.assertFalse(self.steering.queue(None, "x")[0])
        self.assertEqual(self.steering.drain(None), [])

    def test_injection_states_that_later_instructions_win(self):
        text = self.steering.format_injection(["use Method not Intro"])
        self.assertIn("WHILE YOU WERE WORKING", text)
        self.assertIn("WINS", text)
        self.assertIn("use Method not Intro", text)

    def test_injection_empty_for_no_messages(self):
        self.assertEqual(self.steering.format_injection([]), "")

    def test_hook_appends_queued_messages(self):
        self.steering.queue("ps", "change course")
        hook = compaction.make_pre_model_hook(lambda: "ps")
        out = hook({"messages": [HumanMessage(content="original ask")]})
        self.assertIn("messages", out)
        self.assertIn("change course", out["messages"][-1].content)
        self.assertIn("WHILE YOU WERE WORKING", out["messages"][-1].content)

    def test_hook_is_a_noop_with_nothing_queued(self):
        hook = compaction.make_pre_model_hook(lambda: "ps")
        self.assertEqual(hook({"messages": [HumanMessage(content="x")]}), {})

    def test_hook_combines_compaction_and_steering(self):
        self.steering.queue("ps", "also fix the bib")
        msgs = [HumanMessage(content="go")]
        for i in range(30):
            msgs.append(_tool_msg("read_file", 20_000, i))
        hook = compaction.make_pre_model_hook(lambda: "ps")
        out = hook({"messages": msgs})
        self.assertIn("also fix the bib", out["messages"][-1].content)
        self.assertTrue(any("PRUNED" in str(m.content) for m in out["messages"]))

    def test_steering_failure_never_breaks_the_loop(self):
        def boom():
            raise RuntimeError("no project")

        hook = compaction.make_pre_model_hook(boom)
        self.assertEqual(hook({"messages": [HumanMessage(content="x")]}), {})

    def test_ws_queues_instead_of_refusing(self):
        import inspect

        from app.routers import ws

        src = inspect.getsource(ws)
        self.assertIn("steering_queued", src)
        self.assertIn("_steering.queue(project_id", src)


class TestCompactionWiring(unittest.TestCase):
    def test_editor_agent_registers_the_hook(self):
        import inspect

        from app.agent.nodes import editor_agent

        src = inspect.getsource(editor_agent.editor_agent)
        self.assertIn("pre_model_hook=compaction.make_pre_model_hook", src)


if __name__ == "__main__":
    unittest.main()
