"""Tables from real spreadsheets: units, Greek, percent signs, footnote marks, blanks."""
import pytest

from app.agent.tools import toolkit_write as w
from tests.writing.conftest import needs_tex
from tests.writing.harness import paper

DATA = {
    "units and percent": ("biology", "Gene,Change (%),p < 0.05\nTP53,12.5%,yes\nBRCA1 & 2,-3.1%,no\n"),
    "greek and micro": ("biology", "Drug,IC50 (µM),Δ (β-cat)\nα-tocopherol,1.5,−0.3\nγ-secretase,2.0,0.4\n"),
    "subscripts": ("chemistry", "Species,ΔG°,T₁\nCO₂,-394.4,2×10⁻³\nH₂O,-237.1,1.1\n"),
    "underscores and hashes": ("cs_ieee", "model_name,#params,acc@1\nresnet_50,25.6,76.1\nk-NN (k=15),0,0.814\n"),
    "maths already in the cells": ("mathematics", "n,$\\pi(n)$,$\\sqrt{n}$\n10,4,3.16\n100,25,10\n"),
    "quotes, commas and blanks": ("economics", 'Region,"GDP, 2020",Note\n"Île-de-France, FR","1,234.5","he said ""ok"""\nCôte d\'Ivoire,,–\n'),
    "excel export": ("medicine", "\ufeffArm\tn (%)\tHR [95% CI]\nMetformin\t110 (53.4)\t0.81 [0.7–0.9]\nPlacebo\t104 (50.5)\t≥1\n"),
    "semicolons": ("physics", "Größe;Wert;Fehler\nLänge;3,14;0,01\nMasse;2,72;0,02\n"),
    "chinese": ("chinese", "模型,准确率\n基线,0.81\n本文方法,0.93\n"),
}


@needs_tex
@pytest.mark.parametrize("case", DATA)
async def test_a_spreadsheet_becomes_a_table_that_builds(open_project, case):
    name, data = DATA[case]
    p = open_project({**paper(name), "data/t.csv": data.encode()})
    out = await p.use(w.create_table, data_path="data/t.csv", path="tables/t.tex", caption="Résultats – 5\\%", label="tab:new")
    assert out.startswith("Saved"), out
    table = p.text("tables/t.tex")
    assert table.count("\\\\") == 3 and table.split("\\begin{tabular}")[1].count("&") >= 3, table
    text = p.text()
    add = "\\input{tables/t.tex}\n" + ("\\begin{thebibliography}" if "{thebibliography}" in text else "\\end{document}")
    new = text.replace(add.split("\n")[1], add, 1).replace("\\begin{document}", "\\usepackage{booktabs,graphicx}\n\\begin{document}", 1)
    p.session.replace_file_text("main.tex", new)
    built = await p.compile()
    assert "COMPILED OK" in built, built


def test_cells_keep_their_meaning():
    assert w.escape("$R^2$ of β-cat at 10⁻³ costs $5 & $6") == (
        "$R^2$ of $\\beta$-cat at 10$^-$$^3$ costs \\$5 \\& \\$6")
    assert [w._number(x) for x in ("3,14", "1,234.5", "1,234", "−0,3", "12.5%", "n/a")] == [3.14, 1234.5, 1234, -0.3, 12.5, None]


@needs_tex
async def test_the_grouped_bar_example_given_to_the_model_works():
    from app.agent.tools.approval import _CHART_SYSTEM
    from app.services import tikz
    body = _CHART_SYSTEM[_CHART_SYSTEM.rindex("\\begin{tikzpicture}\n"):]
    data = 'Name,First,Second\n$k$-NN ($k=15$),0.8,0.9\nRandom Forest,0.7,0.8\nStackingCV (this work),0.91,0.9\n'
    render = await tikz.render(body, data_files={"data.csv": data})
    assert render.ok, render.errors


@pytest.mark.parametrize("drawing, library", [
    ("\\addplot[pattern=north east lines] table {a.csv};", "patterns"),
    ("\\begin{pgfonlayer}{background layer}", "backgrounds"),
    ("\\draw[decorate, decoration={brace}] (0,0) -- (1,0);", "decorations.pathreplacing"),
])
def test_the_paper_is_told_every_library_a_drawing_needs(drawing, library):
    from app.services import tikz
    assert f"\\usetikzlibrary{{{library}}}" in tikz.preamble_requirements(drawing)
