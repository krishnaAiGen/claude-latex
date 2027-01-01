import asyncio
import posixpath
import re
from datetime import datetime, timezone

from app.services.s3_store import read_file_text, write_file_text, list_files


def read_document(user_id: str, project_id: str) -> tuple[str, str]:
    content = read_file_text(user_id, project_id, "main.tex")
    now = datetime.now(timezone.utc).isoformat()
    return content, now


def _flatten_tex_paths(nodes: list[dict]) -> list[tuple[str, int]]:
    """Depth-first collect (path, size) for every .tex file in a file tree."""
    out: list[tuple[str, int]] = []
    for n in nodes:
        if n.get("type") == "folder":
            out.extend(_flatten_tex_paths(n.get("children") or []))
        elif n.get("path", "").lower().endswith(".tex"):
            out.append((n["path"], n.get("size", 0)))
    return out


def resolve_primary_tex_path(
    user_id: str, project_id: str, preferred: str | None = None,
    _tex: list[tuple[str, int]] | None = None,
) -> str:
    """Pick the project's primary .tex file. Mirrors the compiler's precedence so
    the agent and the compiler target the same file when main.tex was renamed:

      preferred (the open/active file, if a .tex) > main.tex > a .tex containing
      \\documentclass/\\begin{document} (largest first) > largest .tex.

    Falls back to "main.tex" only when the project has no .tex at all (the read
    then raises FileNotFoundError, exactly as before).

    `_tex` lets a caller that already listed the project reuse that listing
    (each list_files is an S3 round trip)."""
    tex = _tex if _tex is not None else _flatten_tex_paths(list_files(user_id, project_id))
    names = [p for p, _ in tex]

    if preferred and preferred.lower().endswith(".tex") and preferred in names:
        return preferred
    if "main.tex" in names:
        return "main.tex"
    if not tex:
        return "main.tex"
    if len(tex) == 1:
        return tex[0][0]
    for path, _ in sorted(tex, key=lambda x: -x[1]):  # largest first
        try:
            content = read_file_text(user_id, project_id, path)
        except Exception:
            continue
        if "\\documentclass" in content or "\\begin{document}" in content:
            return path
    return max(tex, key=lambda x: x[1])[0]


def resolve_primary_tex_path_or_none(
    user_id: str, project_id: str, preferred: str | None = None
) -> str | None:
    """Like resolve_primary_tex_path, but returns None when the project has
    no .tex files at all (instead of the literal "main.tex" fallback). Used
    by the delete endpoint so the client can distinguish "retarget to this
    file" from "nothing left to edit"."""
    tex = _flatten_tex_paths(list_files(user_id, project_id))
    if not tex:
        return None
    return resolve_primary_tex_path(user_id, project_id, preferred, _tex=tex)


def read_primary_document(
    user_id: str, project_id: str, preferred: str | None = None
) -> tuple[str, str, str]:
    """Like read_document, but targets the resolved primary .tex (not hardcoded
    main.tex). Returns (content, iso_timestamp, resolved_path)."""
    path = resolve_primary_tex_path(user_id, project_id, preferred)
    content = read_file_text(user_id, project_id, path)
    now = datetime.now(timezone.utc).isoformat()
    return content, now, path


_INPUT = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")
_COMMENT = re.compile(r"(?<!\\)%")


def read_whole_paper(user_id: str, project_id: str) -> str:
    """The primary .tex with every \\input, \\include and \\subfile put in its place.
    A file that can't be read leaves its command as it was."""
    def expand(text: str, above: tuple[str, ...]) -> str:
        def put(m: re.Match) -> str:
            name = m[1].strip()
            name = name if name.endswith(".tex") else name + ".tex"
            # LaTeX looks from the root file; \\subfile projects also write paths from the file itself.
            for near in dict.fromkeys((above[0], above[-1])):
                path = posixpath.normpath(posixpath.join(posixpath.dirname(near), name))
                if path in above or path.startswith(("..", "/")):
                    continue
                try:
                    return expand(read_file_text(user_id, project_id, path), (*above, path))
                except Exception:
                    continue
            return m[0]

        lines = []
        for line in text.split("\n"):
            comment = _COMMENT.search(line)
            live = line[:comment.start()] if comment else line
            lines.append(_INPUT.sub(put, live) + line[len(live):])
        return "\n".join(lines)

    text, _, root = read_primary_document(user_id, project_id)
    return expand(text, (root,))


def write_document(user_id: str, project_id: str, content: str) -> str:
    write_file_text(user_id, project_id, "main.tex", content)
    now = datetime.now(timezone.utc).isoformat()
    return now


# Async wrappers — run the synchronous boto3 read/write on a worker thread so
# callers in async code don't block the event loop.
async def aread_document(user_id: str, project_id: str) -> tuple[str, str]:
    return await asyncio.to_thread(read_document, user_id, project_id)


async def aread_whole_paper(user_id: str, project_id: str) -> str:
    return await asyncio.to_thread(read_whole_paper, user_id, project_id)


async def aread_primary_document(
    user_id: str, project_id: str, preferred: str | None = None
) -> tuple[str, str, str]:
    return await asyncio.to_thread(read_primary_document, user_id, project_id, preferred)


async def awrite_document(user_id: str, project_id: str, content: str) -> str:
    return await asyncio.to_thread(write_document, user_id, project_id, content)
