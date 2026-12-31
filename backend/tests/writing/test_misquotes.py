"""The AI must quote the text it replaces, and it misquotes. A misquote may be refused or
understood, but must never change anything else."""
import re
import unicodedata

import pytest

from app.services import str_replace
from tests.writing.edits import E as EDITS
from tests.writing.harness import NAMES, paper


def number(s): return "\n".join(f"{i}: {line}" for i, line in enumerate(s.split("\n"), 41))


SLIPS = {
    "straight quotes": lambda s: s.translate(str.maketrans("“”‘’„", "\"\"''\"")),
    "hyphens for dashes": lambda s: s.replace("–", "-").replace("—", "-"),
    "tex dashes": lambda s: s.replace("–", "--"),
    "composed accents": lambda s: unicodedata.normalize("NFD", s),
    "accents dropped": lambda s: "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c)),
    "line numbers": number,
    "extra spaces": lambda s: re.sub(r" ", "  ", s),
    "trailing newline": lambda s: s + "\n",
    "double backslashes": lambda s: s.replace("\\", "\\\\"),
    "lost backslashes": lambda s: s.replace("\\\\", "\\"),
    "written \\n": lambda s: s.replace("\n", "\\n"),
    "a tab for \\t": lambda s: s.replace("\\t", "\t"),
    "a newline for \\n": lambda s: s.replace("\\n", "\n"),
    "indented": lambda s: "\n".join("  " + line if line else line for line in s.split("\n")),
    "one line": lambda s: s.replace("\n", " "),
    "first half": lambda s: s[: max(4, len(s) // 2)],
    "changed digit": lambda s: re.sub(r"\d", "7", s, count=1),
    "different case": str.upper,
}
# Slips that lose nothing: refusing them only costs the user another round trip.
UNDERSTOOD = {"line numbers", "trailing newline", "indented"}


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


@pytest.mark.parametrize("slip", SLIPS)
@pytest.mark.parametrize("name", NAMES)
def test_a_misquote_never_changes_anything_else(name, slip):
    text = paper(name)["main.tex"].decode()
    for old, new in EDITS[name]:
        said = SLIPS[slip](old)
        if said == old:
            continue
        try:
            got, how = str_replace.replace(text, said, new)
        except str_replace.ReplaceError:
            assert slip not in UNDERSTOOD, f"refused: {said!r}"
            continue
        if slip == "first half":
            # A shorter quote is a real, smaller edit. It must be exactly that.
            assert got == text.replace(said, new, 1), how
        else:
            assert squash(got) == squash(text.replace(old, new)), (how, said)


@pytest.mark.parametrize("name", NAMES)
def test_text_that_repeats_is_refused_rather_than_guessed(name):
    text = paper(name)["main.tex"].decode()
    for snippet in ("\\end{", "\n", " the ", "\\"):
        if text.count(snippet) > 1:
            with pytest.raises(str_replace.ReplaceError):
                str_replace.replace(text, snippet, "X")


def test_a_table_row_is_not_confused_with_its_neighbour():
    rows = [f"Model {c} & 0.8{i} & 0.9{i} \\\\" for i, c in enumerate("ABCDEF")]
    text = "\n".join(["\\begin{tabular}{lcc}", *rows, "\\end{tabular}"])
    with pytest.raises(str_replace.ReplaceError):
        str_replace.replace(text, "Model G & 0.86 & 0.96 \\\\", "X")
    # First and last line right, middle invented: must not swallow the real rows.
    wrong = "\n".join([rows[0], "Model Z & 0.11 & 0.22 \\\\", rows[2]])
    try:
        got, how = str_replace.replace(text, wrong, "REPLACED")
    except str_replace.ReplaceError:
        return
    pytest.fail(f"replaced a row the AI never saw ({how}): {got}")


def test_a_quote_that_cuts_a_row_end_or_a_command_is_refused():
    row = "A & 1 \\\\\n\\textit{B} & 2 \\\\\n"
    for cut in ("A & 1 \\", "extit{B}", "\\text"):
        with pytest.raises(str_replace.ReplaceError, match="middle"):
            str_replace.replace(row, cut, "X")


def test_backslashes_lost_in_json_are_put_back():
    fix = str_replace.restore_backslashes
    assert fix("\textbf{x} $\times\theta\tau$") == "\\textbf{x} $\\times\\theta\\tau$"
    assert fix("\begin{a}\n\frac12 \ref{q}\n\nabla f") == "\\begin{a}\n\\frac12 \\ref{q}\n\\nabla f"
    for fine in ("a\tb\n\tto do", "one\nand equal\nnewline", "x\r\ny", "\tthe"):
        assert fix(fine) == fine
