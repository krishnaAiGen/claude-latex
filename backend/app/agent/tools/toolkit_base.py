"""Shared plumbing for the editor's extended toolkit (toolkit_read / toolkit_write).

The core tools in `approval.py` own the hard parts — live-document reads, the
approval gate, applying to the CRDT. This only adds what the extra tools share:
per-run settings, per-turn budgets and caches, and a real on-disk copy of the
project for the programs that need one.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import os
import shutil
import tempfile
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass
from typing import TypeVar

from app.agent.tools import approval
from app.services import file_store

T = TypeVar("T")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".svg")
TEXT_EXTS = (".tex", ".bib", ".cls", ".sty", ".bst", ".csv", ".tsv", ".dat", ".txt", ".md", ".py", ".json")


@dataclass
class RunSettings:
    autonomous: bool = False
    can_images: bool = False
    cite_tools: tuple = ()


_settings_ctx: contextvars.ContextVar[RunSettings] = contextvars.ContextVar(
    "_toolkit_settings", default=RunSettings()
)

# Both per project, both dropped at the turn boundary by approval.clear_resolved.
_counts: dict[str, dict[str, int]] = {}
# edit_id -> the finished, expensive half of a proposal (a render, a script's
# output). A tool re-runs from its first line when the user answers its card, and
# must then return exactly what the card showed, without paying twice.
_prepared: dict[str, dict[str, object]] = {}
# The last picture shown, so "make the arrows thicker" revises it.
_last_figure: dict[str, bytes] = {}


# {(path, first line): (message block, picture or "")}. TeX for the user to paste.
_manual: dict[str, dict[tuple[str, int], tuple[str, str]]] = {}


def manual_fixes(project_id: str, first: int = 0) -> tuple[list[str], list[str]]:
    """(message blocks, pictures). A block shows picture N as ![..](preview:N), counting
    from `first`."""
    blocks, pictures = [], []
    for text, picture in _manual.get(project_id, {}).values():
        if picture:
            text += f"\n\n![How it looks once compiled](preview:{first + len(pictures)})"
            pictures.append(picture)
        blocks.append(text)
    return blocks, pictures


def set_run(settings: RunSettings) -> None:
    _settings_ctx.set(settings)


def run_settings() -> RunSettings:
    return _settings_ctx.get()


def clear(project_id: str | None) -> None:
    for store in (_counts, _prepared, _last_figure, _manual):
        store.pop(project_id or "", None)


def here() -> tuple[str, str, str]:
    """(owner id, project id, active .tex) for this run."""
    active = approval._active_file_ctx.get() or "main.tex"
    return (
        approval._owner_id_ctx.get(), approval._project_id_ctx.get(),
        active if active.lower().endswith(".tex") else "main.tex",
    )


def over_budget(project_id: str, name: str, cap: int) -> str:
    """Count one use. "" while within budget, else what to tell the model."""
    used = _counts.setdefault(project_id, {})
    if used.get(name, 0) >= cap:
        return (
            f"{name} limit reached for this turn ({cap}). Do not call it again: work "
            "with what you have, and say what is left to do."
        )
    used[name] = used.get(name, 0) + 1
    return ""


def prepared(project_id: str) -> dict[str, object]:
    return _prepared.setdefault(project_id, {})


def already_decided(project_id: str, edit_id: str) -> bool:
    return edit_id in (approval._resolved_edits.get(project_id) or set())


def clean_path(path: str) -> str:
    """Project-relative, with no way out of the project."""
    parts = (path or "").strip().replace("\\", "/").split("/")
    return "/".join(p for p in parts if p not in ("", ".", ".."))


def is_text(path: str) -> bool:
    return path.lower().endswith(TEXT_EXTS)


async def file_paths(owner_id: str, project_id: str) -> list[str]:
    return [f["path"] for f in await approval._project_files(owner_id, project_id)]


async def read_bytes(owner_id: str, project_id: str, path: str) -> bytes | None:
    """Current bytes: the live document for text, storage for everything else."""
    if is_text(path):
        text = await approval._read_current_text(owner_id, project_id, path)
        if text:
            return text.encode("utf-8")
    try:
        return await file_store.aread_file_bytes(owner_id, project_id, path)
    except Exception:
        return None


def _write_all(base: str, files: list[tuple[str, bytes]]) -> None:
    for rel, data in files:
        rel = clean_path(rel)
        if not rel:
            continue
        dest = os.path.join(base, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)


@contextlib.asynccontextmanager
async def working_copy(owner_id: str, project_id: str) -> AsyncIterator[str]:
    """The project on disk as it is RIGHT NOW, in a directory that is thrown away.

    Not the compile cache: that is shared with a compile that may be running, and
    it holds the last saved text rather than what is on screen.
    """
    base = os.path.realpath(tempfile.mkdtemp(prefix="editor-tool-"))
    try:
        stored = await file_store.aiter_project_files(owner_id, project_id)
        files = [(p, d) for p, d in stored if not p.endswith("/")]
        live = []
        for path, _ in files:
            if is_text(path):
                text = await approval._read_current_text(owner_id, project_id, path)
                if text:
                    live.append((path, text.encode("utf-8")))
        await asyncio.to_thread(_write_all, base, files + live)
        yield base
    finally:
        await asyncio.to_thread(shutil.rmtree, base, True)


def root_of(base: str, active: str) -> str:
    """Absolute path of the document to build in a working copy."""
    from app.services.compiler import _find_main_tex, resolve_root_document

    path = os.path.join(base, active)
    if not os.path.isfile(path):
        path = _find_main_tex(base)
    return resolve_root_document(base, path)


def picture_url(data: bytes, path: str, *, page: int = 1, max_px: int = 1600) -> str:
    """A PNG data: URL of any image, PDF page or SVG, scaled down to `max_px`."""
    import pymupdf

    kind = os.path.splitext(path)[1].lstrip(".").lower() or "png"
    doc = pymupdf.open(stream=data, filetype=kind)
    try:
        pg = doc[max(0, min(page - 1, doc.page_count - 1))]
        longest = max(pg.rect.width, pg.rect.height) or 1
        # Vector art is enlarged to be readable; a photo is never upscaled.
        zoom = max_px / longest if kind in ("pdf", "svg") else min(1.0, max_px / longest)
        png = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    finally:
        doc.close()
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def trim_margins(data: bytes, pad: int = 24) -> bytes:
    """Cut the empty border image models leave, so \\includegraphics does not reserve
    space for it. Returned unchanged when there is nothing clear to cut."""
    import pymupdf

    pix = pymupdf.Pixmap(data)
    if pix.alpha or pix.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(pix, 0) if pix.alpha else pix)
    raw, stride, w, h = pix.samples, pix.stride, pix.width, pix.height
    # A pixel channel under 200 is ink; near-white is JPEG noise.
    ink = bytes(1 if v < 200 else 0 for v in range(256))
    mask = raw.translate(ink)
    rows = [y for y in range(h) if 1 in mask[y * stride:y * stride + w * 3]]
    if not rows:
        return data
    body = [mask[y * stride:y * stride + w * 3] for y in rows]
    left = min(i for r in body if (i := r.find(1)) >= 0) // 3
    right = max(r.rfind(1) for r in body) // 3
    box = pymupdf.IRect(max(0, left - pad), max(0, rows[0] - pad), min(w, right + pad + 1), min(h, rows[-1] + pad + 1))
    if box.width * box.height > 0.9 * w * h:
        return data
    out = pymupdf.Pixmap(pymupdf.csRGB, box)
    out.copy(pix, box)
    return out.tobytes("png")


async def keep_alive(work: Awaitable[T], every: float = 20) -> T:
    """Await slow work that emits no model events, telling the run it is alive.

    The transport ends a run after three silent minutes, which a cold sandbox can
    reach while doing exactly what it should.
    """
    from langchain_core.callbacks import adispatch_custom_event

    task = asyncio.ensure_future(work)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=every)
            if done:
                return task.result()
            # Outside a run (tests, scripts) there is nobody to tell.
            with contextlib.suppress(Exception):
                await adispatch_custom_event("tool_alive", {})
    finally:
        if not task.done():
            task.cancel()


def card(tool: str, edit_id: str, path: str, **extra) -> dict:
    """An approval card. Fields must also be listed in ws._REVIEW_FIELDS."""
    return {
        "kind": "edit_review", "tool": tool, "edit_id": edit_id, "file_path": path,
        "udiff": None, "diff": [], "original": "", "proposed": "", "is_new": False,
        "failed_hunks": None, **extra,
    }
