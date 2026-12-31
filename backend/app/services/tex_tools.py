"""The command-line tools TeX Live ships, wrapped for the editor agent.

chktex, texcount, latexdiff, synctex and kpsewhich are already in the backend
image. Each runs without a shell, on a throwaway copy or the compile cache, with a
timeout, and never raises: a missing binary comes back as a message.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
from dataclasses import dataclass


@dataclass
class ToolRun:
    ok: bool
    out: str
    err: str = ""


async def run_tool(name: str, *args: str, cwd: str | None = None, timeout: float = 25) -> ToolRun:
    binary = shutil.which(name)
    if not binary:
        return ToolRun(False, "", f"{name} is not installed on this server")
    proc = await asyncio.create_subprocess_exec(
        binary, *args, cwd=cwd, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        from app.services.compiler import _kill_process_tree

        _kill_process_tree(proc)
        await proc.wait()
        return ToolRun(False, "", f"{name} did not finish within {timeout:.0f}s")
    return ToolRun(
        proc.returncode == 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    )


# ── chktex ────────────────────────────────────────────────────────────────────
# Off by default: these fire constantly on correct documents, and a report that is
# mostly noise teaches the model to ignore it.
#   1 command terminated with space   3 brackets   8 dash length   24 space before label
#   13 intersentence spacing          36 space around parentheses   44 vertical rules
_CHKTEX_MUTED = (1, 3, 8, 13, 24, 36, 44)


async def lint(path: str, shown_as: str) -> tuple[list[str], str]:
    """(["file:line: message"], error)."""
    run = await run_tool(
        "chktex", "-q", "-I0", *(f"-n{n}" for n in _CHKTEX_MUTED),
        "-f", "%l\t%n\t%m\n", os.path.basename(path), cwd=os.path.dirname(path),
    )
    # chktex exits non-zero when it finds something, so the output decides.
    if not run.out and run.err and not run.ok:
        return [], run.err.strip()[:300]
    found = []
    for line in run.out.splitlines():
        bits = line.split("\t", 2)
        if len(bits) == 3 and bits[0].isdigit():
            found.append(f"{shown_as}:{bits[0]}: {bits[2].strip()}")
    return found, ""


# ── texcount ──────────────────────────────────────────────────────────────────
_SUBCOUNT_RE = re.compile(r"^\s*(\d+)\+(\d+)\+(\d+)\s+\((\d+)/(\d+)/(\d+)/(\d+)\)\s+(.*)$")


@dataclass
class WordCount:
    text: int = 0
    headers: int = 0
    captions: int = 0
    floats: int = 0
    equations: int = 0
    sections: list[tuple[str, int]] = None  # type: ignore[assignment]


async def count_words(root: str) -> tuple[WordCount | None, str]:
    run = await run_tool(
        "texcount", "-inc", "-total", "-sub=section", "-utf8", "-nocol",
        os.path.basename(root), cwd=os.path.dirname(root),
    )
    if not run.ok and not run.out:
        return None, run.err.strip()[:300]

    def number(label: str) -> int:
        m = re.findall(rf"^{re.escape(label)}[^:]*:\s*(\d+)", run.out, re.MULTILINE)
        return int(m[-1]) if m else 0

    count = WordCount(
        text=number("Words in text"), headers=number("Words in headers"),
        captions=number("Words outside text"), floats=number("Number of floats"),
        equations=number("Number of math displayed"), sections=[],
    )
    if not re.search(r"Words in text", run.out):
        return None, (run.out or run.err).strip()[:300]
    # -total prints no breakdown, so the sections come from a second, merged run.
    detail = await run_tool(
        "texcount", "-merge", "-sub=section", "-utf8", "-nocol",
        os.path.basename(root), cwd=os.path.dirname(root),
    )
    for line in detail.out.splitlines():
        m = _SUBCOUNT_RE.match(line)
        if m:
            count.sections.append((m.group(8).strip(), int(m.group(1))))
    return count, ""


# ── synctex ───────────────────────────────────────────────────────────────────


async def source_at(pdf: str, page: int, x: float, y: float) -> tuple[str, int] | None:
    """(absolute source path, line) for a point on a page."""
    run = await run_tool("synctex", "edit", "-o", f"{page}:{x:.2f}:{y:.2f}:{pdf}", timeout=8)
    src = re.search(r"^Input:(.+)$", run.out, re.MULTILINE)
    line = re.search(r"^Line:(\d+)$", run.out, re.MULTILINE)
    if not src or not line:
        return None
    return os.path.normpath(src.group(1).strip()), int(line.group(1))


async def page_of(pdf: str, source: str, line: int) -> tuple[int, float, float] | None:
    """(page, x, y) where a source line was typeset."""
    run = await run_tool("synctex", "view", "-i", f"{line}:0:{source}", "-o", pdf, timeout=8)
    got = {k: v for k, v in re.findall(r"^(Page|x|y):([\d.]+)$", run.out, re.MULTILINE)}
    if "Page" not in got:
        return None
    return int(got["Page"]), float(got.get("x", 0)), float(got.get("y", 0))


async def boxes_of(pdf: str, source: str, line: int) -> list[tuple[int, tuple[float, float, float, float]]]:
    """[(page, box)] for everything a source line typeset, in PDF points."""
    run = await run_tool("synctex", "view", "-i", f"{line}:0:{source}", "-o", pdf, timeout=8)
    out, got = [], {}
    for key, value in re.findall(r"^(Page|h|v|W|H):(-?[\d.]+)$", run.out, re.MULTILINE):
        got[key] = float(value)
        if key == "H" and len(got) == 5:
            x, y = got["h"], got["v"]
            out.append((int(got["Page"]), (x, y - got["H"], x + got["W"], y)))
            got = {}
    return out


# ── latexdiff ─────────────────────────────────────────────────────────────────


async def latexdiff(old_root: str, new_root: str) -> tuple[str, str]:
    """(marked-up LaTeX, error). Both roots are flattened through their \\inputs."""
    run = await run_tool("latexdiff", "--flatten", old_root, new_root, timeout=60)
    if "\\begin{document}" not in run.out:
        return "", (run.err or "latexdiff produced no document").strip()[-400:]
    return run.out, ""


# ── package documentation ─────────────────────────────────────────────────────
_OPTION_RES = (
    re.compile(r"\\DeclareOption(?:X|Beamer)?\*?\s*(?:<[^>]*>)?\s*\{([A-Za-z][\w\- ]*)\}"),
    re.compile(r"\\Declare(?:Void|Bool|String|Local|Complementary)\w*Option\w*\s*(?:\[[^\]]*\])?\s*\{([\w\-]+)\}"),
    re.compile(r"\\define@(?:key|boolkey|choicekey)\*?\s*\{\w+\}\s*(?:\[[^\]]*\])?\s*\{([\w\-]+)\}"),
    # LaTeX3 keys: "group-digits .choices:nn = ..."
    re.compile(r"^\s*([a-z][a-z0-9\-]*(?: [a-z0-9\-]+)*)\s*\.[a-z_]+:[A-Za-z]", re.MULTILINE),
)
_COMMAND_RE = re.compile(
    r"\\(?:newcommand|DeclareRobustCommand|providecommand|NewDocumentCommand|"
    r"DeclareDocumentCommand|newrobustcmd|def|gdef|let)\*?\s*\{?\\([A-Za-z]+)(?![A-Za-z@])\}?\s*((?:\[[^\]]*\]){0,2})"
)
_ENV_RE = re.compile(r"\\(?:newenvironment|NewDocumentEnvironment)\*?\s*\{([\w*]+)\}")
PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][\w.\-]{0,60}$")


async def installed_file(name: str) -> str:
    """Path of a package or class in this TeX installation, or ""."""
    for ext in (".sty", ".cls"):
        run = await run_tool("kpsewhich", name + ext, timeout=10)
        if run.ok and run.out.strip():
            return run.out.strip().splitlines()[0]
    return ""


def describe_source(text: str) -> dict[str, list[str]]:
    """Options, public commands and environments a .sty/.cls declares."""
    body = re.sub(r"(?<!\\)%.*", "", text)
    options: list[str] = []
    for rx in _OPTION_RES:
        options += rx.findall(body)
    commands = [f"\\{n}{a}" for n, a in _COMMAND_RE.findall(body)]
    return {
        "options": sorted(set(o.strip() for o in options)),
        "commands": sorted(set(commands)),
        "environments": sorted(set(_ENV_RE.findall(body))),
    }
