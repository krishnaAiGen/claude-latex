"""Text that breaks editors: other alphabets, other encodings, other line endings."""
import unicodedata

import pytest
from pycrdt import Doc, Map, Text

from app.agent.tools import approval
from app.agent.tools import toolkit_write as w
from app.services.collab_session import LATEX_FILES_KEY, CollabSession
from tests.conftest import project_key
from tests.writing.conftest import needs_tex

BODY = ("\\documentclass{article}\n\\begin{document}\n%s\n\\section{Method}\\label{sec:m}\n"
        "The rate $r$ is 5\\%% per year, as Section~\\ref{sec:m} says.\nIt is stable.\n\\end{document}\n")
BEFORE = {
    "ascii": "Plain.",
    "accents": "Café, naïve, Łódź, Đặng, Ağaoğlu.",
    "accents as two characters": unicodedata.normalize("NFD", "Café naïve Ångström"),
    "dashes and curly quotes": "1–5 — “quoted” ‘text’…",
    "emoji": "Reviewed 👍🏽 by 👩‍🔬 and 🇫🇷.",
    "bold maths letters": "Let 𝐱 ∈ ℝⁿ and 𝒟 ⊂ 𝔽₂.",
    "chinese": "深度学习取得了显著进展。",
    "hindi": "हिन्दी में लिखा गया शोध पत्र",
    "arabic and hebrew": "البحث العلمي עברית",
    "invisible characters": "zero\u200bwidth\u00a0nbsp\u2009thin\u00adsoft\ufeff",
    "a very long line": "Les élèves étudient. " * 1500,
    "many lines": "Ligne déjà vue.\n" * 4000,
    "tabs and trailing spaces": "\tindented \t \n   \nnext  ",
    "unicode line separators": "a\u2028b\u2029c\u0085d\x0ce",
}
OLD, NEW = "is 5\\% per year", "is $5.5\\,\\%$ per year – à peu près"


@pytest.mark.parametrize("kind", BEFORE)
async def test_edits_land_exactly_after(open_project, kind):
    p = open_project({"main.tex": BODY % BEFORE[kind]})
    await p.read()
    want = p.text().replace(OLD, NEW)
    assert (await p.edit(OLD, NEW)).startswith("Applied")
    p.assert_landed(want)
    # Straight on, without reading again: the next edit must not be refused or displaced.
    want = want.replace("It is stable.", "")
    assert (await p.edit("It is stable.", "")).startswith("Applied")
    p.assert_landed(want)
    want = want.replace("sec:m", "sec:méthode")
    await p.use(w.rename_symbol, kind="label", old="sec:m", new="sec:méthode")
    p.assert_landed(want)


async def test_a_file_from_windows_is_shared_with_unix_line_endings(open_project):
    """The browser counts CRLF as one character and the shared text as two, so anything a
    person typed in such a file landed further off with every line."""
    text = BODY % "Café."
    p = open_project({"main.tex": text.replace("\n", "\r\n"), "ch.tex": "a\r\nb é\r\nc"})
    await p.read()
    assert (await p.edit("says.\nIt is stable.", "says.\nIt is stable.\nIt is slow.")).startswith("Applied")
    p.assert_landed(text.replace("It is stable.", "It is stable.\nIt is slow."))
    await p.read("ch.tex")
    await p.edit("b é\nc", "B\nc", "ch.tex")
    p.assert_landed("a\nB\nc", "ch.tex")
    p.session.replace_file_text("up.tex", "x\r\ny")
    assert p.session.materialize_file_text("up.tex") == "x\ny"


def test_a_project_saved_before_the_fix_is_converted_when_it_opens():
    doc = Doc()
    doc.get(LATEX_FILES_KEY, type=Map)["main.tex"] = Text("é\r\nb\r\n")
    s = CollabSession("p", "o", doc)
    s.use_unix_newlines()
    assert s.materialize_file_text("main.tex") == "é\nb\n"


@needs_tex
async def test_an_old_latin1_file_is_not_taken_for_empty(open_project):
    """Files from old journals and Windows editors. Treating one as empty lets the AI
    create a "new" file over it."""
    old = "\\documentclass{article}\\usepackage[latin1]{inputenc}\n\\begin{document}\nCafé Müller\n\\end{document}\n"
    p = open_project({"main.tex": "x", "old.tex": old.encode("latin-1")})
    out = await p.use(approval.create_file, path="old.tex", content="gone")
    assert not p.cards, out
    assert p.s3.objects[project_key("old.tex")] == old.encode("latin-1")
    assert "encoding" in await p.read("old.tex")


@pytest.mark.parametrize("path", ["My Thesis/Kapitel über.tex", "章节/引言.tex", "a (copy).tex", "v1.2/main.final.tex"])
async def test_awkward_file_names(open_project, path):
    p = open_project({path: BODY % "Café."}, active=path)
    await p.read()
    assert (await p.edit(OLD, NEW)).startswith("Applied")
    p.assert_landed((BODY % "Café.").replace(OLD, NEW))
    if path != "章节/引言.tex":
        built = await p.compile()
        assert "COMPILED OK" in built, built


async def test_a_file_without_a_last_newline_and_an_edit_at_each_end(open_project):
    p = open_project({"main.tex": "é first\nmiddle\nlast é"})
    await p.read()
    await p.edit("é first", "É FIRST")
    await p.edit("last é", "last é\nmore")
    p.assert_landed("É FIRST\nmiddle\nlast é\nmore")
