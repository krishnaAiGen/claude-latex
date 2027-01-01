"""Turning a paper into a file the coding agent can read."""
import gzip
import io
import tarfile

import pymupdf
import pytest

from app.services import paper_source as ps
from app.services.paper_source import PaperInfo, PaperUnavailable

BODY = "Attention weighs values. " * 120


def bundle(**files: str | bytes) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode() if isinstance(text, str) else text
            info = tarfile.TarInfo(name.replace("__", "/").replace("_tex", ".tex"))
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def pdf(*pages: str) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_textbox((40, 40, 550, 800), text)
    return doc.tobytes()


def test_included_files_are_put_in_place_and_comments_dropped():
    text = ps.latex_from_bundle(bundle(
        main_tex=r"\documentclass{x}\begin{document}\input{sec/model} 50\% done % secret note" + "\n" + BODY + r"\end{document} after",
        sec__model_tex=r"\include{deep}" + "\n$QK^T$",
        sec__deep_tex="deepest",
    ))
    assert "deepest" in text and "$QK^T$" in text and r"50\% done" in text
    assert "secret note" not in text and "after" not in text and r"\input" not in text


def test_files_that_include_each_other_end():
    text = ps.latex_from_bundle(bundle(
        main_tex=r"\begin{document}\input{a}" + BODY, a_tex=r"\input{b}", b_tex=r"x\input{a}\input{main}"))
    assert "x" in text


def test_a_paper_of_one_file():
    assert "Attention" in ps.latex_from_bundle(gzip.compress((r"\begin{document}" + BODY).encode()))


@pytest.mark.parametrize("data", [
    b"", b"%PDF-1.5 whatever", gzip.compress(b"%PDF-1.5"), b"\x1f\x8bbroken",
    bundle(readme="hello"),
    # only wraps a finished PDF, as Adam's does
    bundle(main_tex=r"\begin{document}\includepdf[pages=1-last]{paper.pdf}\end{document}"),
])
def test_what_is_not_latex_is_left_to_the_pdf(data):
    assert ps.latex_from_bundle(data) is None


def test_every_page_of_a_pdf_is_kept():
    text, _ = ps.text_from_pdf(pdf(*[f"Page body {n}. " + "word " * 60 for n in range(1, 31)]))
    assert all(f"## Page {n}\n" in text and f"Page body {n}." in text for n in range(1, 31))


@pytest.mark.parametrize("data, why", [(b"%PDF-junk", "couldn't be read"), (pdf(""), "no text")])
def test_a_useless_pdf_says_why(data, why):
    with pytest.raises(PaperUnavailable, match=why):
        ps.text_from_pdf(data)


def test_the_file_is_named_after_the_paper_and_stays_in_its_folder():
    made = ps.make_file(PaperInfo(title="../../Étude: a\n% b?"), "x", "latex")
    assert made.path == "papers/tude-a-b.tex"
    assert made.content.startswith("% Title: ../../Étude: a % b?\n")
    assert ps.make_file(PaperInfo(title="中文"), "x", "text").path == "papers/paper.md"


@pytest.fixture
def web(monkeypatch):
    """Nothing is online unless a test says so."""
    state = {"latex": {}, "match": None, "real": None}

    async def latex(paper_id):
        return state["latex"].get(paper_id)

    async def by_title(_):
        return state["match"]

    async def info(_):
        return state["real"]

    async def nothing(*_, **__):
        return None

    monkeypatch.setattr(ps, "_arxiv_latex", latex)
    monkeypatch.setattr(ps, "arxiv_info", info)
    monkeypatch.setattr(ps.arxiv_pdf, "resolve_arxiv_pdf", by_title)
    monkeypatch.setattr(ps.arxiv_pdf, "download_arxiv_pdf", nothing)
    monkeypatch.setattr(ps, "resolve_pdf_url", nothing)
    return state


STORED = pdf("stored copy " * 60)


@pytest.mark.asyncio
async def test_latex_beats_the_stored_pdf(web):
    web["latex"] = {"1706.03762": "source"}
    made = await ps.collect(PaperInfo(title="A", link="https://arxiv.org/abs/1706.03762v7"), pdf=STORED)
    assert (made.format, "source" in made.content) == ("latex", True)


@pytest.mark.asyncio
async def test_a_different_paper_with_a_similar_title_is_not_used(web):
    web.update(latex={"2001.00001": "wrong"}, match="https://arxiv.org/pdf/2001.00001",
               real=PaperInfo(title="Attention Is Not All You Need"))
    made = await ps.collect(PaperInfo(title="Attention"), pdf=STORED)
    assert made.format == "text" and "stored copy" in made.content


@pytest.mark.asyncio
async def test_no_full_text_is_said_plainly(web):
    with pytest.raises(PaperUnavailable, match="upload it instead"):
        await ps.collect(PaperInfo(title="Paywalled"))
