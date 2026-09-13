"""S0.3 — standing instructions survive more than two and a half turns.

The old builder kept `chat_history[-6:-1]` — five messages — and cut each at 1500
chars. A turn is one human + one AI message, so five messages is 2.5 turns:
"keep the paper to six pages" said on turn 1 was gone by turn 4. The 1500-char
cut lost instructions that were still inside the window but buried in a long
message.

Now history is verbatim, newest-first, to a character budget, and a message that
does not fit is dropped WHOLE with an elision note.
"""
import unittest

from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph import (
    CONV_CHAR_BUDGET,
    CONV_MAX_MESSAGES,
    _build_conv_context,
    _message_text,
)


def _history(n, human_text=lambda i: f"instruction {i}", ai_text=lambda i: f"reply {i}"):
    msgs = []
    for i in range(n):
        msgs.append(HumanMessage(content=human_text(i)))
        msgs.append(AIMessage(content=ai_text(i)))
    return msgs


class TestTheOriginalBug(unittest.TestCase):
    def test_instruction_from_ten_turns_ago_is_still_visible(self):
        """The regression test for the actual complaint."""
        msgs = [HumanMessage(content="Keep the whole paper under six pages.")]
        msgs.append(AIMessage(content="Understood — six pages."))
        msgs += _history(10)
        msgs.append(HumanMessage(content="now expand the related work"))

        out = _build_conv_context({"messages": msgs})
        self.assertIn("six pages", out)

    def test_old_window_would_have_lost_it(self):
        """Pin the old behaviour so the fix can't silently regress: with a
        5-message window that instruction is not in the output."""
        msgs = [
            HumanMessage(content="Keep the whole paper under six pages."),
            AIMessage(content="Understood."),
        ]
        msgs += _history(10)
        msgs.append(HumanMessage(content="now expand the related work"))

        out = _build_conv_context({"messages": msgs}, max_messages=5)
        self.assertNotIn("six pages", out)

    def test_long_message_is_not_cut_mid_content(self):
        buried = "Context. " * 200 + "IRON RULE: never use em-dashes."
        msgs = [
            HumanMessage(content=buried),
            AIMessage(content="ok"),
            HumanMessage(content="write the intro"),
        ]
        out = _build_conv_context({"messages": msgs})
        self.assertIn("never use em-dashes", out)

    def test_explicit_truncate_chars_still_cuts_for_the_classifier(self):
        buried = "x" * 5000
        msgs = [HumanMessage(content=buried), AIMessage(content="ok"),
                HumanMessage(content="go")]
        out = _build_conv_context({"messages": msgs}, truncate_chars=400)
        self.assertIn("...", out)
        self.assertNotIn("x" * 1000, out)


class TestBudgeting(unittest.TestCase):
    def test_output_respects_the_char_budget(self):
        msgs = _history(400, human_text=lambda i: f"{i}:" + "y" * 500)
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context({"messages": msgs})
        # Budget bounds the history block; the summary/notes add a little.
        self.assertLess(len(out), CONV_CHAR_BUDGET + 2000)

    def test_newest_turns_are_the_ones_kept(self):
        msgs = _history(200, human_text=lambda i: f"MARK{i} " + "z" * 400)
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context({"messages": msgs})
        self.assertIn("MARK199", out)
        self.assertNotIn("MARK0 ", out)

    def test_elision_is_announced_not_silent(self):
        msgs = _history(200, human_text=lambda i: f"MARK{i} " + "z" * 400)
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context({"messages": msgs})
        self.assertIn("omitted for length", out)

    def test_elision_note_points_at_the_summary_when_one_exists(self):
        msgs = _history(200, human_text=lambda i: f"MARK{i} " + "z" * 400)
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context(
            {"messages": msgs, "conversation_summary": "venue is NeurIPS"}
        )
        self.assertIn("see the conversation summary above", out)

    def test_one_oversized_message_is_still_included(self):
        """Never return an empty history: if the single most recent message blows
        the budget on its own, it is better to send it than nothing."""
        msgs = [
            HumanMessage(content="q" * (CONV_CHAR_BUDGET * 2)),
            HumanMessage(content="current"),
        ]
        out = _build_conv_context({"messages": msgs})
        self.assertIn("Recent messages", out)

    def test_message_ceiling_is_a_rail_not_the_binding_limit(self):
        self.assertGreater(CONV_MAX_MESSAGES, 10)
        self.assertGreaterEqual(CONV_CHAR_BUDGET, 20_000)

    def test_count_rail_elision_is_also_announced(self):
        """The rail trims before the budget is consulted. If that drop were silent
        the original bug would just reappear further out in a long thread."""
        msgs = _history(200, human_text=lambda i: f"MARK{i}")  # tiny messages
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context({"messages": msgs})
        self.assertIn("omitted for length", out)
        # 400 history messages, rail keeps CONV_MAX_MESSAGES.
        self.assertIn(f"[{400 - CONV_MAX_MESSAGES} earlier message", out)

    def test_dropped_count_is_correct_with_duplicate_message_content(self):
        """`history.index(m)` matched by equality; identical messages made the
        reported count wrong."""
        msgs = [HumanMessage(content="same"), AIMessage(content="same")] * 40
        msgs = [HumanMessage(content="x" * 30_000), AIMessage(content="ok")] + msgs
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context({"messages": msgs}, char_budget=5_000)
        note = [l for l in out.splitlines() if "omitted" in l][0]
        count = int(note.split("[")[1].split(" ")[0])
        self.assertGreater(count, 0)
        self.assertLess(count, len(msgs))


class TestStructure(unittest.TestCase):
    def test_current_turn_message_is_excluded(self):
        msgs = [HumanMessage(content="old"), AIMessage(content="reply"),
                HumanMessage(content="THIS TURN")]
        out = _build_conv_context({"messages": msgs})
        self.assertIn("old", out)
        self.assertNotIn("THIS TURN", out)

    def test_summary_is_carried_when_present(self):
        out = _build_conv_context({"messages": [], "conversation_summary": "prior state"})
        self.assertIn("prior state", out)

    def test_empty_state_returns_empty_string(self):
        self.assertEqual(_build_conv_context({}), "")

    def test_single_message_thread_has_no_history_block(self):
        out = _build_conv_context({"messages": [HumanMessage(content="first ever")]})
        self.assertEqual(out, "")

    def test_roles_are_labelled(self):
        msgs = [HumanMessage(content="ask"), AIMessage(content="answer"),
                HumanMessage(content="now")]
        out = _build_conv_context({"messages": msgs})
        self.assertIn("User: ask", out)
        self.assertIn("AI: answer", out)

    def test_tool_messages_are_excluded(self):
        from langchain_core.messages import ToolMessage

        msgs = [
            HumanMessage(content="ask"),
            ToolMessage(content="tool noise", tool_call_id="t1"),
            AIMessage(content="answer"),
            HumanMessage(content="now"),
        ]
        out = _build_conv_context({"messages": msgs})
        self.assertNotIn("tool noise", out)


class TestMultimodalContent(unittest.TestCase):
    def test_list_content_is_flattened_to_text(self):
        m = HumanMessage(content=[
            {"type": "text", "text": "look at this figure"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
        ])
        text = _message_text(m)
        self.assertIn("look at this figure", text)
        self.assertIn("[image attachment]", text)
        self.assertNotIn("base64", text)

    def test_multimodal_message_length_is_measured_in_chars_not_parts(self):
        """`len(m.content)` on a list is a PART COUNT — 2 for a long image
        message — so the old truncation check could never fire on one."""
        m = HumanMessage(content=[
            {"type": "text", "text": "w" * 9000},
            {"type": "image_url", "image_url": {"url": "x"}},
        ])
        self.assertEqual(len(m.content), 2)
        self.assertGreater(len(_message_text(m)), 9000)

    def test_multimodal_history_is_budgeted_correctly(self):
        msgs = []
        for i in range(60):
            msgs.append(HumanMessage(content=[{"type": "text", "text": f"M{i} " + "v" * 2000}]))
            msgs.append(AIMessage(content="ok"))
        msgs.append(HumanMessage(content="current"))
        out = _build_conv_context({"messages": msgs})
        self.assertLess(len(out), CONV_CHAR_BUDGET + 2000)
        self.assertIn("M59", out)

    def test_plain_string_content_unaffected(self):
        self.assertEqual(_message_text(HumanMessage(content="hello")), "hello")


if __name__ == "__main__":
    unittest.main()
