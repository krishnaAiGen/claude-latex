import asyncio
import logging
import os
import re
import shutil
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


def parse_undefined(log: str) -> tuple[list[str], list[str]]:
    """(undefined citation keys, undefined reference labels), de-duplicated."""
    log = log or ""
    cites, refs = [], []
    for key in _UNDEF_CITATION_RE.findall(log):
        if key not in cites:
            cites.append(key)
    for label in _UNDEF_REFERENCE_RE.findall(log):
        if label not in refs:
            refs.append(label)
    return cites, refs


def parse_latex_log(log: str) -> tuple[list[CompilationError], list[str]]:
    errors: list[CompilationError] = []
    warnings: list[str] = []

    for line in log.split("\n"):
        error_match = re.match(r"^!\s+(.+)", line)
        if error_match:
            errors.append(CompilationError(line=None, message=error_match.group(1)))
            continue

        line_error = re.match(r"^(.+):(\d+):\s+(.+)", line)
        if line_error:
            errors.append(
                CompilationError(
                    file=line_error.group(1),
                    line=int(line_error.group(2)),
                    message=line_error.group(3),
                )
            )
            continue

        if "Warning:" in line:
            warnings.append(line.strip())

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
    """Copy a subdir target's flat latexmk outputs (PDF + synctex) to their
    project-relative locations. Copy, not move: the flat copy keeps latexmk's
    up-to-date bookkeeping intact for the next run."""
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


async def _run_pdflatex(work_dir: str, tex_file: str | None = None) -> tuple[int, str]:
    """Run latexmk (like Overleaf) to compile LaTeX with automatic multi-pass."""
    abs_dir = os.path.abspath(work_dir)
    # _find_main_tex walks the dir and reads .tex files — off the loop (short-circuits if tex_file given).
    target = tex_file or await asyncio.to_thread(_find_main_tex, abs_dir)
    latexmk_bin = shutil.which("latexmk")

    # `-no-shell-escape` is the safe default: `\write18{cmd}` becomes a TeX error
    # instead of a real shell exec. If you genuinely need shell-escape for a
    # package like `minted`, `gnuplot`, or `epstopdf`, swap to `-shell-restricted`
    # (allowlist of kpathsea-approved binaries only) — never re-enable
    # `-shell-escape` without a sandboxed compile container.
    if latexmk_bin:
        proc = await asyncio.create_subprocess_exec(
            latexmk_bin,
            "-pdf",
            "-f",
            "-g",
            "-interaction=nonstopmode",
            "-no-shell-escape",
            "-synctex=1",
            "-outdir=" + abs_dir,
            target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=abs_dir,
        )
    else:
        pdflatex_bin = shutil.which("pdflatex") or "/usr/bin/pdflatex"
        proc = await asyncio.create_subprocess_exec(
            pdflatex_bin,
            "-interaction=nonstopmode",
            "-no-shell-escape",
            "-synctex=1",
            "-output-directory", abs_dir,
            target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=abs_dir,
        )

    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(),
            timeout=settings.compile_timeout_seconds,
        )
    except asyncio.TimeoutError:
        proc.kill()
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
) -> CompilationResult:
    cache_dir = get_cache_dir(user_id, project_id)

    # Sync project files from S3 to cache (manifest-based: only downloads changed/new files).
    # boto3 is synchronous — run it in a thread so it doesn't freeze the event loop
    # (and stall every other request) while listing/downloading from S3.
    s3_state = await asyncio.to_thread(sync_to_cache, user_id, project_id, cache_dir)

    try:
        # Resolve compile target: explicit file_path if safe, else auto-detect.
        tex_path = _resolve_compile_target(cache_dir, file_path)
        rel_tex = os.path.relpath(tex_path, cache_dir)
        s3_etag_before = s3_state.get(rel_tex)
        # latexmk runs with a flat -outdir=<cache_dir>, so the PDF always
        # lands at <cache_dir>/<basename>.pdf regardless of the target's
        # subdirectory. For subdir targets we copy it to the project-relative
        # location after the run, because GET /pdf and the S3 sync both
        # address PDFs by the .tex file's relative path.
        flat_pdf_path = os.path.join(cache_dir, os.path.basename(rel_tex).rsplit(".", 1)[0] + ".pdf")
        pdf_path = os.path.join(cache_dir, os.path.splitext(rel_tex)[0] + ".pdf")

        # Write content to the resolved target file. For non-main targets the
        # parent directory may not exist in cache (sync_to_cache only creates
        # dirs for files that exist in S3), so ensure it before writing.
        #
        # Empty/None latex_content means "use whatever sync_to_cache just put
        # on disk" — without this guard a cold-start compile (where the CRDT
        # entry for this file hasn't been seeded yet) would blank main.tex
        # with an empty string and pdflatex would emergency-stop.
        if latex_content:
            await asyncio.to_thread(_write_tex_file, tex_path, latex_content)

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
            )

        # Second pass only if needed — MUST reuse the pass-1 target. Passing
        # no target here used to re-run _find_main_tex, which could compile a
        # completely different file (main.tex) than the one the user asked for.
        if "Rerun" in log_text or "rerun" in log_text:
            returncode, log_text = await _run_pdflatex(cache_dir, tex_path)

        errors, warnings = parse_latex_log(log_text)

        # Relocate flat outputs to the project-relative location for subdir
        # targets, so GET /pdf and the S3 sync find them where they expect.
        if os.path.dirname(rel_tex) and os.path.exists(flat_pdf_path):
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
            )
        else:
            return CompilationResult(
                success=False,
                log=log_text,
                errors=errors or [CompilationError(line=None, message=_extract_error_summary(log_text))],
                warnings=warnings,
                tex_rel_path=rel_tex,
                s3_etag_before=s3_etag_before,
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
