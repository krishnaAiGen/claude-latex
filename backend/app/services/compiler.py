import asyncio
import logging
import os
import re
import shutil
import signal
from dataclasses import dataclass, field

import sentry_sdk

from app.config import settings
from app.services.s3_store import sync_to_cache

logger = logging.getLogger(__name__)


@dataclass
class CompilationError:
    line: int | None
    message: str
    file: str | None = None


@dataclass
class CompilationResult:
    success: bool
    pdf_path: str | None = None
    log: str = ""
    errors: list[CompilationError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Page count, parsed from the log's "Output written on ... (N pages" line.
    # Read from the log rather than the PDF so it needs no extra dependency and
    # no second process. None when the compile produced no PDF.
    pages: int | None = None
    # Project-relative path of the .tex that was ACTUALLY compiled (after
    # target resolution). The S3 writeback must use this — re-resolving the
    # target after the fact is what used to resurrect deleted main.tex files.
    tex_rel_path: str | None = None
    # S3 ETag of that .tex as observed by sync_to_cache at compile start
    # (None = object absent). Lets the writeback skip its S3 write when a
    # concurrent save changed the object mid-compile (compare-and-swap).
    s3_etag_before: str | None = None
    # Project-relative path of the file `latex_content` belongs to. Differs from
    # `tex_rel_path` when a chapter was open and its ROOT document was compiled.
    # The source writeback must use this one: writing the chapter's text to
    # `tex_rel_path` would overwrite the root document with it.
    content_rel_path: str | None = None


_PAGES_RE = re.compile(r"Output written on\s+\S+\s+\((\d+)\s+pages?", re.IGNORECASE)


def parse_page_count(log: str) -> int | None:
    """Pages in the produced PDF, from the log line pdflatex always emits:

        Output written on main.pdf (7 pages, 123456 bytes).

    The LAST match wins: latexmk runs pdflatex several times to settle
    references, and only the final pass reflects the finished document.
    """
    matches = _PAGES_RE.findall(log or "")
    if not matches:
        return None
    try:
        return int(matches[-1])
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return None


# LaTeX's own verdict on whether references resolved. Authoritative in a way
# static analysis cannot be: it is the engine reporting what it could not link.
_UNDEF_CITATION_RE = re.compile(r"Citation [`'\"]([^'\"`]+)['\"`] on page \S+ undefined")
_UNDEF_REFERENCE_RE = re.compile(r"Reference [`'\"]([^'\"`]+)['\"`] on page \S+ undefined")

# Start of one pdflatex run inside a latexmk log.
_PASS_BOUNDARY_RE = re.compile(r"^Latexmk: applying rule '(?:pdf|lua|xe)?latex", re.MULTILINE)


def final_pass(log: str) -> str:
    """The LAST pdflatex run's slice of a latexmk log (the whole log when there
    are no pass markers, e.g. the bare-pdflatex fallback).

    Everything about reference resolution is only true of the final pass. A
    latexmk run is pdflatex → bibtex → pdflatex → bibtex → pdflatex, and the
    FIRST pass necessarily reports every citation undefined — bibtex has not run
    yet, so there is no .bbl to link against. Reading those early warnings as the
    document's state is how a fully-resolved paper gets reported as "25 undefined
    citations" with a .bbl sitting right there holding all 25 entries.
    """
    if not log:
        return ""
    starts = [m.start() for m in _PASS_BOUNDARY_RE.finditer(log)]
    return log[starts[-1]:] if starts else log


# "Overfull \hbox (124.96762pt too wide) in paragraph at lines 9--17", and the
# `alignment` variant TeX emits for a tabular.
_OVERFULL_RE = re.compile(
    r"Overfull \\hbox \(([\d.]+)pt too wide\)(?: in \w+)?(?: at lines? ([\d-]+))?"
)

# Below this, an overfull box is typographic noise — a justified line a couple of
# points long, which every real document has dozens of. Above it, something is
# sticking into the margin: a table wider than the text block, an unbroken url, a
# verbatim line. The table that shipped visibly broken in a live run measured
# 124.97pt, roughly 4cm past the margin.
OVERFULL_REPORT_PT = 20.0


def parse_overfull(log: str, min_pt: float = OVERFULL_REPORT_PT) -> list[tuple[float, str]]:
    """Significant overfull boxes from the FINAL pass, widest first.

    This is the check that catches a table too wide for the page — the most
    common way a document compiles cleanly and still reaches the reader broken.
    Nothing else in the pipeline sees it: it is not an error, so `parse_latex_log`
    files it under warnings that no caller reads; and it typically overflows the
    text MARGIN without crossing the paper edge, so `pdf_inspect`'s geometric
    check cannot see it either. The engine measures it for us, in points.
    """
    out: list[tuple[float, str]] = []
    seen: set[tuple[float, str]] = set()
    for m in _OVERFULL_RE.finditer(final_pass(log or "")):
        try:
            pt = float(m.group(1))
        except (TypeError, ValueError):  # pragma: no cover - defensive
            continue
        if pt < min_pt:
            continue
        where = f"lines {m.group(2)}" if m.group(2) else "location not reported"
        key = (round(pt, 2), where)
        if key not in seen:
            seen.add(key)
            out.append((pt, where))
    out.sort(key=lambda x: -x[0])
    return out


def parse_undefined(log: str) -> tuple[list[str], list[str]]:
    """(undefined citation keys, undefined reference labels), de-duplicated.

    Read from the FINAL pass only — see `final_pass`. These are what will
    actually render as [?] and ?? in the PDF the user gets.
    """
    log = final_pass(log or "")
    cites, refs = [], []
    for key in _UNDEF_CITATION_RE.findall(log):
        if key not in cites:
            cites.append(key)
    for label in _UNDEF_REFERENCE_RE.findall(log):
        if label not in refs:
            refs.append(label)
    return cites, refs


_ERROR_LINE_RE = re.compile(r"^l\.(\d+)\s?(.*)$")


def _error_context(lines: list[str], i: int, message: str) -> tuple[str, int | None]:
    """(message, line) for the error at lines[i], read from TeX's `l.<n> <source>`
    echo a few lines below it.

    "Undefined control sequence." does not say WHICH one, so that is added.
    """
    if "Undefined control sequence" in message:
        # The first line of context stops right after it. The `l.<n>` line does too, except
        # inside an argument such as \footnote{...}, where it runs to the closing brace.
        first = next((x for x in lines[i + 1:i + 4] if x.strip()), "")
        if tokens := re.findall(r"\\(?:[A-Za-z@]+|.)", first):
            message = f"{message.rstrip('.')}: {tokens[-1]}"
    for follow in lines[i + 1:i + 14]:
        if follow.startswith("!"):
            break
        m = _ERROR_LINE_RE.match(follow)
        if m:
            return message, int(m.group(1))
    return message, None


def _runaway(lines: list[str], i: int, message: str) -> str:
    """`message`, plus the text TeX was swallowing when a brace never closed. It reports
    those at the end of the file, with no line."""
    if "ended while scanning" in message or "Paragraph ended" in message:
        for j in range(i - 1, max(-1, i - 5), -1):
            if lines[j].startswith("Runaway ") and j + 1 < i:
                return f"{message.rstrip(' .')}. {_RUNAWAY}{lines[j + 1].removesuffix(chr(92) + 'ETC.')[:80]}"
    return message


_RUNAWAY = "A brace is never closed. The unclosed part starts: "


def _locate_runaway(message: str, root: str, project_dir: str) -> tuple[str, int] | None:
    """(file, line) where the text quoted by `_runaway` begins. TeX prints it with
    its own spacing, so compare without any."""
    _, found, start = message.partition(_RUNAWAY)
    want = re.sub(r"\s", "", start)[:30]
    if not found or len(want) < 6:
        return None
    for path, text in _included_files(root, project_dir).items():
        places = [i for i, c in enumerate(text) if not c.isspace()]
        at = "".join(text[i] for i in places).find(want)
        if at >= 0:
            return os.path.relpath(path, project_dir), text.count("\n", 0, places[at]) + 1
    return None


def parse_latex_log(log: str) -> tuple[list[CompilationError], list[str]]:
    """Errors and warnings from a compile log, DE-DUPLICATED.

    latexmk runs pdflatex up to three times and a source error reproduces on
    every one of them, so an undeduplicated list reports the same four errors
    twelve times — and `_COMPILE_MAX_ERRORS` then truncates the report to the
    first pass's worth, hiding the rest behind "and 8 more".
    """
    errors: list[CompilationError] = []
    warnings: list[str] = []
    seen_errors: set[tuple] = set()
    seen_warnings: set[str] = set()

    lines = log.split("\n")
    for i, line in enumerate(lines):
        error_match = re.match(r"^!\s+(.+)", line)
        if error_match:
            message, at = _error_context(lines, i, error_match.group(1))
            message = _runaway(lines, i, message)
            err = CompilationError(line=at, message=message)
            key = (err.file, err.line, err.message)
            if key not in seen_errors:
                seen_errors.add(key)
                errors.append(err)
            continue

        line_error = re.match(r"^(.+):(\d+):\s+(.+)", line)
        if line_error:
            message, _ = _error_context(lines, i, line_error.group(3))
            message = _runaway(lines, i, message)
            err = CompilationError(
                file=line_error.group(1).removeprefix("./"),
                line=int(line_error.group(2)),
                message=message,
            )
            key = (err.file, err.line, err.message)
            if key not in seen_errors:
                seen_errors.add(key)
                errors.append(err)
            continue

        if "Warning:" in line:
            w = line.strip()
            if w not in seen_warnings:
                seen_warnings.add(w)
                warnings.append(w)

    return errors, warnings


def _extract_error_summary(log: str) -> str:
    """Extract meaningful error lines from a log when structured parsing finds nothing."""
    error_keywords = re.compile(r"error|fatal|not found|undefined|missing|emergency stop", re.IGNORECASE)
    relevant = [ln.strip() for ln in log.splitlines() if ln.strip() and error_keywords.search(ln)]
    if relevant:
        return "\n".join(relevant[:8])
    # Fallback: last non-empty lines
    tail = [ln.strip() for ln in log.splitlines() if ln.strip()][-8:]
    return "\n".join(tail) if tail else "Compilation failed (no log output)"


def get_cache_dir(user_id: str, project_id: str) -> str:
    cache = os.path.join(str(settings.storage_dir), "cache", user_id, project_id)
    os.makedirs(cache, exist_ok=True)
    return cache


def _relocate_outputs(flat_pdf_path: str, pdf_path: str) -> None:
    """Copy a subdir target's FLAT latexmk outputs (PDF + synctex) to their
    project-relative locations. Copy, not move: the flat copy keeps latexmk's
    up-to-date bookkeeping intact for the next run.

    Legacy path. latexmk now writes into the target's own directory, so this only
    fires for artifacts left by the old flat -outdir layout."""
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    shutil.copyfile(flat_pdf_path, pdf_path)
    flat_synctex = os.path.splitext(flat_pdf_path)[0] + ".synctex.gz"
    if os.path.exists(flat_synctex):
        shutil.copyfile(flat_synctex, os.path.splitext(pdf_path)[0] + ".synctex.gz")


def _write_tex_file(tex_path: str, latex_content: str) -> None:
    """Pure blocking I/O: ensure parent dir + write normalized LaTeX. Offloaded via to_thread."""
    os.makedirs(os.path.dirname(tex_path), exist_ok=True)
    with open(tex_path, "w", encoding="utf-8") as f:
        f.write(latex_content.replace("\r\n", "\n").replace("\r", "\n"))


def _find_main_tex(work_dir: str) -> str:
    """Auto-detect the main .tex file — the one containing \\begin{document}.

    Priority: main.tex > largest file with \\begin{document} > first .tex file.
    """
    abs_dir = os.path.abspath(work_dir)
    main_path = os.path.join(abs_dir, "main.tex")

    # If main.tex exists, always use it
    if os.path.exists(main_path):
        return main_path

    # Scan all .tex files for \begin{document}
    candidates = []
    for root, _, files in os.walk(abs_dir):
        for f in files:
            if f.endswith(".tex"):
                full = os.path.join(root, f)
                try:
                    content = open(full, "r", encoding="utf-8", errors="replace").read()
                    if r"\begin{document}" in content:
                        candidates.append((full, len(content)))
                except Exception:
                    pass

    if candidates:
        # Pick the largest one (most likely the main document, not a sub-file)
        candidates.sort(key=lambda x: x[1], reverse=True)
        print(f"[compiler] Auto-detected main tex: {candidates[0][0]} ({candidates[0][1]} chars)")
        return candidates[0][0]

    # Fallback: any .tex file
    for root, _, files in os.walk(abs_dir):
        for f in files:
            if f.endswith(".tex"):
                return os.path.join(root, f)

    return main_path  # will fail with "not found" — expected


_INCLUDE_RE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")
_MAGIC_ROOT_RE = re.compile(r"^\s*%\s*!\s*T[eE]X\s+root\s*=\s*(\S.*?)\s*$", re.MULTILINE)
_MAGIC_PROGRAM_RE = re.compile(
    r"^\s*%\s*!\s*T[eE]X\s+(?:TS-)?program\s*=\s*(\w+)", re.MULTILINE | re.IGNORECASE
)
_PACKAGE_RE = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_LUA_ONLY = {"luacode", "luatexja", "luamplib", "lua-ul", "luatexbase"}
_XE_OR_LUA = {"fontspec", "xecjk", "polyglossia", "unicode-math", "mathspec", "xltxtra"}
# A document that tests for its engine already handles pdfLaTeX; leave it there.
_ENGINE_TEST_RE = re.compile(r"\\if(?:xetex|luatex|pdftex|tutex|XeTeX|LuaTeX|PDFTeX|TUTeX)\b")


def _read_tex(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _uncomment(text: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", text)


def _is_root_document(text: str) -> bool:
    body = _uncomment(text)
    return "\\documentclass" in body or "\\begin{document}" in body


def _included_files(root: str, project_dir: str) -> dict[str, str]:
    """{absolute path: text} of `root` and every .tex it pulls in, transitively.
    Never follows a path out of the project."""
    base = os.path.abspath(project_dir)
    root = os.path.abspath(root)
    root_dir = os.path.dirname(root)
    out: dict[str, str] = {}
    queue = [root]
    while queue:
        path = queue.pop()
        if path in out or not os.path.isfile(path):
            continue
        out[path] = _read_tex(path)
        for name in _INCLUDE_RE.findall(_uncomment(out[path])):
            name = name.strip()
            for d in (root_dir, os.path.dirname(path), base):
                for cand in (os.path.join(d, name), os.path.join(d, name + ".tex")):
                    cand = os.path.abspath(cand)
                    if cand.startswith(base + os.sep) and os.path.isfile(cand):
                        queue.append(cand)
                        break
                else:
                    continue
                break
    return out


def resolve_root_document(cache_dir: str, tex_path: str) -> str:
    """The document that has to be compiled for `tex_path` to appear in a PDF.

    A chapter has no \\documentclass, so compiling it alone can only fail with
    "Missing \\begin{document}". Order: the file itself when it is a document; its
    `% !TEX root` comment; a document that \\inputs it; the project's main
    document; otherwise the file unchanged.
    """
    base = os.path.abspath(cache_dir)
    tex_path = os.path.abspath(tex_path)
    text = _read_tex(tex_path)
    if not text or _is_root_document(text):
        return tex_path

    magic = _MAGIC_ROOT_RE.search(text)
    if magic:
        cand = os.path.abspath(os.path.join(os.path.dirname(tex_path), magic.group(1)))
        if cand.startswith(base + os.sep) and os.path.isfile(cand):
            return cand

    main = os.path.abspath(_find_main_tex(base))
    roots = [main] if _is_root_document(_read_tex(main)) else []
    for folder, _, names in os.walk(base):
        for name in sorted(names):
            path = os.path.join(folder, name)
            if name.endswith(".tex") and path != main and _is_root_document(_read_tex(path)):
                roots.append(path)
    for root in roots:
        if tex_path in _included_files(root, base):
            return root
    return roots[0] if roots and roots[0] == main else tex_path


def detect_engine(tex_path: str, project_dir: str) -> str:
    """"pdflatex", "xelatex" or "lualatex" for this document.

    pdfLaTeX unless the document says otherwise: a `% !TEX program` comment, or a
    package that refuses to run on pdfLaTeX (fontspec and friends abort at once).
    """
    files = _included_files(tex_path, project_dir)
    magic = _MAGIC_PROGRAM_RE.search(files.get(os.path.abspath(tex_path), ""))
    if magic and magic.group(1).lower() in ("pdflatex", "xelatex", "lualatex"):
        return magic.group(1).lower()
    text = "\n".join(_uncomment(t) for t in files.values())
    if _ENGINE_TEST_RE.search(text):
        return "pdflatex"
    packages = {
        p.strip().lower() for group in _PACKAGE_RE.findall(text) for p in group.split(",")
    }
    if packages & _LUA_ONLY:
        return "lualatex"
    return "xelatex" if packages & _XE_OR_LUA else "pdflatex"


_LATEXMK_ENGINE_FLAG = {"pdflatex": "-pdf", "xelatex": "-pdfxe", "lualatex": "-pdflua"}


def _search_path_env(run_dir: str, project_root: str) -> dict[str, str] | None:
    """Environment that keeps the PROJECT ROOT on kpathsea's search path when the
    compile runs in a subdirectory.

    Returns None for a root-level target — nothing to add, so the child just
    inherits the parent environment.

    Each variable is set to "<cwd>:<project root>:", and the trailing separator is
    load-bearing: to kpathsea an empty element means "and the built-in defaults
    here". Without it the run would lose every system .sty/.bst and fail far worse
    than the missing-figure bug this is guarding.
    """
    if os.path.abspath(run_dir) == os.path.abspath(project_root):
        return None
    env = dict(os.environ)
    prefix = os.pathsep.join([".", os.path.abspath(project_root)])
    # TEXINPUTS: \input, \usepackage, \includegraphics. BIBINPUTS: .bib.
    # BSTINPUTS: .bst styles (a project-local IEEEtran.bst is common).
    for var in ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS"):
        prev = env.get(var, "")
        env[var] = f"{prefix}{os.pathsep}{prev}" if prev else f"{prefix}{os.pathsep}"
    return env


def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """SIGKILL proc's whole process group (it was started with
    start_new_session=True, so its pgid is its pid). Falls back to killing just
    proc if the group is already gone."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        proc.kill()


async def _run_pdflatex(work_dir: str, tex_file: str | None = None) -> tuple[int, str]:
    """Run latexmk (like Overleaf) to compile LaTeX with automatic multi-pass.

    The run happens IN THE TARGET .TEX'S OWN DIRECTORY, not the project root.
    Every path inside a .tex — \\bibliography{icc_ref}, \\includegraphics{fig.pdf},
    \\input{...} — is resolved by kpathsea relative to the CURRENT WORKING
    DIRECTORY. Compiling `ICC v2/paper.tex` from the project root therefore could
    not see `ICC v2/icc_ref.bib` or `ICC v2/fig_*.pdf`, and the compile reported
    every citation undefined and every figure missing — files that were sitting
    right next to the .tex the whole time. That is the same reason Overleaf makes
    you designate a root file: the document's directory IS its resolution base.

    `-outdir` follows the cwd, so aux/bbl/log/pdf land next to the source, which is
    also where bibtex must find the .bib and where `compile_latex` expects the PDF.

    The project root stays on the search path via TEXINPUTS/BIBINPUTS, so a subdir
    document that references a shared root-level `figures/` or `references.bib`
    (which DID resolve under the old root-cwd behaviour) keeps working. Nearest
    wins: the document's own directory is searched first.
    """
    abs_dir = os.path.abspath(work_dir)
    # _find_main_tex walks the dir and reads .tex files — off the loop (short-circuits if tex_file given).
    target = tex_file or await asyncio.to_thread(_find_main_tex, abs_dir)
    # For a root-level target this is exactly the old behaviour (run_dir == abs_dir).
    run_dir = os.path.dirname(os.path.abspath(target)) or abs_dir
    engine = await asyncio.to_thread(detect_engine, os.path.join(run_dir, os.path.basename(target)), abs_dir)
    target = os.path.basename(target)
    # TeX wraps log lines at 79 columns, which cuts paths and messages in half and
    # makes them unparseable. This only affects the log.
    env = {**(_search_path_env(run_dir, abs_dir) or os.environ), "max_print_line": "1000"}
    latexmk_bin = shutil.which("latexmk")

    # `-no-shell-escape` is the safe default: `\write18{cmd}` becomes a TeX error
    # instead of a real shell exec. If you genuinely need shell-escape for a
    # package like `minted`, `gnuplot`, or `epstopdf`, swap to `-shell-restricted`
    # (allowlist of kpathsea-approved binaries only) — never re-enable
    # `-shell-escape` without a sandboxed compile container.
    #
    # `start_new_session=True` puts latexmk and every pdflatex/bibtex it spawns
    # in their own process group so a timeout can kill the whole tree. Killing
    # only latexmk orphaned a looping pdflatex that pinned prod CPU at 100% for
    # 63 days (Oct–Dec 2026) and ran up T3 unlimited-credit charges.
    if latexmk_bin:
        proc = await asyncio.create_subprocess_exec(
            latexmk_bin,
            _LATEXMK_ENGINE_FLAG[engine],
            "-f",
            "-g",
            "-interaction=nonstopmode",
            # Errors as `file:line: message` — otherwise the log never says which
            # file of a multi-file project an error is in.
            "-file-line-error",
            "-no-shell-escape",
            "-synctex=1",
            "-outdir=" + run_dir,
            target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=run_dir,
            env=env,
            start_new_session=True,
        )
    else:
        pdflatex_bin = shutil.which(engine) or f"/usr/bin/{engine}"
        proc = await asyncio.create_subprocess_exec(
            pdflatex_bin,
            "-interaction=nonstopmode",
            "-file-line-error",
            "-no-shell-escape",
            "-synctex=1",
            "-output-directory", run_dir,
            target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=run_dir,
            env=env,
            start_new_session=True,
        )

    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(),
            timeout=settings.compile_timeout_seconds,
        )
    except asyncio.TimeoutError:
        _kill_process_tree(proc)
        await proc.wait()
        return -1, "Compilation timed out"

    output = stdout.decode("utf-8", errors="replace")
    err = stderr.decode("utf-8", errors="replace")
    return proc.returncode or 0, output + err


def _resolve_compile_target(cache_dir: str, file_path: str | None) -> str:
    """Resolve which .tex file to compile, with path-traversal safety.

    When `file_path` is provided (collaborative compile from a specific
    active file in the editor), validate it stays inside cache_dir and use
    it as the entry point. If it doesn't end in .tex, or escapes the cache,
    fall back to `_find_main_tex` — the caller's pdflatex run then targets
    the project's canonical main file rather than refusing outright.
    """
    abs_cache = os.path.abspath(cache_dir)
    if file_path and file_path.lower().endswith(".tex"):
        candidate = os.path.abspath(os.path.join(abs_cache, file_path))
        # Block .. and absolute-path escapes — candidate must live inside the cache.
        if (candidate == abs_cache or candidate.startswith(abs_cache + os.sep)):
            return candidate
    return _find_main_tex(abs_cache)


async def compile_latex(
    user_id: str,
    project_id: str,
    latex_content: str | None = None,
    file_path: str | None = None,
    clean: bool = False,
) -> CompilationResult:
    """Compile a project's .tex to PDF.

    `clean=True` is the HARD COMPILE: throw the whole cache directory away first,
    so the run redownloads every file from S3 and starts with no .aux, .bbl,
    .fdb_latexmk or previous .pdf. It exists because an incremental build has
    several ways to be quietly wrong that no amount of recompiling fixes —
    latexmk's bookkeeping deciding nothing changed, a .bbl left from when the
    bibliography lived elsewhere, an .aux still naming a file that has since
    moved, or a deleted file surviving in the cache. The evidence for all of
    those looks identical to the user: "I edited it and the PDF didn't change."
    Slower (a full download plus every pass from scratch), so it is a choice.
    """
    if clean:
        # Blow away the cache dir ENTIRELY, including .manifest.json — that is
        # what makes the next sync a full download rather than a diff against a
        # manifest that may itself be the thing that is wrong. S3 is the
        # authoritative store; anything only in the cache was derived.
        logger.info("[compile] hard compile: clearing cache for project %s", project_id)
        await asyncio.to_thread(clear_cache, user_id, project_id)
    cache_dir = get_cache_dir(user_id, project_id)

    # Sync project files from S3 to cache (manifest-based: only downloads changed/new files).
    # boto3 is synchronous — run it in a thread so it doesn't freeze the event loop
    # (and stall every other request) while listing/downloading from S3.
    s3_state = await asyncio.to_thread(sync_to_cache, user_id, project_id, cache_dir)

    try:
        # Resolve compile target: explicit file_path if safe, else auto-detect.
        content_path = _resolve_compile_target(cache_dir, file_path)
        content_rel = os.path.relpath(content_path, cache_dir)
        # The ETag guards the SOURCE writeback, so it belongs to the edited file.
        s3_etag_before = s3_state.get(content_rel)
        if latex_content:
            await asyncio.to_thread(_write_tex_file, content_path, latex_content)
        # An open chapter is compiled through the document that includes it.
        # Resolved after the write above, so a \\documentclass typed a moment ago
        # counts.
        tex_path = await asyncio.to_thread(resolve_root_document, cache_dir, content_path)
        rel_tex = os.path.relpath(tex_path, os.path.abspath(cache_dir))
        # latexmk now runs IN the target's own directory (see _run_pdflatex), so
        # its outputs land next to the .tex — which is exactly the project-relative
        # path GET /pdf and the S3 sync address PDFs by.
        pdf_path = os.path.join(cache_dir, os.path.splitext(rel_tex)[0] + ".pdf")
        # The OLD layout: a flat -outdir=<cache_dir> put every PDF at
        # <cache_dir>/<basename>.pdf. Kept as a read-only fallback so a project
        # whose last successful compile predates this change still has its PDF
        # found; nothing writes here for subdir targets any more.
        flat_pdf_path = os.path.join(cache_dir, os.path.basename(rel_tex).rsplit(".", 1)[0] + ".pdf")

        # Write content to the resolved target file. For non-main targets the
        # parent directory may not exist in cache (sync_to_cache only creates
        # dirs for files that exist in S3), so ensure it before writing.
        #
        # Empty/None latex_content means "use whatever sync_to_cache just put
        # on disk" — without this guard a cold-start compile (where the CRDT
        # entry for this file hasn't been seeded yet) would blank main.tex
        # with an empty string and pdflatex would emergency-stop. (The write
        # itself happens above, before the root document is resolved.)

        if not os.path.exists(tex_path):
            return CompilationResult(
                success=False,
                errors=[CompilationError(line=None, message="No .tex file found in project")],
            )

        # First pass
        returncode, log_text = await _run_pdflatex(cache_dir, tex_path)

        if returncode == -1:
            return CompilationResult(
                success=False,
                log="Compilation timed out",
                errors=[CompilationError(
                    line=None,
                    message=f"Compilation timed out after {settings.compile_timeout_seconds}s",
                )],
                tex_rel_path=rel_tex,
                s3_etag_before=s3_etag_before,
                content_rel_path=content_rel,
            )

        # Second pass only if needed — MUST reuse the pass-1 target. Passing
        # no target here used to re-run _find_main_tex, which could compile a
        # completely different file (main.tex) than the one the user asked for.
        if "Rerun" in log_text or "rerun" in log_text:
            returncode, log_text = await _run_pdflatex(cache_dir, tex_path)

        _, warnings = parse_latex_log(log_text)
        # Errors from the LAST pass: that is the one that produced the PDF.
        errors, _ = parse_latex_log(final_pass(log_text))
        run_rel = os.path.dirname(rel_tex)
        for e in errors:
            # TeX names files relative to the directory it ran in.
            if e.file and not os.path.isabs(e.file):
                e.file = os.path.normpath(os.path.join(run_rel, e.file))
            if spot := _locate_runaway(e.message, tex_path, os.path.abspath(cache_dir)):
                e.file, e.line = spot

        # Back-compat only: a compile that still produced flat outputs (the bare
        # `pdflatex` fallback with an older cache, or a stale pre-change artifact)
        # gets copied to the project-relative location. Guarded on pdf_path being
        # absent so a fresh in-directory PDF is never overwritten by an old one.
        if (
            os.path.dirname(rel_tex)
            and not os.path.exists(pdf_path)
            and os.path.exists(flat_pdf_path)
        ):
            await asyncio.to_thread(_relocate_outputs, flat_pdf_path, pdf_path)

        if os.path.exists(pdf_path):
            return CompilationResult(
                success=True,
                pdf_path=pdf_path,
                log=log_text,
                errors=errors,
                warnings=warnings,
                pages=parse_page_count(log_text),
                tex_rel_path=rel_tex,
                s3_etag_before=s3_etag_before,
                content_rel_path=content_rel,
            )
        else:
            return CompilationResult(
                success=False,
                log=log_text,
                errors=errors or [CompilationError(line=None, message=_extract_error_summary(log_text))],
                warnings=warnings,
                tex_rel_path=rel_tex,
                s3_etag_before=s3_etag_before,
                content_rel_path=content_rel,
            )

    except FileNotFoundError:
        return CompilationResult(
            success=False,
            log="pdflatex not found",
            errors=[CompilationError(
                line=None,
                message="pdflatex is not installed on the server.",
            )],
        )
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.exception("Unexpected compiler failure")
        return CompilationResult(
            success=False,
            log="Internal compiler error",
            errors=[CompilationError(line=None, message="Something went wrong. Please try again later.")],
        )


def clear_cache(user_id: str, project_id: str) -> None:
    cache = os.path.join(str(settings.storage_dir), "cache", user_id, project_id)
    if os.path.exists(cache):
        shutil.rmtree(cache, ignore_errors=True)
