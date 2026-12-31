import os
import shutil
import tempfile

import pytest

from app.agent.tools import approval
from tests.conftest import PROJECT
from tests.writing.harness import Project, paper

# On a Mac, two biber runs that share this folder break each other.
os.environ["PAR_GLOBAL_TMPDIR"] = tempfile.mkdtemp(prefix="biber-")

needs_tex = pytest.mark.skipif(not shutil.which("latexmk"), reason="needs TeX")


@pytest.fixture
def open_project(monkeypatch, tmp_path):
    """open_project("biology"), or open_project({"main.tex": "..."}, active=..., opened=...)."""
    def make(files, **k) -> Project:
        p = Project(paper(files) if isinstance(files, str) else files, **k).install(monkeypatch, tmp_path)
        monkeypatch.setattr(approval, "interrupt", p.interrupt)
        monkeypatch.setattr("langgraph.types.interrupt", p.interrupt)
        approval.clear_resolved(PROJECT)
        return p

    yield make
    approval.clear_resolved(PROJECT)
