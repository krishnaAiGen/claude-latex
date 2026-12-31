"""Papers from 14 kinds of user: read them, edit them, build them."""
import difflib
import re

import pytest

from app.agent.nodes import editor_agent
from app.agent.nodes.analyze_latex import analyze_latex
from app.agent.tools import approval
from tests.conftest import OWNER, PROJECT
from tests.writing.conftest import needs_tex
from tests.writing.edits import E as EDITS
from tests.writing.harness import NAMES, paper

HEADING = re.compile(r"^\\(?:chapter|section|subsection)\*?(?:\[[^\]]*\])?\{(.*?)\}(?:\\label\{[^}]*\})?$", re.M)


def test_every_paper_has_edits():
    assert set(EDITS) == set(NAMES)


@needs_tex
@pytest.mark.parametrize("name", NAMES)
async def test_a_healthy_paper_raises_no_alarm(open_project, name):
    """A false alarm sends the AI off to "repair" a correct paper."""
    p = open_project(name)
    refs = await p.use(approval.check_references)
    built = await p.compile()
    state = {"user_id": OWNER, "project_id": PROJECT, "active_file_path": "main.tex",
             "applied_files": ["main.tex"], "response_message": "Done."}
    verdict = await editor_agent.autonomous_verify(state)
    assert "COMPILED OK" in built and "No undefined" in built, built
    assert refs.startswith("PASS"), refs
    assert "Verified" in (verdict.get("response_message") or ""), verdict


@pytest.mark.parametrize("name", NAMES)
async def test_every_section_can_be_opened_by_name(open_project, name):
    p = open_project(name)
    missed = []
    for path in [f for f in paper(name) if f.endswith(".tex")]:
        lines = p.text(path).split("\n")
        for m in HEADING.finditer(p.text(path)):
            n = p.text(path)[:m.start()].count("\n") + 1
            out = await p.use(approval.read_section, path=path, section_title=m.group(1))
            if f"{n}: {lines[n - 1]}" not in out:
                missed.append(f"{path}:{n} {m.group(1)}")
    assert not missed


async def test_the_exact_section_wins_and_slides_have_names(open_project):
    p = open_project({"main.tex": "\\section{Results and Discussion}\nA\n\\section{Results}\nB\n"})
    assert "4: B" in await p.use(approval.read_section, path="main.tex", section_title="results")
    p = open_project("slides")
    assert "90" in await p.use(approval.read_section, path="main.tex", section_title="Why the ocean?")


async def test_a_thesis_is_not_told_its_chapter_labels_are_broken():
    text = "\\input{ch1}\nSee \\ref{ch:one}."
    assert "BROKEN" not in (await analyze_latex({"latex_content": text}))["ref_health"]
    assert "BROKEN" in (await analyze_latex({"latex_content": "See \\ref{ch:one}."}))["ref_health"]


@needs_tex
@pytest.mark.parametrize("tool", ["edit_file", "apply_patch"])
@pytest.mark.parametrize("name", NAMES)
async def test_edits_land_exactly_and_the_paper_still_builds(open_project, name, tool):
    p = open_project(name)
    await p.read()
    expected = p.text()
    for old, new in EDITS[name]:
        assert expected.count(old) == 1, old
        before, expected = expected, expected.replace(old, new)
        if tool == "edit_file":
            out = await p.edit(old, new)
        else:
            diff = "".join(line if line.endswith("\n") else line + "\n" for line in difflib.unified_diff(
                before.splitlines(True), expected.splitlines(True), "main.tex", "main.tex"))
            out = await p.use(approval.apply_patch, path="main.tex", udiff=diff)
        assert out.startswith("Applied"), out
        p.assert_landed(expected)
    built = await p.compile()
    assert "COMPILED OK" in built and "No undefined" in built, built
