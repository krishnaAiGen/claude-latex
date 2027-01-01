"""Switching between OpenRouter and Ollama must not strand a code chat."""
import pytest
from fastapi import HTTPException

from app.routers import code


@pytest.fixture(autouse=True)
def on_ollama(monkeypatch):
    monkeypatch.setattr(code.settings, "code_model", "sagittra/qwen3:4b")
    monkeypatch.setattr(code.settings, "code_allowed_models", ["qwen3:4b"])


@pytest.mark.parametrize("asked", [None, "qwen3:4b", "deepseek/deepseek-v4-flash-0731"])
def test_a_model_from_before_the_switch_becomes_the_current_one(monkeypatch, asked):
    monkeypatch.setattr(code.settings, "local_mode", True)
    assert code._model_ref(asked) == {"providerID": "sagittra", "id": "qwen3:4b"}


def test_hosted_still_refuses_an_unknown_model(monkeypatch):
    monkeypatch.setattr(code.settings, "local_mode", False)
    with pytest.raises(HTTPException):
        code._model_ref("someone/else")
