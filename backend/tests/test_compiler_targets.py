"""Compile target resolution + pass/output correctness (Bug 1 regressions).

Covers:
- _resolve_compile_target precedence and traversal safety
- the second "Rerun" pass reusing the pass-1 target (used to re-resolve and
  compile main.tex instead of the requested file)
- subdir targets getting their PDF at the project-relative path GET /pdf serves
- empty client content never blanking the on-disk target
"""

import os

import pytest

from app.services import compiler
from app.services.compiler import (
    _find_main_tex,
    _resolve_compile_target,
    compile_latex,
)
from tests.conftest import OWNER, PROJECT, project_key


def _write(base, rel, content):
    path = os.path.join(base, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)
    return path


class TestFindMainTex:
    def test_main_tex_wins(self, tmp_path):
        _write(tmp_path, "main.tex", "x")
        _write(tmp_path, "big.tex", "\\begin{document}" + "y" * 500)
        assert _find_main_tex(str(tmp_path)) == os.path.join(str(tmp_path), "main.tex")

    def test_largest_begin_document_next(self, tmp_path):
        _write(tmp_path, "small.tex", "\\begin{document}s")
        _write(tmp_path, "big.tex", "\\begin{document}" + "y" * 500)
        assert _find_main_tex(str(tmp_path)).endswith("big.tex")

    def test_first_tex_fallback(self, tmp_path):
        _write(tmp_path, "only.tex", "no document env")
        assert _find_main_tex(str(tmp_path)).endswith("only.tex")

    def test_empty_dir_returns_nonexistent_main(self, tmp_path):
        assert _find_main_tex(str(tmp_path)) == os.path.join(str(tmp_path), "main.tex")


class TestResolveCompileTarget:
    def test_subdir_target(self, tmp_path):
        _write(tmp_path, "chapters/intro.tex", "x")
        got = _resolve_compile_target(str(tmp_path), "chapters/intro.tex")
        assert got == os.path.join(str(tmp_path), "chapters", "intro.tex")

    def test_traversal_falls_back(self, tmp_path):
        _write(tmp_path, "main.tex", "x")
        got = _resolve_compile_target(str(tmp_path), "../../etc/evil.tex")
        assert got == os.path.join(str(tmp_path), "main.tex")

    def test_non_tex_falls_back(self, tmp_path):
        _write(tmp_path, "main.tex", "x")
        got = _resolve_compile_target(str(tmp_path), "figure.png")
        assert got == os.path.join(str(tmp_path), "main.tex")


@pytest.fixture
def fake_pdflatex(monkeypatch):
    """Replace _run_pdflatex with a recorder that 'produces' the PDF where the
    real one does — NEXT TO THE SOURCE, since latexmk runs in the target's own
    directory — and can emit a Rerun log on the first call."""
    calls = []
    state = {"logs": ["ok"], "flat": False}

    async def _fake(work_dir, tex_file=None):
        calls.append(tex_file)
        if tex_file:
            stem = os.path.splitext(tex_file)[0]
            # `flat` reproduces the OLD layout, for the back-compat test below.
            if state["flat"]:
                stem = os.path.join(work_dir, os.path.basename(stem))
            with open(stem + ".pdf", "wb") as f:
                f.write(b"%PDF-fake")
        log = state["logs"].pop(0) if state["logs"] else "ok"
        return 0, log

    monkeypatch.setattr(compiler, "_run_pdflatex", _fake)
    return {"calls": calls, "state": state}


class TestCompileLatex:
    async def test_second_pass_reuses_pass1_target(self, seeded_project, fake_pdflatex):
        seeded_project["s3"].seed(project_key("chapter1.tex"), "\\begin{document}ch1")
        fake_pdflatex["state"]["logs"] = ["Rerun to get cross-references right", "ok"]

        result = await compile_latex(OWNER, PROJECT, None, file_path="chapter1.tex")

        assert result.success
        assert len(fake_pdflatex["calls"]) == 2
        # Both passes must target chapter1.tex — the second used to be None,
        # re-resolving to main.tex.
        assert all(c and c.endswith("chapter1.tex") for c in fake_pdflatex["calls"])

    async def test_subdir_compile_places_pdf_at_relpath(self, seeded_project, fake_pdflatex):
        seeded_project["s3"].seed(project_key("chapters/intro.tex"), "\\begin{document}i")

        result = await compile_latex(OWNER, PROJECT, None, file_path="chapters/intro.tex")

        assert result.success
        assert result.tex_rel_path == os.path.join("chapters", "intro.tex").replace(os.sep, "/") or \
            result.tex_rel_path == os.path.join("chapters", "intro.tex")
        # The PDF must exist where GET /pdf looks for it.
        cache = os.path.join(str(seeded_project["storage"]), "cache", OWNER, PROJECT)
        assert os.path.exists(os.path.join(cache, "chapters", "intro.pdf"))

    async def test_empty_content_does_not_blank_target(self, seeded_project, fake_pdflatex):
        result = await compile_latex(OWNER, PROJECT, "", file_path="main.tex")

        assert result.success
        cache = os.path.join(str(seeded_project["storage"]), "cache", OWNER, PROJECT)
        with open(os.path.join(cache, "main.tex")) as f:
            assert "hello" in f.read()

    async def test_result_carries_etag_before(self, seeded_project, fake_pdflatex):
        result = await compile_latex(OWNER, PROJECT, None, file_path="main.tex")
        assert result.s3_etag_before == seeded_project["s3"].etag(project_key("main.tex"))

    async def test_missing_target_reports_no_tex(self, fake_s3, tmp_storage, fake_pdflatex):
        result = await compile_latex(OWNER, PROJECT, None)
        assert not result.success
        assert any("No .tex file" in e.message for e in result.errors)

    async def test_legacy_flat_output_is_still_picked_up(self, seeded_project, fake_pdflatex):
        """A compile that produced the OLD flat layout must still be served."""
        seeded_project["s3"].seed(project_key("chapters/intro.tex"), "\\begin{document}i")
        fake_pdflatex["state"]["flat"] = True

        result = await compile_latex(OWNER, PROJECT, None, file_path="chapters/intro.tex")

        assert result.success
        cache = os.path.join(str(seeded_project["storage"]), "cache", OWNER, PROJECT)
        assert os.path.exists(os.path.join(cache, "chapters", "intro.pdf"))


class TestHardCompile:
    """`clean=True` exists for the failure that recompiling cannot fix: the
    staleness lives in the cache, not the source. Wiping the directory (manifest
    included) is what forces the next sync to be a full download rather than a
    diff against bookkeeping that may itself be the thing that is wrong.
    """

    async def test_clean_discards_stale_cache_artifacts(self, seeded_project, fake_pdflatex):
        cache = os.path.join(str(seeded_project["storage"]), "cache", OWNER, PROJECT)
        await compile_latex(OWNER, PROJECT, None, file_path="main.tex")
        # Junk that a wedged incremental build would keep believing in.
        _write(cache, "main.fdb_latexmk", "stale bookkeeping")
        _write(cache, "main.bbl", "stale bibliography")
        _write(cache, "ghost.tex", "a file no longer in S3")

        await compile_latex(OWNER, PROJECT, None, file_path="main.tex", clean=True)

        assert not os.path.exists(os.path.join(cache, "main.fdb_latexmk"))
        assert not os.path.exists(os.path.join(cache, "main.bbl"))
        assert not os.path.exists(os.path.join(cache, "ghost.tex"))
        # ...and the real project came back from S3.
        assert os.path.exists(os.path.join(cache, "main.tex"))

    async def test_clean_still_produces_the_pdf(self, seeded_project, fake_pdflatex):
        result = await compile_latex(OWNER, PROJECT, None, file_path="main.tex", clean=True)
        assert result.success
        assert result.tex_rel_path == "main.tex"

    async def test_the_default_keeps_the_cache(self, seeded_project, fake_pdflatex):
        """The incremental path must stay incremental — a hard compile on every
        build would mean a full S3 download every time."""
        cache = os.path.join(str(seeded_project["storage"]), "cache", OWNER, PROJECT)
        await compile_latex(OWNER, PROJECT, None, file_path="main.tex")
        _write(cache, "main.fdb_latexmk", "bookkeeping")

        await compile_latex(OWNER, PROJECT, None, file_path="main.tex")

        assert os.path.exists(os.path.join(cache, "main.fdb_latexmk"))


class TestRunDirectory:
    """The .tex's own directory is the resolution base for \\bibliography,
    \\includegraphics and \\input — compiling a subfolder document from the
    project root reported every citation undefined and every figure missing,
    with the files sitting right next to the .tex.
    """

    @pytest.fixture
    def spawned(self, monkeypatch):
        captured = {}

        class _Proc:
            returncode = 0

            async def communicate(self):
                return b"ok", b""

        async def _fake_exec(*argv, **kwargs):
            captured["argv"] = argv
            captured["cwd"] = kwargs.get("cwd")
            captured["env"] = kwargs.get("env")
            return _Proc()

        monkeypatch.setattr(compiler.asyncio, "create_subprocess_exec", _fake_exec)
        monkeypatch.setattr(compiler.shutil, "which", lambda name: f"/usr/bin/{name}")
        return captured

    async def test_runs_in_the_tex_files_own_directory(self, spawned, tmp_path):
        tex = _write(tmp_path, "ICC v2/paper.tex", "\\begin{document}x")

        await compiler._run_pdflatex(str(tmp_path), tex)

        assert spawned["cwd"] == os.path.join(str(tmp_path), "ICC v2")
        assert f"-outdir={os.path.join(str(tmp_path), 'ICC v2')}" in spawned["argv"]
        # The target is passed as a bare basename, resolved against that cwd.
        assert spawned["argv"][-1] == "paper.tex"

    async def test_project_root_stays_on_the_search_path(self, spawned, tmp_path):
        """A subdir document referencing a shared root-level figures/ or .bib
        resolved under the old root-cwd behaviour and must keep working."""
        tex = _write(tmp_path, "ICC v2/paper.tex", "\\begin{document}x")

        await compiler._run_pdflatex(str(tmp_path), tex)

        env = spawned["env"]
        for var in ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS"):
            assert str(tmp_path) in env[var], var
            # Trailing separator = "and the built-in defaults here". Without it
            # the run loses every system .sty/.bst.
            assert env[var].endswith(os.pathsep), var

    async def test_root_level_target_is_unchanged(self, spawned, tmp_path):
        """No subdirectory: nothing is added to TeX's search path."""
        tex = _write(tmp_path, "main.tex", "\\begin{document}x")

        await compiler._run_pdflatex(str(tmp_path), tex)

        assert spawned["cwd"] == str(tmp_path)
        for var in ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS"):
            assert spawned["env"].get(var) == os.environ.get(var), var
        # Unwrapped log lines, so paths and messages can be parsed.
        assert spawned["env"]["max_print_line"] == "1000"


class TestTimeoutKillsProcessTree:
    """latexmk spawns pdflatex as a child. Killing only latexmk on timeout left a
    looping pdflatex orphaned at 100% CPU for 63 days in prod. The timeout must
    take down the whole process group."""

    async def test_timeout_kills_grandchild(self, monkeypatch, tmp_path):
        pid_file = tmp_path / "child.pid"
        fake_latexmk = tmp_path / "latexmk"
        # Stand-in latexmk: start a never-ending child (the "pdflatex"), record
        # its pid, then block on it.
        fake_latexmk.write_text(
            "#!/bin/sh\n"
            f"sleep 1000 &\necho $! > '{pid_file}'\nwait\n"
        )
        fake_latexmk.chmod(0o755)
        tex = _write(tmp_path, "main.tex", "\\begin{document}x")

        monkeypatch.setattr(
            compiler.shutil, "which",
            lambda name: str(fake_latexmk) if name == "latexmk" else None,
        )
        monkeypatch.setattr(compiler.settings, "compile_timeout_seconds", 1)

        returncode, log = await compiler._run_pdflatex(str(tmp_path), tex)

        assert returncode == -1
        assert log == "Compilation timed out"
        child_pid = int(pid_file.read_text())
        with pytest.raises(ProcessLookupError):
            os.kill(child_pid, 0)
