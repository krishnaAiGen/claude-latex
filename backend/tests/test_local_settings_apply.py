"""Saving Settings has to reach code mode, the sandbox gate and dictation."""
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.auth import get_current_user
from app.routers import local
from app.services import local_config


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_INTERNET_FILE", str(tmp_path / "internet"))
    for name in ("code_allowed_models", "code_model", *local_config.SEARCH_KEYS):
        monkeypatch.setattr(local.settings, name, getattr(local.settings, name))
    return {**local_config.DEFAULTS, "ollama_model": "qwen3:4b"}


def test_code_mode_follows_the_provider_and_back(config):
    hosted = list(local.settings.code_allowed_models)
    local.apply_config({**config, "provider": "ollama"})
    assert local.settings.code_allowed_models == ["qwen3:4b"]
    assert local.settings.code_model == "sagittra/qwen3:4b"
    local.apply_config({**config, "provider": "openrouter"})
    assert list(local.settings.code_allowed_models) == hosted


def test_the_gate_is_told_one_word_and_no_keys(config, tmp_path):
    local.apply_config({**config, "sandbox_internet": "off", "openrouter_api_key": "sk-or-secret"})
    assert (tmp_path / "internet").read_text() == "off"


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(local.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: {"id": "u"}
    return TestClient(app)


def _voice(monkeypatch, answer):
    real = httpx.AsyncClient
    monkeypatch.setattr(local.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer)))


def test_dictation_passes_the_sound_and_language_on(client, monkeypatch):
    seen = []

    def answer(request):
        seen.append((request.url.path, request.url.params.get("language"), request.content))
        return httpx.Response(200, json={"text": "hello", "language": "en"})
    _voice(monkeypatch, answer)
    assert client.post("/api/local/transcribe?language=en", content=b"\0\1").json()["text"] == "hello"
    assert seen == [("/transcribe", "en", b"\0\1")]


def test_dictation_says_so_when_the_service_is_down(client, monkeypatch):
    def answer(request):
        raise httpx.ConnectError("no")
    _voice(monkeypatch, answer)
    assert client.post("/api/local/transcribe", content=b"\0\1").status_code == 503
    assert client.post("/api/local/transcribe", content=b"\0" * (local._MAX_RECORDING + 2)).status_code == 413
