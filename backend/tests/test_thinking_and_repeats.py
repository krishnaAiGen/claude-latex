from langchain_core.messages import AIMessage, HumanMessage

from app.agent import repeats, thinking

LEAK = """I can see the corruption clearly now. Lines 266-270 are scrambled.

Let me construct the clean text:

```
draft one
```

Wait, let me re-read. Line 266 is partly intact.

The user explicitly asked for text to paste.

Let me produce the answer.

Here is the clean TeX to replace lines 266-270:

```latex
Let me stay, I am code.
```
Paste it over the scrambled block."""


def test_deliberation_inside_an_answer_is_folded():
    thought, answer = thinking.split(LEAK)
    assert answer.startswith("Here is the clean TeX") and "Let me stay, I am code." in answer
    assert "Wait, let me re-read" in thought and "draft one" in thought


def test_an_ordinary_answer_is_left_whole():
    for text in ("Done. I moved the table.\n\nLet me know if you want it wider.",
                 "Let me explain.\n\nThe proof has two steps.\n\nNow I would add a lemma.",
                 # Folding would hide the only code block.
                 "Let me fix it.\n\n```latex\nx\n```\n\nWait, one more.\n\nLet me add that this also needs a package in the preamble.\n\nI should mention that you need to compile twice for the references."):
        assert thinking.split(text) == ("", text)


def test_tagged_thinking_and_a_lost_opening_tag():
    assert thinking.split("<think>hmm</think>Yes.") == ("hmm", "Yes.")
    assert thinking.split("hmm</think>Yes.") == ("hmm", "Yes.")
    assert thinking.split("<think>only this</think>")[1]


def test_provider_reasoning_is_collected_and_bounded():
    m = AIMessage(content="a", additional_kwargs={"reasoning_content": "why"})
    assert thinking.join(thinking.of_messages([HumanMessage(content="q"), m]), "") == "why"
    assert len(thinking.join("x" * 99_999)) == thinking.MAX_CHARS and thinking.join("", None) is None


def test_what_is_written_before_a_tool_call_is_thinking_not_answer():
    call = [{"name": "read_section", "args": {}, "id": "1"}]
    turn = [HumanMessage(content="q"), AIMessage(content="The user means Table IX.", tool_calls=call),
            AIMessage(content="Now compile.", tool_calls=call), AIMessage(content="Done.")]
    assert thinking.of_messages(turn) == "The user means Table IX.\n\nNow compile."
    # A turn that ended on a tool call shows that text as the reply: not twice.
    assert thinking.of_messages(turn[:3], answer="Now compile.") == "The user means Table IX."


def test_a_lead_in_above_the_summary_heading_is_folded():
    text = ("I've reached the read_pdf limit for this turn.\n\nLet me give a clear summary.\n\n"
            "## Summary\n\nI had plotted the wrong table. It now shows Table IX.")
    thought, answer = thinking.split(text)
    assert answer.startswith("## Summary") and thought.endswith("clear summary.")
    plain = "Let me give a short overview.\n\nThe paper has three parts, and the second is the longest."
    assert thinking.split(plain) == ("", plain)


async def test_text_that_led_to_a_tool_call_is_reported_as_working():
    import json

    from app.routers import ws as ws_router

    sent = []

    class Socket:
        async def send_text(self, data):
            sent.append(json.loads(data)["type"])

    class Graph:
        async def astream_events(self, *_a, **_k):
            inside = {"langgraph_node": "agent", "langgraph_checkpoint_ns": "editor_agent:1|agent:2"}
            call = AIMessage(content="", tool_calls=[{"name": "x", "args": {}, "id": "1"}])
            for output, meta in ((call, inside), (AIMessage(content="Done."), inside),
                                 (call, {**inside, "langgraph_node": "tools"})):
                yield {"event": "on_chat_model_end", "data": {"output": output}, "metadata": meta}

    await ws_router._stream_graph_events(Socket(), Graph(), {}, {})
    assert sent == ["agent_working"]


def test_the_model_client_keeps_openrouter_reasoning():
    from langchain_core.messages import AIMessageChunk

    from app.services.llm import build_chat_llm

    chunk = {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "", "reasoning": "because"}}]}
    kept = build_chat_llm("m", max_tokens=9, keep_reasoning=True)._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, None)
    plain = build_chat_llm("m", max_tokens=9)._convert_chunk_to_generation_chunk(chunk, AIMessageChunk, None)
    assert kept.message.additional_kwargs == {"reasoning_content": "because"}
    assert not plain.message.additional_kwargs


def test_repeats_are_counted_across_rewordings_and_reset_by_new_work():
    assert repeats.times_asked(["fix equation 3", "still not fixed", "its not fixed, fix it again"]) == 3
    assert repeats.times_asked(["make equation 3 inline please", "Make equation 3 inline, please!"]) == 2
    assert repeats.times_asked(["fix equation 3", "still broken", "now add a conclusion"]) == 1
    assert repeats.times_asked(["shorten the introduction", "shorten the conclusion paragraph a lot"]) == 1


def test_the_third_ask_and_a_request_for_tex_change_the_instructions():
    def state(*asks):
        return {"messages": [HumanMessage(content=a) for a in asks], "user_instruction": asks[-1]}

    assert repeats.note(state("fix equation 3", "still not fixed")) == ""
    assert "3 TIMES" in repeats.note(state("fix equation 3", "still not fixed", "this is not working"))
    assert "paste in themself" in repeats.note(state("give me tex that I can write there"))
    assert repeats.note(state("add a table about latex tools")) == ""


def test_a_repeated_complaint_reaches_the_agent_that_can_check_tex():
    from app.agent.graph import route_after_analyze

    asks = ["fix equation 3", "still not fixed", "why is it still broken?"]
    state = {"messages": [HumanMessage(content=a) for a in asks], "user_instruction": asks[-1], "effort": "medium"}
    assert route_after_analyze(state) == "editor_agent"
