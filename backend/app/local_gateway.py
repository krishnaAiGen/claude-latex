"""LLM gateway for the local edition: the one place that knows the provider.

The app has some 35 places that build an OpenAI-style client. They all point
here, with a placeholder key, and this process does the rest:

  * OpenRouter: adds the user's key and, unless they turned it off, restricts
    the request to endpoints that do not retain prompts.
  * Ollama: swaps whichever hosted model was asked for with the local one and
    rewrites the parts of the request Ollama does not understand.

It is a separate process so that a new key applies at once everywhere, including
clients built at import time. Reachable only inside the compose network.

    uvicorn app.local_gateway:app --port 8900
"""
from __future__ import annotations

import asyncio
import json
import re

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from app.services import local_config

OPENROUTER_URL = "https://openrouter.ai/api/v1"

app = FastAPI(title="Sagitra local LLM gateway", docs_url=None, redoc_url=None, openapi_url=None)

# No read timeout: a laptop can spend minutes on a long prompt before the first
# token. Callers have their own limits, and closing the request cancels it here.
_client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0))

# What Ollama's OpenAI endpoint accepts. Everything else (provider routing, usage
# flags, cache hints) is OpenRouter's and is dropped.
_OLLAMA_FIELDS = (
    "messages", "stream", "stream_options", "tools", "tool_choice", "temperature", "top_p",
    "stop", "response_format", "seed", "frequency_penalty", "presence_penalty",
)
# Ollama counts thinking as output. Small models think for thousands of tokens, so up
# to this limit (a label, a verdict, one reviewer's JSON) nothing would be left for the
# answer. Callers with larger limits, the editing and code agents, still think.
_SHORT_REPLY_TOKENS = 4096


class Refused(Exception):
    """Something the user has to fix. 400, because the OpenAI client retries 5xx."""


@app.exception_handler(Refused)
async def _refused(_: Request, exc: Refused) -> JSONResponse:
    return JSONResponse(status_code=400, content={"error": {"message": str(exc), "code": 400}})


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def _config() -> dict:
    config = local_config.load()
    if not local_config.is_configured(config):
        raise Refused("No AI model is set up yet. Open Settings and choose OpenRouter or Ollama.")
    return config


# ── Ollama ───────────────────────────────────────────────────────────────────
_capabilities: dict[tuple[str, str], set[str]] = {}
_prepared: dict[tuple[str, str, int], str] = {}
_prepare_lock = asyncio.Lock()


async def _ollama(config: dict, path: str, body: dict) -> dict:
    try:
        resp = await _client.post(f"{config['ollama_url']}{path}", json=body)
    except httpx.HTTPError as exc:
        raise Refused(f"Could not reach Ollama at {config['ollama_url']}. Is it running?") from exc
    if resp.status_code >= 400:
        raise Refused(f"Ollama: {_message(resp.content)}")
    return resp.json()


async def _prepare(config: dict) -> tuple[str, set[str]]:
    """(name to call, capabilities) for the chosen model at the chosen context size.

    Ollama's OpenAI endpoint has no per-request context setting, so the size goes
    into a variant of the model. The variant shares the original's weights and
    takes no extra disk space.
    """
    url, model, context = config["ollama_url"], config["ollama_model"], int(config["ollama_context"])
    async with _prepare_lock:
        if (url, model, context) not in _prepared:
            info = await _ollama(config, "/api/show", {"model": model})
            _capabilities[url, model] = set(info.get("capabilities") or [])
            variant = f"sagitra-{re.sub(r'[^a-z0-9._-]+', '-', model.lower())}-{context // 1024}k"
            await _ollama(config, "/api/create", {
                "model": variant, "from": model, "parameters": {"num_ctx": context}, "stream": False,
            })
            _prepared[url, model, context] = variant
    return _prepared[url, model, context], _capabilities[url, model]


async def _check_fits(config: dict, out: dict) -> None:
    """Refuse a prompt that is larger than the model's context.

    Ollama would otherwise drop the start of it without a word, instructions first,
    and the assistant would go on to edit a paper it has not read. Only Ollama's own
    endpoint can count exactly. The count costs little: Ollama keeps the prompt it
    has just read, and the real request reuses it.
    """
    context = int(config["ollama_context"])
    size = len(json.dumps([out["messages"], out.get("tools")], ensure_ascii=False).encode())
    if size / 2 <= context:  # two bytes a token is denser than any real text
        return
    probe = {
        "model": out["model"], "messages": [_native_message(m) for m in out["messages"]],
        "stream": False, "truncate": False, "options": {"num_predict": 1},
    }
    if out.get("tools"):
        probe["tools"] = out["tools"]
    if out.get("reasoning_effort") == "none":
        probe["think"] = False
    try:
        resp = await _client.post(f"{config['ollama_url']}/api/chat", json=probe)
    except httpx.HTTPError as exc:
        raise Refused(f"Could not reach Ollama at {config['ollama_url']}. Is it running?") from exc
    if resp.status_code < 400:
        return
    message = _message(resp.content)
    needed = re.search(r"\((\d+) tokens\) exceeds", message)
    if not needed:
        raise Refused(f"Ollama: {message}")
    raise Refused(
        f"This is too long for the local model: it needs {int(needed[1]):,} tokens and the context size is "
        f"{context:,}. Choose a larger context size in Settings, or work on a smaller part."
    )


def _native_message(message: dict) -> dict:
    """An OpenAI message in the form Ollama's own endpoint reads."""
    content = message.get("content") or ""
    native = {"role": message["role"], "content": content}
    if isinstance(content, list):
        native["content"] = content[0]["text"]
        native["images"] = [p["image_url"]["url"].partition("base64,")[2] for p in content[1:]]
    if message.get("tool_calls"):
        native["tool_calls"] = [
            {"function": {"name": c["function"]["name"], "arguments": _arguments(c["function"].get("arguments"))}}
            for c in message["tool_calls"]
        ]
    return native


def _arguments(raw) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


async def _until_closed(request: Request, work):
    """Run `work`, but give up when the caller hangs up (the user pressed Stop)."""
    task = asyncio.ensure_future(work)
    try:
        while not (await asyncio.wait({task}, timeout=0.5))[0]:
            if await request.is_disconnected():
                raise Refused("Stopped.")
        return task.result()
    finally:
        task.cancel()


def _plain_content(content, can_see: bool):
    """Join text parts (which also drops cache hints). Keep pictures only if the
    model can read them, and say so in the text when it cannot."""
    if not isinstance(content, list):
        return content
    texts, images = [], []
    for part in content:
        if isinstance(part, str):
            texts.append(part)
        elif part.get("type") == "text":
            texts.append(part.get("text") or "")
        elif part.get("type") == "image_url":
            if can_see:
                images.append({"type": "image_url", "image_url": part["image_url"]})
            else:
                texts.append("[An image was attached here, but this model cannot read images.]")
    text = "\n\n".join(t for t in texts if t)
    return [{"type": "text", "text": text}, *images] if images else text


def ollama_request(body: dict, model: str, capabilities: set[str]) -> dict:
    out = {k: body[k] for k in _OLLAMA_FIELDS if body.get(k) is not None}
    out["model"] = model
    out["messages"] = [
        {**m, "content": _plain_content(m.get("content"), "vision" in capabilities)} for m in body.get("messages") or []
    ]
    limit = body.get("max_tokens") or body.get("max_completion_tokens")
    if limit:
        out["max_tokens"] = limit
    if "thinking" in capabilities:
        reasoning = body.get("reasoning") or {}
        asked_off = reasoning.get("enabled") is False or reasoning.get("effort") == "none"
        if asked_off or body.get("response_format") or (limit and limit <= _SHORT_REPLY_TOKENS):
            out["reasoning_effort"] = "none"
    return out


# ── OpenRouter ───────────────────────────────────────────────────────────────
def openrouter_request(body: dict, config: dict) -> dict:
    if not config["zero_retention"]:
        return body
    return {**body, "provider": {**(body.get("provider") or {}), "data_collection": "deny", "zdr": True}}


def _message(raw: bytes) -> str:
    try:
        error = json.loads(raw).get("error")
        return str(error.get("message") if isinstance(error, dict) else error)
    except (ValueError, AttributeError):
        return raw.decode("utf-8", "replace")[:300] or "no details given"


# ── endpoints ────────────────────────────────────────────────────────────────
async def _forward(url: str, body: dict, headers: dict) -> Response:
    try:
        resp = await _client.send(_client.build_request("POST", url, json=body, headers=headers), stream=True)
    except httpx.HTTPError as exc:
        raise Refused(f"Could not reach the model provider ({type(exc).__name__}).") from exc
    media_type = resp.headers.get("content-type", "application/json")
    if resp.status_code >= 400 or not body.get("stream"):
        try:
            content = await resp.aread()
        except httpx.HTTPError as exc:
            raise Refused("The connection to the model dropped. Please try again.") from exc
        finally:
            await resp.aclose()
        return Response(content, resp.status_code, media_type=media_type)

    async def relay():
        # Closing the upstream response is what makes the provider stop generating
        # when the user presses Stop.
        try:
            async for chunk in resp.aiter_bytes():
                yield chunk
        except httpx.HTTPError:
            error = {"error": {"message": "The connection to the model dropped. Please try again.", "code": 502}}
            yield f"data: {json.dumps(error)}\n\n".encode()
        finally:
            await resp.aclose()

    return StreamingResponse(relay(), media_type=media_type)


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    config, body = _config(), await request.json()
    if config["provider"] == local_config.OPENROUTER:
        return await _forward(
            f"{OPENROUTER_URL}/chat/completions", openrouter_request(body, config),
            {"Authorization": f"Bearer {config['openrouter_api_key']}"},
        )
    if "image" in (body.get("modalities") or []):
        raise Refused("Local models cannot draw images. Switch to OpenRouter in Settings to generate figures.")
    model, capabilities = await _prepare(config)
    if body.get("tools") and "tools" not in capabilities:
        raise Refused(f"{config['ollama_model']} cannot use tools, which this needs. Pick another model in Settings.")
    out = ollama_request(body, model, capabilities)

    async def answer() -> Response:
        await _check_fits(config, out)
        return await _forward(f"{config['ollama_url']}/v1/chat/completions", out, {})

    resp = await _until_closed(request, answer())
    if resp.status_code == 404:
        # The variant was removed from Ollama behind our back: make it again next time.
        _prepared.clear()
    return resp


@app.post("/v1/embeddings")
async def embeddings(request: Request) -> Response:
    config, body = _config(), await request.json()
    if config["provider"] == local_config.OPENROUTER:
        return await _forward(
            f"{OPENROUTER_URL}/embeddings", openrouter_request(body, config),
            {"Authorization": f"Bearer {config['openrouter_api_key']}"},
        )
    # Ollama's own endpoint, because only it shortens over-long input.
    texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
    result = await _ollama(config, "/api/embed", {
        "model": config["ollama_embed_model"], "input": texts, "truncate": True,
    })
    used = result.get("prompt_eval_count", 0)
    return JSONResponse({
        "object": "list",
        "model": body.get("model"),
        "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(result["embeddings"])],
        "usage": {"prompt_tokens": used, "total_tokens": used},
    })
