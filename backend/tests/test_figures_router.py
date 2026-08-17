"""Contract tests for the Figure Studio router.

Builds a minimal FastAPI app with just the figures router, overrides auth/db, and
monkeypatches the service + billing helpers so nothing hits the network or DB.
Asserts the HTTP contract: feature flag, quota (402), access (403), the happy
path shape, and that billing is recorded + the reservation is always released.

Run:
    pytest backend/tests/test_figures_router.py
"""
import base64
import os
import sys

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.routers import figures  # noqa: E402
from app.middleware.auth import get_current_user  # noqa: E402
from app.db import get_db  # noqa: E402
import app.services.usage_tracker as usage_tracker  # noqa: E402

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


class _Usage:
    prompt_tokens = 100
    completion_tokens = 1290


@pytest.fixture
def client(monkeypatch):
    """A TestClient over an app with only the figures router, fully stubbed."""
    calls = {"record_usage": [], "void_reservation": 0}

    app = FastAPI()
    app.include_router(figures.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "plan": "pro"}

    async def _fake_db():
        yield None

    app.dependency_overrides[get_db] = _fake_db

    # Feature flag on by default; individual tests can flip it back off.
    monkeypatch.setattr(figures.settings, "figures_enabled", True)

    # Access + billing stubs.
    async def _owner(db, project_id, user_id):
        return "owner-1"

    monkeypatch.setattr(figures, "_get_owner_id", _owner)

    async def _check_quota(user_id, project_id=None):
        return True, 1000.0, None, "res-1", "owner-1"

    async def _record_usage(user_id, project_id, category, source, model, in_tok, out_tok, billed_user_id=None):
        calls["record_usage"].append(source)
        return 1.0

    async def _void(reservation_id):
        calls["void_reservation"] += 1

    monkeypatch.setattr(usage_tracker, "check_quota", _check_quota)
    monkeypatch.setattr(usage_tracker, "record_usage", _record_usage)
    monkeypatch.setattr(usage_tracker, "void_reservation", _void)

    # Service stubs (called via the figure_gen module attributes in the router).
    async def _plan(context_text, style, user_notes="", model=None, client=None):
        return "planned prompt", _Usage()

    async def _gen(prompt, prev_image_base64=None, instruction=None, model=None, client=None):
        return _PNG, _Usage()

    monkeypatch.setattr(figures.figure_gen, "plan_figure_prompt", _plan)
    monkeypatch.setattr(figures.figure_gen, "generate_figure_image", _gen)

    tc = TestClient(app)
    tc.calls = calls
    tc.monkeypatch = monkeypatch
    return tc


def test_happy_path_selection_bills_plan_and_image(client):
    r = client.post(
        "/api/projects/p1/figures/generate",
        json={"scope": "selection", "selection_text": "encoder then decoder", "style": "pipeline"},
    )
    assert r.status_code == 200
    data = r.json()
    assert set(data) == {"figure_id", "image_base64", "prompt_used"}
    assert base64.b64decode(data["image_base64"]) == _PNG
    # Both stages billed, reservation released.
    assert client.calls["record_usage"] == ["figure_plan", "figure_gen"]
    assert client.calls["void_reservation"] == 1


def test_freeform_skips_planner_bills_image_only(client):
    r = client.post(
        "/api/projects/p1/figures/generate",
        json={"scope": "freeform", "prompt": "a 3-stage ML pipeline", "style": "pipeline"},
    )
    assert r.status_code == 200
    assert client.calls["record_usage"] == ["figure_gen"]
    assert client.calls["void_reservation"] == 1


def test_feature_flag_off_returns_404(client):
    client.monkeypatch.setattr(figures.settings, "figures_enabled", False)
    r = client.post(
        "/api/projects/p1/figures/generate",
        json={"scope": "freeform", "prompt": "x"},
    )
    assert r.status_code == 404


def test_out_of_credits_returns_402(client):
    async def _deny(user_id, project_id=None):
        return False, 0.0, "no_coupon", "res-1", "owner-1"

    client.monkeypatch.setattr(usage_tracker, "check_quota", _deny)
    r = client.post(
        "/api/projects/p1/figures/generate",
        json={"scope": "freeform", "prompt": "x"},
    )
    assert r.status_code == 402
    assert r.json()["detail"]["code"] == "out_of_credits"


def test_access_denied_returns_403(client):
    async def _deny_owner(db, project_id, user_id):
        raise HTTPException(status_code=403, detail="Access denied")

    client.monkeypatch.setattr(figures, "_get_owner_id", _deny_owner)
    r = client.post(
        "/api/projects/p1/figures/generate",
        json={"scope": "freeform", "prompt": "x"},
    )
    assert r.status_code == 403


# ── Context assembly (the whole-paper "unrelated diagram" fix) ────────────────

_DOC = (
    "\\documentclass{article}\n"
    "\\usepackage{amsmath}\n\\usepackage{graphicx}\n\\usepackage{hyperref}\n"
    "\\title{FooNet}\n"
    "\\begin{document}\n\\maketitle\n"
    "\\section{Introduction}\nWe introduce FooNet.\n"
    "\\section{Method}\n"
    "FooNet has an Encoder module and a Decoder module linked by an Attention bridge.\n"
    "\\section{Experiments}\nResults on CIFAR.\n"
    "\\end{document}\n"
)


def test_denumber_strips_gutter_and_omitted_markers():
    numbered = "  12 | \\section{Method}\n  ... (lines omitted) ...\n  13 | body text"
    out = figures._denumber(numbered)
    assert "|" not in out
    assert "lines omitted" not in out
    assert "\\section{Method}" in out
    assert "body text" in out


def test_document_body_drops_preamble_and_tail():
    body = figures._document_body(_DOC)
    assert "\\documentclass" not in body
    assert "\\usepackage" not in body
    assert "FooNet has an Encoder module" in body


async def test_assemble_context_paper_uses_method_not_preamble(monkeypatch):
    async def _doc(owner_id, project_id):
        return _DOC, "main.tex", ""

    monkeypatch.setattr(figures.document_store, "aread_primary_document", _doc)
    body = figures.FigureGenerateRequest(scope="paper", style="architecture")
    ctx = await figures._assemble_context(None, "owner-1", "p1", body)

    # The paper's real components survive; the preamble boilerplate does not.
    assert "Encoder module" in ctx and "Decoder module" in ctx
    assert "\\documentclass" not in ctx
    assert "\\usepackage" not in ctx
    # No leftover line-number gutter.
    assert "|" not in ctx.split("Encoder")[0][-6:]


async def test_assemble_context_falls_back_to_body_when_no_section_match(monkeypatch):
    # A doc whose sections don't match the target list → extract_sections returns
    # the full numbered doc (with preamble); _assemble_context must strip it.
    doc = (
        "\\documentclass{article}\n\\usepackage{tikz}\n\\usepackage{amsmath}\n\\usepackage{xcolor}\n"
        "\\begin{document}\n"
        "\\section{Background}\nOur BarNet couples a Sampler with a Refiner.\n"
        "\\section{Discussion}\nFuture work.\n"
        "\\end{document}\n"
    )

    async def _doc(owner_id, project_id):
        return doc, "main.tex", ""

    monkeypatch.setattr(figures.document_store, "aread_primary_document", _doc)
    body = figures.FigureGenerateRequest(scope="paper", style="architecture")
    ctx = await figures._assemble_context(None, "owner-1", "p1", body)
    assert "BarNet couples a Sampler with a Refiner" in ctx
    assert "\\documentclass" not in ctx


def test_generation_failure_returns_502_and_releases_reservation(client):
    async def _boom(prompt, prev_image_base64=None, instruction=None, model=None, client=None):
        raise figures.FigureGenError("no image")

    client.monkeypatch.setattr(figures.figure_gen, "generate_figure_image", _boom)
    r = client.post(
        "/api/projects/p1/figures/generate",
        json={"scope": "freeform", "prompt": "x"},
    )
    assert r.status_code == 502
    # Reservation must still be released on failure.
    assert client.calls["void_reservation"] == 1
