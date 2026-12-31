"""What people really break, and what our checks must say about it.

A fault is one change to a healthy paper. The report has to name the right file, a line
close to it, and the cause: a wrong pointer is what sends the AI in circles.
"""
import re

import pytest

from app.agent.tools import approval
from app.services import citation_lint
from tests.writing.conftest import needs_tex
from tests.writing.harness import NAMES, paper

M = "main.tex"
# (paper, file, old, new, words the report must contain)
FAULTS = {
    "unknown command": ("cs_ieee", M, "Leakage inflates", r"Leakage \inflates", "inflates"),
    "missing dollar": ("mathematics", M, r"0$ for $i > 0$.", r"0 for i_0 > 0.", "Missing"),
    "unclosed brace in a formula": ("physics", M, r"\frac{K}{2}\,", r"\frac{K{2}\,", "|".join(["Missing", "Runaway", "ended", "Extra", "Paragraph"])),
    "one brace too many": ("cs_ieee", M, r"Table~\ref{tab:baselines} reports", r"Table~\ref{tab:baselines}s } reports", "Too many }'s|Extra }"),
    "wrong end": ("medicine", M, r"\end{tikzpicture}", r"\end{tikzpictures}", "tikzpicture"),
    "end missing": ("mathematics", M, "\\end{proof}\n\\begin{corollary}", "\\begin{corollary}", "proof"),
    "too many columns": ("economics", M, r" & (0.005) & (0.004) \\", r" & (0.005) & (0.004) & (0.1) \\", "Extra alignment tab"),
    "percent eats a row end": ("medicine", M, r"Male & 96 (46.6)", r"Male & 96 (46.6%)", "Misplaced|Extra alignment|noalign"),
    "bare ampersand": ("history", M, "Church, State,", "Church & State,", "Misplaced alignment tab"),
    "bare underscore": ("logic", M, "Listing~", "The file_name in Listing~", r"Missing \$"),
    "bare hash": ("economics", M, "Following ", "Item #3. Following ", "macro parameter"),
    "double superscript": ("physics", M, r"\hat{a}^{\dagger 2}\hat{a}^2 +", r"\hat{a}^{\dagger 2}\hat{a}^2^3 +", "Double superscript"),
    "left without right": ("mathematics", M, r"\left\lvert #1 \right\rvert", r"\left\lvert #1 \rvert", r"right|\}"),
    "align outside maths": ("cs_ieee", M, r"\end{align}", r"\end{equation}", "align|equation"),
    "package not loaded": ("chemistry", M, "siunitx,", "", "qty|unit|Undefined"),
    "package misspelt": ("biology", M, "booktabs,", "bookatbs,", "bookatbs.sty"),
    "picture missing": ("biology", M, "{example-image-a}", "{figures/fig1.png}", "fig1.png"),
    "chapter missing": ("thesis", M, r"\input{macros}", r"\input{macross}", "macross"),
    "error inside a chapter": ("thesis", "chapters/methods.tex", r"\log f(x_i", r"\logg f(x_i", "logg"),
    "glossing left open": ("linguistics", M, r"\glt `The man saw the dog.'", r"\glt `The man \textit{saw the dog.'", r"ended|Missing|Runaway|Paragraph|\}"),
    "emoji in the text": ("medicine", M, "Patients aged", "Patients 😀 aged", "Unicode character"),
    "greek letter in the text": ("engineering", M, "The gain of", "The β gain of", "Unicode character"),
    "chemistry left open": ("chemistry", M, r"\ce{N2 + 3 H2 <=> 2 NH3}", r"\ce{N2 + 3 H2 <=> 2 NH3", r"ended|Runaway|Missing|Paragraph|\}"),
    "circuit part unknown": ("engineering", M, "to[R, l=$R_1$]", "to[Resistor, l=$R_1$]", "Resistor"),
    "bad column type": ("economics", M, r"{l*{2}{d{3.4}}}", r"{l*{2}{q{3.4}}}", "preamble|array|Illegal"),
    "proof tree too short": ("logic", M, "\\AxiomC{$\\Gamma, A \\vdash B$}\n", "", "Hypotheses|premises|Error|Missing|Undefined"),
    "environment misspelt": ("slides", M, r"\begin{itemize}", r"\begin{itemise}", "itemise"),
    "verbatim in a plain frame": ("slides", M, r"\begin{frame}[fragile]", r"\begin{frame}", "ended|verbatim|Runaway|Paragraph"),
}


def where(text: str, old: str) -> int:
    return text[: text.index(old)].count("\n") + 1


@needs_tex
@pytest.mark.parametrize("fault", FAULTS)
async def test_the_report_points_at_the_fault(open_project, fault):
    name, path, old, new, cause = FAULTS[fault]
    p = open_project(name)
    text = p.text(path)
    assert text.count(old) == 1
    p.session.replace_file_text(path, text.replace(old, new))
    report = await p.compile()
    assert "COMPILED OK" not in report and re.search(r"ERROR", report), report
    assert re.search(cause, report, re.I), report
    first, last = where(text, old), where(text, old) + old.count("\n")
    at = [(f, int(n)) for f, n in re.findall(r"ERROR (\S+?):(\d+):", report)]
    assert any(f == path and first - 2 <= n <= last + (25 if name == "slides" else 12) for f, n in at) or "missing" in fault or "preamble" in cause \
        or fault in {"package not loaded", "left without right"}, f"expected {path}:{first}, got {at}\n{report}"


# Things that print [?] or ?? and are invisible in the source.
BROKEN_LINKS = {
    "citation typo": ("cs_ieee", "{kaufman2012,saeb2017}", "{kaufman2012,saeb2018}", "saeb2018"),
    "citation in a list over two lines": ("cs_ieee", "{kaufman2012,saeb2017}", "{kaufman2012,\n  nobody1999}", "nobody1999"),
    "bibitem typo": ("physics", r"\cite{puri2017}", r"\cite{puri2018}", "puri2018"),
    "reference typo": ("medicine", r"\ref{fig:consort}", r"\ref{fig:consrt}", "consrt"),
    "clever reference typo": ("mathematics", "{def:exact,lem:snake}", "{def:exact,lem:snak}", "lem:snak"),
    "space in a clever list": ("mathematics", "{def:exact,lem:snake}", "{def:exact, lem:snake}", " lem:snake"),
    "label used twice": ("biology", r"\label{fig:rnai}", r"\label{fig:ctrl}", "fig:ctrl"),
    "bibliography file renamed": ("economics", r"\bibliography{econ}", r"\bibliography{economics}", "economics"),
    "listing reference typo": ("logic", r"\ref{lst:check}", r"\ref{lst:chekc}", "lst:chekc"),
}


@pytest.mark.parametrize("fault", BROKEN_LINKS)
async def test_a_broken_link_is_named_and_nothing_else_is(open_project, fault):
    name, old, new, key = BROKEN_LINKS[fault]
    p = open_project(name)
    p.session.replace_file_text(M, p.text().replace(old, new))
    out = await p.use(approval.check_references)
    assert key in out and not out.startswith("PASS"), out
    assert out.startswith("1 ") or "2 " in out[:2], out


DOC = "\\documentclass{article}\n%s\n\\begin{document}\n%s\n\\end{document}\n"
BIB = "@book{knuth, title={TeX}, author={Knuth, D.}, year={1984}}\n"
FINE = {
    "cite everything": {M: DOC % ("", "\\nocite{*}\\bibliographystyle{plain}\\bibliography{r}"), "r.bib": BIB},
    "a macro that cites": {M: DOC % (r"\newcommand{\see}[1]{(see \cite{#1})}\newcommand{\fig}[1]{Fig.~\ref{#1}}",
                                      "\\see{knuth}\\bibliographystyle{plain}\\bibliography{r}"), "r.bib": BIB},
    "an old draft beside the paper": {M: DOC % ("", "\\section{A}\\label{sec:a} \\ref{sec:a}"),
                                      "old/draft_v1.tex": DOC % ("", "\\section{A}\\label{sec:a} \\ref{sec:a}")},
    "a cover letter beside the paper": {M: DOC % ("", "\\section{A}\\label{sec:a} \\ref{sec:a}"),
                                        "letter.tex": DOC % ("", "Dear Editor")},
    "clever ranges": {M: DOC % (r"\usepackage{amsmath,cleveref}",
                                "\\begin{align}a\\label{e:a}\\\\b\\label{e:b}\\end{align}\\crefrange{e:a}{e:b} \\Cref{e:a,e:b}")},
    "optional arguments with brackets": {M: DOC % (r"\usepackage{natbib}", "\\citep[see][{[sic], p.~3}]{knuth}\\bibliographystyle{plainnat}\\bibliography{r}"), "r.bib": BIB},
    "commented out": {M: DOC % ("", "Text. % \\cite{gone} \\ref{gone}\n%\\label{x}\\label{x}")},
    "key=value labels": {M: DOC % (r"\usepackage{listings}", "\\lstinline|x|\\ref{lst:a}\n\\begin{lstlisting}[caption={A},label=lst:a]\nx\n\\end{lstlisting}")},
}


@needs_tex
@pytest.mark.parametrize("case", FINE)
async def test_correct_documents_are_left_alone(open_project, case):
    p = open_project(FINE[case])
    built = await p.compile()
    assert "COMPILED OK" in built and "No undefined" in built, built
    out = await p.use(approval.check_references)
    assert out.startswith("PASS"), out


@needs_tex
async def test_a_table_too_wide_for_its_column_is_reported(open_project):
    p = open_project("cs_ieee")
    p.session.replace_file_text(M, p.text().replace("{lcccc}", "{lcccccccc}").replace(
        "0.878 \\\\", "0.878 & 0.8571 & 0.8571 & 0.8571 & 0.8571428 \\\\"))
    out = await p.compile()
    line = where(p.text(), r"\begin{tabular}")
    assert "TOO WIDE" in out, out
    assert any(line <= int(n) <= line + 14 for pair in re.findall(r"lines (\d+)(?:--(\d+))?", out) for n in pair if n), out


@pytest.mark.parametrize("name", NAMES)
def test_healthy_maths_is_not_called_loose(name):
    for path, text in paper(name).items():
        if path.endswith(".tex"):
            assert citation_lint.math_in_prose(text.decode()) == [], path


async def test_maths_left_outside_dollars_is_reported_with_the_edit(open_project):
    p = open_project("mathematics")
    await p.read()
    old = r"So $\beta(b) = f'(a')$"
    said = await p.edit(old, r"Since g'(\beta(b))=0, $\beta(b) = f'(a')$")
    line = p.text().split("\n").index(next(x for x in p.text().split("\n") if "Since g'" in x)) + 1
    assert f"main.tex:{line} \\beta" in said
    assert "MATHS" not in await p.edit(r"Since g'(\beta(b))=0, ", r"Since $g'(\beta(b))=0$, ")


def test_loose_maths_is_only_claimed_when_certain():
    loose = citation_lint.math_in_prose
    assert loose("a \\alpha b") == [(1, "\\alpha")]
    for fine in (r"\eqn{\alpha}", r"costs \$5 and $\alpha$ at \$6", "\\begin{dmath}\n\\alpha\n\\end{dmath}",
                 "\\newcommand{\\be}{\\begin{equation}}\n\\be \\alpha \\ee", "% \\alpha", r"\verb|\alpha|", r"\ce{\alpha}"):
        assert loose(fine) == [], fine


@needs_tex
async def test_an_unknown_command_inside_a_footnote_is_named(open_project):
    p = open_project({"main.tex": "\\documentclass{article}\n\\begin{document}\nA\\footnote{Of 1872; \\textenglish{We go} Cf.~\\emph{x}, ch.~3.}\n\\end{document}\n"})
    said = await p.compile()
    assert "main.tex:3" in said and "\\textenglish" in said and "\\emph" not in said
