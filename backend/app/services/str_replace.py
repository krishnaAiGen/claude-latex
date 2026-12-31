"""Tolerant string replacement for LaTeX edits — a Python port of opencode's
9-strategy replacer cascade.

Why this exists
---------------
The editor's original edit format was a unified diff. Producing one correctly is
a hard generation task — the model must emit `@@` headers, 3+ context lines, and
exact `-`/`+` prefixes over LaTeX full of braces and backslashes — and the
evidence that it is hard is in this repo: `services/udiff.py` carries a five-tier
tolerant matcher whose docstring says it exists "to absorb whitespace drift from
cheap models", plus a Sonnet escalation for hunks the cascade still refuses.

Neither opencode nor deepseek-harness asks a model for diff syntax. Both use
`old_string -> new_string` against the file, and absorb model sloppiness in the
MATCHER rather than the format. This is that matcher.

Ported from opencode (MIT, (c) 2025 opencode),
`packages/opencode/src/tool/edit.ts` lines 217-737. The strategy order and the
similarity thresholds are kept as-is: they encode real calibration against model
output, and re-deriving them would be guesswork.

The cascade
-----------
Each strategy is a generator yielding CANDIDATE substrings that actually occur in
`content`. `replace()` takes the first candidate that appears exactly once (or
every occurrence when `replace_all`). Earlier strategies are stricter, so a
precise match always wins over a fuzzy one.

1. simple                 — the string as given
2. line_trimmed           — per-line, ignoring leading/trailing whitespace
3. block_anchor           — first and last line anchor a block; middle compared
                            by Levenshtein similarity (>= 0.65)
4. whitespace_normalized  — collapse all runs of whitespace
5. indentation_flexible   — strip the common indent from both sides
6. escape_normalized      — the model emitted `\\n` where the file has a newline
7. trimmed_boundary       — the model included stray leading/trailing whitespace
8. context_aware          — anchors plus >= 50% of middle lines matching
9. multi_occurrence       — every exact occurrence, for replace_all
"""
from __future__ import annotations

import re
from collections.abc import Iterator

# Block-anchor acceptance. Same value for the single- and multi-candidate cases
# in the original; kept separate because they are conceptually distinct
# decisions and a future calibration may split them.
_SINGLE_CANDIDATE_SIMILARITY = 0.65
_MULTIPLE_CANDIDATES_SIMILARITY = 0.65


class ReplaceError(Exception):
    """Base for replacement failures. Each subclass maps to a distinct, actionable
    message for the model — "not found" and "ambiguous" call for opposite fixes,
    and collapsing them into one error is what made the old udiff failure path
    ("that diff produced no change") cost a wasted round trip."""


class NotFoundError(ReplaceError):
    pass


class MultipleMatchesError(ReplaceError):
    pass


class DisproportionateMatchError(ReplaceError):
    pass


def levenshtein(a: str, b: str) -> int:
    """Edit distance. Two rolling rows rather than the full matrix — the original
    allocates (len(a)+1) x (len(b)+1), which is wasteful for the line-length
    strings this is called with, and quadratic in memory for long ones."""
    if not a or not b:
        return max(len(a), len(b))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[len(b)]


def _line_offsets(lines: list[str]) -> list[int]:
    """Character offset of the start of each line, so a line-range match can be
    turned back into the exact substring of the original content."""
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    return offsets


def _span(content: str, lines: list[str], start: int, end: int) -> str:
    """The substring covering lines[start..end] inclusive, without a trailing
    newline."""
    offsets = _line_offsets(lines)
    begin = offsets[start]
    stop = offsets[end] + len(lines[end])
    return content[begin:stop]


# ── 1. simple ────────────────────────────────────────────────────────────────


def simple(content: str, find: str) -> Iterator[str]:
    yield find


# ── 2. line trimmed ──────────────────────────────────────────────────────────


def line_trimmed(content: str, find: str) -> Iterator[str]:
    original = content.split("\n")
    search = find.split("\n")
    if search and search[-1] == "":
        search.pop()
    if not search:
        return
    for i in range(len(original) - len(search) + 1):
        if all(
            original[i + j].strip() == search[j].strip() for j in range(len(search))
        ):
            yield _span(content, original, i, i + len(search) - 1)


# ── 3. block anchor ──────────────────────────────────────────────────────────


def _middle_similarity(
    original: list[str], search: list[str], start: int, block_size: int
) -> float:
    """Average per-line similarity of the lines BETWEEN the anchors."""
    to_check = min(len(search) - 2, block_size - 2)
    if to_check <= 0:
        return 1.0  # nothing between the anchors; the anchors alone decide
    total = 0.0
    for j in range(1, min(len(search) - 1, block_size - 1)):
        o = original[start + j].strip()
        s = search[j].strip()
        longest = max(len(o), len(s))
        if longest == 0:
            continue
        total += 1 - levenshtein(o, s) / longest
    return total / to_check


def block_anchor(content: str, find: str) -> Iterator[str]:
    original = content.split("\n")
    search = find.split("\n")
    if len(search) < 3:
        return
    if search[-1] == "":
        search.pop()
    if len(search) < 3:
        return

    first, last = search[0].strip(), search[-1].strip()
    block_size = len(search)
    max_delta = max(1, block_size // 4)

    candidates: list[tuple[int, int]] = []
    for i, line in enumerate(original):
        if line.strip() != first:
            continue
        for j in range(i + 2, len(original)):
            if original[j].strip() == last:
                if abs((j - i + 1) - block_size) <= max_delta:
                    candidates.append((i, j))
                break  # only the first occurrence of the closing anchor
    if not candidates:
        return

    if len(candidates) == 1:
        start, end = candidates[0]
        if _middle_similarity(original, search, start, end - start + 1) >= _SINGLE_CANDIDATE_SIMILARITY:
            yield _span(content, original, start, end)
        return

    best, best_sim = None, -1.0
    for start, end in candidates:
        sim = _middle_similarity(original, search, start, end - start + 1)
        if sim > best_sim:
            best_sim, best = sim, (start, end)
    if best and best_sim >= _MULTIPLE_CANDIDATES_SIMILARITY:
        yield _span(content, original, best[0], best[1])


# ── 4. whitespace normalized ─────────────────────────────────────────────────

_WS_RUN = re.compile(r"\s+")


def _normalize_ws(text: str) -> str:
    return _WS_RUN.sub(" ", text).strip()


def whitespace_normalized(content: str, find: str) -> Iterator[str]:
    target = _normalize_ws(find)
    lines = content.split("\n")

    for line in lines:
        if _normalize_ws(line) == target:
            yield line
        elif target and target in _normalize_ws(line):
            # The match is a substring; recover the real span by matching the
            # search words separated by arbitrary whitespace.
            words = find.strip().split()
            if not words:
                continue
            pattern = r"\s+".join(re.escape(w) for w in words)
            try:
                m = re.search(pattern, line)
            except re.error:  # pragma: no cover - escaped words are always valid
                continue
            if m:
                yield m.group(0)

    find_lines = find.split("\n")
    if len(find_lines) > 1:
        for i in range(len(lines) - len(find_lines) + 1):
            block = "\n".join(lines[i:i + len(find_lines)])
            if _normalize_ws(block) == target:
                yield block


# ── 5. indentation flexible ──────────────────────────────────────────────────


def _strip_common_indent(text: str) -> str:
    lines = text.split("\n")
    body = [l for l in lines if l.strip()]
    if not body:
        return text
    indent = min(len(l) - len(l.lstrip()) for l in body)
    return "\n".join(l if not l.strip() else l[indent:] for l in lines)


def indentation_flexible(content: str, find: str) -> Iterator[str]:
    target = _strip_common_indent(find)
    lines = content.split("\n")
    n = len(find.split("\n"))
    for i in range(len(lines) - n + 1):
        block = "\n".join(lines[i:i + n])
        if _strip_common_indent(block) == target:
            yield block


# ── 6. escape normalized ─────────────────────────────────────────────────────

# A model that has been shown JSON-ish content sometimes writes the escape
# sequence instead of the character. Note `\\\\` -> `\\` is deliberately NOT
# unescaped: in LaTeX `\\` is a real line break and collapsing it would corrupt
# tabular and align environments.
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "'": "'", '"': '"', "`": "`", "$": "$", "\n": "\n"}
_ESCAPE_RE = re.compile(r"\\(n|t|r|'|\"|`|\n|\$)")


def _unescape(text: str) -> str:
    return _ESCAPE_RE.sub(lambda m: _ESCAPES.get(m.group(1), m.group(0)), text)


def escape_normalized(content: str, find: str) -> Iterator[str]:
    target = _unescape(find)
    if target and target in content:
        yield target
    lines = content.split("\n")
    n = len(target.split("\n"))
    for i in range(len(lines) - n + 1):
        block = "\n".join(lines[i:i + n])
        if _unescape(block) == target:
            yield block


# ── 7. trimmed boundary ──────────────────────────────────────────────────────


def trimmed_boundary(content: str, find: str) -> Iterator[str]:
    target = find.strip()
    if target == find:
        return  # nothing to gain
    if target and target in content:
        yield target
    lines = content.split("\n")
    n = len(find.split("\n"))
    for i in range(len(lines) - n + 1):
        block = "\n".join(lines[i:i + n])
        if block.strip() == target:
            yield block


# ── 8. context aware ─────────────────────────────────────────────────────────


def context_aware(content: str, find: str) -> Iterator[str]:
    find_lines = find.split("\n")
    if len(find_lines) < 3:
        return
    if find_lines[-1] == "":
        find_lines.pop()
    if len(find_lines) < 3:
        return

    lines = content.split("\n")
    first, last = find_lines[0].strip(), find_lines[-1].strip()

    for i, line in enumerate(lines):
        if line.strip() != first:
            continue
        for j in range(i + 2, len(lines)):
            if lines[j].strip() != last:
                continue
            block_lines = lines[i:j + 1]
            if len(block_lines) == len(find_lines):
                matching = total = 0
                for k in range(1, len(block_lines) - 1):
                    b, f = block_lines[k].strip(), find_lines[k].strip()
                    if b or f:
                        total += 1
                        if b == f:
                            matching += 1
                if total == 0 or matching / total >= 0.5:
                    yield "\n".join(block_lines)
                    return  # first plausible context block only
            break


# ── 9. multi occurrence ──────────────────────────────────────────────────────


def multi_occurrence(content: str, find: str) -> Iterator[str]:
    if not find:
        return
    start = 0
    while True:
        idx = content.find(find, start)
        if idx == -1:
            return
        yield find
        start = idx + len(find)


STRATEGIES = (
    ("simple", simple),
    ("line_trimmed", line_trimmed),
    ("block_anchor", block_anchor),
    ("whitespace_normalized", whitespace_normalized),
    ("indentation_flexible", indentation_flexible),
    ("escape_normalized", escape_normalized),
    ("trimmed_boundary", trimmed_boundary),
    ("context_aware", context_aware),
    ("multi_occurrence", multi_occurrence),
)


# JSON turns an under-escaped "\\textbf" into a tab and "extbf", "\\begin" into a backspace
# and "egin". Models send that often, and it prints as garbage.
_LOST = {"\a": "\\a", "\b": "\\b", "\f": "\\f", "\v": "\\v", "\r": "\\r", "\t": "\\t", "\n": "\\n"}
_LOST_RE = re.compile(
    r"[\a\b\f\v\r](?=[A-Za-z])"
    r"|\t(?=(?:ext[a-z]+|heta|au|imes|itle|ilde|riangle|abcolsep|oprule|abular|iny|o)\b)"
    r"|\n(?=(?:abla|ewcommand|ewpage|ewline|oindent|onumber|ormalsize|umberwithin|eq)\b)"
)


def restore_backslashes(text: str) -> str:
    """`text` with commands whose backslash was lost to JSON escaping put back."""
    return _LOST_RE.sub(lambda m: _LOST[m.group(0)], text or "")


_LINE_NO_RE = re.compile(r"^\s{0,8}\d{1,6}: ?", re.MULTILINE)


def _without_line_numbers(text: str) -> str | None:
    """`text` without the `12: ` a read adds, or None unless every line has one."""
    lines = text.rstrip("\n").split("\n")
    return _LINE_NO_RE.sub("", text) if all(_LINE_NO_RE.match(x) for x in lines) else None


def _cut_command(content: str, start: int, end: int) -> str | None:
    """The command that content[start:end] begins or ends in the middle of, if any."""
    for at in (start, end):
        slashes = len(content[:at]) - len(content[:at].rstrip("\\"))
        if slashes % 2 and content[at:at + 1] == "\\":
            return "\\\\"
        name = re.search(r"\\[A-Za-z]*\Z", content[max(0, at - 40):at])
        rest = re.match(r"[A-Za-z]+", content[at:at + 40])
        if slashes % 2 == 0 and name and len(name.group()) > 1 and rest:
            return name.group() + rest.group()
    return None


_NUMBER_RE = re.compile(r"\d+")
# These accept lines that differ from the quote.
_GUESSES = {"block_anchor", "context_aware"}


def _is_disproportionate(search: str, old: str) -> bool:
    """Whether a fuzzy strategy matched far more text than was asked for.

    Without this guard `block_anchor` and `context_aware` can anchor on a first
    and last line that happen to recur and swallow an entire section — the edit
    "succeeds" and silently deletes content. Refusing is strictly better than a
    plausible-looking destructive replacement.
    """
    old_lines = len(old.split("\n"))
    search_lines = len(search.split("\n"))
    if search_lines >= max(old_lines + 3, old_lines * 2):
        return True
    if old_lines == 1:
        return False
    return len(search.strip()) > max(len(old.strip()) + 500, len(old.strip()) * 4)


def replace(
    content: str, old_string: str, new_string: str, replace_all: bool = False
) -> tuple[str, str]:
    """Replace `old_string` with `new_string` in `content`.

    Returns (new_content, strategy_name) so the caller can report HOW the match
    was made — a fuzzy hit is worth surfacing, because it means the model's idea
    of the file has drifted from the file.

    Raises NotFoundError, MultipleMatchesError or DisproportionateMatchError.
    Those are distinct on purpose: "add more context" and "your text is not in
    the file" require opposite responses from the model.
    """
    if old_string == new_string:
        raise ReplaceError("old_string and new_string are identical — nothing to do.")
    if not old_string:
        raise ReplaceError(
            "old_string cannot be empty when editing an existing file. Give the "
            "exact text to replace, or use create_file for a new file."
        )

    found_but_ambiguous = False
    for name, strategy in STRATEGIES:
        for search in strategy(content, old_string):
            if not search:
                continue
            idx = content.find(search)
            if idx == -1:
                continue
            if _is_disproportionate(search, old_string):
                raise DisproportionateMatchError(
                    f"Refusing this edit: the text matched spans "
                    f"{len(search.splitlines())} lines but old_string is only "
                    f"{len(old_string.splitlines())}. That usually means the "
                    "anchors matched the wrong block and applying it would delete "
                    "content. Re-read the file and pass the exact text."
                )
            # A wrong number is a wrong row, or results the model misremembers and would
            # now write into the paper.
            if name in _GUESSES and _NUMBER_RE.findall(search) != _NUMBER_RE.findall(old_string):
                continue
            if replace_all:
                return content.replace(search, new_string), name
            if idx != content.rfind(search):
                found_but_ambiguous = True
                continue
            if cut := _cut_command(content, idx, idx + len(search)):
                raise ReplaceError(
                    f"old_string begins or ends in the middle of {cut}, so replacing it would break that "
                    "command. Quote whole commands; a table row ends with two backslashes."
                )
            return content[:idx] + new_string + content[idx + len(search):], name

    if found_but_ambiguous:
        raise MultipleMatchesError(
            "Found MULTIPLE matches for old_string. Include more surrounding "
            "lines so the match is unique, or pass replace_all=true to change "
            "every occurrence."
        )
    numbered = _without_line_numbers(old_string)
    if numbered and numbered != old_string:
        return replace(content, numbered, _without_line_numbers(new_string) or new_string, replace_all)
    raise NotFoundError(
        "Could not find old_string in the file. It must match the file's actual "
        "text — check whitespace, indentation and line endings. Re-read the file "
        "(read_section or read_file) and copy the text exactly, WITHOUT the "
        "`12: ` line-number prefix."
    )
