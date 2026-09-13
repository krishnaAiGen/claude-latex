"""Tolerant unified-diff parser and applier for LaTeX edits.

The cascade absorbs whitespace drift from cheap models (DeepSeek V4 Flash,
Gemini Flash) so they can be used as the primary editor model. When the cascade
refuses a hunk, the caller (modify_latex.py) escalates to Sonnet for regeneration.

Five tiers: four match on content (exact → whitespace-normalized →
indent-flexible → fuzzy), then a last one that strips `N: ` line-number prefixes
the model copied out of a numbered `read_file` and retries the content tiers.
That one runs last precisely so it cannot mis-fire on a real line that begins
with digits and a colon — such a line anchors at tier 1.

The parser intentionally ignores `@@ -X,Y +X,Y @@` line numbers — models hallucinate
them, and the context-line anchoring makes them unnecessary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher


@dataclass
class Hunk:
    file: str | None
    pre_lines: list[str]
    post_lines: list[str]
    raw: str


@dataclass
class ApplyResult:
    document: str
    applied: list[tuple[Hunk, str]] = field(default_factory=list)
    failed: list[Hunk] = field(default_factory=list)

    @property
    def tier_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for _, tier in self.applied:
            counts[tier] = counts.get(tier, 0) + 1
        return counts


_FUZZY_THRESHOLD = 0.80
_FUZZY_AMBIGUITY_DELTA = 0.05


def _strip_markdown_fences(text: str) -> str:
    """Cheap models often wrap the diff in ```diff ... ```. Strip a single outer fence."""
    t = text.strip()
    if t.startswith("```"):
        first_nl = t.find("\n")
        if first_nl != -1:
            t = t[first_nl + 1 :]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3].rstrip()
    return t


def parse_udiff(response_text: str) -> list[Hunk]:
    """Parse a unified-diff response into hunks.

    Recognises ``--- path`` / ``+++ path`` file headers (multi-file support) and
    ``@@ ... @@`` hunk markers. Line numbers in hunk headers are ignored.
    """
    text = _strip_markdown_fences(response_text or "")
    if not text:
        return []

    hunks: list[Hunk] = []
    current_file: str | None = None
    lines = text.split("\n")
    i = 0

    while i < len(lines):
        line = lines[i]

        if line.startswith("--- "):
            # `--- a/path` or `--- path`; strip the optional a/ prefix
            path = line[4:].strip()
            if path.startswith("a/"):
                path = path[2:]
            current_file = path or current_file
            i += 1
            continue

        if line.startswith("+++ "):
            path = line[4:].strip()
            if path.startswith("b/"):
                path = path[2:]
            current_file = path or current_file
            i += 1
            continue

        if line.startswith("@@"):
            # Hunk body runs until the next header, a closing markdown fence, or EOF.
            hunk_start = i
            i += 1
            body: list[str] = []
            while i < len(lines):
                nxt = lines[i]
                if nxt.startswith("@@") or nxt.startswith("--- ") or nxt.startswith("+++ "):
                    break
                # A line of only backticks is a closing markdown fence — the diff
                # block is over. Tool-agent responses embed the diff inside a ```
                # code block followed by prose/BibTeX; without this guard the body
                # parser would consume all of that text into pre_lines, making the
                # hunk impossible to match against the document.
                if nxt.rstrip() and all(c == "`" for c in nxt.rstrip()):
                    i += 1  # skip the fence line itself
                    break
                body.append(nxt)
                i += 1

            pre_lines: list[str] = []
            post_lines: list[str] = []
            for hl in body:
                if not hl:
                    # Blank line — treat as blank context line (tolerant).
                    pre_lines.append("")
                    post_lines.append("")
                elif hl[0] == "+":
                    post_lines.append(hl[1:])
                elif hl[0] == "-":
                    pre_lines.append(hl[1:])
                elif hl[0] == " ":
                    pre_lines.append(hl[1:])
                    post_lines.append(hl[1:])
                else:
                    # Unprefixed line inside a hunk body — cheap-model drift.
                    # Treat as context.
                    pre_lines.append(hl)
                    post_lines.append(hl)

            # Trim trailing blank lines that snuck in between hunks.
            while pre_lines and pre_lines[-1] == "" and post_lines and post_lines[-1] == "":
                pre_lines.pop()
                post_lines.pop()

            if pre_lines or post_lines:
                hunks.append(
                    Hunk(
                        file=current_file,
                        pre_lines=pre_lines,
                        post_lines=post_lines,
                        raw="\n".join(lines[hunk_start:i]),
                    )
                )
            continue

        i += 1

    return hunks


# --- Splicing helpers ----------------------------------------------------------


def _split_doc(doc: str) -> tuple[list[str], bool]:
    """Split doc into lines, preserving whether the original had a trailing newline."""
    has_trailing_nl = doc.endswith("\n")
    parts = doc.split("\n")
    if has_trailing_nl:
        parts = parts[:-1]
    return parts, has_trailing_nl


def _join_doc(lines: list[str], has_trailing_nl: bool) -> str:
    out = "\n".join(lines)
    if has_trailing_nl:
        out += "\n"
    return out


def _splice_lines(doc: str, start: int, count: int, new_lines: list[str]) -> str:
    doc_lines, has_trailing_nl = _split_doc(doc)
    spliced = doc_lines[:start] + list(new_lines) + doc_lines[start + count :]
    return _join_doc(spliced, has_trailing_nl)


# --- Tier 1: exact ------------------------------------------------------------


def _try_exact(doc: str, pre_lines: list[str], post_lines: list[str]) -> str | None:
    if not pre_lines:
        return None
    pre_text = "\n".join(pre_lines)
    post_text = "\n".join(post_lines)
    if pre_text in doc:
        return doc.replace(pre_text, post_text, 1)
    return None


# --- Tier 2: whitespace-normalized --------------------------------------------


def _normalize_ws(line: str) -> str:
    """Collapse internal whitespace runs and strip trailing whitespace.

    Leading whitespace is preserved so indent-flexible matching is delegated to
    the next tier rather than being absorbed silently here (which would produce
    correctly-matched but wrongly-indented output).
    """
    j = 0
    while j < len(line) and line[j] in " \t":
        j += 1
    leading = line[:j]
    rest = line[j:].rstrip()
    return leading + " ".join(rest.split())


def _try_ws_normalized(
    doc: str, pre_lines: list[str], post_lines: list[str]
) -> str | None:
    if not pre_lines:
        return None
    doc_lines, _ = _split_doc(doc)
    if len(pre_lines) > len(doc_lines):
        return None

    pre_norm = [_normalize_ws(l) for l in pre_lines]
    n = len(pre_lines)
    for i in range(len(doc_lines) - n + 1):
        window = doc_lines[i : i + n]
        if [_normalize_ws(l) for l in window] == pre_norm:
            return _splice_lines(doc, i, n, post_lines)
    return None


# --- Tier 3: indent-flexible --------------------------------------------------


def _leading_indent(line: str) -> str:
    j = 0
    while j < len(line) and line[j] in " \t":
        j += 1
    return line[:j]


def _common_indent(lines: list[str]) -> str:
    non_empty = [l for l in lines if l.strip()]
    if not non_empty:
        return ""
    indents = [_leading_indent(l) for l in non_empty]
    # Find longest common prefix among the indent strings
    base = indents[0]
    for ind in indents[1:]:
        i = 0
        m = min(len(base), len(ind))
        while i < m and base[i] == ind[i]:
            i += 1
        base = base[:i]
        if not base:
            return ""
    return base


def _strip_indent(lines: list[str], indent: str) -> list[str]:
    if not indent:
        return list(lines)
    return [l[len(indent) :] if l.startswith(indent) else l for l in lines]


def _try_indent_flexible(
    doc: str, pre_lines: list[str], post_lines: list[str]
) -> str | None:
    if not pre_lines:
        return None
    doc_lines, _ = _split_doc(doc)
    n = len(pre_lines)
    if n > len(doc_lines):
        return None

    pre_indent = _common_indent(pre_lines)
    pre_stripped = _strip_indent(pre_lines, pre_indent)
    pre_norm = [_normalize_ws(l) for l in pre_stripped]

    for i in range(len(doc_lines) - n + 1):
        window = doc_lines[i : i + n]
        win_indent = _common_indent(window)
        if win_indent == pre_indent:
            # Tier 2 would have matched this; skip to avoid redundant work.
            continue
        win_stripped = _strip_indent(window, win_indent)
        if [_normalize_ws(l) for l in win_stripped] == pre_norm:
            # Re-indent post_lines: strip pre's indent, add window's indent
            post_stripped = _strip_indent(post_lines, pre_indent)
            post_reindented = [
                (win_indent + l) if l.strip() else l for l in post_stripped
            ]
            return _splice_lines(doc, i, n, post_reindented)
    return None


# --- Tier 4: fuzzy ------------------------------------------------------------


def _try_fuzzy(
    doc: str,
    pre_lines: list[str],
    post_lines: list[str],
    threshold: float = _FUZZY_THRESHOLD,
    ambiguity_delta: float = _FUZZY_AMBIGUITY_DELTA,
) -> str | None:
    if not pre_lines:
        return None
    doc_lines, _ = _split_doc(doc)
    n = len(pre_lines)
    if n == 0 or n > len(doc_lines):
        return None

    pre_text = "\n".join(pre_lines)

    best_score = 0.0
    second_best = 0.0
    best_pos = -1
    best_count = 0

    # Search windows of length n-1, n, n+1 to tolerate one-line drift.
    window_sizes = sorted({max(1, n - 1), n, min(len(doc_lines), n + 1)})
    for w in window_sizes:
        if w > len(doc_lines):
            continue
        for i in range(len(doc_lines) - w + 1):
            window_text = "\n".join(doc_lines[i : i + w])
            ratio = SequenceMatcher(None, pre_text, window_text).ratio()
            if ratio > best_score:
                second_best = best_score
                best_score = ratio
                best_pos = i
                best_count = w
            elif ratio > second_best:
                second_best = ratio

    if best_score < threshold or best_pos < 0:
        return None
    # Ambiguity guard: refuse if a near-tie exists elsewhere in the doc.
    if best_score - second_best < ambiguity_delta and second_best >= threshold:
        return None

    return _splice_lines(doc, best_pos, best_count, post_lines)


# --- Tier 5: line-number prefixes copied out of a numbered read ---------------
#
# `read_file` / `read_section` return `   12: content` so the model can reason
# about positions. The cost is that it sometimes copies the prefix into a hunk,
# and such a hunk can never anchor — the document has no "12: " in it.
#
# This runs LAST, only after all four content tiers have refused, so it cannot
# mis-fire on a legitimate line that happens to start with digits and a colon
# (a tabular row, an enumerate label): such a line would have matched at tier 1.

_LINE_NO_RE = re.compile(r"^\s{0,8}\d{1,6}:\s?")


def _strip_line_numbers(lines: list[str]) -> tuple[list[str], int]:
    """Remove a leading `N: ` from each line. Returns (stripped, how_many_hit)."""
    out: list[str] = []
    hits = 0
    for line in lines:
        stripped = _LINE_NO_RE.sub("", line, count=1)
        if stripped != line:
            hits += 1
        out.append(stripped)
    return out, hits


def _try_denumbered(doc: str, pre_lines: list[str], post_lines: list[str]) -> str | None:
    pre_clean, pre_hits = _strip_line_numbers(pre_lines)
    if not pre_hits:
        return None  # nothing numbered — this tier has no opinion
    post_clean, _ = _strip_line_numbers(post_lines)
    # Give the CLEANED hunk the full cascade, fuzzy included: once the prefixes
    # are gone, a fuzzy match is matching real content again.
    for _name, fn in (*_STRICT_TIERS, ("fuzzy", _try_fuzzy)):
        out = fn(doc, pre_clean, post_clean)
        if out is not None:
            return out
    return None


# --- Top-level apply ----------------------------------------------------------

# Strict tiers first: they compare real content and cannot match a hunk whose
# lines carry `N: ` prefixes, so a LEGITIMATE line that begins with digits and a
# colon (a tabular row, an enumerate label) anchors here and never reaches the
# de-numbering step.
_STRICT_TIERS = (
    ("exact", _try_exact),
    ("ws_normalized", _try_ws_normalized),
    ("indent_flexible", _try_indent_flexible),
)

# `denumbered` MUST precede `fuzzy`. Fuzzy at threshold 0.80 will happily match a
# numbered hunk against the unnumbered document — and then splice the numbered
# `+` lines in, writing "  2: text" into the .tex. Stripping a prefix we can
# identify exactly beats approximating over it.
_TIERS = _STRICT_TIERS + (
    ("denumbered", _try_denumbered),
    ("fuzzy", _try_fuzzy),
)


def apply_udiff(document: str, hunks: list[Hunk]) -> ApplyResult:
    """Apply hunks to `document` using the 4-tier cascade.

    Hunks are applied left-to-right against the running document. A hunk that
    fails all four tiers is recorded in `result.failed` and the document is left
    unchanged at that position; subsequent hunks still attempt to apply.
    """
    doc = document
    result = ApplyResult(document=doc)

    for hunk in hunks:
        applied = False
        if hunk.pre_lines:
            for tier_name, tier_fn in _TIERS:
                out = tier_fn(doc, hunk.pre_lines, hunk.post_lines)
                if out is not None:
                    doc = out
                    result.applied.append((hunk, tier_name))
                    applied = True
                    break
        if not applied:
            result.failed.append(hunk)

    result.document = doc
    return result


def minimal_char_edits(old: str, new: str) -> list[tuple[int, int, str]]:
    """Return minimal (start, end, replacement) character-range edits transforming
    `old` into `new`.

    Ranges are in OLD-string coordinates, non-overlapping and ascending; applying
    them in REVERSE order keeps earlier offsets valid. This is used to push an AI
    edit into a live CRDT Y.Text as localized splices instead of a whole-document
    delete+insert — so concurrent human edits in *untouched* regions of the file
    merge cleanly (a full replace would catch them inside the deleted range and
    relocate/clobber them).

    The result is derived from `new` directly (not from the udiff), so it is exactly
    consistent with whatever the tolerant cascade produced — there is no second,
    divergent application path.
    """
    if old == new:
        return []

    n_old, n_new = len(old), len(new)

    # Trim the common prefix/suffix so SequenceMatcher only runs on the changed
    # middle. For the common case (a small edit in a large file) this is what keeps
    # the diff cheap and the resulting splice tight.
    p = 0
    max_p = min(n_old, n_new)
    while p < max_p and old[p] == new[p]:
        p += 1
    s = 0
    max_s = min(n_old - p, n_new - p)
    while s < max_s and old[n_old - 1 - s] == new[n_new - 1 - s]:
        s += 1

    old_mid = old[p : n_old - s]
    new_mid = new[p : n_new - s]

    if not old_mid and not new_mid:
        return []

    edits: list[tuple[int, int, str]] = []
    sm = SequenceMatcher(None, old_mid, new_mid, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        edits.append((p + i1, p + i2, new_mid[j1:j2]))

    # Fallback: prefix/suffix trim left a pure replace with no internal structure.
    if not edits:
        edits.append((p, n_old - s, new_mid))
    return edits


def render_hunks(hunks: list[Hunk]) -> str:
    """Reconstruct unified-diff text from hunks, for prompting the Sonnet retry."""
    out: list[str] = []
    current_file: str | None = object()  # sentinel != any string
    for h in hunks:
        if h.file != current_file:
            path = h.file or "main.tex"
            out.append(f"--- {path}")
            out.append(f"+++ {path}")
            current_file = h.file
        out.append("@@ ... @@")
        # Reconstruct interleaved lines. We've lost the original ordering of `-`
        # and `+` lines (they're split into pre/post), so we emit deletions then
        # additions then any pure-context tail — a minor cosmetic hit. Models
        # don't need byte-exact rendering since they only read it as a hint.
        pre = list(h.pre_lines)
        post = list(h.post_lines)
        # Identify trailing shared context (lines equal at the tail of both)
        tail_ctx: list[str] = []
        while pre and post and pre[-1] == post[-1]:
            tail_ctx.insert(0, pre.pop())
            post.pop()
        head_ctx: list[str] = []
        while pre and post and pre[0] == post[0]:
            head_ctx.append(pre.pop(0))
            post.pop(0)
        for l in head_ctx:
            out.append(f" {l}")
        for l in pre:
            out.append(f"-{l}")
        for l in post:
            out.append(f"+{l}")
        for l in tail_ctx:
            out.append(f" {l}")
    return "\n".join(out)
