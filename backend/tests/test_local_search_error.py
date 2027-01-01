"""A refused paper search must not look like "no papers found" in the local edition."""
import asyncio

import httpx
import pytest

from app.services import paper_search


@pytest.fixture(autouse=True)
def refused(monkeypatch):
    async def at_once(*args, **kwargs):
        return None
    monkeypatch.setattr(paper_search, "_ss_throttle", at_once)
    monkeypatch.setattr(paper_search, "_ss_cooldown", at_once)
    real = httpx.AsyncClient
    monkeypatch.setattr(paper_search.httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(lambda request: httpx.Response(429))))


def test_local_says_why(monkeypatch):
    monkeypatch.setattr(paper_search.settings, "local_mode", True)
    with pytest.raises(paper_search.SearchUnavailable, match="API key"):
        asyncio.run(paper_search._ss_get("https://x.example", {}, {}))


def test_hosted_is_unchanged(monkeypatch):
    monkeypatch.setattr(paper_search.settings, "local_mode", False)
    assert asyncio.run(paper_search._ss_get("https://x.example", {}, {})) == {}
