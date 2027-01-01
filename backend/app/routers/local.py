"""Endpoints that exist only in the local edition (settings.local_mode).

There is one user and no sign-in: the app listens on this computer only, so
whoever can open it is the owner.
"""
from __future__ import annotations

import logging
import os
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import null, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db
from app.middleware.auth import get_current_user
from app.models.research import ResearchPaper
from app.models.review import Review
from app.models.user import User
from app.routers.auth import _user_dict
from app.services import local_config
from app.services.auth import create_token
from app.services.sandbox_client import SandboxUnavailable, orchestrator

router = APIRouter(prefix="/local")
logger = logging.getLogger("local")

VOICE_URL = os.environ.get("VOICE_URL", "http://voice:8903")

LOCAL_EMAIL = "you@localhost"

_HOSTED_TIMEOUTS = (settings.llm_stall_timeout_s, settings.run_stall_timeout_s)
# A local model reads a long prompt in minutes, not seconds, before it answers.
_LOCAL_TIMEOUTS = (900.0, 1800.0)


_CODE_MODELS, _CODE_MODEL = tuple(settings.code_allowed_models), settings.code_model


def apply_config(config: dict) -> None:
    """Point the running app at the saved choices. No restart needed."""
    settings.local_provider = config["provider"]
    settings.embed_model = local_config.embedding_id(config)
    settings.llm_stall_timeout_s, settings.run_stall_timeout_s = (
        _LOCAL_TIMEOUTS if config["provider"] == local_config.OLLAMA else _HOSTED_TIMEOUTS
    )
    for name in local_config.SEARCH_KEYS:
        setattr(settings, name, config[name])
    if config["provider"] == local_config.OLLAMA:
        # Every request goes to the one local model, whatever it asks for.
        settings.code_allowed_models = [config["ollama_model"]]
        settings.code_model = f"sagittra/{config['ollama_model']}"
    else:
        settings.code_allowed_models, settings.code_model = list(_CODE_MODELS), _CODE_MODEL
    local_config.publish_sandbox_internet(config)


# ── session ──────────────────────────────────────────────────────────────────
async def _local_user(db: AsyncSession) -> User:
    return (await db.execute(select(User).where(User.email == LOCAL_EMAIL))).scalar_one_or_none()


@router.post("/session")
async def open_session(db: AsyncSession = Depends(get_db)) -> dict:
    user = await _local_user(db)
    if user is None:
        db.add(User(
            email=LOCAL_EMAIL, name="You", plan="unlimited", is_verified=True,
            onboarding_completed=True, signup_bonus_granted=True,
            # The tour and the "rate us" prompt lead to pages only the hosted site has.
            has_seen_tour=True, has_reviewed=True,
        ))
        try:
            await db.commit()
        except IntegrityError:  # two tabs opened at once
            await db.rollback()
        user = await _local_user(db)
    return {"token": create_token(str(user.id)), "user": _user_dict(user)}


# ── settings ─────────────────────────────────────────────────────────────────
class SettingsUpdate(BaseModel):
    """Keys: None keeps the saved one, "" removes it."""

    provider: str = Field(pattern="^(openrouter|ollama)$")
    openrouter_api_key: str | None = None
    zero_retention: bool = True
    ollama_url: str = Field(default=local_config.DEFAULTS["ollama_url"], pattern=r"^https?://")
    ollama_model: str = ""
    ollama_embed_model: str = local_config.DEFAULTS["ollama_embed_model"]
    ollama_context: int = Field(default=32768, ge=8192, le=262144)
    sandbox_internet: str = Field(default="packages", pattern="^(off|packages|all)$")
    semantic_scholar_api_key: str | None = None
    openalex_api_key: str | None = None
    scholar_serp_api_key: str | None = None
    firecrawl_api_key: str | None = None


def _public(config: dict) -> dict:
    """Everything but the keys themselves."""
    secret = ("openrouter_api_key", *local_config.SEARCH_KEYS)
    return {
        **{k: v for k, v in config.items() if k not in secret},
        "configured": local_config.is_configured(config),
        "saved_keys": {k: f"…{config[k][-4:]}" for k in secret if config[k]},
    }


@router.get("/settings")
async def read_settings(_: dict = Depends(get_current_user)) -> dict:
    return _public(local_config.load())


@router.put("/settings")
async def save_settings(
    body: SettingsUpdate, _: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> dict:
    before = local_config.load()
    config = {**before, **{k: v.strip() if isinstance(v, str) else v
                           for k, v in body.model_dump().items() if v is not None}}
    config["ollama_url"] = config["ollama_url"].rstrip("/")

    if config["provider"] == local_config.OPENROUTER:
        await _check_openrouter(config["openrouter_api_key"])
    else:
        await _check_ollama(config)

    if before["provider"] and local_config.embedding_id(before) != local_config.embedding_id(config):
        # Vectors from two models cannot be compared (they even differ in length).
        # Both are caches: papers are embedded again when next searched, and a
        # review's chat goes without its index until the review is run again.
        await db.execute(update(ResearchPaper).values(abstract_embedding=null()))
        await db.execute(update(Review).values(knowledge_base_json=None))
        await db.commit()

    local_config.save(config)
    apply_config(config)
    if before["provider"] and _models_of(before) != _models_of(config):
        await _stop_sandboxes()
    return _public(config)


def _models_of(config: dict) -> tuple:
    return config["provider"], config["ollama_model"] if config["provider"] == local_config.OLLAMA else ""


async def _stop_sandboxes() -> None:
    """The agent learns which models exist when its sandbox starts."""
    if not settings.code_mode:
        return
    try:
        for sandbox in await orchestrator.list_sandboxes():
            if sandbox["status"] == "ready":
                await orchestrator.stop_sandbox(sandbox["sandbox_id"])
    except SandboxUnavailable as exc:
        logger.warning("could not restart sandboxes for the new model: %s", exc)


async def _check_openrouter(key: str) -> None:
    if not key:
        raise HTTPException(400, "Paste your OpenRouter API key.")
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        raise HTTPException(400, "Could not reach OpenRouter to check the key. Are you online?")
    if resp.status_code in (401, 403):
        raise HTTPException(400, "OpenRouter did not accept this key.")
    if resp.status_code != 200:
        raise HTTPException(400, f"OpenRouter could not check the key (error {resp.status_code}). Try again shortly.")


# ── voice ────────────────────────────────────────────────────────────────────
_MAX_RECORDING = 60 * 16_000 * 2  # same as local/voice/server.py


@router.post("/transcribe")
async def transcribe(request: Request, language: str | None = None, _: dict = Depends(get_current_user)) -> dict:
    """Speech to text, done by a container on this computer."""
    if int(request.headers.get("content-length") or 0) > _MAX_RECORDING:
        raise HTTPException(413, "That recording is too long.")
    pcm = await request.body()
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{VOICE_URL}/transcribe", content=pcm,
                                     params={"language": language} if language else None)
    except httpx.HTTPError:
        raise HTTPException(503, "The voice service is not running. Restart Sagitra and try again.")
    if resp.status_code != 200:
        raise HTTPException(resp.status_code, resp.json().get("detail", "Could not understand that recording."))
    return resp.json()


# ── Ollama ───────────────────────────────────────────────────────────────────
class OllamaAddress(BaseModel):
    url: str = Field(pattern=r"^https?://")


class OllamaPull(OllamaAddress):
    model: str = Field(min_length=1, max_length=200)


# The first version that can refuse a prompt that is too long. Older ones cut it
# without saying so (see _check_fits in app/local_gateway.py).
_OLLAMA_MINIMUM = (0, 12, 6)


def _check_ollama_version(version: str) -> None:
    numbers = tuple(int(n) for n in re.findall(r"\d+", version)[:3])
    if numbers and numbers != (0, 0, 0) and numbers < _OLLAMA_MINIMUM:  # 0.0.0 is a development build
        raise HTTPException(400, f"Ollama {version} is too old. Update it to {'.'.join(map(str, _OLLAMA_MINIMUM))} "
                                 "or newer from https://ollama.com/download, then try again.")


async def _ollama_models(url: str) -> list[dict]:
    """Installed models with what each can do. Our own context variants are left out."""
    try:
        async with httpx.AsyncClient(timeout=15.0, base_url=url.rstrip("/")) as client:
            _check_ollama_version((await client.get("/api/version")).json().get("version") or "")
            resp = await client.get("/api/tags")
            resp.raise_for_status()
            found = []
            for m in resp.json().get("models") or []:
                if m["name"].startswith("sagitra-"):
                    continue
                info = (await client.post("/api/show", json={"model": m["name"]})).json()
                found.append({"name": m["name"], "size": m.get("size", 0),
                              "capabilities": info.get("capabilities") or []})
            return found
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(400, f"Could not reach Ollama at {url}. Is it running?")


def _same_model(a: str, b: str) -> bool:
    return a.removesuffix(":latest") == b.removesuffix(":latest")


async def _check_ollama(config: dict) -> None:
    if not config["ollama_model"]:
        raise HTTPException(400, "Choose an Ollama model.")
    installed = await _ollama_models(config["ollama_url"])
    model = next((m for m in installed if _same_model(m["name"], config["ollama_model"])), None)
    if model is None:
        raise HTTPException(400, f"{config['ollama_model']} is not installed in Ollama.")
    if "tools" not in model["capabilities"]:
        raise HTTPException(400, f"{config['ollama_model']} cannot use tools, which the assistant needs. "
                                 "Choose a model that can, such as qwen3.")
    if not any(_same_model(m["name"], config["ollama_embed_model"]) for m in installed):
        raise HTTPException(400, f"The search model {config['ollama_embed_model']} is not installed in Ollama yet.")


@router.post("/ollama/models")
async def list_ollama_models(body: OllamaAddress, _: dict = Depends(get_current_user)) -> dict:
    return {"models": await _ollama_models(body.url)}


@router.post("/ollama/pull")
async def pull_ollama_model(body: OllamaPull, _: dict = Depends(get_current_user)) -> StreamingResponse:
    """Relay Ollama's download progress, one JSON object per line."""
    async def progress():
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0)) as client:
                async with client.stream(
                    "POST", f"{body.url.rstrip('/')}/api/pull", json={"model": body.model},
                ) as resp:
                    async for chunk in resp.aiter_bytes():
                        yield chunk
        except httpx.HTTPError:
            yield b'{"error": "The download was interrupted. Start it again to continue."}\n'

    return StreamingResponse(progress(), media_type="application/x-ndjson")
