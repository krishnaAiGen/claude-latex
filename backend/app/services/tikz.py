"""Compile-validated TikZ diagrams.

Why this exists alongside `image_gen`. Writing mode already has a figure tool
(`generate_figure`), and it calls an image model — the same service research
mode's `generate_illustration` uses. That is the right tool for an explanatory
picture and the wrong one for a paper's architecture diagram:

  * it returns a RASTER image, which is soft on a 300dpi page next to vector type;
  * image models misspell labels, and a misspelt module name in a figure is worse
    than no figure;
  * the result cannot be edited — a reviewer asking to rename one box means
    re-rolling the whole picture and hoping;
  * it is barred outright from anything carrying data, because an image model
    invents axes and numbers.

TikZ has none of those problems: it is vector, its text is real text set in the
document's own font, and it is source the author can edit. What it has instead is
one failure mode that matters more in an auto-applying agent than anywhere else —
TikZ that does not compile takes the whole document down with it. A model writing
TikZ into a .tex through `edit_file` gets no feedback until the next compile, and
in autonomous mode that lands unreviewed.

So the unit of work here is not "generate TikZ", it is "generate TikZ AND PROVE IT
BUILDS". Every body is compiled standalone in a temp directory before anything is
proposed, and the rendered page comes back as a PNG so the approval card can show
the actual picture even though the artifact is source.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
from dataclasses import dataclass, field

logger = logging.getLogger("tikz")

# Libraries worth loading by default: between them they cover the shapes a paper
# diagram is actually made of (boxes, arrows, stacks, braces, groups). Declaring
# them up front costs nothing at compile time and removes the most common
# generation failure — a `\node[rounded corners]` whose library was never loaded.
DEFAULT_LIBRARIES = (
    "arrows.meta", "positioning", "shapes.geometric", "calc", "fit",
    "backgrounds", "decorations.pathreplacing", "patterns",
)

# pgfplots rides along in the VALIDATION preamble whether or not the body is a
# chart: one fixed wrapper has to compile anything we generate, and the cost of
# loading it for a plain diagram is a fraction of a second against the cost of a
# chart failing validation for a package the wrapper forgot. `compat` is pinned
# because pgfplots changes defaults between versions and warns loudly without it.
_PREAMBLE = "\n".join(
    [
        r"\usepackage{tikz}",
        r"\usepackage{amsmath,amssymb}",
        r"\usepackage{pgfplots}",
        r"\pgfplotsset{compat=1.18}",
    ]
    + [rf"\usetikzlibrary{{{lib}}}" for lib in DEFAULT_LIBRARIES]
)


@dataclass
class TikzRender:
    ok: bool
    body: str
    png: bytes | None = None
    log: str = ""
    errors: list[str] = field(default_factory=list)
    # Natural width in points, without the 4pt border. None when it did not render.
    width_pt: float | None = None

    @property
    def first_error(self) -> str:
        return self.errors[0] if self.errors else ""


def standalone_document(body: str, preamble: str = "") -> str:
    """Wrap a tikzpicture in the smallest document that renders just the figure.

    `standalone` crops the page to the drawing, so the PNG we hand back is the
    diagram rather than a diagram marooned on A4.
    """
    return (
        "\\documentclass[border=4pt]{standalone}\n"
        f"{_PREAMBLE}\n{preamble}\n"
        "\\begin{document}\n"
        f"{body.strip()}\n"
        "\\end{document}\n"
    )


def preamble_requirements(body: str) -> list[str]:
    """The lines the HOST document needs in its preamble for `body` to compile.

    Only what the body actually uses: loading nine libraries into a paper that
    draws three boxes is noise in someone else's file.
    """
    import re

    needed = [r"\usepackage{tikz}"]
    # A chart needs pgfplots in the HOST document too, and the compat line with
    # it — without the pin pgfplots emits a version warning on every compile and
    # silently changes defaults when the image is upgraded.
    if re.search(r"\\begin\{axis\}|\\addplot|\\begin\{(semilogx|semilogy|loglog)axis\}", body):
        needed += [r"\usepackage{pgfplots}", r"\pgfplotsset{compat=1.18}"]
    used = set(re.findall(r"\\usetikzlibrary\{([^}]*)\}", body))
    libs: set[str] = set()
    for group in used:
        libs.update(part.strip() for part in group.split(",") if part.strip())
    # Infer the ones the body relies on implicitly — the generator is told to
    # declare them, but a missing declaration is exactly the error we are here to
    # prevent, so recover it from the drawing itself.
    if re.search(r"->|-Stealth|Latex\[|\bStealth\b", body):
        libs.add("arrows.meta")
    if re.search(r"\b(above|below|left|right) of=|\b(above|below|left|right)=", body):
        libs.add("positioning")
    if re.search(r"\b(rectangle split|ellipse|diamond|trapezium|cylinder)\b", body):
        libs.add("shapes.geometric")
    if re.search(r"\bfit=", body):
        libs.add("fit")
    if re.search(r"\$\(", body):
        libs.add("calc")
    # `render` loads every default library, so one missed here passes the check and then
    # breaks the user's paper.
    if re.search(r"\bpattern(?: color)?\s*=|\\pattern\b|postaction=\{?pattern", body):
        libs.add("patterns")
    if "background layer" in body:
        libs.add("backgrounds")
    if re.search(r"decoration\s*=|\bdecorate\b", body):
        libs.add("decorations.pathreplacing")
    if re.search(r"\bchain\b|on chain", body):
        libs.add("chains")
    if re.search(r"matrix of|\\matrix\b", body):
        libs.add("matrix")
    for lib in sorted(libs):
        needed.append(rf"\usetikzlibrary{{{lib}}}")
    return needed


def _tex_errors(log: str) -> list[str]:
    """The engine's own complaints, first one first — that is the one to fix."""
    from app.services.compiler import final_pass, parse_latex_log

    errors, _ = parse_latex_log(final_pass(log or ""))
    out: list[str] = []
    for e in errors:
        loc = f"line {e.line}: " if e.line else ""
        out.append(f"{loc}{e.message}")
    return out


async def render(
    body: str, *, dpi: int = 150, data_files: dict[str, str] | None = None,
    preamble: str = "",
) -> TikzRender:
    """Compile `body` standalone and rasterize it. Never raises.

    `data_files` maps PROJECT-RELATIVE path -> contents, for a chart that reads
    its numbers from a file (`\\addplot table {data/results.csv}`). They are
    materialized at the same relative paths inside the temp directory, so the
    source validated here is character-for-character the source that will run in
    the real document — a chart validated against a different path than it ships
    with is not validated at all.
    """
    import asyncio

    from app.services.compiler import _run_pdflatex

    tmp = tempfile.mkdtemp(prefix="tikz-")
    try:
        tex_path = os.path.join(tmp, "diagram.tex")
        await asyncio.to_thread(
            _write_text, tex_path, standalone_document(body, preamble)
        )
        for rel, content in (data_files or {}).items():
            # Traversal guard: these paths come from a model, and this writes to
            # disk. Anything that escapes the temp dir is dropped, not clamped.
            safe = "/".join(p for p in str(rel).split("/") if p not in ("", ".", ".."))
            if not safe:
                continue
            dest = os.path.join(tmp, safe)
            os.makedirs(os.path.dirname(dest) or tmp, exist_ok=True)
            await asyncio.to_thread(_write_text, dest, content)
        try:
            _rc, log = await _run_pdflatex(tmp, tex_path)
        except FileNotFoundError:
            return TikzRender(
                ok=False, body=body,
                errors=["LaTeX is not available on the server, so the diagram could not be checked."],
            )

        # A produced PDF is NOT proof of success. `_run_pdflatex` runs latexmk
        # with -f and nonstopmode, so a tikzpicture referencing an undefined node
        # or an unknown style still emits a page — a blank or half-drawn one.
        # Checked live: `\draw (a) -- (nonexistent)` returned a 1KB image and a
        # clean exit, with "! Package pgf Error: No shape named `nonexistent'" sat
        # in the log. The log is the verdict; the PDF is just the artifact.
        pdf_path = os.path.join(tmp, "diagram.pdf")
        errors = _tex_errors(log)
        if errors or not os.path.exists(pdf_path):
            return TikzRender(
                ok=False, body=body, log=log,
                errors=errors or ["the diagram did not produce a page"],
            )

        pdf_bytes = await asyncio.to_thread(_read_bytes, pdf_path)
        png: bytes | None = None
        width_pt: float | None = None
        try:
            from app.services import pdf_inspect

            width_pt = await asyncio.to_thread(pdf_inspect.page_width, pdf_bytes)
            width_pt = max(0.0, width_pt - 8)
            urls = await asyncio.to_thread(pdf_inspect.render_pages, pdf_bytes, [1], dpi)
            if urls:
                import base64

                png = base64.b64decode(urls[0].split(",", 1)[1])
        except Exception:  # a preview is a nicety; a validated diagram is not
            logger.warning("tikz preview render failed", exc_info=True)
        return TikzRender(ok=True, body=body, png=png, log=log, width_pt=width_pt)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()
