"""What the sandbox's model gateway does when the provider misbehaves.

Each of these once left code mode on "Thinking…" for ever: opencode ends a turn
without any event if an error arrives under a 200, and OpenRouter keeps a dead
generation's connection open indefinitely.
"""
import asyncio
import json
import os
import sys

import httpx
import pytest
from fastapi import FastAPI, HTTPException

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.routers import code, llm_gateway  # noqa: E402
from app.services.sandbox_client import _not_running, mint_gateway_token  # noqa: E402

RealClient = httpx.AsyncClient


class Stream(httpx.AsyncByteStream):
    """Yields text chunks; None means "go silent"."""

    def __init__(self, *parts):
        self.parts = parts

    async def __aiter__(self):
        for part in self.parts:
            if part is None:
                await asyncio.sleep(30)
            else:
                yield part.encode()


def chunk(text):
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n\n"


@pytest.fixture
def call(monkeypatch):
    """Send one streamed request through the gateway; replies are consumed in order."""
    state = {"calls": 0, "voided": []}

    async def quota(*_):
        return state.get("quota", (True, 1, "", "res-1", "u"))

    async def void(reservation):
        state["voided"].append(reservation)

    async def record(*_):
        pass

    monkeypatch.setattr(llm_gateway.usage_tracker, "check_quota", quota)
    monkeypatch.setattr(llm_gateway.usage_tracker, "void_reservation", void)
    monkeypatch.setattr(llm_gateway, "_record", record)
    monkeypatch.setattr(settings, "llm_stall_timeout_s", 0.2)

    def send(*replies):
        def upstream(_request):
            state["calls"] += 1
            return replies[state["calls"] - 1]

        monkeypatch.setattr(
            llm_gateway.httpx, "AsyncClient",
            lambda **_: RealClient(transport=httpx.MockTransport(upstream)),
        )
        app = FastAPI()
        prefix = llm_gateway.router.prefix
        app.include_router(llm_gateway.router)

        async def go():
            async with RealClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                return await c.post(
                    f"{prefix}/v1/chat/completions", json={"model": settings.code_allowed_models[0], "stream": True, "messages": []},
                    headers={"authorization": f"Bearer {mint_gateway_token('u', 'p')}"},
                )

        return asyncio.run(go())

    send.state = state
    return send


def test_provider_error_keeps_its_status_and_message(call):
    resp = call(httpx.Response(429, json={"error": {"message": "slow down"}}))
    assert resp.status_code == 429
    assert resp.json()["error"]["message"] == "slow down"
    assert call.state["voided"] == ["res-1"]


def test_out_of_credits_is_a_readable_402(call):
    call.state["quota"] = (False, 0, "daily limit", None, "u")
    resp = call()
    assert resp.status_code == 402
    assert "daily limit" in resp.json()["error"]["message"]
    assert call.state["calls"] == 0


def test_silence_before_the_first_word_is_retried(call):
    resp = call(httpx.Response(200, stream=Stream(": OPENROUTER PROCESSING\n\n", None)),
                httpx.Response(200, stream=Stream(chunk("hello"), "data: [DONE]\n\n")))
    assert call.state["calls"] == 2
    assert "hello" in resp.text and '"error"' not in resp.text


def test_silence_after_text_ends_in_an_error_not_a_repeat(call):
    resp = call(httpx.Response(200, stream=Stream(chunk("half"), None)))
    assert call.state["calls"] == 1
    assert "half" in resp.text and "stopped responding" in resp.text


@pytest.mark.parametrize("status,detail,expected", [
    (404, "no such sandbox", "stopped"),
    (409, "sandbox is starting", "starting"),
    (404, "not found", None),             # a missing file, sandbox is fine
    (409, "a.py already exists", None),   # a name clash, likewise
    (500, "no such sandbox", None),
])
def test_stopped_sandbox_is_told_apart_from_file_errors(status, detail, expected):
    assert _not_running(httpx.Response(status, json={"detail": detail})) == expected


def test_model_ref():
    default = code._model_ref(None)
    assert default["id"] in settings.code_allowed_models
    assert code._model_ref(f"{default['providerID']}/{default['id']}") == default
    with pytest.raises(HTTPException):
        code._model_ref("someone/very-expensive")
