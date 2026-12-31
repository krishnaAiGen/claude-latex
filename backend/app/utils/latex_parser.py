import re
from dataclasses import dataclass, field


@dataclass
class LatexSection:
    level: str  # "section", "subsection", "subsubsection", "frame"
    title: str
    start_line: int
    end_line: int | None = None
    content: str = ""


@dataclass
class LatexStructure:
    preamble_start: int = 0
    preamble_end: int = 0
    document_start: int = 0
    document_end: int = 0
    sections: list[LatexSection] = field(default_factory=list)
    # Beamer frames, kept SEPARATE from `sections` on purpose: a frame lives
    # inside a section, so folding them into one list would make each frame
    # close its enclosing section and corrupt every section's end_line. It
    # would also feed frames to build_reference_map, which wants prose
    # sections. Empty for non-beamer documents.
    frames: list[LatexSection] = field(default_factory=list)
    packages: list[str] = field(default_factory=list)
    document_class: str = ""


# \begin{frame}, any number of option groups, then an optional {Title}. The
# title group is matched greedily to the final closing brace so titles that
# themselves contain braces (\textbf{...}) survive intact.
_FRAME_BEGIN_RE = re.compile(r"^\\begin\{frame\}((?:\[[^\]]*\])*)\s*(?:\{(.+)\})?\s*$")
_FRAMETITLE_RE = re.compile(r"^\\frametitle\{(.+)\}\s*$")
# One-liner frames: \frame{\titlepage}, \frame{\tableofcontents}, …
_FRAME_SHORT_RE = re.compile(r"^\\frame\{(.+)\}\s*$")
_UNTITLED_FRAME = "(untitled frame)"
_GROUP = r"(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*"
# Starred forms, [short titles] and titles with commands in them are all common.
_HEADING_RE = re.compile(
    r"\\(part|chapter|section|subsection|subsubsection)\*?\s*(?:\[" + _GROUP.replace("[^{}]|", r"[^{}\]]|", 1)
    + r"\])?\s*\{(" + _GROUP + r")\}"
)


def parse_latex(content: str) -> LatexStructure:
    lines = content.split("\n")
    structure = LatexStructure()
    current_section: LatexSection | None = None
    current_frame: LatexSection | None = None

    for i, line in enumerate(lines, 1):
        stripped = line.strip()

        # ── Beamer frames ────────────────────────────────────────────────────
        # Handled before the section rules so a \section inside a deck still
        # closes at the right place: frames close on their own \end{frame} and
        # never touch current_section.
        frame_begin = _FRAME_BEGIN_RE.match(stripped)
        if frame_begin:
            current_frame = LatexSection(
                level="frame",
                title=(frame_begin.group(2) or "").strip() or _UNTITLED_FRAME,
                start_line=i,
            )
            continue

        if stripped == r"\end{frame}" and current_frame:
            current_frame.end_line = i
            structure.frames.append(current_frame)
            current_frame = None
            continue

        # \frametitle on its own line — the common form when \begin{frame}
        # carried no title argument.
        if current_frame and current_frame.title == _UNTITLED_FRAME:
            ft = _FRAMETITLE_RE.match(stripped)
            if ft:
                current_frame.title = ft.group(1).strip()
                continue

        # Single-line \frame{...}: opens and closes on the same line.
        short = _FRAME_SHORT_RE.match(stripped)
        if short and not current_frame:
            body = short.group(1).strip()
            title = "Title page" if r"\titlepage" in body else body
            structure.frames.append(
                LatexSection(level="frame", title=title, start_line=i, end_line=i)
            )
            continue

        # Document class
        dc_match = re.match(r"\\documentclass(?:\[.*?\])?\{(.+?)\}", stripped)
        if dc_match:
            structure.document_class = dc_match.group(1)
            structure.preamble_start = i

        # Packages
        pkg_match = re.match(r"\\usepackage(?:\[.*?\])?\{(.+?)\}", stripped)
        if pkg_match:
            structure.packages.append(pkg_match.group(1))

        # Document begin/end
        if stripped == r"\begin{document}":
            structure.preamble_end = i - 1
            structure.document_start = i
        if stripped.startswith(r"\end{document}"):
            structure.document_end = i
            if current_section:
                current_section.end_line = i - 1
                structure.sections.append(current_section)
                current_section = None
            # A frame left open by a missing \end{frame} (mid-edit, or a broken
            # deck) still gets recorded rather than silently vanishing from the
            # outline the agent reads.
            if current_frame:
                current_frame.end_line = i - 1
                structure.frames.append(current_frame)
                current_frame = None

        # Sections
        sec_match = _HEADING_RE.match(stripped)
        if sec_match:
            if current_section:
                current_section.end_line = i - 1
                structure.sections.append(current_section)

            current_section = LatexSection(
                level=sec_match.group(1),
                title=sec_match.group(2),
                start_line=i,
            )

    # A chapter file has no \end{document} to close its last section.
    if current_section:
        current_section.end_line = len(lines)
        structure.sections.append(current_section)
    return structure


def find_section(structure: LatexStructure, title: str) -> LatexSection | None:
    """The section or slide called `title`: the exact name first, then a partial match,
    so "Results" is not answered with "Results and Discussion"."""
    want = title.lower().strip()
    every = structure.sections + structure.frames
    return next((s for s in every if s.title.lower().strip() == want), None) or next(
        (s for s in every if want and (want in s.title.lower() or s.title.lower() in want)), None
    )


def get_structure_summary(content: str) -> str:
    structure = parse_latex(content)
    lines = [f"Document class: {structure.document_class}"]
    lines.append(f"Packages: {', '.join(structure.packages)}")
    lines.append(f"Preamble: lines {structure.preamble_start}-{structure.preamble_end}")
    lines.append(
        f"Document body: lines {structure.document_start}-{structure.document_end}"
    )

    # Sections and frames are parsed into separate lists but read as one
    # document, so interleave them by position. In a deck the frames are the
    # unit the agent edits, and a frame sitting under \section{Results} should
    # look like it does — nested — not like a sibling.
    outline = sorted(
        structure.sections + structure.frames, key=lambda s: s.start_line
    )
    lines.append("Frames:" if structure.frames and not structure.sections else "Sections:")
    for item in outline:
        if item.level == "frame":
            indent = "    " if structure.sections else "  "
        elif item.level == "section":
            indent = "  "
        else:
            indent = "    "
        lines.append(
            f"{indent}{item.title} ({item.level}, lines {item.start_line}-{item.end_line})"
        )
    return "\n".join(lines)
