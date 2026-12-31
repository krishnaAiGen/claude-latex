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
