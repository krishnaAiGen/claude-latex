"""Tests for the approval-gated `generate_figure` tool.

The assertion that matters most is `test_resume_does_not_regenerate`. The
editor_agent node re-runs from its top on every interrupt resume, so a naive
implementation would call the image model again on Accept — charging the user a
second time AND saving a different picture than the one they approved on the
card. The `_rendered_images` cache is what prevents that; this pins it.

Run:
    pytest backend/tests/test_generate_figure.py
"""
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app.agent.tools.approval as approval  # noqa: E402
from app.services import image_gen  # noqa: E402

PNG_A = b"\x89PNG\r\n\x1a\nFIRST"
PNG_B = b"\x89PNG\r\n\x1a\nSECOND"


# autouse fixture, NOT setup_function: pytest skips setup_function for methods
# inside a class, so the class-based tests below would inherit whatever module-level
# state the previous test left — an earlier test's render count pushed a later one
# past the cap and failed it for the wrong reason.
@pytest.fixture(autouse=True)
def _run_state():
    approval._resolved_edits.clear()
    approval._paraphrased_udiffs.clear()
    approval._rendered_images.clear()
    approval._render_attempts.clear()
    approval.set_run_context("owner1", "projX", "main.tex")


class _FakeGen:
    """Hands back a DIFFERENT image each call, so a second render is detectable."""

    def __init__(self, images=(PNG_A, PNG_B)):
        self.calls = 0
        self._images = list(images)

    async def __call__(self, prompt, **kwargs):
        data = self._images[min(self.calls, len(self._images) - 1)]
        self.calls += 1
        return image_gen.GeneratedImage(
            data=data, mime="image/png", ext=".png",
            model="google/gemini-2.5-flash-image",
            usage={"prompt_tokens": 10, "completion_tokens": 1290},
        )


def _patches(gen, *, existing_files=(), writes=None):
    """Patch the tool's three outside-world dependencies."""
    async def _list_files(owner, project):
        return [{"path": p} for p in existing_files]

    async def _write(owner, project, path, data):
        if writes is not None:
            writes.append((path, data))
        return path

    return (
        mock.patch.object(image_gen, "generate", gen),
        mock.patch.object(approval.file_store, "alist_files", _list_files),
        mock.patch.object(approval.file_store, "awrite_file_bytes", _write),
        mock.patch.object(approval, "_bill_render", mock.AsyncMock()),
        mock.patch.object(approval, "get_session", lambda pid: None),
    )


async def _call(prompt="a diagram", path="figures/a.png", caption=""):
    return await approval.generate_figure.ainvoke(
        {"prompt": prompt, "path": path, "caption": caption}
    )


# ── Path normalization ────────────────────────────────────────────────────────

class TestNormalizePath:
    def test_adds_extension_and_directory(self):
        assert approval._normalize_figure_path("diagram") == "figures/diagram.png"

    def test_keeps_an_explicit_directory(self):
        assert approval._normalize_figure_path("assets/x.png") == "assets/x.png"

    def test_adds_png_when_suffix_is_not_an_image(self):
        assert approval._normalize_figure_path("figures/v1.2") == "figures/v1.2.png"

    def test_preserves_other_image_extensions(self):
        assert approval._normalize_figure_path("figures/a.webp") == "figures/a.webp"

    def test_strips_leading_slash(self):
        assert approval._normalize_figure_path("/figures/a.png") == "figures/a.png"

    def test_strips_traversal_segments(self):
        # Must be neutralised BEFORE the render — file_store only validates on write.
        assert approval._normalize_figure_path("../../etc/x.png") == "etc/x.png"
        assert approval._normalize_figure_path("figures/../a.png") == "figures/a.png"

    def test_backslashes_become_separators(self):
        assert approval._normalize_figure_path("figures\\a.png") == "figures/a.png"

    def test_empty_path_still_yields_something_valid(self):
        assert approval._normalize_figure_path("") == "figures/figure.png"


# ── The regeneration guard ────────────────────────────────────────────────────

async def test_accept_saves_the_previewed_bytes():
    gen = _FakeGen()
    writes = []
    ps = _patches(gen, writes=writes)
    for p in ps:
        p.start()
    try:
        with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}):
            out = await _call()
    finally:
        for p in ps:
            p.stop()

    assert gen.calls == 1
    assert writes == [("figures/a.png", PNG_A)]
    assert "accepted and saved" in out
    assert "figures/a.png" in out


async def test_resume_does_not_regenerate():
    """The node re-runs on resume; the image must NOT be rendered a second time.

    Simulates the real sequence: first pass suspends at interrupt(), the run is
    resumed, and the node re-executes the tool from the top with identical args.
    If the cache were missing, gen.calls would be 2 and the SAVED bytes would be
    PNG_B — a different picture than the one on the approved card.
    """
    gen = _FakeGen()
    writes = []
    ps = _patches(gen, writes=writes)
    for p in ps:
        p.start()
    try:
        # Pass 1: interrupt() raises, exactly as LangGraph does when suspending.
        with mock.patch.object(approval, "interrupt", side_effect=RuntimeError("suspend")):
            try:
                await _call()
            except RuntimeError:
                pass
        assert gen.calls == 1
        assert writes == []  # nothing saved while suspended

        # Pass 2: same args, node re-runs from the top, user accepts.
        with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}):
            await _call()
    finally:
        for p in ps:
            p.stop()

    assert gen.calls == 1, "the image was regenerated on resume — double charge + drift"
    assert writes == [("figures/a.png", PNG_A)], "saved bytes differ from the previewed ones"


async def test_second_call_after_resolution_does_not_regenerate_or_rewrite():
    """A later re-run of an already-decided edit must be inert, not a re-render."""
    gen = _FakeGen()
    writes = []
    ps = _patches(gen, writes=writes)
    for p in ps:
        p.start()
    try:
        with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}):
            await _call()
            out = await _call()  # same args → same edit_id, already resolved
    finally:
        for p in ps:
            p.stop()

    assert gen.calls == 1
    assert len(writes) == 1
    assert "already handled" in out


async def test_reject_saves_nothing():
    gen = _FakeGen()
    writes = []
    ps = _patches(gen, writes=writes)
    for p in ps:
        p.start()
    try:
        with mock.patch.object(approval, "interrupt", return_value={"decision": "reject"}):
            out = await _call()
    finally:
        for p in ps:
            p.stop()

    assert gen.calls == 1        # it had to exist to be judged
    assert writes == []          # ...but nothing was written
    assert "REJECTED" in out


# ── Refusals and guards ───────────────────────────────────────────────────────

async def test_existing_path_refused_before_spending_money():
    gen = _FakeGen()
    ps = _patches(gen, existing_files=("figures/a.png",))
    for p in ps:
        p.start()
    try:
        out = await _call()
    finally:
        for p in ps:
            p.stop()

    assert gen.calls == 0, "the overwrite guard must run BEFORE the render"
    assert "already exists" in out


async def test_generation_failure_is_reported_not_raised():
    async def _boom(prompt, **kwargs):
        raise image_gen.ImageGenUnavailable("out of credits")

    gen = _FakeGen()
    ps = _patches(gen)
    for p in ps:
        p.start()
    try:
        with mock.patch.object(image_gen, "generate", _boom):
            out = await _call()
    finally:
        for p in ps:
            p.stop()

    assert "out of credits" in out
    assert "Could not generate" in out


async def test_review_payload_carries_the_preview():
    gen = _FakeGen()
    captured = {}

    def _capture(review):
        captured.update(review)
        return {"decision": "reject"}

    ps = _patches(gen)
    for p in ps:
        p.start()
    try:
        with mock.patch.object(approval, "interrupt", _capture):
            await _call(caption="An overview")
    finally:
        for p in ps:
            p.stop()

    assert captured["tool"] == "generate_figure"
    assert captured["file_path"] == "figures/a.png"
    assert captured["caption"] == "An overview"
    assert captured["preview_image"].startswith("data:image/png;base64,")
    assert captured["is_new"] is True


def test_clear_resolved_drops_the_render_cache():
    """Otherwise an abandoned turn's bytes would live until the process restarts."""
    approval._rendered_images["projX"] = {"e1": {"data": PNG_A, "mime": "image/png"}}
    approval.clear_resolved("projX")
    assert "projX" not in approval._rendered_images


def test_generate_figure_is_registered_as_mutating():
    assert "generate_figure" in approval.MUTATING_TOOLS
    assert approval.generate_figure in approval.IMAGE_TOOLS
    # Must NOT be in the default toolset — it's plan-gated, bound separately.
    assert approval.generate_figure not in approval.FILE_TOOLS


class TestPerTurnRenderCap:
    """A turn may spend at most `image_gen_max_per_turn` renders.

    The one-mutating-call-per-turn invariant bounds how many EDITS land, not how
    many images are generated: a rejected figure re-proposed with a different
    prompt derives a different edit_id and renders again, at ~$0.04 each.
    """

    async def test_renders_stop_at_the_cap(self):
        gen = _FakeGen(images=[b"\x89PNG" + bytes([i]) for i in range(10)])
        ps = _patches(gen)
        for p in ps:
            p.start()
        try:
            with mock.patch.object(approval.settings, "image_gen_max_per_turn", 3), \
                 mock.patch.object(approval, "interrupt", return_value={"decision": "reject"}):
                outs = [await _call(prompt=f"figure {i}", path=f"figures/f{i}.png") for i in range(5)]
        finally:
            for p in ps:
                p.stop()

        assert gen.calls == 3, "spend must stop at the cap, not merely the output"
        assert "limit reached" in outs[3] and "limit reached" in outs[4]
        # Phrased as a stop instruction — a bare error invites a retry, which is
        # exactly what the cap exists to prevent.
        assert "Do not call" in outs[3]

    async def test_a_resume_does_not_consume_budget_twice(self):
        """The node re-runs on every interrupt resume; only a cache MISS spends."""
        gen = _FakeGen()
        ps = _patches(gen)
        for p in ps:
            p.start()
        try:
            with mock.patch.object(approval.settings, "image_gen_max_per_turn", 1):
                # Pass 1 suspends at interrupt().
                with mock.patch.object(approval, "interrupt", side_effect=RuntimeError("suspend")):
                    try:
                        await _call()
                    except RuntimeError:
                        pass
                # Pass 2: same args, node re-runs, user accepts.
                with mock.patch.object(approval, "interrupt", return_value={"decision": "accept"}):
                    out = await _call()
        finally:
            for p in ps:
                p.stop()

        assert gen.calls == 1
        assert "limit reached" not in out, "the resume burned the turn's only render"

    def test_clear_resolved_refills_the_budget(self):
        approval._render_attempts["projX"] = 5
        approval.clear_resolved("projX")
        assert "projX" not in approval._render_attempts
