"""Check that BibTeX entries describe papers that exist.

`citation_lint` proves every \\cite has an entry. It cannot tell whether the entry
is TRUE, and an invented reference is the most damaging thing a writing assistant
can leave in a paper. This looks each one up in Crossref, then OpenAlex.

"Not found" is not "fake": books, theses, software and very new preprints are
often missing from both. The report keeps the two apart.
"""
from __future__ import annotations

import asyncio
import difflib
import logging
import re
import unicodedata
from dataclasses import dataclass, field

import httpx

logger = logging.getLogger("bib_verify")

_ENTRY_RE = re.compile(r"@(\w+)\s*\{\s*([^,\s{}]+)\s*,")
_SKIP_TYPES = {"string", "comment", "preamble"}
# Kinds these indexes rarely hold; absence says nothing about them.
_OFTEN_ABSENT = {"misc", "online", "software", "manual", "techreport", "phdthesis",
                 "mastersthesis", "unpublished", "book", "booklet", "report", "thesis"}
_UA = {"User-Agent": "latex-editor/1.0"}
_GATE = asyncio.Semaphore(4)
SAME_TITLE = 0.90


@dataclass
class BibEntry:
    key: str
    kind: str
    fields: dict[str, str]
    path: str = ""
    line: int = 0


@dataclass
class Verdict:
    entry: BibEntry
    status: str                      # verified | mismatch | not_found | unchecked
    problems: list[str] = field(default_factory=list)
    doi: str = ""


def parse_bib(text: str, path: str = "") -> list[BibEntry]:
    """Every entry. A small brace-aware reader: values nest braces, which no
    regular expression handles."""
    out: list[BibEntry] = []
    for m in _ENTRY_RE.finditer(text or ""):
        kind = m.group(1).lower()
        if kind in _SKIP_TYPES:
            continue
        i, depth, start = m.end(), 1, m.end()
        while i < len(text) and depth:
            if text[i] == "\\":
                i += 2
                continue
            depth += (text[i] == "{") - (text[i] == "}")
            i += 1
        out.append(BibEntry(
            key=m.group(2), kind=kind, fields=_fields(text[start:i - 1]),
            path=path, line=text.count("\n", 0, m.start()) + 1,
        ))
    return out


def _fields(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    i = 0
    while True:
        m = re.compile(r"\s*,?\s*([A-Za-z][\w\-]*)\s*=\s*").match(body, i)
        if not m:
            return fields
        i = m.end()
        if i < len(body) and body[i] in "{\"":
            closer, depth, j = ("}" if body[i] == "{" else "\""), 0, i + 1
            while j < len(body):
                c = body[j]
                if c == "\\":
                    j += 2
                    continue
                if c == closer and depth == 0:
                    break
                depth += (c == "{") - (c == "}")
                j += 1
            value, i = body[i + 1:j], j + 1
        else:
            j = body.find(",", i)
            j = len(body) if j < 0 else j
            value, i = body[i:j], j
        fields[m.group(1).lower()] = re.sub(r"\s+", " ", value).strip()


def plain(text: str) -> str:
    """Comparable form: LaTeX markup, accents, case and punctuation removed."""
    t = re.sub(r"\\[\"'`^~=.uvHtcdbk]\s*\{?\\?([A-Za-z])\}?", r"\1", text or "")
    t = re.sub(r"\\[A-Za-z]+\s*", " ", t).replace("{", "").replace("}", "")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def similarity(a: str, b: str) -> float:
    a, b = plain(a), plain(b)
    if not a or not b:
        return 0.0
    # A record often drops the subtitle after a colon.
    if len(min(a, b, key=len)) > 20 and (a.startswith(b) or b.startswith(a)):
        return 0.95
    return difflib.SequenceMatcher(None, a, b).ratio()


def _surname(author: str) -> str:
    first = re.split(r"\s+and\s+", author or "", maxsplit=1)[0]
    name = first.split(",")[0] if "," in first else (first.split() or [""])[-1]
    return plain(name)


def _doi(entry: BibEntry) -> str:
    raw = entry.fields.get("doi", "") or entry.fields.get("url", "")
    m = re.search(r"10\.\d{4,9}/[^\s}\"]+", raw.replace("\\_", "_"))
    return m.group(0).rstrip(".,") if m else ""


def _record(item: dict) -> dict:
    parts = ((item.get("issued") or {}).get("date-parts") or [[None]])[0]
    years = {parts[0]} if parts and parts[0] else set()
    for k in ("published-print", "published-online"):
        p = ((item.get(k) or {}).get("date-parts") or [[None]])[0]
        if p and p[0]:
            years.add(p[0])
    return {
        "title": (item.get("title") or [""])[0], "years": years,
        "surnames": [plain(a.get("family", "")) for a in item.get("author") or []],
        "doi": item.get("DOI", ""),
    }


async def _get(client: httpx.AsyncClient, url: str, **params) -> dict | None:
    """Parsed JSON, {} for a definite 404, None when the lookup itself failed."""
    async with _GATE:
        for attempt in (1, 2):
            try:
                r = await client.get(url, params=params or None, headers=_UA)
            except httpx.HTTPError as e:
                logger.info("bib lookup failed: %r", e)
                return None
            if r.status_code == 404:
                return {}
            if r.status_code == 429 and attempt == 1:
                await asyncio.sleep(2)
                continue
            try:
                return r.json() if r.status_code == 200 else None
            except ValueError:
                return None
    return None


def compare(entry: BibEntry, rec: dict) -> list[str]:
    problems = []
    title = entry.fields.get("title", "")
    if title and rec["title"] and similarity(title, rec["title"]) < SAME_TITLE:
        problems.append(f"title differs — the record says \"{rec['title']}\"")
    year = re.search(r"\d{4}", entry.fields.get("year", "") or entry.fields.get("date", ""))
    # One year of slack: a preprint and its proceedings straddle a new year.
    if year and rec["years"] and min(abs(int(year.group(0)) - y) for y in rec["years"]) > 1:
        problems.append(f"year is {year.group(0)}, the record says {min(rec['years'])}")
    surname = _surname(entry.fields.get("author", ""))
    if surname and any(rec["surnames"]) and not any(
        surname in s or s in surname for s in rec["surnames"] if s
    ):
        problems.append(f"first author \"{surname}\" is not among the record's authors")
    return problems


async def verify_entry(entry: BibEntry, client: httpx.AsyncClient) -> Verdict:
    doi, title = _doi(entry), entry.fields.get("title", "")
    if doi:
        got = await _get(client, f"https://api.crossref.org/works/{doi}")
        if got and got.get("message"):
            problems = compare(entry, _record(got["message"]))
            return Verdict(entry, "mismatch" if problems else "verified", problems, doi)
        # A 404 is not proof: DataCite DOIs (arXiv, Zenodo) are not in Crossref.
    if not title:
        return Verdict(entry, "unchecked", ["no title or resolvable DOI to look up"], doi)

    query = plain(title)
    answered = False
    best: tuple[float, dict] | None = None
    got = await _get(client, "https://api.crossref.org/works",
                     **{"query.bibliographic": query, "rows": 5})
    if got is not None:
        answered = True
        for item in (got.get("message") or {}).get("items") or []:
            rec = _record(item)
            score = similarity(title, rec["title"])
            if score >= SAME_TITLE and (
                best is None or len(compare(entry, rec)) < len(compare(entry, best[1]))
            ):
                best = (score, rec)
    if best is None or compare(entry, best[1]):
        got = await _get(client, "https://api.openalex.org/works",
                         **{"search": query, "per-page": 5})
        if got is not None:
            answered = True
            for w in got.get("results") or []:
                rec = {
                    "title": w.get("title") or "",
                    "years": {w["publication_year"]} if w.get("publication_year") else set(),
                    "surnames": [
                        plain(((a.get("author") or {}).get("display_name") or "").split(" ")[-1])
                        for a in w.get("authorships") or []
                    ],
                    "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
                }
                if similarity(title, rec["title"]) >= SAME_TITLE and (
                    best is None or len(compare(entry, rec)) < len(compare(entry, best[1]))
                ):
                    best = (1.0, rec)
    if best is not None:
        problems = compare(entry, best[1])
        return Verdict(entry, "mismatch" if problems else "verified", problems, best[1]["doi"])
    if not answered:
        return Verdict(entry, "unchecked", ["the lookup services did not answer"], doi)
    return Verdict(entry, "not_found", [], doi)


async def verify(entries: list[BibEntry]) -> list[Verdict]:
    async with httpx.AsyncClient(timeout=12, follow_redirects=True) as client:
        return list(await asyncio.gather(*(verify_entry(e, client) for e in entries)))


def duplicates(entries: list[BibEntry]) -> list[list[BibEntry]]:
    """Groups of entries that are the same paper under different keys."""
    groups: dict[str, list[BibEntry]] = {}
    for e in entries:
        title = plain(e.fields.get("title", ""))
        ident = title if len(title) > 12 else _doi(e).lower()
        if ident:
            groups.setdefault(ident, []).append(e)
    return [g for g in groups.values() if len({e.key for e in g}) > 1]


def often_absent(entry: BibEntry) -> bool:
    return entry.kind in _OFTEN_ABSENT
