"""A paper as a text file the coding agent can read.

The LaTeX source is used whenever arXiv has it: text taken out of a PDF loses
the equations and tables, which are exactly what code has to follow. Otherwise
the PDF's text is used, page by page. Never cut short either way.
"""
from __future__ import annotations

import asyncio
import gzip
import io
import logging
import posixpath
import re
import tarfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import httpx

from app.services import arxiv_pdf
from app.services.executors import run_cpu
from app.services.openalex_pdf import download_pdf, is_openalex_content_url, resolve_pdf_url

logger = logging.getLogger("paper_source")

_MAX_DOWNLOAD = 50 * 1024 * 1024
_MAX_UNPACKED = 150 * 1024 * 1024
_MAX_TEX = 4 * 1024 * 1024
_MIN_BODY = 2000
_LOOKUP_TIMEOUT_S = 15.0

_ID = r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_ARXIV_LINK = re.compile(rf"(?:arxiv\.org/(?:abs|pdf|html|e-print|src)/|arxiv[.:]\s*){_ID}", re.IGNORECASE)
_ARXIV_BARE = re.compile(rf"^\s*{_ID}\s*$")


class PaperUnavailable(Exception):
    """No full text could be had. The message is meant for the user."""


@dataclass
class PaperInfo:
    title: str
    authors: str = ""
    year: int | None = None
    abstract: str = ""
    link: str = ""
    doi: str = ""


@dataclass
class PaperFile:
    path: str
    title: str
    content: str
    format: str  # "latex" | "text"

    @property
    def lines(self) -> int:
        return self.content.count("\n") + 1


def arxiv_id(*texts: str | None, typed: bool = False) -> str | None:
    """The arXiv id in a link or DOI; with `typed`, also one written by itself."""
    for text in texts:
        if match := _ARXIV_LINK.search(text or "") or (typed and _ARXIV_BARE.match(text or "")):
            return match.group(1)
    return None


# ── arXiv ────────────────────────────────────────────────────────────────────
async def arxiv_info(paper_id: str) -> PaperInfo | None:
    atom = "{http://www.w3.org/2005/Atom}"
    try:
        async with httpx.AsyncClient(timeout=_LOOKUP_TIMEOUT_S, follow_redirects=True) as client:
            await arxiv_pdf._throttle()
            resp = await client.get(arxiv_pdf._QUERY_URL, params={"id_list": paper_id},
                                    headers={"User-Agent": arxiv_pdf._UA})
            resp.raise_for_status()
            entry = ET.fromstring(resp.text).find(f"{atom}entry")
    except (httpx.HTTPError, ET.ParseError) as exc:
        logger.warning("arXiv lookup of %s failed: %r", paper_id, exc)
        return None
    title = " ".join((entry.findtext(f"{atom}title") or "").split()) if entry is not None else ""
    if not title or title == "Error":
        return None
    return PaperInfo(
        title=title,
        authors=", ".join(a.findtext(f"{atom}name") or "" for a in entry.findall(f"{atom}author")),
        year=int((entry.findtext(f"{atom}published") or "0")[:4]) or None,
        abstract=" ".join((entry.findtext(f"{atom}summary") or "").split()),
        link=f"https://arxiv.org/abs/{paper_id}",
    )


async def _download(url: str) -> bytes | None:
    data = bytearray()
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            await arxiv_pdf._throttle()
            async with client.stream("GET", url, headers={"User-Agent": arxiv_pdf._UA}) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes():
                    data += chunk
                    if len(data) > _MAX_DOWNLOAD:
                        return None
    except httpx.HTTPError as exc:
        logger.warning("download of %s failed: %r", url, exc)
        return None
    return bytes(data)


async def _arxiv_latex(paper_id: str) -> str | None:
    data = await _download(f"https://arxiv.org/e-print/{paper_id}")
    return await run_cpu(latex_from_bundle, data) if data else None


# ── LaTeX ────────────────────────────────────────────────────────────────────
_COMMENT = re.compile(r"(?<!\\)((?:\\\\)*)%.*")
_COMMENT_BLOCK = re.compile(r"\\begin\{comment\}.*?\\end\{comment\}", re.DOTALL)
_INPUT = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")


def latex_from_bundle(data: bytes) -> str | None:
    """The whole paper as one LaTeX text, or None if this isn't LaTeX source."""
    try:
        if data[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as zipped:
                data = zipped.read(_MAX_UNPACKED + 1)
            if len(data) > _MAX_UNPACKED:
                return None
        sources: dict[str, str] = {}
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
                for member in tar:
                    if member.isfile() and member.size <= _MAX_TEX and member.name.lower().endswith((".tex", ".ltx")):
                        sources[posixpath.normpath(member.name)] = _decode(tar.extractfile(member).read())
        except tarfile.ReadError:  # a paper of one file is sent as just that file
            if data[:4] != b"%PDF" and len(data) <= _MAX_TEX:
                sources["main.tex"] = _decode(data)
    except (OSError, EOFError, tarfile.TarError) as exc:
        logger.warning("unreadable arXiv source: %r", exc)
        return None

    clean = {name: _without_comments(text) for name, text in sources.items()}
    mains = [n for n, t in clean.items() if r"\begin{document}" in t]
    if not mains:
        return None
    # A bundle can hold a supplement or a poster too: the paper is the longest.
    text = max((_joined(name, clean) for name in mains), key=len)
    text = text.split(r"\end{document}")[0]
    # Some "sources" only wrap a finished PDF.
    if len(text.split(r"\begin{document}", 1)[-1]) < _MIN_BODY:
        return None
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def _decode(raw: bytes) -> str:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _without_comments(text: str) -> str:
    return _COMMENT_BLOCK.sub("", _COMMENT.sub(r"\1", text))


def _joined(name: str, sources: dict[str, str], above: tuple[str, ...] = ()) -> str:
    """`name` with the files it includes put in their places."""
    def included(match: re.Match) -> str:
        wanted = match.group(1).strip()
        for folder in ("", posixpath.dirname(name)):
            for ending in ("", ".tex"):
                path = posixpath.normpath(posixpath.join(folder, wanted + ending))
                if path in sources and path != name and path not in above:
                    return "\n" + _joined(path, sources, (*above, name)) + "\n"
        return match.group(0)

    return _INPUT.sub(included, sources[name]) if len(above) < 8 else sources[name]


# ── PDF ──────────────────────────────────────────────────────────────────────
def text_from_pdf(data: bytes) -> tuple[str, str]:
    """(the text, page by page; the title found in the file, if any)."""
    import pymupdf

    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise PaperUnavailable("This PDF is locked with a password.")
            pages = [page.get_text().strip() for page in doc]
            title = " ".join(((doc.metadata or {}).get("title") or "").split())
    except PaperUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever a broken file makes it raise
        raise PaperUnavailable("This PDF couldn't be read.") from exc
    if sum(map(len, pages)) < 200:
        raise PaperUnavailable("This PDF has no text in it. It may be a scan.")
    text = "\n\n".join(f"## Page {n}\n\n{page}" for n, page in enumerate(pages, 1) if page)
    return text.replace("\0", ""), title


# ── the file ─────────────────────────────────────────────────────────────────
def make_file(info: PaperInfo, text: str, format: str) -> PaperFile:
    title = " ".join(info.title.split()) or "Paper"
    about = [f"Title: {title}", f"Authors: {info.authors}" if info.authors else "",
             f"Year: {info.year}" if info.year else "", f"Link: {info.link}" if info.link else ""]
    if format == "latex":
        about.append("This is the paper's LaTeX source from arXiv, without its reference list and figures.")
        head = "\n".join(f"% {' '.join(line.split())}" for line in about if line)
    else:
        about.append("This is text taken from the PDF. Equations and tables may be garbled, and figures are missing.")
        head = "\n".join(f"> {' '.join(line.split())}  " for line in about if line)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].strip("-") or "paper"
    return PaperFile(path=f"papers/{slug}.{'tex' if format == 'latex' else 'md'}", title=title,
                     content=f"{head}\n\n{text}\n", format=format)


async def collect(info: PaperInfo, *, pdf: bytes | None = None, text: str | None = None) -> PaperFile:
    """The best full text there is. `pdf` and `text` are what we already hold."""
    found = arxiv_id(info.link, info.doi)
    pdf_url = None
    if not found:
        try:
            async with asyncio.timeout(_LOOKUP_TIMEOUT_S):
                pdf_url = await arxiv_pdf.resolve_arxiv_pdf(info.title)
        except TimeoutError:
            pass
        candidate = arxiv_id(pdf_url)
        # That lookup also accepts titles that merely begin alike.
        if candidate and (real := await arxiv_info(candidate)):
            if arxiv_pdf._norm_title(real.title) == arxiv_pdf._norm_title(info.title):
                found = candidate
        if not found:
            pdf_url = None
    if found and (latex := await _arxiv_latex(found)):
        return make_file(info, latex, "latex")
    if not pdf and not text:
        url = f"https://arxiv.org/pdf/{found}" if found else await resolve_pdf_url(info.doi or None, info.title)
        if url:
            pdf = await (download_pdf(url) if is_openalex_content_url(url) else arxiv_pdf.download_arxiv_pdf(url))
    if pdf:
        return make_file(info, (await run_cpu(text_from_pdf, pdf))[0], "text")
    if text:
        return make_file(info, text, "text")
    raise PaperUnavailable("There's no free full text of this paper. If you have the PDF, upload it instead.")
