"""The extended editor tools, run for real against an in-memory project.

Storage, the live document and paid model calls are faked. TeX, chktex, texcount,
latexdiff and the sandbox runner are not.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import zipfile

import pytest

from app.agent.tools import approval, toolkit
from app.agent.tools import toolkit_base as base
from app.agent.tools import toolkit_read as r
from app.agent.tools import toolkit_write as w
from app.services import bib_verify, editor_sandbox, figure_brief

needs_tex = pytest.mark.skipif(not shutil.which("latexmk"), reason="needs TeX")

MAIN = r"""\documentclass{article}
\usepackage{graphicx}
\title{Sparse Routing}
\author{Ada Example}
\begin{document}
\maketitle
\begin{abstract}
We route tokens through a gating network.
\end{abstract}
\section{Method}\label{sec:method}
The gating network selects two experts. See \cite{shazeer2017}.
\input{chapters/results}
\end{document}
"""
CHAPTER = "\\section{Results}\nAs in \\ref{sec:method}, method works.\n"


class Suspended(Exception):
    pass


class Project:
    """An in-memory project plus the user's queued answers to approval cards."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.answers: list[dict] = []
        self.cards: list[dict] = []

    def text(self, path: str) -> str:
        return self.files[path].decode()

    def interrupt(self, card: dict):
        self.cards.append(card)
        if not self.answers:
            raise Suspended
        return self.answers.pop(0)


@pytest.fixture
def project(monkeypatch):
    p = Project()
    p.files = {"main.tex": MAIN.encode(), "chapters/results.tex": CHAPTER.encode()}

    async def listing(o, i):
        return [{"path": k} for k in p.files]

    async def read(o, i, path):
        return p.files[path].decode("utf-8", "replace") if path in p.files else ""

    async def raw(o, i, path):
        return p.files[path]

    async def everything(o, i):
        return list(p.files.items())

    async def replace(o, i, path, new, old):
        p.files[path] = new.encode()

    async def create(o, i, path, content):
        p.files[path] = content.encode()

    async def binary(o, i, path, data):
        p.files[path] = data

    async def move(o, i, old, new):
        for k in [k for k in p.files if k == old or k.startswith(old + "/")]:
            p.files[new + k[len(old):]] = p.files.pop(k)

    async def nothing(*a, **k):
        return ""

    monkeypatch.setattr(approval, "_project_files", listing)
    monkeypatch.setattr(approval, "_read_current_text", read)
    monkeypatch.setattr(approval, "_replace_file_live", replace)
    monkeypatch.setattr(approval, "_create_file_live", create)
    monkeypatch.setattr(approval, "_create_binary_file_live", binary)
    monkeypatch.setattr(approval, "_post_edit_diagnostics", nothing)
    monkeypatch.setattr(approval, "interrupt", p.interrupt)
    monkeypatch.setattr("langgraph.types.interrupt", p.interrupt)
    monkeypatch.setattr(w.file_store, "aread_file_bytes", raw)
    monkeypatch.setattr(w.file_store, "aiter_project_files", everything)
    monkeypatch.setattr(w.file_store, "awrite_file", create)
    monkeypatch.setattr(w.file_store, "arename_path", move)
    approval.set_run_context("owner", "proj", "main.tex", model="m")
    base.set_run(base.RunSettings(can_images=True))
    yield p
    approval.clear_resolved("proj")


ACCEPT = {"decision": "accept"}


# ── selection ─────────────────────────────────────────────────────────────────


def test_plan_mode_cannot_execute_anything_that_writes(monkeypatch):
    monkeypatch.setattr(editor_sandbox, "is_configured", lambda: True)
    names = {t.name for t in toolkit.select(plan_mode=True, autonomous=False, minimal=False)}
    assert not names & (toolkit.WRITE_NAMES | {"ask_user"})


def test_groups_and_core_cover_every_tool_once():
    grouped = [t for _, tools in toolkit.GROUPS.values() for t in tools]
    assert sorted([*grouped, *toolkit.CORE]) == sorted(toolkit._ALL)


@pytest.mark.parametrize("sandbox", [True, False])
def test_the_prompt_names_exactly_the_bound_tools(monkeypatch, sandbox):
    monkeypatch.setattr(editor_sandbox, "is_configured", lambda: sandbox)
    for plan, auto, minimal in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]:
        tools = toolkit.select(plan_mode=plan, autonomous=auto, minimal=minimal)
        text, bound = toolkit.note(tools), {t.name for t in tools}
        for name in toolkit._ALL:
            assert (name in text) == (name in bound), name


def test_a_group_appears_after_load_tools_or_a_hint():
    from langchain_core.messages import AIMessage

    tools = toolkit.select(plan_mode=False, autonomous=False, minimal=False)

    def shown(messages, ask):
        return {t.name for t in toolkit.visible(tools, messages, ask)}

    assert "lint_latex" not in shown([], "Tighten the introduction")
    assert "submission_check" in shown([], "Get this ready to submit")
    call = AIMessage(content="", tool_calls=[{"name": "load_tools", "args": {"groups": ["layout"]}, "id": "1"}])
    assert "lint_latex" in shown([call], "Tighten the introduction")


def test_every_card_field_reaches_the_browser():
    from app.routers.ws import _REVIEW_FIELDS

    sent = set(base.card("t", "e", "p", preview_image="", caption="", note="", files={}))
    assert sent - {"kind"} <= set(_REVIEW_FIELDS)


# ── files and symbols ─────────────────────────────────────────────────────────


async def test_renaming_a_chapter_updates_its_input(project):
    project.answers = [ACCEPT]
    out = await w.manage_files.ainvoke({"action": "rename", "path": "chapters/results.tex", "new_path": "chapters/eval.tex"})
    assert "chapters/eval.tex" in project.files and "chapters/results.tex" not in project.files
    assert r"\input{chapters/eval}" in project.text("main.tex"), out


async def test_moving_a_folder_updates_figures_found_through_graphicspath(project):
    project.files["main.tex"] = rb"\documentclass{article}\graphicspath{{img/}}" + b"\n\\includegraphics[width=1cm]{plot}\n"
    project.files["img/plot.png"] = b"x"
    project.answers = [ACCEPT]
    await w.manage_files.ainvoke({"action": "rename", "path": "img", "new_path": "figures"})
    assert r"{figures/plot}" in project.text("main.tex")
    assert "figures/plot.png" in project.files


async def test_rename_never_lands_on_an_existing_file(project):
    out = await w.manage_files.ainvoke({"action": "rename", "path": "chapters/results.tex", "new_path": "main.tex"})
    assert "already exists" in out and not project.cards


async def test_delete_is_refused_when_nobody_reviews_it(project):
    base.set_run(base.RunSettings(autonomous=True))
    out = await w.manage_files.ainvoke({"action": "delete", "path": "main.tex"})
    assert "not deleted in autonomous" in out and "main.tex" in project.files


async def test_delete_always_asks_and_says_who_uses_the_file(project):
    with pytest.raises(Suspended):
        await w.manage_files.ainvoke({"action": "delete", "path": "chapters/results.tex"})
    assert project.cards[0]["always_ask"] and "main.tex" in project.cards[0]["note"]


async def test_rename_label_touches_the_symbol_and_not_the_word(project):
    project.answers = [ACCEPT]
    await w.rename_symbol.ainvoke({"kind": "label", "old": "sec:method", "new": "sec:approach"})
    assert r"\label{sec:approach}" in project.text("main.tex")
    assert project.text("chapters/results.tex") == CHAPTER.replace("sec:method", "sec:approach")
    assert set(project.cards[0]["files"]) == {"main.tex", "chapters/results.tex"}


async def test_rename_refuses_to_merge_two_symbols(project):
    project.files["main.tex"] += b"\\label{sec:other}"
    out = await w.rename_symbol.ainvoke({"kind": "label", "old": "sec:method", "new": "sec:other"})
    assert "already used" in out


def test_rename_citation_in_lists_options_and_bib():
    text = r"\citep[see][p.~2]{a, old,b} \nocite{old} \cite{older} old"
    assert w.rename_in(text, "citation", "old", "new", False) == r"\citep[see][p.~2]{a, new,b} \nocite{new} \cite{older} old"
    assert w.rename_in("@article{old,\n title={old}}", "citation", "old", "new", True) == "@article{new,\n title={old}}"
    assert w.rename_in(r"\foo \foobar \foo{x}", "macro", "foo", "baz", False) == r"\baz \foobar \baz{x}"


# ── the approval cycle ────────────────────────────────────────────────────────


async def test_a_question_returns_the_answer_even_when_the_node_replays(project):
    ask = {"question": "Which section?", "options": ["Intro", "Method"]}
    with pytest.raises(Suspended):
        await r.ask_user.ainvoke(ask)
    assert project.cards[0]["always_ask"]
    project.answers = [{"decision": "accept", "feedback": "Method"}]
    assert "Method" in await r.ask_user.ainvoke(ask)
    assert "Method" in await r.ask_user.ainvoke(ask)
    assert len(project.cards) == 2


async def test_feedback_on_a_rejection_reaches_the_model(project):
    project.answers = [{"decision": "reject", "feedback": "call it sec:model"}]
    out = await w.rename_symbol.ainvoke({"kind": "label", "old": "sec:method", "new": "sec:x"})
    assert "call it sec:model" in out and "sec:method" in project.text("main.tex")


# ── tables ────────────────────────────────────────────────────────────────────


def test_table_values_are_copied_and_escaped():
    out = w.build_tabular([["A_1", "91.25", "-3"], ["B & C", "90.1", ""]], 1, {1: "max"}, ["Model", "Acc (%)", "Δ"])
    assert r"A\_1 & \textbf{91.2} & $-3$" in out
    assert r"B \& C & 90.1 & --" in out and r"Acc (\%)" in out and "{@{}lrr@{}}" in out


@needs_tex
async def test_create_table_compiles_and_shrinks_only_when_wide(project):
    project.files["d.csv"] = "Model,Acc\nOurs,91.2\nBase,88\n".encode()
    project.files["wide.csv"] = (",".join(f"A long column name {i}" for i in range(9)) + "\n" + ",".join("1" * 9) + "\n").encode()
    project.answers = [ACCEPT, ACCEPT]
    await w.create_table.ainvoke({"data_path": "d.csv", "path": "tables/a.tex", "caption": "Accuracy", "bold_max": ["Acc"]})
    await w.create_table.ainvoke({"data_path": "wide.csv", "path": "tables/b.tex", "caption": "Wide"})
    a = project.text("tables/a.tex")
    assert r"\textbf{91.2}" in a and r"\label{tab:a}" in a and "resizebox" not in a
    assert "resizebox" in project.text("tables/b.tex")
    assert project.cards[0]["preview_image"].startswith("data:image/png")


# ── the sandbox ───────────────────────────────────────────────────────────────


class LocalOrchestrator:
    """The real runner script, in a temp folder instead of a container."""

    def __init__(self, root) -> None:
        self.root = str(root)
        # Stand-ins, so the runner's "install what is missing" step has nothing to do.
        self.libs = os.path.join(self.root, "libs")
        for m in ("numpy", "matplotlib", "pandas", "scipy"):
            os.makedirs(os.path.join(self.libs, m))
            open(os.path.join(self.libs, m, "__init__.py"), "w").close()

    async def ensure_sandbox(self, *a, gateway=True, **k):
        assert gateway is False, "an editor run must not carry an LLM credential"

    async def exec(self, sid, command, cwd, timeout):
        done = subprocess.run([sys.executable, "runner.py"], cwd=os.path.join(self.root, cwd),
                              env={**os.environ, "PYTHONPATH": self.libs}, capture_output=True, text=True)
        return {"exit_code": done.returncode, "stdout": done.stdout, "stderr": done.stderr}

    async def call(self, sid, target, route, method, json_body=None, params=None):
        path = os.path.join(self.root, (json_body or params)["path"])
        body: dict = {}
        if route == "fs/write":
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(json_body["content"])
        elif route == "fs/read":
            with open(path) as f:
                body = {"content": f.read()}
        else:
            shutil.rmtree(path)

        class Reply:
            status_code = 200

            def json(self):
                return body

        return Reply()


@pytest.fixture
def sandbox(monkeypatch, tmp_path):
    local = LocalOrchestrator(tmp_path)
    monkeypatch.setattr(editor_sandbox, "orchestrator", local)
    return tmp_path


async def test_run_python_moves_binary_files_both_ways_and_cleans_up(sandbox):
    blob = bytes(range(256)) * 6000  # over one transfer block
    code = "d=open('in/a.bin','rb').read()\nopen('out/b.bin','wb').write(d[::-1])\nprint(len(d))"
    run = await editor_sandbox.run_python("o", "p", code, {"in/a.bin": blob}, ["out/b.bin"])
    assert run.exit_code == 0, run.stderr
    assert run.files == {"out/b.bin": blob[::-1]} and run.stdout.strip() == str(len(blob))
    assert os.listdir(sandbox / ".editor-runs") == []


async def test_run_python_stops_a_script_that_hangs(sandbox, monkeypatch):
    run = await editor_sandbox.run_python("o", "p", "import time; print('hi', flush=True); time.sleep(60)", {}, [], timeout=5)
    assert run.timed_out and "hi" in run.stdout


async def test_a_script_runs_once_and_saves_what_was_approved(project, sandbox):
    project.files["d.csv"] = b"1\n2\n"
    args = {"code": "import uuid\nn=open('d.csv').read()\nopen('out.csv','w').write(uuid.uuid4().hex)\nprint('rows',len(n.split()))",
            "inputs": ["d.csv"], "outputs": ["out.csv"]}
    with pytest.raises(Suspended):
        await w.run_python.ainvoke(args)
    shown = "".join(d["content"] for d in project.cards[0]["diff"])
    project.answers = [ACCEPT]
    out = await w.run_python.ainvoke(args)
    assert project.text("out.csv") == shown and "rows 2" in out
    assert project.text("scripts/out.py") == args["code"]


async def test_run_python_reports_failure_and_flags_scripts_without_data(project, sandbox):
    out = await w.run_python.ainvoke({"code": "raise ValueError('boom')"})
    assert "FAILED" in out and "boom" in out and not project.cards
    out = await w.run_python.ainvoke({"code": "open('main.tex','w').write('x')", "outputs": ["main.tex"]})
    assert "may not overwrite" in out
    with pytest.raises(Suspended):
        await w.run_python.ainvoke({"code": "open('x.csv','w').write('9')", "outputs": ["x.csv"]})
    assert "read no project file" in project.cards[0]["note"]


# ── figures ───────────────────────────────────────────────────────────────────


def brief_json(**over) -> str:
    import json

    return json.dumps({
        "renderer": "image", "message": "m", "render_prompt": "Draw a gate.", "caption": "Routing.",
        "components": [{"name": "Gate", "evidence": "We route tokens through a gating network"},
                       {"name": "Memory bank", "evidence": "a large external memory stores keys"}],
        "allowed_labels": ["Gate"], "checks": ["Is there a gate?"], **over})


def test_a_component_the_paper_never_mentions_is_flagged():
    brief = figure_brief.read_brief(brief_json(), MAIN, "show the routing")
    assert brief.unsupported == ["Memory bank"]


@pytest.fixture
def studio(monkeypatch):
    """Fake planner, renderer and checker."""
    from app.services import image_gen, side_calls

    class Studio:
        brief, verdicts, prompts = brief_json(), ['{"pass": true}'], []

    s = Studio()
    s.prompts = []
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20))
    pix.clear_with(255)
    png = pix.tobytes("png")

    async def ask(system, user, **k):
        s.asked = user
        return s.brief

    async def look(system, user, images, **k):
        return s.verdicts.pop(0)

    class Made:
        data, ext = png, ".png"

    async def generate(prompt, reference=None, **k):
        s.prompts.append((prompt, reference))
        return Made()

    async def free(gen):
        return None

    monkeypatch.setattr(figure_brief, "ask_model", ask)
    monkeypatch.setattr(figure_brief, "ask_vision", look)
    monkeypatch.setattr(image_gen, "generate", generate)
    monkeypatch.setattr(approval, "_bill_render", free)
    return s


async def test_figure_is_planned_from_the_paper_corrected_once_and_rendered_once_per_card(project, studio):
    studio.verdicts = ['{"pass": false, "problems": ["Gate is misspelt"]}', '{"pass": true}']
    args = {"request": "show the routing", "path": "figures/route.png"}
    with pytest.raises(Suspended):
        await w.create_scientific_image.ainvoke(args)
    assert "Sparse Routing" in studio.asked and "selects two experts" in studio.asked
    assert "Gate is misspelt" in studio.prompts[1][0] and studio.prompts[1][1].startswith("data:image/png")
    note = project.cards[0]["note"]
    assert "AI image model" in note and "Memory bank" in note
    project.answers = [ACCEPT]
    await w.create_scientific_image.ainvoke(args)
    assert len(studio.prompts) == 2 and "figures/route.png" in project.files


async def test_figure_tool_refuses_data_and_hands_structure_to_tikz(project, studio):
    studio.brief = brief_json(renderer="refuse", reason="This is a results plot.", render_prompt="")
    out = await w.create_scientific_image.ainvoke({"request": "accuracy plot", "path": "a.png"})
    assert "must not be drawn" in out
    studio.brief = brief_json(renderer="tikz", kind="pipeline")
    out = await w.create_scientific_image.ainvoke({"request": "pipeline", "path": "b.png"})
    assert "create_diagram" in out and "kind='pipeline'" in out
    assert not studio.prompts and not project.cards


def test_empty_margins_are_trimmed_and_the_drawing_is_kept():
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 400))
    pix.clear_with(255)
    pix.set_rect(pymupdf.IRect(100, 150, 300, 200), (10, 20, 200))
    out = pymupdf.Pixmap(base.trim_margins(pix.tobytes("png")))
    assert (out.width, out.height) == (248, 98)
    assert out.pixel(24, 24) == (10, 20, 200) and out.pixel(0, 0) == (255, 255, 255)


async def test_revising_edits_the_previous_picture(project, studio):
    studio.verdicts = ['{"pass": true}'] * 2
    project.answers = [{"decision": "reject", "feedback": "thicker"}, ACCEPT]
    await w.create_scientific_image.ainvoke({"request": "routing", "path": "a.png"})
    await w.create_scientific_image.ainvoke({"request": "thicker arrows", "path": "a.png", "revise_last": True})
    assert studio.prompts[1][0].startswith("Edit the attached figure") and studio.prompts[1][1]


# ── citations ─────────────────────────────────────────────────────────────────

BIB = r"""@string{x = "y"}
@inproceedings{real, title={{Attention} Is All You Need}, author={Vaswani, Ashish and Shazeer, Noam}, year={2017}}
@article{dup, title = "Attention is all you need", author = "A. Vaswani", year = 2017, doi={10.1/x}}
"""


def test_bib_parsing_and_duplicates():
    entries = bib_verify.parse_bib(BIB, "r.bib")
    assert [e.key for e in entries] == ["real", "dup"]
    assert entries[0].fields["title"] == "{Attention} Is All You Need" and entries[1].fields["year"] == "2017"
    assert [[e.key for e in g] for g in bib_verify.duplicates(entries)] == [["real", "dup"]]


async def test_verdicts_separate_wrong_missing_and_unanswered(monkeypatch):
    real = {"title": ["Attention Is All You Need"], "issued": {"date-parts": [[2017]]}, "author": [{"family": "Vaswani"}], "DOI": "10.1/x"}

    def entry(**f):
        return bib_verify.BibEntry("k", "article", {"title": "Attention is all you need", **f})

    replies: dict = {}

    async def get(client, url, **params):
        return replies["crossref" if "crossref" in url else "openalex"]

    monkeypatch.setattr(bib_verify, "_get", get)
    replies.update(crossref={"message": {"items": [real]}}, openalex={"results": []})
    assert (await bib_verify.verify_entry(entry(year="2017", author="Vaswani, A."), None)).status == "verified"
    wrong = await bib_verify.verify_entry(entry(year="2012", author="Smith, J."), None)
    assert wrong.status == "mismatch" and len(wrong.problems) == 2
    replies.update(crossref={"message": {"items": []}})
    assert (await bib_verify.verify_entry(entry(), None)).status == "not_found"
    replies.update(crossref=None, openalex=None)
    assert (await bib_verify.verify_entry(entry(), None)).status == "unchecked"


# ── whole-document tools, with real TeX ───────────────────────────────────────


@needs_tex
async def test_stats_and_lint(project):
    out = await r.document_stats.ainvoke({"word_limit": 5})
    assert "OVER by" in out and "Method" in out and "Results" in out
    project.files["main.tex"] = MAIN.replace("two experts.", 'two "experts" ...').encode()
    assert "main.tex:11:" in await r.lint_latex.ainvoke({"path": "main.tex"})


@needs_tex
async def test_latex_diff_marks_up_the_change(project):
    project.files["old.tex"] = MAIN.replace("two experts", "one expert").encode()
    project.answers = [ACCEPT]
    out = await w.latex_diff.ainvoke({"against": "old.tex"})
    assert project.files["revision/changes.pdf"].startswith(b"%PDF"), out


@needs_tex
async def test_submission_zip_holds_only_what_the_build_used(project):
    project.files["notes.tex"] = b"private"
    project.answers = [ACCEPT]
    out = await w.build_submission_zip.ainvoke({})
    names = zipfile.ZipFile(io.BytesIO(project.files["submission.zip"])).namelist()
    assert sorted(names) == ["chapters/results.tex", "main.tex"], out
    assert "notes.tex" in project.cards[0]["note"]


@needs_tex
async def test_switch_template_keeps_the_body_word_for_word(project, monkeypatch):
    async def convert(system, user, **k):
        return ("```latex\n\\documentclass[11pt]{article}\n\\usepackage{graphicx}\n\\title{Sparse Routing}\n"
                "\\begin{document}\n\\maketitle\n```")

    monkeypatch.setattr("app.services.side_calls.ask_model", convert)
    project.answers = [ACCEPT]
    out = await w.switch_template.ainvoke({"target": "article"})
    new = project.text("main.tex")
    assert new.startswith(r"\documentclass[11pt]"), out
    assert new.endswith(MAIN[MAIN.index(r"\section{Method}"):])


@needs_tex
async def test_latex_docs_reads_the_installed_package(monkeypatch):
    class Offline:
        def __init__(self, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return None
        async def get(self, *a):
            import httpx
            raise httpx.ConnectError("offline")

    monkeypatch.setattr(r.httpx, "AsyncClient", Offline)
    assert "\\toprule" in await r.latex_docs.ainvoke({"package": "booktabs"})
    assert "NOT installed" in await r.latex_docs.ainvoke({"package": "no-such-package-x"})


# ── inside a real agent loop ──────────────────────────────────────────────────


async def test_the_loop_shows_a_group_only_after_it_is_loaded(project):
    """LangGraph's own ReAct agent, with the model chosen per step as the node does."""
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.prebuilt import create_react_agent

    tools = toolkit.select(plan_mode=False, autonomous=False, minimal=False)
    offered: list[set[str]] = []

    def call(name, args, i):
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": i}])

    class Model(GenericFakeChatModel):
        def bind_tools(self, given, **k):
            offered.append({t.name for t in given})
            return self

    model = Model(messages=iter([call("load_tools", {"groups": ["layout"]}, "1"),
                                 call("document_stats", {}, "2"), AIMessage(content="done")]))
    agent = create_react_agent(lambda s, _rt: model.bind_tools(toolkit.visible(tools, s["messages"], "shorten it")), tools)
    out = await agent.ainvoke({"messages": [HumanMessage(content="go")]})
    assert "document_stats" not in offered[0] and "document_stats" in offered[1]
    assert "Body text" in out["messages"][-2].content or "Could not count" in out["messages"][-2].content


# ── tools that need a compiled PDF ────────────────────────────────────────────


@pytest.fixture
def compiled(project, monkeypatch, tmp_path):
    """compile_latex reads the in-memory project instead of S3."""
    from app.services import compiler

    def sync(owner, proj, folder, *a, **k):
        base._write_all(folder, list(project.files.items()))
        return {}

    monkeypatch.setattr(compiler, "sync_to_cache", sync)
    monkeypatch.setattr(compiler, "get_cache_dir", lambda o, p: str(tmp_path))
    return project


@needs_tex
async def test_submission_check_reports_what_blocks_a_submission(compiled):
    compiled.files["main.tex"] = MAIN.replace("two experts.", "two experts. TODO: explain").encode()
    out = await r.submission_check.ainvoke({"double_blind": True})
    assert out.startswith("NOT READY")
    assert "shazeer2017" in out                       # cited, no entry
    assert "\\author is filled in: Ada Example" in out
    assert "main.tex:11: leftover" in out


@needs_tex
async def test_locate_in_pdf_works_in_both_directions(compiled):
    from app.services import compiler

    assert "no compiled PDF" in await r.locate_in_pdf.ainvoke({"text": "gating"})
    await compiler.compile_latex("owner", "proj", file_path="main.tex")
    assert "main.tex:11" in await r.locate_in_pdf.ainvoke({"text": "selects two experts"})
    assert "chapters/results.tex:2" in await r.locate_in_pdf.ainvoke({"text": "method works"})
    assert "page 1" in await r.locate_in_pdf.ainvoke({"path": "chapters/results.tex", "line": 2})


async def test_review_ranks_findings_and_survives_a_failed_reviewer(project, monkeypatch):
    from app.review.agents import clarity, novelty, rigor, soundness
    from app.review.schemas import AtomicFinding as Finding
    from app.services import paper_search

    project.files["main.tex"] = MAIN.replace("selects two experts.", "selects two experts. " * 90).encode()

    async def search(*a, **k):
        return [{"title": "Switch Transformers", "year": 2021, "abstract": "Long abstract."}]

    def finding(severity):
        return Finding(id="F1", section="Method", severity=severity, agent="Rigor", title=f"{severity} issue", body="b", fix="f", confidence=0.7)

    def agent(severity):
        async def run(latex, marks, mode, tracker=None, context="", **k):
            assert "FILE chapters/results.tex" in latex and marks[0].title == "Switch Transformers"
            if severity is None:
                raise RuntimeError("down")
            return [], [finding(severity)]
        return run

    monkeypatch.setattr(paper_search, "search_semantic_scholar_bulk", search)
    monkeypatch.setattr(rigor, "run_rigor_agent", agent("minor"))
    monkeypatch.setattr(soundness, "run_soundness_agent", agent("major"))
    monkeypatch.setattr(clarity, "run_clarity_agent", agent(None))
    monkeypatch.setattr(novelty, "run_novelty_agent", agent("minor"))
    out = await r.review_paper.ainvoke({})
    assert out.index("major issue") < out.index("minor issue") and "missing: clarity" in out


async def test_accept_all_still_stops_for_a_card_only_the_user_may_answer(monkeypatch):
    from typing import TypedDict

    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    from app.routers import ws

    class State(TypedDict, total=False):
        response_message: str

    def node(state):
        interrupt({"edit_id": "a", "tool": "edit_file", "file_path": "main.tex"})
        got = interrupt({"edit_id": "b", "tool": "ask_user", "file_path": "", "always_ask": True})
        return {"response_message": got["feedback"]}

    g = StateGraph(State)
    g.add_node("n", node)
    g.add_edge(START, "n")
    g.add_edge("n", END)
    graph = g.compile(checkpointer=MemorySaver())
    sent: list[dict] = []

    async def broadcast(pid, message, **k):
        sent.append(message)

    class Socket:
        async def send_text(self, text): ...

    monkeypatch.setattr(ws, "broadcast_to_project", broadcast)
    config = {"configurable": {"thread_id": "t"}}
    held, _ = await ws._drive_run(Socket(), graph, {"response_message": None}, config, "pq", auto_accept=True)
    assert held["edit_id"] == "b" and [m["edit_id"] for m in sent] == ["a"]
    resume = Command(resume={"decision": "accept_all", "edit_id": "b", "feedback": "Method"})
    held, final = await ws._drive_run(Socket(), graph, resume, config, "pq", auto_accept=True)
    assert held is None and final["response_message"] == "Method"


# ── seeing one place, and TeX to paste ────────────────────────────────────────


@pytest.fixture
def eyes(monkeypatch):
    """The vision model: records what it was shown, answers from `says`."""
    from app.services import side_calls

    class Eyes:
        shown: list = []
        says = "OK"

    e = Eyes()
    e.shown = []

    async def look(system, user, images, **k):
        e.shown += images
        return e.says

    monkeypatch.setattr(side_calls, "ask_vision", look)
    return e


@needs_tex
async def test_screenshot_finds_a_misquoted_place_and_its_source(compiled, eyes):
    import base64

    import pymupdf

    out = await r.screenshot_pdf.ainvoke({"text": "gating netwrk selects the two experts"})
    assert "Page 1" in out and "main.tex:11" in out and out.endswith("OK")
    pic = pymupdf.Pixmap(base64.b64decode(eyes.shown[0].split(",")[1]))
    assert pic.width > 2 * pic.height  # a strip of the page, not the whole of it
    assert "resembles" in await r.screenshot_pdf.ainvoke({"text": "zebra umbrella marmalade"})
    assert "Page 1" in await r.screenshot_pdf.ainvoke({"path": "chapters/results.tex", "line": 2})


@needs_tex
async def test_manual_fix_is_compiled_pictured_and_changes_nothing(project, eyes):
    before = project.text("main.tex")
    args = {"path": "main.tex", "start_line": 11, "end_line": 11}
    assert "does NOT compile" in await r.manual_fix.ainvoke({**args, "tex": r"Broken $x^{2$ text."})
    assert base.manual_fixes("proj") == ([], [])
    out = await r.manual_fix.ainvoke({**args, "tex": r"The gate picks $k=2$ experts \label{x}."})
    blocks, pictures = base.manual_fixes("proj", first=3)
    assert "Checked: the document compiles" in blocks[0] and "replacing line 11" in blocks[0]
    assert "```latex\nThe gate picks $k=2$ experts \\label{x}.\n```" in blocks[0]
    assert "(preview:3)" in blocks[0] and pictures[0].startswith("data:image/png")
    assert project.text("main.tex") == before and not project.cards, out


@needs_tex
async def test_a_visible_fault_is_reported_and_the_corrected_tex_replaces_it(project, eyes):
    eyes.says = "The superscript overlaps the bracket."
    args = {"path": "main.tex", "start_line": 11, "end_line": 11}
    assert "overlaps the bracket" in await r.manual_fix.ainvoke({**args, "tex": "First."})
    eyes.says = "OK"
    await r.manual_fix.ainvoke({**args, "tex": "Second."})
    blocks, _ = base.manual_fixes("proj")
    assert len(blocks) == 1 and "Second." in blocks[0]
