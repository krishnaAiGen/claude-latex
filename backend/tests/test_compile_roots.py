"""Compiling the right document, with the right engine, and saying what broke."""
from __future__ import annotations

import os
import shutil

import pytest

from app.services import compiler


def write(root, **files):
    for name, text in files.items():
        path = os.path.join(root, name.replace("__", "/") + ".tex")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)


ROOT = "\\documentclass{article}\n\\begin{document}\n\\input{ch/a}\n\\end{document}\n"


def test_a_chapter_resolves_to_the_document_that_includes_it(tmp_path):
    base = os.path.realpath(tmp_path)
    write(base, main=ROOT, ch__a="hello")
    got = compiler.resolve_root_document(base, os.path.join(base, "ch/a.tex"))
    assert got == os.path.join(base, "main.tex")


def test_a_document_is_its_own_root(tmp_path):
    base = os.path.realpath(tmp_path)
    write(base, main=ROOT, ch__a="x", other=ROOT)
    assert compiler.resolve_root_document(base, os.path.join(base, "other.tex")) == os.path.join(base, "other.tex")


@pytest.mark.skipif(not shutil.which("latexmk"), reason="needs TeX")
async def test_an_undefined_command_is_reported_with_its_file_and_line(tmp_path):
    base = os.path.realpath(tmp_path)
    write(base, main=ROOT, ch__a="fine\n\\badcommand\n")
    _, log = await compiler._run_pdflatex(base, os.path.join(base, "main.tex"))
    errors, _ = compiler.parse_latex_log(compiler.final_pass(log))
    assert errors and errors[0].line == 2 and "badcommand" in errors[0].message


def test_saving_a_chapter_compile_never_writes_it_over_the_root(monkeypatch):
    from app.routers import compile as route

    wrote, uploaded = [], []
    monkeypatch.setattr(route, "s3_head_etag", lambda *a: "e")
    monkeypatch.setattr(route, "s3_write", lambda o, p, path, text: wrote.append((path, text)))
    monkeypatch.setattr(route, "s3_set_manifest_entry", lambda *a: None)
    monkeypatch.setattr(route, "s3_upload", lambda o, p, d, path: uploaded.append(path))
    route._bg_sync_to_s3("o", "p", "/tmp", "chapter text", "main.tex", "e", "ch/a.tex")
    assert wrote == [("ch/a.tex", "chapter text")] and uploaded == ["main.pdf"]


async def test_the_agent_sees_files_inside_folders(monkeypatch):
    from app.agent.tools import approval

    tree = [{"path": "main.tex", "type": "tex"},
            {"path": "ch", "type": "folder", "children": [{"path": "ch/a.tex", "type": "tex"}]}]

    async def listing(o, p):
        return tree

    async def read(o, p, path):
        return "needle here" if path == "ch/a.tex" else ""

    monkeypatch.setattr(approval.file_store, "alist_files", listing)
    monkeypatch.setattr(approval, "_read_current_text", read)
    approval.set_run_context("o", "nested", "main.tex")
    assert "ch/a.tex" in await approval.grep.ainvoke({"pattern": "needle"})
    approval.clear_resolved("nested")


async def test_read_pdf_opens_the_document_a_chapter_belongs_to(monkeypatch, tmp_path):
    from app.agent.tools import approval

    base = os.path.realpath(tmp_path)
    write(base, main=ROOT, ch__a="x")
    with open(os.path.join(base, "main.pdf"), "wb") as f:
        f.write(b"%PDF")
    monkeypatch.setattr(compiler, "get_cache_dir", lambda o, p: base)
    assert await approval._load_compiled_pdf("o", "p", "ch/a.tex") == b"%PDF"
