"""Cross-file citation and cross-reference linting for a LaTeX project.

`utils/reference_map` answers the document-internal question (which keys are
cited, which \\ref has no \\label). This module answers the part that needs the
whole project, which is where citations actually break:

  * a \\cite key with no BibTeX entry in any .bib file  -> renders as [?]
  * no \\bibliography{} at all                          -> EVERY \\cite is [?]
  * \\bibliography{refs} naming a file that isn't there  -> every \\cite is [?]
  * a \\label defined twice                             -> \\ref points at the wrong one

All four are silent in the editor: the .tex looks perfect and only the compiled
PDF shows question marks. That is exactly the failure the agent kept shipping,
because nothing ever told it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# @article{key, ... — the entry types BibTeX accepts, plus the key. `@string`,
# `@preamble` and `@comment` are not entries and must not be collected as keys.
_BIB_ENTRY_RE = re.compile(
    r"@(?!string\b|preamble\b|comment\b)([A-Za-z]+)\s*\{\s*([^,\s}]+)",
    re.IGNORECASE,
)

# \bibliography{a,b} and biblatex's \addbibresource{a.bib}
_BIBLIOGRAPHY_RE = re.compile(r"\\bibliography\s*\{([^}]*)\}")
_ADDBIBRESOURCE_RE = re.compile(r"\\addbibresource\s*\{([^}]*)\}")
_BIBSTYLE_RE = re.compile(r"\\bibliographystyle\s*\{([^}]*)\}")

# \cite, \citep, \citet, \citeauthor, \citeyear, \parencite, \textcite, \autocite
_CITE_RE = re.compile(r"\\(?:[a-zA-Z]*cite[a-zA-Z]*)\s*(?:\[[^\]]*\])*\s*\{([^}]*)\}")
_LABEL_RE = re.compile(r"\\label\s*\{([^}]+)\}")
_REF_RE = re.compile(r"\\(?:eq|page|auto|c|C|name)?ref\s*\{([^}]+)\}")

_TEX_EXTS = (".tex",)
_BIB_EXTS = (".bib",)


@dataclass
class CitationReport:
    cited: dict[str, list[str]] = field(default_factory=dict)   # key -> ["main.tex:12"]
    bib_keys: dict[str, str] = field(default_factory=dict)      # key -> "references.bib"
    missing_entries: list[str] = field(default_factory=list)
    unused_entries: list[str] = field(default_factory=list)
    bib_files_present: list[str] = field(default_factory=list)
    bibliography_declared: list[str] = field(default_factory=list)
    bibliography_missing_files: list[str] = field(default_factory=list)
    has_bibliography_cmd: bool = False
    has_bibstyle: bool = False
    uses_biblatex: bool = False
    dangling_refs: dict[str, list[str]] = field(default_factory=dict)
    duplicate_labels: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not (
            self.missing_entries
            or self.dangling_refs
            or self.duplicate_labels
            or self.bibliography_missing_files
            or (self.cited and not self.has_bibliography_cmd)
        )


def _strip_comments(text: str) -> str:
    """Drop LaTeX line comments so a commented-out \\cite isn't linted.

    `\\%` is an escaped percent and does not start a comment.
    """
    out = []
    for line in text.split("\n"):
        idx = None
        i = 0
        while i < len(line):
            if line[i] == "%" and (i == 0 or line[i - 1] != "\\"):
                idx = i
                break
            i += 1
        out.append(line if idx is None else line[:idx])
    return "\n".join(out)


def _split_keys(raw: str) -> list[str]:
    return [k.strip() for k in raw.split(",") if k.strip()]


def analyze(files: dict[str, str]) -> CitationReport:
    """Lint a whole project.

    `files` maps project-relative path -> text content. Only .tex and .bib are
    inspected; anything else is ignored.
    """
    rep = CitationReport()
    label_sites: dict[str, list[str]] = {}
    ref_sites: dict[str, list[str]] = {}

    for path, raw in sorted(files.items()):
        lower = path.lower()
        if lower.endswith(_BIB_EXTS):
            rep.bib_files_present.append(path)
            for _etype, key in _BIB_ENTRY_RE.findall(raw or ""):
                # First definition wins; a duplicate key across .bib files is a
                # BibTeX warning, not the failure we are hunting here.
                rep.bib_keys.setdefault(key, path)
            continue
        if not lower.endswith(_TEX_EXTS):
            continue

        text = _strip_comments(raw or "")
        for i, line in enumerate(text.split("\n"), 1):
            site = f"{path}:{i}"
            for m in _CITE_RE.finditer(line):
                for key in _split_keys(m.group(1)):
                    rep.cited.setdefault(key, []).append(site)
            for m in _LABEL_RE.finditer(line):
                label_sites.setdefault(m.group(1), []).append(site)
            for m in _REF_RE.finditer(line):
                ref_sites.setdefault(m.group(1), []).append(site)

        if _BIBLIOGRAPHY_RE.search(text):
            rep.has_bibliography_cmd = True
            for m in _BIBLIOGRAPHY_RE.finditer(text):
                rep.bibliography_declared += _split_keys(m.group(1))
        if _ADDBIBRESOURCE_RE.search(text):
            rep.has_bibliography_cmd = True
            rep.uses_biblatex = True
            for m in _ADDBIBRESOURCE_RE.finditer(text):
                rep.bibliography_declared += _split_keys(m.group(1))
        if _BIBSTYLE_RE.search(text):
            rep.has_bibstyle = True

    rep.missing_entries = sorted(k for k in rep.cited if k not in rep.bib_keys)
    rep.unused_entries = sorted(k for k in rep.bib_keys if k not in rep.cited)

    # A declared bibliography name must correspond to a real file. `\bibliography{refs}`
    # means refs.bib; \addbibresource carries the extension already.
    present = {p.lower() for p in rep.bib_files_present}
    present_bases = {p.rsplit("/", 1)[-1].lower() for p in rep.bib_files_present}
    for declared in rep.bibliography_declared:
        cand = declared if declared.lower().endswith(".bib") else f"{declared}.bib"
        if cand.lower() not in present and cand.rsplit("/", 1)[-1].lower() not in present_bases:
            rep.bibliography_missing_files.append(cand)

    rep.dangling_refs = {k: v for k, v in sorted(ref_sites.items()) if k not in label_sites}
    rep.duplicate_labels = {
        k: v for k, v in sorted(label_sites.items()) if len(v) > 1
    }
    return rep


_MAX_LISTED = 15


def _cap(items: list[str]) -> str:
    if len(items) <= _MAX_LISTED:
        return ", ".join(items)
    return ", ".join(items[:_MAX_LISTED]) + f", … (+{len(items) - _MAX_LISTED} more)"


def format_report(rep: CitationReport, *, verbose: bool = True) -> str:
    """Render the report for the agent.

    Problems first, each with the remedy, because a diagnostic the model cannot
    act on is just tokens. Silence on success is deliberate: "PASS" plus nothing
    else is the cheapest useful answer.
    """
    lines: list[str] = []
    problems = 0

    if rep.cited and not rep.has_bibliography_cmd:
        problems += 1
        lines.append(
            "BROKEN: the document cites papers but never loads a bibliography, so "
            "EVERY \\cite renders as [?]. Add \\bibliographystyle{plain} and "
            "\\bibliography{references} immediately before \\end{document} "
            "(or \\addbibresource{references.bib} in the preamble for biblatex)."
        )

    if rep.bibliography_missing_files:
        problems += 1
        lines.append(
            f"BROKEN: \\bibliography names {_cap(rep.bibliography_missing_files)}, "
            f"which does not exist in the project. Bib files present: "
            f"{_cap(rep.bib_files_present) or 'none'}. Either create the named file "
            "or change the \\bibliography{...} argument to match."
        )

    if rep.missing_entries:
        problems += 1
        sites = []
        for k in rep.missing_entries[:_MAX_LISTED]:
            first = rep.cited.get(k, ["?"])[0]
            sites.append(f"{k} (cited at {first})")
        more = "" if len(rep.missing_entries) <= _MAX_LISTED else \
            f", … (+{len(rep.missing_entries) - _MAX_LISTED} more)"
        lines.append(
            f"BROKEN: {len(rep.missing_entries)} \\cite key(s) have no BibTeX entry "
            f"in any .bib file, so they render as [?]: {', '.join(sites)}{more}. "
            "Add the matching entry — read the .bib first and APPEND via edit_file; "
            "never re-create it, that drops the entries already there."
        )

    if rep.dangling_refs:
        problems += 1
        shown = [f"{k} (at {v[0]})" for k, v in list(rep.dangling_refs.items())[:_MAX_LISTED]]
        lines.append(
            f"BROKEN: {len(rep.dangling_refs)} \\ref target(s) have no \\label, so "
            f"they render as ??: {', '.join(shown)}. Add the \\label or fix the \\ref."
        )

    if rep.duplicate_labels:
        problems += 1
        shown = [f"{k} ({', '.join(v)})" for k, v in list(rep.duplicate_labels.items())[:_MAX_LISTED]]
        lines.append(
            f"BROKEN: {len(rep.duplicate_labels)} \\label(s) are defined more than "
            f"once, so \\ref resolves to the wrong one: {', '.join(shown)}."
        )

    if not problems:
        head = (
            f"PASS — {len(rep.cited)} \\cite key(s), all with BibTeX entries; "
            f"no dangling \\ref; no duplicate \\label."
        )
        if not rep.cited:
            head = "PASS — nothing cited and no broken cross-references."
        if not verbose:
            return head
        extra = []
        if rep.has_bibliography_cmd and not rep.has_bibstyle and not rep.uses_biblatex:
            extra.append(
                "Note: \\bibliography is present but \\bibliographystyle is not; "
                "most classes need one (e.g. \\bibliographystyle{plain})."
            )
        if rep.unused_entries:
            extra.append(
                f"FYI {len(rep.unused_entries)} unused .bib entry(ies) "
                f"({_cap(rep.unused_entries)}) — harmless, not an error."
            )
        return "\n".join([head, *extra])

    header = f"{problems} citation/reference problem(s) found:"
    body = "\n".join(f"{i}. {t}" for i, t in enumerate(lines, 1))
    return f"{header}\n{body}"
