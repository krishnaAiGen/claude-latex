"""Deep review's agents: a bad reply is retried, never read as "nothing wrong". No network."""
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from app.review.agents import base

GOOD = '{"strengths": [], "weaknesses": [{"title": "Leak"}]}'


@pytest.mark.parametrize("reply", ["", '{"weaknesses": [{"title": "Le', "ERROR"])
async def test_an_empty_cut_off_or_failed_reply_goes_to_the_fallback(monkeypatch, reply):
    async def stream(messages):
        if reply == "ERROR":
            raise RuntimeError("stream dropped")
        yield AIMessageChunk(content=reply)

    async def invoke(messages):
        return AIMessage(content=GOOD)

    monkeypatch.setattr(base, "get_llm", lambda **kw: SimpleNamespace(ainvoke=invoke))
    text = await base.stream_llm(SimpleNamespace(astream=stream), [], "novelty")
    assert base.safe_parse_json(text, expect_array=False)["weaknesses"] == [{"title": "Leak"}]


def test_hidden_thinking_does_not_use_up_the_reply():
    llm = base.get_llm()
    assert llm.extra_body == {"reasoning": {"enabled": False}}
    assert llm.max_tokens == 8192
