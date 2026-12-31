"""Build a dependency map of labels, references, and citations in a LaTeX document."""

import re
from dataclasses import dataclass, field


@dataclass
class RefEntry:
    label: str
    defined_at: int | None = None  # line number
    defined_in: str | None = None  # section name
    referenced_at: list[dict] = field(default_factory=list)  # [{line, section}]


def build_reference_map(content: str, sections: list[dict]) -> dict[str, RefEntry]:
    """Scan document for \\label, \\ref, \\eqref, \\cite and build dependency map."""
    lines = content.split("\n")
    refs: dict[str, RefEntry] = {}

    def _section_for_line(line_num: int) -> str | None:
        """Find which section a line belongs to."""
        for sec in reversed(sections):
            if line_num >= sec.get("start_line", 0):
                return sec.get("title", "Unknown")
        return None

    # Pass 1: Find all \label definitions
    for i, line in enumerate(lines, 1):
        for m in re.finditer(r"\\label\{([^}]+)\}", line):
            label = m.group(1)
            refs[label] = RefEntry(
                label=label,
                defined_at=i,
                defined_in=_section_for_line(i),
            )

    # Pass 2: Find all references (\ref, \eqref, \pageref, \autoref)
    for i, line in enumerate(lines, 1):
        for m in re.finditer(r"\\(?:eq)?ref\{([^}]+)\}", line):
            label = m.group(1)
            if label not in refs:
                refs[label] = RefEntry(label=label)
            refs[label].referenced_at.append({
                "line": i,
                "section": _section_for_line(i),
            })

    # Pass 3: Find all citations (\cite, \citep, \citet)
    for i, line in enumerate(lines, 1):
        for m in re.finditer(r"\\cite[pt]?\{([^}]+)\}", line):
            keys = [k.strip() for k in m.group(1).split(",")]
            for key in keys:
                cite_label = f"cite:{key}"
                if cite_label not in refs:
                    refs[cite_label] = RefEntry(label=cite_label)
                refs[cite_label].referenced_at.append({
                    "line": i,
                    "section": _section_for_line(i),
                })

    return refs


def reference_map_summary(refs: dict[str, RefEntry]) -> str:
    """Format reference map as a concise string for LLM consumption."""
    if not refs:
        return "No labels, references, or citations found."

    lines = ["Dependencies:"]
    for label, entry in refs.items():
        if entry.defined_at:
            loc = f"defined at line {entry.defined_at}"
            if entry.defined_in:
                loc += f" ({entry.defined_in})"
        else:
            loc = "defined externally"

        ref_parts = []
        for r in entry.referenced_at:
            s = f"line {r['line']}"
            if r.get("section"):
                s += f" ({r['section']})"
            ref_parts.append(s)

        if ref_parts:
            lines.append(f"  {label}: {loc} → referenced at {', '.join(ref_parts)}")
        elif entry.defined_at:
            lines.append(f"  {label}: {loc} (unreferenced)")

    return "\n".join(lines)


# ── Compact, issues-first view (what the editing agent actually needs) ────────
# `reference_map_summary` above enumerates every label × every reference site,
# which is fine for a classifier but token-heavy for the editing loop and buries
# the actionable part. This one leads with what is BROKEN and caps every list, so
# it stays a handful of lines on a thesis-sized document.

_MAX_LISTED = 12


def _fmt_list(items: list[str]) -> str:
    if len(items) <= _MAX_LISTED:
        return ", ".join(items)
    head = ", ".join(items[:_MAX_LISTED])
    return f"{head}, … (+{len(items) - _MAX_LISTED} more)"


def cite_keys(refs: dict[str, RefEntry]) -> list[str]:
    """Every bibkey the document cites, in first-seen order."""
    return [label[len("cite:"):] for label in refs if label.startswith("cite:")]


def dangling_refs(refs: dict[str, RefEntry]) -> list[tuple[str, int | None]]:
    """`\\ref{x}` with no `\\label{x}` anywhere — renders as ?? in the PDF.
    Returns (label, first referencing line)."""
    out: list[tuple[str, int | None]] = []
    for label, e in refs.items():
        if label.startswith("cite:") or e.defined_at is not None or not e.referenced_at:
            continue
        out.append((label, e.referenced_at[0].get("line")))
    return out


def unreferenced_labels(refs: dict[str, RefEntry]) -> list[str]:
    """`\\label{x}` nothing points at. Not an error — often just a section anchor —
    so it is reported last and never as a problem to fix unprompted."""
    return [
        label for label, e in refs.items()
        if not label.startswith("cite:") and e.defined_at is not None and not e.referenced_at
    ]


def reference_health(refs: dict[str, RefEntry], *, file_label: str = "main.tex",
                     has_parts: bool = False) -> str:
    """Compact cross-reference health report for the editing agent's prompt.

    Document-INTERNAL only: it cannot see .bib files, so it reports which keys are
    cited, not whether each has a BibTeX entry. The `check_references` tool does
    the cross-file half.
    """
    if not refs:
        return f"Cross-references in {file_label}: none (no \\label, \\ref or \\cite)."

    keys = cite_keys(refs)
    dangling = dangling_refs(refs)
    unused = unreferenced_labels(refs)

    lines = [f"Cross-references in {file_label}:"]
    if keys:
        lines.append(f"  \\cite keys used ({len(keys)}): {_fmt_list(keys)}")
    else:
        lines.append("  \\cite keys used: none")
    if dangling:
        shown = [f"{lbl} (line {ln})" if ln else lbl for lbl, ln in dangling]
        lines.append(
            f"  \\ref to labels outside {file_label}, probably in a file it includes "
            f"(check_references tells): {_fmt_list(shown)}" if has_parts else
            f"  BROKEN — \\ref with no matching \\label ({len(dangling)}): {_fmt_list(shown)}"
        )
    if unused:
        lines.append(f"  \\label never referenced ({len(unused)}): {_fmt_list(unused)}")
    return "\n".join(lines)
