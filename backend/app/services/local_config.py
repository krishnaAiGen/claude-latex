"""The local edition's own settings: which model provider to use, and the keys.

Kept in one small JSON file on its own volume, not in the database, because two
processes read it: the backend, and the LLM gateway (app/local_gateway.py), which
has no database access. Standard library only, for the same reason.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

OPENROUTER, OLLAMA = "openrouter", "ollama"

DEFAULTS: dict = {
    "provider": "",  # "" until first-run setup is done
    "openrouter_api_key": "",
    # Only use OpenRouter endpoints that neither store nor train on prompts.
    "zero_retention": True,
    "ollama_url": os.environ.get("OLLAMA_DEFAULT_URL", "http://host.docker.internal:11434"),
    "ollama_model": "",
    "ollama_embed_model": "nomic-embed-text",
    # Ollama's own default is a few thousand tokens and it drops the overflow
    # silently. The agents' instructions and tools alone are larger than that.
    "ollama_context": 32768,
    # What code in a sandbox may reach: off, packages or all (app/local_gate.py).
    "sandbox_internet": "packages",
    # Optional search providers. Search works without them.
    "semantic_scholar_api_key": "",
    "openalex_api_key": "",
    "scholar_serp_api_key": "",
    "firecrawl_api_key": "",
}
SEARCH_KEYS = ("semantic_scholar_api_key", "openalex_api_key", "scholar_serp_api_key", "firecrawl_api_key")


def path() -> Path:
    return Path(os.environ.get("LOCAL_CONFIG_PATH", "/config/settings.json"))


def load() -> dict:
    try:
        saved = json.loads(path().read_text("utf-8"))
    except FileNotFoundError:
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}


def save(config: dict) -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent)  # created 0600: it holds keys
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({k: config[k] for k in DEFAULTS}, f, indent=2)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def publish_sandbox_internet(config: dict) -> None:
    """Tell the gate. It gets this one word, not the settings file with the keys."""
    if target := os.environ.get("SANDBOX_INTERNET_FILE"):
        Path(target).write_text(config["sandbox_internet"], "utf-8")


def is_configured(config: dict) -> bool:
    if config["provider"] == OPENROUTER:
        return bool(config["openrouter_api_key"])
    return config["provider"] == OLLAMA and bool(config["ollama_model"])


def embedding_id(config: dict) -> str:
    """Names the vectors, so ones made by another model are never compared with them."""
    if config["provider"] == OLLAMA:
        return f"ollama/{config['ollama_embed_model']}"
    return "openai/text-embedding-3-small"
