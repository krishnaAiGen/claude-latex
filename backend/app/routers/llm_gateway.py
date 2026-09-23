"""OpenAI-compatible LLM gateway for sandboxes.

Sandboxes run untrusted, model-written code, so they never hold a provider key.
Instead each sandbox is configured to send model traffic here with a
short-lived token scoped to one (user, project). This gateway is the only place
the real OpenRouter key is used.

What that buys us:
  * a compromised sandbox cannot spend anything beyond its own project's quota
  * every token is attributable to a user for billing, with no trust in what
    the sandbox reports
  * the model choice is ours, not the sandbox's — see `code_allowed_models`

This is the *only* backend surface sandboxes are permitted to reach. Egress
policy on the sandbox host should allow this endpoint and the public package
registries, and deny the rest of the VPC.
"""
from __future__ import annotations

import json
import time

import httpx
import sentry_sdk
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.config import settings
from app.services import usage_tracker
from app.services.sandbox_client import verify_gateway_token

router = APIRouter(prefix="/llm", tags=["llm-gateway"])

# Requests are forwarded verbatim apart from these, which we own.
_STRIPPED = {"authorization", "host", "content-length", "connection", "accept-encoding"}


def _authorize(authorization: str) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    claims = verify_gateway_token(authorization.removeprefix("Bearer ").strip())
    if not claims:
        raise HTTPException(status_code=401, detail="invalid or expired sandbox token")
    return claims


def _check_model(model: str) -> str:
    """A sandbox does not get to choose an arbitrary model.

    Without this, prompt injection inside a sandbox could silently switch to
    the most expensive model available and bill it to the project owner.
    """
    if model not in settings.code_allowed_models:
        raise HTTPException(
            status_code=400,
            detail=f"model {model!r} is not available in code mode",
        )
    return model


@router.get("/v1/models")
async def list_models(authorization: str = Header(default="")) -> dict:
    _authorize(authorization)
    return {
        "object": "list",
        "data": [
            {"id": m, "object": "model", "owned_by": "sagittra", "created": 0}
            for m in settings.code_allowed_models
        ],
    }


@router.post("/v1/chat/completions")
async def chat_completions(request: Request, authorization: str = Header(default="")):
    claims = _authorize(authorization)
    user_id = claims["sub"]
    project_id = claims.get("project_id")

    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="invalid json body")

    model = _check_model(body.get("model") or "")
    streaming = bool(body.get("stream"))

    allowed, remaining, reason, reservation_id, billed_user_id = await usage_tracker.check_quota(
        user_id, project_id
    )
    if not allowed:
        # 402 rather than 429: this is "out of credit", not "too fast", and
        # opencode surfaces the body text to the user.
        raise HTTPException(
            status_code=402,
            detail=f"Out of credits ({reason}). Top up to keep using code mode.",
        )

    if streaming:
        # Ask the provider to report usage on the final chunk; otherwise a
        # streamed call bills nothing and the quota check above is theatre.
        body["stream_options"] = {"include_usage": True}

    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
        # OpenRouter attribution headers.
        "HTTP-Referer": "https://sagittra.com",
        "X-Title": "Sagittra Code Mode",
    }
    for k, v in request.headers.items():
        if k.lower().startswith("x-") and k.lower() not in _STRIPPED:
            headers.setdefault(k, v)

    upstream = f"{settings.openrouter_base_url.rstrip('/')}/chat/completions"
    client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, read=None))

    if not streaming:
        try:
            resp = await client.post(upstream, json=body, headers=headers)
        except httpx.HTTPError as exc:
            await client.aclose()
            await usage_tracker.void_reservation(reservation_id)
            sentry_sdk.capture_exception(exc)
            raise HTTPException(status_code=502, detail="model provider unreachable")
        try:
            payload = resp.json()
        except Exception:  # noqa: BLE001
            payload = {}
        finally:
            await client.aclose()

        usage = payload.get("usage") or {}
        await _record(user_id, project_id, billed_user_id, model,
                      usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        # Release the worst-case hold now that the real usage row is written.
        # Without this the pending reservation leaks and the stale-sweeper later
        # PROMOTES it to committed — billing ~50x the real cost of the call.
        await usage_tracker.void_reservation(reservation_id)
        return payload

    async def relay():
        prompt_tokens = completion_tokens = 0
        try:
            async with client.stream("POST", upstream, json=body, headers=headers) as resp:
                if resp.status_code >= 400:
                    raw = await resp.aread()
                    yield raw
                    return
                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        chunk = line[6:].strip()
                        if chunk and chunk != "[DONE]":
                            try:
                                parsed = json.loads(chunk)
                                if usage := parsed.get("usage"):
                                    # Trust the provider's count, never the
                                    # sandbox's — the sandbox never sees this.
                                    prompt_tokens = usage.get("prompt_tokens", prompt_tokens)
                                    completion_tokens = usage.get("completion_tokens", completion_tokens)
                            except json.JSONDecodeError:
                                pass
                    yield f"{line}\n".encode()
        except httpx.HTTPError as exc:
            sentry_sdk.capture_exception(exc)
            yield b'data: {"error":{"message":"model provider stream failed"}}\n\n'
        finally:
            await client.aclose()
            # Bill whatever the provider reported, even on a client disconnect
            # or a mid-stream failure — the tokens were spent either way.
            await _record(user_id, project_id, billed_user_id, model,
                          prompt_tokens, completion_tokens)
            # Then release the reservation hold. Every other LLM consumer
            # (chat_stream, research, ws, review) voids here; the code-mode
            # streaming path was the one that did not, so its holds piled up
            # and falsely exhausted the user's balance.
            await usage_tracker.void_reservation(reservation_id)

    return StreamingResponse(
        relay(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _record(user_id, project_id, billed_user_id, model, input_tokens, output_tokens) -> None:
    try:
        await usage_tracker.record_usage(
            user_id=user_id,
            project_id=project_id,
            category="code",
            source="code_mode_agent",
            model=model,
            input_tokens=int(input_tokens or 0),
            output_tokens=int(output_tokens or 0),
            billed_user_id=billed_user_id,
        )
    except Exception as exc:  # noqa: BLE001 - a billing failure must not break the run
        sentry_sdk.capture_exception(exc)
        print(f"[llm_gateway] usage recording failed for {user_id}/{project_id}: {exc!r}")
