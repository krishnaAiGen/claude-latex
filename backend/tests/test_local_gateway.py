"""The local LLM gateway: what is sent to each provider, and what is not."""
import json

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from app import local_gateway as gw
from app.config import settings
from app.services import local_config
from app.services.llm_errors import GENERIC, error_text

KEY = "sk-or-secret"
CHAT = {"model": "deepseek/deepseek-v4-flash-0731", "messages": [{"role": "user", "content": "hi"}]}


@pytest.fixture
def sent(tmp_path, monkeypatch):
    """Requests the gateway makes. Replies come from `sent.reply`."""
    monkeypatch.setenv("LOCAL_CONFIG_PATH", str(tmp_path / "settings.json"))
    gw._prepared.clear()
    gw._capabilities.clear()

    class Sent(list):
        capabilities = ["completion", "tools", "thinking"]
        status = 200
        too_long = False

    calls = Sent()

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((str(request.url), body, request.headers.get("authorization")))
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": calls.capabilities})
        if request.url.path == "/api/chat" and calls.too_long:
            return httpx.Response(400, json={"error": "request (28038 tokens) exceeds the available context size (16384 tokens), try increasing it"})
        if request.url.path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.1, 0.2] for _ in body["input"]], "prompt_eval_count": 3})
        if body.get("stream") and request.url.path != "/api/create":
            return httpx.Response(200, content=b"data: {}\n\ndata: [DONE]\n\n", headers={"content-type": "text/event-stream"})
        return httpx.Response(calls.status, json={"ok": True} if calls.status < 400 else {"error": {"message": "no"}})

    monkeypatch.setattr(gw, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    return calls


def configure(**values):
    local_config.save({**local_config.DEFAULTS, **values})


def openrouter(**kw):
    configure(provider="openrouter", openrouter_api_key=KEY, **kw)


def ollama(**kw):
    configure(provider="ollama", ollama_url="http://ollama:11434", ollama_model="qwen3:8b", **kw)


client = TestClient(gw.app)


def test_refuses_until_set_up(sent):
    resp = client.post("/v1/chat/completions", json=CHAT)
    assert resp.status_code == 400 and "Settings" in resp.json()["error"]["message"]
    assert sent == []


def test_openrouter_gets_the_key_and_the_retention_rule(sent):
    openrouter()
    body = {**CHAT, "provider": {"order": ["baseten/fp8"], "allow_fallbacks": True}}
    assert client.post("/v1/chat/completions", json=body, headers={"Authorization": "Bearer local-gateway"}).json() == {"ok": True}
    url, out, auth = sent[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions" and auth == f"Bearer {KEY}"
    assert out["provider"] == {"order": ["baseten/fp8"], "allow_fallbacks": True, "data_collection": "deny", "zdr": True}


def test_retention_rule_can_be_turned_off_and_a_new_key_applies_at_once(sent):
    openrouter(zero_retention=False)
    client.post("/v1/chat/completions", json=CHAT)
    configure(provider="openrouter", openrouter_api_key="sk-or-new")
    client.post("/v1/embeddings", json={"model": "openai/text-embedding-3-small", "input": ["a"]})
    assert "provider" not in sent[0][1]
    assert sent[1][2] == "Bearer sk-or-new" and sent[1][1]["provider"]["zdr"] is True


def test_streams_pass_through(sent):
    openrouter()
    resp = client.post("/v1/chat/completions", json={**CHAT, "stream": True})
    assert resp.text.endswith("data: [DONE]\n\n") and resp.headers["content-type"].startswith("text/event-stream")


def test_provider_errors_keep_their_status(sent):
    openrouter()
    sent.status = 402
    assert client.post("/v1/chat/completions", json={**CHAT}).status_code == 402


def test_ollama_uses_the_local_model_at_the_chosen_context(sent):
    ollama(ollama_context=65536)
    client.post("/v1/chat/completions", json={
        **CHAT, "provider": {"order": ["x"]}, "usage": {"include": True}, "max_completion_tokens": 8000,
        "tools": [{"type": "function"}],
    })
    client.post("/v1/chat/completions", json=CHAT)
    assert [u.split("11434")[1] for u, *_ in sent] == ["/api/show", "/api/create", "/v1/chat/completions", "/v1/chat/completions"]
    assert sent[1][1]["from"] == "qwen3:8b" and sent[1][1]["parameters"] == {"num_ctx": 65536}
    out = sent[2][1]
    assert out["model"] == sent[1][1]["model"] == "sagitra-qwen3-8b-64k"
    assert out["max_tokens"] == 8000
    assert not {"provider", "usage", "max_completion_tokens"} & out.keys()
    assert all(auth is None for *_, auth in sent)


@pytest.mark.parametrize("extra, off", [
    ({"reasoning": {"enabled": False}, "max_tokens": 9000}, True),
    ({"max_tokens": 512}, True),
    ({"response_format": {"type": "json_object"}}, True),
    ({"reasoning": {"effort": "low"}, "max_tokens": 9000}, False),
])
def test_thinking_is_off_when_it_would_eat_the_answer(extra, off):
    out = gw.ollama_request({**CHAT, **extra}, "m", {"thinking"})
    assert ("reasoning_effort" in out) is off
    assert "reasoning_effort" not in gw.ollama_request({**CHAT, **extra}, "m", set())  # it would be an error


def test_content_parts_are_flattened_and_images_need_a_model_that_sees():
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}
    parts = [{"type": "text", "text": "a", "cache_control": {"type": "ephemeral"}}, {"type": "text", "text": "b"}]
    body = {"messages": [{"role": "system", "content": parts}, {"role": "user", "content": [*parts, image]},
                         {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]}]}
    blind = gw.ollama_request(body, "m", set())["messages"]
    assert blind[0]["content"] == "a\n\nb" and "cannot read images" in blind[1]["content"]
    assert blind[2] == body["messages"][2]
    assert gw.ollama_request(body, "m", {"vision"})["messages"][1]["content"] == [{"type": "text", "text": "a\n\nb"}, image]


def test_ollama_refusals_say_what_to_do(sent):
    ollama()
    assert "OpenRouter" in client.post("/v1/chat/completions", json={**CHAT, "modalities": ["image", "text"]}).json()["error"]["message"]
    sent.capabilities = ["completion"]
    assert "tools" in client.post("/v1/chat/completions", json={**CHAT, "tools": [{}]}).json()["error"]["message"]


def test_ollama_embeddings_have_the_openai_shape(sent):
    ollama()
    data = client.post("/v1/embeddings", json={"model": "x", "input": ["a", "b"], "encoding_format": "base64"}).json()["data"]
    assert [d["embedding"] for d in data] == [[0.1, 0.2], [0.1, 0.2]]
    assert sent[0][1] == {"model": "nomic-embed-text", "input": ["a", "b"], "truncate": True}


def test_saved_settings_are_private_and_survive_unknown_fields(tmp_path, monkeypatch):
    target = tmp_path / "c" / "settings.json"
    monkeypatch.setenv("LOCAL_CONFIG_PATH", str(target))
    openrouter()
    assert target.stat().st_mode & 0o077 == 0
    target.write_text(json.dumps({**json.loads(target.read_text()), "from_a_newer_version": 1}))
    assert local_config.load()["openrouter_api_key"] == KEY


LONG = {"messages": [
    {"role": "system", "content": "s"}, {"role": "user", "content": "x " * 40000},
    {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}]},
    {"role": "tool", "tool_call_id": "1", "content": "ok"},
]}


def test_a_prompt_that_does_not_fit_is_refused_not_cut(sent):
    ollama(ollama_context=16384)
    sent.too_long = True
    resp = client.post("/v1/chat/completions", json=LONG)
    assert resp.status_code == 400
    assert "28,038" in resp.json()["error"]["message"] and "16,384" in resp.json()["error"]["message"]
    assert not any(url.endswith("/v1/chat/completions") for url, *_ in sent)


def test_a_long_prompt_that_fits_is_checked_then_sent(sent):
    ollama(ollama_context=16384)
    assert client.post("/v1/chat/completions", json=LONG).status_code == 200
    probe, real = sent[-2], sent[-1]
    assert probe[0].endswith("/api/chat") and probe[1]["truncate"] is False
    assert probe[1]["messages"][2]["tool_calls"] == [{"function": {"name": "f", "arguments": {"a": 1}}}]
    assert real[0].endswith("/v1/chat/completions") and len(real[1]["messages"]) == 4


def test_short_prompts_are_not_checked(sent):
    ollama()
    client.post("/v1/chat/completions", json=CHAT)
    assert not any(url.endswith("/api/chat") for url, *_ in sent)


def _status_error(status, message):
    request = httpx.Request("POST", "http://llm/v1")
    return openai.APIStatusError(message, response=httpx.Response(status, request=request), body={"message": message})


def test_ai_errors_reach_the_user_only_in_local_mode(monkeypatch):
    wrapped = RuntimeError("node failed")
    wrapped.__cause__ = _status_error(400, "Could not reach Ollama")
    monkeypatch.setattr(settings, "local_mode", False)
    assert error_text(wrapped) == GENERIC
    monkeypatch.setattr(settings, "local_mode", True)
    assert error_text(wrapped) == "Could not reach Ollama"
    assert "credit" in error_text(_status_error(402, "x")) and "key" in error_text(_status_error(401, "x"))
    assert error_text(ValueError("secret detail")) == GENERIC


@pytest.mark.parametrize("version, ok", [("0.1.43", False), ("0.12.5", False), ("0.12.6", True), ("0.13.0-rc1", True), ("1.0.0", True), ("0.0.0", True), ("", True)])
def test_an_ollama_that_would_cut_prompts_is_turned_away(version, ok):
    from fastapi import HTTPException

    from app.routers.local import _check_ollama_version
    if ok:
        return _check_ollama_version(version)
    with pytest.raises(HTTPException, match="Update"):
        _check_ollama_version(version)


def test_a_reviewer_waits_its_turn_on_a_local_model(monkeypatch):
    """The reviewers start together; the library's own limit is two minutes."""
    from app.review.agents import base
    monkeypatch.setattr(base.settings, "llm_stall_timeout_s", 900.0)
    monkeypatch.setattr(base.settings, "local_provider", "ollama")
    llm = base.get_llm("m")
    assert llm.stream_chunk_timeout == 900.0
    # Its JSON has to fit, so the model must not think the allowance away.
    out = gw.ollama_request({**CHAT, "max_tokens": llm.max_tokens}, "m", {"thinking"})
    assert out["reasoning_effort"] == "none"
    assert base._json_only(llm).model_kwargs == {"response_format": {"type": "json_object"}}
    # With OpenRouter the request is the hosted one.
    monkeypatch.setattr(base.settings, "local_provider", "openrouter")
    hosted = base.get_llm("m")
    assert hosted.stream_chunk_timeout != 900.0 and base._json_only(hosted) is hosted
