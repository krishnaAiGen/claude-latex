"""Extended toolkit, the half that changes the project. Every tool here proposes, and
`approval._gated` decides.

Ordering rule inherited from approval.py: when the user answers a card the tool runs
again from its first line, so expensive work is stored in `prepared()` under the
edit id before the card goes up.
"""
from __future__ import annotations

import asyncio
import base64
import csv
import io
import logging
import os
import posixpath
import re
import zipfile
from typing import Literal

from langchain_core.tools import tool

from app.agent.tools import approval
from app.agent.tools.approval import _emit_status, _gated, stable_edit_id
from app.agent.tools.toolkit_base import (
    _last_figure, already_decided, card, clean_path, file_paths, here, is_text, keep_alive,
    over_budget, picture_url, prepared, read_bytes, root_of, run_settings, trim_margins, working_copy,
)
from app.config import settings
from app.services import file_store
from app.services.collab_session import get_session
from app.services.diff import compute_diff

logger = logging.getLogger("agent.toolkit")

_BUSY = "var(--accent-2)"
_HANDLED = "That was already handled earlier in this turn."


async def _save(owner: str, project: str, path: str, data: bytes) -> None:
    if is_text(path):
        text = data.decode("utf-8", "replace")
        await approval._create_file_live(owner, project, path, text)
        approval._observe(project, path, text)
    else:
        await approval._create_binary_file_live(owner, project, path, data)


async def _project_texts(owner: str, project: str) -> dict[str, str]:
    """Every file whose contents can refer to another file or symbol."""
    out = {}
    for p in await file_paths(owner, project):
        if p.lower().endswith((".tex", ".bib", ".sty", ".cls")):
            if text := await approval._read_current_text(owner, project, p):
                out[p] = text
    return out


def _merged_diff(changes: dict[str, tuple[str, str]]) -> list:
    out: list = []
    for path, (old, new) in changes.items():
        out.append({"type": "insert", "line": 0, "content": f"── {path}"})
        out += compute_diff(old, new)
    return out[:600]


async def _apply_changes(owner: str, project: str, changes: dict[str, tuple[str, str]]) -> None:
    for path, (old, new) in changes.items():
        await approval._replace_file_live(owner, project, path, new, old)
        approval._observe(project, path, new)


# ── Files ─────────────────────────────────────────────────────────────────────

_REF_RE = re.compile(
    r"(\\(?:input|include|subfile|includegraphics|includepdf|includesvg|lstinputlisting|"
    r"verbatiminput|bibliography|addbibresource|documentclass|usepackage)\*?"
    r"\s*(?:\[[^\]]*\]\s*)?\{|\btable\s*(?:\[[^\]]*\]\s*)?\{)([^{}\n]+)(\})"
)
_GRAPHICSPATH_RE = re.compile(r"\\graphicspath\s*\{((?:\s*\{[^{}]*\}\s*)+)\}")
_IMPLIED = (".tex", ".bib", ".cls", ".sty", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg")


def rewrite_references(texts: dict[str, str], moved: dict[str, str], roots: set[str]) -> dict[str, tuple[str, str]]:
    """{file: (old text, new text)} with every reference to a moved file updated.

    A path in LaTeX is relative to the folder of the document being compiled, may drop
    its extension, and may be found through \\graphicspath. A reference is rewritten in
    the style it was written in. `roots` are the folders documents compile from.
    """
    gfx = [clean_path(d) for t in texts.values() for m in _GRAPHICSPATH_RE.findall(t)
           for d in re.findall(r"\{([^{}]*)\}", m)]
    out: dict[str, tuple[str, str]] = {}
    for path, text in texts.items():
        bases = list(dict.fromkeys(["", *sorted(roots), posixpath.dirname(path)]))
        search = bases + [posixpath.normpath(posixpath.join(b, g)) for b in bases for g in gfx]

        def retarget(ref: str) -> str:
            name = ref.strip()
            for base in search:
                full = posixpath.normpath(posixpath.join(base, name))
                for ext in ("", *_IMPLIED):
                    new = moved.get(full + ext)
                    if new is None:
                        continue
                    # A \graphicspath folder only helps while the file stays in it.
                    home = base if base in bases or new.startswith(base + "/") else bases[0]
                    rel = posixpath.relpath(new, home or ".")
                    if ext and rel.lower().endswith(ext):
                        rel = rel[: -len(ext)]
                    return ref.replace(name, rel)
            return ref

        new = _REF_RE.sub(
            lambda m: m.group(1) + ",".join(retarget(r) for r in m.group(2).split(",")) + m.group(3), text)
        if new != text:
            out[path] = (text, new)
    return out


def _document_folders(texts: dict[str, str]) -> set[str]:
    return {posixpath.dirname(p) for p, t in texts.items() if "\\documentclass" in t}


@tool
async def manage_files(action: Literal["rename", "delete"], path: str, new_path: str = "") -> str:
    """Rename, move or delete a project file, after the user approves.

    A rename (or a move to another folder) also updates every \\input, \\includegraphics,
    \\bibliography and similar reference, so nothing breaks. It accepts a folder too.
    Deleting takes one file at a time, always asks, and cannot be undone: only do it when
    the user asked for that file to go. Never delete a file because it looks unused.
    """
    owner, project, _ = here()
    path, new_path = clean_path(path), clean_path(new_path)
    paths = await file_paths(owner, project)
    edit_id = stable_edit_id("manage_files", {"a": action, "p": path, "n": new_path})
    if already_decided(project, edit_id):
        return _HANDLED
    inside = [p for p in paths if p.startswith(path + "/")]
    if path not in paths and not inside:
        return f"{path} does not exist. Check with list_project_files."
    texts = await _project_texts(owner, project)
    roots = _document_folders(texts)

    if action == "delete":
        if run_settings().autonomous:
            return "Files are not deleted in autonomous mode, where nobody reviews it. Tell the user which file you would remove."
        if inside:
            return f"{path} is a folder. Delete files one at a time."
        users = sorted(rewrite_references(texts, {path: path + "~gone"}, roots))
        users = [u for u in users if u != path]
        old = texts.get(path) or (await approval._read_current_text(owner, project, path) if is_text(path) else "")
        review = card(
            "delete_file", edit_id, path, diff=compute_diff(old, "")[:300], original=old, always_ask=True,
            note="This deletes the file for everyone on the project and cannot be undone."
            + (f" It is still used in {', '.join(users)}." if users else ""),
        )

        async def _delete() -> str:
            from app.routers.files import _delete_from_cache, _purge_from_collab

            approval._note_applied(project, path)
            await file_store.adelete_path(owner, project, path)
            await asyncio.to_thread(_delete_from_cache, owner, project, path)
            await _purge_from_collab(project, owner, path)
            if sess := get_session(project):
                await sess.broadcast_json({"type": "file_deleted", "path": path, "primary_tex": None})
            return f"Deleted {path}." + (f" Remove what still refers to it in {', '.join(users)}." if users else "")

        return await _gated(review, _delete)

    if not new_path or new_path == path:
        return "Pass new_path, different from path."
    if not inside and not posixpath.splitext(new_path)[1]:
        new_path += posixpath.splitext(path)[1]
    moved = {p: new_path + p[len(path):] for p in inside} or {path: new_path}
    if clash := [n for n in moved.values() if n in paths and n not in moved]:
        return f"{clash[0]} already exists. Pick another name."
    changes = rewrite_references(texts, moved, roots)
    review = card(
        "rename_file", edit_id, path, diff=_merged_diff(changes),
        note=f"{path} becomes {new_path}. " + (
            f"References are updated in {', '.join(changes)}." if changes else "Nothing refers to it by path."),
        files={p: old for p, (old, _) in changes.items()},
    )

    async def _rename() -> str:
        await _apply_changes(owner, project, changes)
        # Storage can be seconds behind the live text, and it is storage that moves.
        latest = {}
        for old in moved:
            if is_text(old) and (text := await approval._read_current_text(owner, project, old)):
                latest[old] = text
                await file_store.awrite_file(owner, project, old, text)
        await file_store.arename_path(owner, project, path, new_path)
        if sess := get_session(project):
            await sess.broadcast_json({"type": "file_renamed", "old_path": path, "new_path": new_path})
            for old, new in moved.items():
                for update in (
                    sess.replace_file_text(new, latest[old]) if old in latest else None, sess.remove_file(old),
                ):
                    if update:
                        await sess.broadcast_update(update, exclude_ws=None)
            sess.schedule_snapshot()
        for old, new in moved.items():
            approval._note_applied(project, new)
            if old in latest:
                approval._observe(project, new, latest[old])
        return f"Renamed {path} to {new_path}. References updated in: {', '.join(changes) or 'none needed'}."

    return await _gated(review, _rename)


_NAME_OK = {
    "label": re.compile(r"^[^\s{}\\,%#]+$"), "citation": re.compile(r"^[^\s{}\\,%#]+$"),
    "macro": re.compile(r"^[A-Za-z@]+$"),
}


def rename_in(text: str, kind: str, old: str, new: str, is_bib: bool) -> str:
    """`text` with one symbol renamed: only where it is that symbol, never in prose."""
    def in_list(m: re.Match) -> str:
        keys = [k.replace(k.strip(), new) if k.strip() == old else k for k in m.group(2).split(",")]
        return m.group(1) + ",".join(keys) + m.group(3)

    if kind == "macro":
        return re.sub(rf"\\{re.escape(old)}(?![A-Za-z@])", lambda _: "\\" + new, text)
    if kind == "label":
        return re.sub(r"(\\(?:label|\w*ref\w*|hyperref)\*?\s*(?:\{|\[(?=[^\]]*\]\s*\{)))([^{}\]]+)([}\]])", in_list, text)
    if is_bib:
        text = re.sub(rf"(@\w+\s*\{{\s*){re.escape(old)}(\s*,)", lambda m: m.group(1) + new + m.group(2), text)
        return re.sub(r"(\bcrossref\s*=\s*[{\"]\s*)([^}\"]+)([}\"])", in_list, text)
    return re.sub(r"(\\(?:\w*cite\w*|nocite|bibitem)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{)([^{}]+)(\})", in_list, text, flags=re.I)


@tool
async def rename_symbol(kind: Literal["label", "citation", "macro"], old: str, new: str) -> str:
    """Rename a \\label, a citation key or a macro everywhere it is used, in every file, as
    ONE change to approve. Safer than edit_file with replace_all: it touches the symbol
    only, never the same word in the text. Give macro names with or without the backslash."""
    owner, project, _ = here()
    old, new = old.strip().lstrip("\\"), new.strip().lstrip("\\")
    if not _NAME_OK[kind].match(new) or not old or old == new:
        return f"{new!r} is not a valid new {kind} name."
    edit_id = stable_edit_id("rename_symbol", {"k": kind, "o": old, "n": new})
    if already_decided(project, edit_id):
        return _HANDLED
    texts = await _project_texts(owner, project)
    # Renaming onto a name in use silently merges two things that were different.
    if any(rename_in(t, kind, new, new + "~x", p.lower().endswith(".bib")) != t for p, t in texts.items()):
        return f"{new} is already used in this project. Pick another name."
    changes = {}
    for p, t in texts.items():
        after = rename_in(t, kind, old, new, p.lower().endswith(".bib"))
        if after != t:
            changes[p] = (t, after)
    if not changes:
        return f"No {kind} named {old} was found."
    review = card("rename_symbol", edit_id, next(iter(changes)), diff=_merged_diff(changes),
                  original=next(iter(changes.values()))[0], files={p: o for p, (o, _) in changes.items()},
                  note=f"Renames the {kind} {old} to {new} in {len(changes)} file(s).")

    async def _apply() -> str:
        await _apply_changes(owner, project, changes)
        return f"Renamed {old} to {new} in {', '.join(changes)}." + await approval._post_edit_diagnostics(
            owner, project, next(iter(changes)))

    return await _gated(review, _apply)


@tool
async def restore_version(version: str, path: str) -> str:
    """Put one file back to how it was in an earlier version (an id from project_history),
    after the user approves. Look at the difference with project_history first."""
    from app.agent.tools.toolkit_read import find_version

    owner, project, _ = here()
    path = clean_path(path)
    edit_id = stable_edit_id("restore_version", {"v": version, "p": path})
    if already_decided(project, edit_id):
        return _HANDLED
    got, why = await find_version(version)
    if not got:
        return why
    if path not in got["files"]:
        return f"{version} does not contain {path}. It has: {', '.join(got['files'])}"
    old, now = got["files"][path], await approval._read_current_text(owner, project, path)
    if old == now:
        return f"{path} is already identical to {version}."
    if not old.strip():
        return f"{path} was empty in {version}; restoring it would erase the file. Nothing was changed."
    review = card("restore_version", edit_id, path, diff=compute_diff(now, old), original=now, proposed=old,
                  note=f"Puts {path} back to {version}. Everything written in it since then is removed.")

    async def _apply() -> str:
        await _apply_changes(owner, project, {path: (now, old)})
        return f"Restored {path} from {version}." + await approval._post_edit_diagnostics(owner, project, path)

    return await _gated(review, _apply)


# ── Python ────────────────────────────────────────────────────────────────────

_PROTECTED = (".tex", ".bib", ".cls", ".sty", ".bst")


@tool
async def run_python(code: str, inputs: list[str] | None = None, outputs: list[str] | None = None,
                     caption: str = "", timeout: int = 60) -> str:
    """Run a Python script in an isolated sandbox: analyse data, compute statistics, make
    publication-quality plots, build tables. numpy, pandas, matplotlib and scipy are there.

    - `inputs`: project files the script reads. They appear at the same relative paths.
    - `outputs`: files to keep, e.g. ["figures/accuracy.pdf"]. The script must write them at
      exactly these paths. The user approves them, and the script is saved in scripts/ so the
      figure can be reproduced. With no outputs you just get what the script printed.
    - Save plots as .pdf (vector). Paper-sized fonts, a one-column 3.5in width and
      colour-blind-safe colours are already the default: use figsize=(7.1, 2.8) for two
      columns and do not restyle without a reason.

    REAL DATA ONLY. Read numbers from `inputs`. If the user typed them in the chat, save them
    with create_file first. Never invent, extrapolate or "simulate" results, and never type in
    values you remember from a paper. Random numbers are fine only when the user asked for a
    simulation, and then the caption must say so. Quote only numbers the script printed.
    Each call starts clean: nothing is kept between runs. There is no way to ask for input.
    """
    from app.services import editor_sandbox
    from app.services.sandbox_client import SandboxUnavailable

    owner, project, _ = here()
    inputs = list(dict.fromkeys(clean_path(p) for p in inputs or [] if clean_path(p)))
    outputs = list(dict.fromkeys(clean_path(p) for p in outputs or [] if clean_path(p)))
    if len(code) > 60_000:
        return "The script is too long. Split the work into smaller runs."
    edit_id = stable_edit_id("run_python", {"c": code, "i": inputs, "o": outputs})
    done = prepared(project)
    if edit_id not in done:
        if already_decided(project, edit_id):
            return _HANDLED
        existing = set(await file_paths(owner, project))
        if clash := [p for p in outputs if p in existing and p.lower().endswith(_PROTECTED)]:
            return f"A script may not overwrite {clash[0]}. Write to a new file, or change it with edit_file."
        data: dict[str, bytes] = {}
        for p in inputs:
            blob = await read_bytes(owner, project, p)
            if blob is None:
                return f"Input {p} does not exist. Check the path with list_project_files."
            if len(blob) > editor_sandbox.MAX_INPUT_BYTES:
                return f"Input {p} is larger than {editor_sandbox.MAX_INPUT_BYTES // 1024 // 1024}MB."
            data[p] = blob
        if stop := over_budget(project, "run_python", 10):
            return stop
        await _emit_status("Python", "Running a script in the sandbox", _BUSY)
        try:
            run = await keep_alive(editor_sandbox.run_python(owner, project, code, data, outputs, timeout))
        except SandboxUnavailable as e:
            return f"The Python sandbox is not available ({e}). Tell the user; do not make up what the script would have printed."
        printed = f"\nOUTPUT:\n{run.stdout.strip()}" if run.stdout.strip() else "\n(The script printed nothing.)"
        errors = f"\nERRORS AND WARNINGS:\n{run.stderr.strip()}" if run.stderr.strip() else ""
        if run.timed_out:
            return f"The script was stopped after {timeout}s.{printed}{errors}"
        if run.exit_code:
            return f"The script FAILED (exit code {run.exit_code}). Fix it and run it again.{printed}{errors}"
        if not outputs:
            extra = f"\nIt also wrote {', '.join(run.files)}; pass a path in `outputs` to keep it." if run.files else ""
            return f"The script ran.{printed}{errors}{extra}"
        if missing := [p for p in outputs if p not in run.files]:
            dropped = f" Too large or too many: {', '.join(run.skipped)}." if run.skipped else ""
            return (f"The script ran but did not write {', '.join(missing)}. It wrote: "
                    f"{', '.join(run.files) or 'nothing'}.{dropped}{printed}{errors}")
        done[edit_id] = {"files": {p: run.files[p] for p in outputs}, "said": printed + errors,
                         "replaces": [p for p in outputs if p in existing]}

    got: dict = done[edit_id]  # type: ignore[assignment]
    script = f"scripts/{posixpath.splitext(posixpath.basename(outputs[0]))[0]}.py"
    notes = [f"Made from {', '.join(inputs)}." if inputs else
             "This script read no project file, so every number in it comes from the script itself. Check them."]
    if re.search(r"\brandom\b|\brng\b|default_rng", code):
        notes.append("It uses random numbers.")
    notes.append(f"Saves {', '.join([*outputs, script])}.")
    if got["replaces"]:
        notes.append(f"Replaces the existing {', '.join(got['replaces'])}.")
    preview = None
    shown = next((p for p in outputs if p.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".svg"))), None)
    if shown:
        try:
            preview = await asyncio.to_thread(picture_url, got["files"][shown], shown, max_px=1200)
        except Exception:
            return f"{shown} is not a readable {posixpath.splitext(shown)[1]} file. Fix how the script saves it."
    first = outputs[0]
    text = got["files"][first].decode("utf-8", "replace") if is_text(first) and not preview else ""
    review = card("run_python", edit_id, first, preview_image=preview, caption=caption, is_new=not got["replaces"],
                  diff=compute_diff("", text)[:300] if text else [], proposed=code, note=" ".join(notes))

    async def _apply() -> str:
        for p, blob in got["files"].items():
            await _save(owner, project, p, blob)
        await _save(owner, project, script, code.encode("utf-8"))
        use = f" Add it with \\includegraphics[width=\\linewidth]{{{shown}}} in a figure environment." if shown else ""
        return f"Saved {', '.join([*outputs, script])}.{use}{got['said']}"

    return await _gated(review, _apply)


# ── Tables ────────────────────────────────────────────────────────────────────

_SPECIAL = {"&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
            "~": r"\textasciitilde{}", "^": r"\textasciicircum{}", "\\": r"\textbackslash{}",
            "<": r"\textless{}", ">": r"\textgreater{}", "±": r"$\pm$", "−": "$-$"}
_GREEK = dict(zip("αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΥΦΨΩ", (
    "alpha beta gamma delta varepsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon varphi chi "
    "psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega").split()))
_SPECIAL |= {c: f"$\\{name}$" for c, name in _GREEK.items()}
_SPECIAL |= {c: f"$\\{name}$" for c, name in {
    "µ": "mu", "×": "times", "·": "cdot", "≤": "leq", "≥": "geq", "≠": "neq", "≈": "approx", "∞": "infty",
    "→": "rightarrow", "←": "leftarrow", "∼": "sim", "∂": "partial", "√": "surd", "∈": "in", "Ω": "Omega", "∆": "Delta"}.items()}
_SPECIAL |= {c: f"$_{n}$" for n, c in enumerate("₀₁₂₃₄₅₆₇₈₉")} | {c: f"$^{n}$" for n, c in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")}
_SPECIAL |= {"⁻": "$^-$", "⁺": "$^+$", "₋": "$_-$", "₊": "$_+$", "°": r"$^\circ$", "′": "$'$", "\u202f": "~", "\u2009": "~", "\xa0": "~"}
_COLUMN_PT = {"column": 240.0, "page": 469.0}


def escape(text: str) -> str:
    # A cell that is already maths, like $R^2$, is meant as maths.
    return "".join(
        part if i % 2 else "".join(_SPECIAL.get(c, c) for c in part)
        for i, part in enumerate(re.split(r"(\$(?=[^$\s])[^$]*[\\^_][^$]*\$)", text)))


def _read_rows(raw: str) -> list[list[str]]:
    """A spreadsheet's rows. Where the decimal mark is a comma, columns are split by ";"."""
    raw = raw.lstrip("\ufeff")
    first = raw.split("\n")[0]
    mark = max("\t;,", key=lambda c: (first.count(c), c == ","))
    return [r for r in csv.reader(io.StringIO(raw), delimiter=mark) if any(x.strip() for x in r)]


def _number(text: str) -> float | None:
    text = text.strip().replace("−", "-")
    if re.fullmatch(r"-?\d+,\d+\s*%?", text) and not re.fullmatch(r"-?[1-9]\d{0,2},\d{3}\s*%?", text):
        text = text.replace(",", ".")  # 3,14 in most of Europe
    try:
        return float(text.replace(",", "").rstrip("% "))
    except ValueError:
        return None


def build_tabular(rows: list[list[str]], decimals: int | None, best: dict[int, str], headers: list[str]) -> str:
    """A booktabs tabular. Values come from the file; only their rounding can change."""
    cols = range(len(headers))
    numeric = [all(_number(r[c]) is not None for r in rows if r[c].strip()) and any(r[c].strip() for r in rows)
               for c in cols]
    marks = {}
    for c, goal in best.items():
        values = [v for r in rows if (v := _number(r[c])) is not None]
        if values:
            marks[c] = max(values) if goal == "max" else min(values)

    def cell(r: list[str], c: int) -> str:
        raw, value = r[c].strip(), _number(r[c])
        if not raw:
            return "--"
        shown = raw
        if numeric[c] and decimals is not None and "." in raw:
            shown = f"{value:.{decimals}f}" + ("%" if raw.endswith("%") else "")
        shown = f"${escape(shown)}$" if numeric[c] and raw.startswith("-") else escape(shown)
        if c in marks and value == marks[c]:
            return f"\\textbf{{{shown}}}" if not shown.startswith("$") else f"$\\mathbf{{{shown[1:-1]}}}$"
        return shown

    head = " & ".join(escape(h) for h in headers)
    body = "\n".join("    " + " & ".join(cell(r, c) for c in cols) + r" \\" for r in rows)
    spec = "".join("r" if n else "l" for n in numeric)
    return (f"\\begin{{tabular}}{{@{{}}{spec}@{{}}}}\n    \\toprule\n    {head} \\\\\n    \\midrule\n"
            f"{body}\n    \\bottomrule\n  \\end{{tabular}}")


@tool
async def create_table(data_path: str, path: str, caption: str, label: str = "",
                       columns: list[str] | None = None, headers: list[str] | None = None,
                       decimals: int | None = None, bold_max: list[str] | None = None,
                       bold_min: list[str] | None = None, width: Literal["column", "page"] = "column") -> str:
    """Build a publication-style table (booktabs) from a .csv or .tsv in the project, after
    the user approves. Values are copied from the file by code, so they cannot be mistyped.
    It is compiled first and shrunk if it is wider than the column.

    `columns` picks and orders columns by their name in the file; `headers` renames them for
    print. `decimals` rounds. `bold_max` / `bold_min` name columns whose best value is bold.
    `width`="page" for a table that spans both columns. If the user gave the numbers in chat,
    save them as a .csv with create_file first. After approval, \\input the file.
    """
    owner, project, _ = here()
    data_path, path = clean_path(data_path), clean_path(path) or "tables/table.tex"
    if not path.endswith(".tex"):
        path += ".tex"
    edit_id = stable_edit_id("create_table", {
        "d": data_path, "p": path, "c": columns, "h": headers, "n": decimals, "x": bold_max,
        "m": bold_min, "w": width, "t": caption, "l": label})
    done = prepared(project)
    if edit_id not in done:
        if already_decided(project, edit_id):
            return _HANDLED
        if path in await file_paths(owner, project):
            return f"{path} already exists. Choose another name, or change it with edit_file."
        raw = await approval._read_current_text(owner, project, data_path)
        if not raw.strip():
            return f"{data_path} does not exist or is empty."
        rows = _read_rows(raw)
        names, rows = [h.strip() for h in rows[0]], rows[1:]
        want = columns or names
        asked = [*want, *(bold_max or []), *(bold_min or [])]
        if unknown := [c for c in asked if c not in names]:
            return f"No column {', '.join(unknown)} in {data_path}. It has: {', '.join(names)}"
        if headers and len(headers) != len(want):
            return f"`headers` has {len(headers)} names for {len(want)} columns."
        if not rows or len(rows) > 60:
            return f"{data_path} has {len(rows)} data rows; a printed table needs 1 to 60. Aggregate it with run_python first."
        pick = [names.index(c) for c in want]
        rows = [[r[i] if i < len(r) else "" for i in pick] for r in rows]
        best = {want.index(c): "max" for c in bold_max or [] if c in want}
        best |= {want.index(c): "min" for c in bold_min or [] if c in want}
        tabular = build_tabular(rows, decimals, best, headers or want)
        await _emit_status("Table", f"Building {path}", _BUSY)
        from app.services import tikz

        built = await tikz.render(tabular, preamble="\\usepackage{booktabs}")
        # Chinese or Arabic needs the fonts of the user's document, which the test page lacks.
        foreign = built.errors and all("Unicode character" in e for e in built.errors)
        if not built.ok and not foreign:
            return f"The table does not compile: {built.first_error}. Nothing was written."
        wide = (built.width_pt or 0) > _COLUMN_PT[width]
        env = "table*" if width == "page" else "table"
        inner = f"\\resizebox{{\\linewidth}}{{!}}{{%\n  {tabular}}}" if wide else tabular
        name = label or "tab:" + posixpath.splitext(posixpath.basename(path))[0]
        done[edit_id] = {
            "png": built.png, "wide": wide,
            "tex": f"% Generated from {data_path}\n\\begin{{{env}}}[htbp]\n  \\centering\n  \\caption{{{caption}}}\n"
                   f"  \\label{{{name}}}\n  {inner}\n\\end{{{env}}}\n"}
    got: dict = done[edit_id]  # type: ignore[assignment]
    preview = "data:image/png;base64," + base64.b64encode(got["png"]).decode() if got["png"] else None
    review = card("create_table", edit_id, path, preview_image=preview, caption=caption, proposed=got["tex"],
                  diff=compute_diff("", got["tex"]), is_new=True,
                  note=f"Values copied from {data_path}." + (" It is wider than the column, so it is scaled down." if got["wide"] else ""))

    async def _apply() -> str:
        await _save(owner, project, path, got["tex"].encode("utf-8"))
        pk = "booktabs" + (" and graphicx" if got["wide"] else "")
        return (f"Saved {path}. Next, add \\input{{{path}}} where it belongs and make sure the preamble loads {pk}."
                + (" It was scaled down to fit; fewer columns would keep the text at full size." if got["wide"] else ""))

    return await _gated(review, _apply)


# ── Scientific figures ────────────────────────────────────────────────────────


def paper_context(texts: dict[str, str], section: str, active: str) -> str:
    """What an illustrator needs from the paper: title, abstract, the section being
    illustrated, and the captions already there. Nothing is cut mid-passage: a part
    that does not fit is left out whole."""
    from app.utils.latex_parser import parse_latex

    tex = {p: t for p, t in texts.items() if p.lower().endswith(".tex")}
    order = sorted(tex, key=lambda p: (p != active, p))
    parts: list[str] = []
    for p in order:
        if m := re.search(r"\\title\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", tex[p]):
            parts.append(f"TITLE: {m.group(1)}")
            break
    for p in order:
        if m := re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", tex[p], re.S):
            parts.append(f"ABSTRACT:\n{m.group(1).strip()}")
            break
    want = section.lower().strip()
    rank = ("method", "approach", "architecture", "model", "framework", "design", "system", "overview", "introduction")
    found: list[tuple[int, str]] = []
    for p in order:
        lines = tex[p].split("\n")
        for s in parse_latex(tex[p]).sections:
            title = s.title.lower()
            body = "\n".join(lines[max(0, s.start_line - 1):s.end_line or len(lines)])
            if want:
                score = 0 if want in title or title in want else None
            else:
                score = next((i for i, w in enumerate(rank, 1) if w in title), None)
            if score is not None:
                found.append((score, f"SECTION \"{s.title}\" ({p}):\n{body}"))
    found.sort(key=lambda f: f[0])
    if not found:
        found = [(9, f"DOCUMENT ({p}):\n{tex[p]}") for p in order]
    room = 60_000
    for _, passage in found:
        if len(passage) <= room and passage not in parts:
            parts.append(passage)
            room -= len(passage)
    captions = [c.strip() for p in order for c in re.findall(r"\\caption\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", tex[p])]
    if captions:
        parts.append("CAPTIONS OF EXISTING FIGURES AND TABLES:\n" + "\n".join(f"- {c}" for c in captions[:20]))
    return "\n\n".join(parts)


@tool
async def create_scientific_image(request: str, path: str, section: str = "", caption: str = "",
                                  reference_image: str = "", revise_last: bool = False) -> str:
    """Create a scientific illustration FROM THE PAPER. It reads the title, abstract and the
    relevant section itself, plans a figure in which every component is backed by a sentence
    of the paper, draws it, checks labels and arrows, and shows it for approval.

    Use it when the user wants a figure of their method, mechanism, apparatus, concept, or a
    graphical abstract. For structure made of boxes and arrows it hands you a finished
    specification to pass to create_diagram, which gives an editable vector figure. It
    refuses to draw data: use run_python or create_diagram kind='chart' for results.

    `request`: what the figure should show and why, in the user's words. `section`: title of
    the section it illustrates. `reference_image`: a project image whose style to match.
    `revise_last`=true changes the previous picture; put only the changes in `request`.
    """
    from app.services import figure_brief, image_gen

    owner, project, active = here()
    path = approval._normalize_figure_path(path)
    edit_id = stable_edit_id("create_scientific_image", {
        "r": request, "p": path, "s": section, "i": reference_image, "v": revise_last})
    done = prepared(project)
    if edit_id not in done:
        if already_decided(project, edit_id):
            return _HANDLED
        if path in await file_paths(owner, project):
            return f"{path} already exists. Choose another filename: a figure is never overwritten."
        if stop := over_budget(project, "create_scientific_image", 6):
            return stop
        reference = None
        if revise_last:
            if project not in _last_figure:
                return "There is no earlier picture this turn to revise. Call it without revise_last."
            reference = await asyncio.to_thread(picture_url, _last_figure[project], "last.png")
        elif reference_image:
            blob = await read_bytes(owner, project, clean_path(reference_image))
            if not blob:
                return f"{reference_image} does not exist."
            reference = await asyncio.to_thread(picture_url, blob, reference_image)

        await _emit_status("Figure", "Reading the paper to plan the figure", _BUSY)
        paper = paper_context(await _project_texts(owner, project), section, active)
        brief = await figure_brief.plan(request, paper, approval._run_model_ctx.get())
        if brief is None:
            return "The figure could not be planned. Try again with a more specific request."
        if brief.renderer == "refuse":
            return f"This must not be drawn by an image model: {brief.reason} Plot the real data instead, or ask the user for the original file."
        doubts = (f"\nNot backed by the paper, so confirm or drop: {', '.join(brief.unsupported)}." if brief.unsupported else "")
        if brief.renderer == "tikz" and not revise_last:
            stem = posixpath.splitext(path)[0]
            return (f"This figure is structure, so draw it as an editable vector diagram. Now call create_diagram with "
                    f"path='{stem}.tex', kind='{brief.kind}', caption={brief.caption or caption!r} and this spec:\n"
                    f"{brief.render_prompt}\nLabels, exactly: {', '.join(brief.labels)}{doubts}")
        if not run_settings().can_images:
            return "Drawing this needs AI image generation, which is not in the user's plan. Offer a TikZ diagram with create_diagram instead."

        prompt = figure_brief.image_prompt(brief)
        if revise_last:
            prompt = f"Edit the attached figure. Change ONLY this and keep everything else identical:\n{request}\n\nFor reference, its specification:\n{prompt}"
        elif reference:
            prompt = f"Match the visual style (palette, line weight, shapes) of the attached figure. Do not copy its content.\n\n{prompt}"
        best: tuple[int, bytes, list[str] | None] | None = None
        for attempt in range(2):
            # Shared with generate_figure: one budget for everything that costs a render.
            used = approval._render_attempts.get(project, 0)
            if used >= settings.image_gen_max_per_turn:
                if best is None:
                    return f"Figure limit reached for this turn ({settings.image_gen_max_per_turn}). Continue with the figures you have."
                break
            approval._render_attempts[project] = used + 1
            await _emit_status("Figure", "Drawing the figure" if not attempt else "Correcting the figure", _BUSY)
            try:
                made = await keep_alive(image_gen.generate(prompt, reference=reference))
            except image_gen.ImageGenUnavailable as e:
                if best is None:
                    return f"The figure could not be drawn: {e}"
                break
            await approval._bill_render(made)
            await _emit_status("Figure", "Checking labels and arrows", _BUSY)
            url = await asyncio.to_thread(picture_url, made.data, "f" + made.ext)
            try:
                problems = await figure_brief.check(url, brief)
            except Exception:
                logger.warning("figure check failed", exc_info=True)
                problems = None
            score = len(problems) if problems is not None else 99
            if best is None or score < best[0]:
                best = (score, made.data, problems)
            if not problems:  # passed, or no verdict to act on
                break
            reference = url
            prompt = ("Fix these mistakes in the attached figure and keep everything else identical:\n- "
                      + "\n- ".join(problems) + f"\n\nIts specification:\n{figure_brief.image_prompt(brief)}")
        assert best is not None
        final = await asyncio.to_thread(trim_margins, best[1]) if path.endswith(".png") else best[1]
        done[edit_id] = {"data": final, "problems": best[2], "caption": caption or brief.caption,
                         "alt": brief.alt_text, "unsupported": brief.unsupported}
        _last_figure[project] = final

    got: dict = done[edit_id]  # type: ignore[assignment]
    notes = ["Drawn by an AI image model. Some publishers restrict these, so check your venue's policy."]
    if got["problems"]:
        notes.append("The automatic check still sees: " + "; ".join(got["problems"]) + ".")
    elif got["problems"] is None:
        notes.append("It could not be checked automatically, so read every label.")
    if got["unsupported"]:
        notes.append(f"Not found in the paper: {', '.join(got['unsupported'])}.")
    preview = await asyncio.to_thread(picture_url, got["data"], "figure.png", max_px=1200)
    review = card("create_scientific_image", edit_id, path, preview_image=preview, caption=got["caption"],
                  is_new=True, note=" ".join(notes))

    async def _apply() -> str:
        await _save(owner, project, path, got["data"])
        return (f"Saved {path}. Next, insert it with edit_file in a figure environment with "
                f"\\includegraphics[width=\\linewidth]{{{path}}} and \\caption{{{got['caption']}}}, and refer to it in the "
                f"text. Alt text, if the class supports it: {got['alt']}")

    return await _gated(review, _apply)


# ── Whole-document operations ─────────────────────────────────────────────────


@tool
async def latex_diff(against: str, path: str = "") -> str:
    """Make a marked-up PDF of what changed (additions blue, deletions struck out in red), the
    kind journals ask for with a revision. `against` is a version id from project_history,
    or another .tex file in the project holding the old text. `path` is where to save the
    PDF. The user approves it first; the paper itself is not touched."""
    from app.agent.tools.toolkit_read import find_version
    from app.services import tex_tools
    from app.services.compiler import _run_pdflatex

    owner, project, active = here()
    out_path = clean_path(path) or "revision/changes.pdf"
    if not out_path.endswith(".pdf"):
        out_path += ".pdf"
    edit_id = stable_edit_id("latex_diff", {"a": against, "p": out_path})
    done = prepared(project)
    if edit_id not in done:
        if already_decided(project, edit_id):
            return _HANDLED
        if stop := over_budget(project, "latex_diff", 3):
            return stop
        names = await file_paths(owner, project)
        old_file = clean_path(against)
        version = None
        if old_file not in names:
            version, why = await find_version(against)
            if not version:
                return why
        await _emit_status("Diff", f"Comparing with {against}", _BUSY)
        async with working_copy(owner, project) as new_dir, working_copy(owner, project) as old_dir:
            new_root = root_of(new_dir, active)
            rel_root = os.path.relpath(new_root, new_dir)
            for p, text in (version["files"] if version else {}).items():
                dest = os.path.join(old_dir, clean_path(p))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                await asyncio.to_thread(_write_text, dest, text)
            old_root = os.path.join(old_dir, old_file if version is None else rel_root)
            marked, err = await tex_tools.latexdiff(old_root, new_root)
            if err:
                return f"The comparison failed: {err}"
            if "\\DIFadd{" not in marked.split("\\begin{document}", 1)[-1] and "\\DIFdel{" not in marked.split("\\begin{document}", 1)[-1]:
                return f"Nothing in the text differs from {against}."
            diff_tex = os.path.join(os.path.dirname(new_root), "zz-latexdiff.tex")
            await asyncio.to_thread(_write_text, diff_tex, marked)
            _, log = await keep_alive(_run_pdflatex(new_dir, diff_tex))
            pdf = os.path.splitext(diff_tex)[0] + ".pdf"
            if not os.path.exists(pdf):
                return "The marked-up version did not compile. A change inside a table or equation is the usual cause."
            from app.services.compiler import final_pass, parse_latex_log

            errors, _ = parse_latex_log(final_pass(log))
            done[edit_id] = {"pdf": await asyncio.to_thread(approval._read_bytes, pdf), "errors": len(errors)}
    got: dict = done[edit_id]  # type: ignore[assignment]
    preview = await asyncio.to_thread(picture_url, got["pdf"], "d.pdf", max_px=1200)
    note = f"Changes since {against}. Page 1 is shown."
    if got["errors"]:
        note += f" LaTeX reported {got['errors']} error(s) while marking it up, so look it over."
    review = card("latex_diff", edit_id, out_path, preview_image=preview, is_new=True, note=note)

    async def _apply() -> str:
        await _save(owner, project, out_path, got["pdf"])
        return f"Saved the marked-up PDF to {out_path}."

    return await _gated(review, _apply)


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# name -> (class file to look for, what the front matter looks like)
TEMPLATES = {
    "ieee-conference": ("IEEEtran", "\\documentclass[conference]{IEEEtran}. Authors in \\IEEEauthorblockN / \\IEEEauthorblockA inside one \\author. \\begin{IEEEkeywords}. Bibliography style IEEEtran."),
    "ieee-journal": ("IEEEtran", "\\documentclass[journal]{IEEEtran}. Authors in one \\author with \\thanks for affiliations. \\markboth. \\begin{IEEEkeywords}. Bibliography style IEEEtran."),
    "acm": ("acmart", "\\documentclass[sigconf]{acmart}. One \\author, \\affiliation{\\institution{}\\city{}\\country{}} and \\email per author. The abstract goes BEFORE \\maketitle. \\keywords. acmart already loads amsmath, graphicx, hyperref, natbib and booktabs: remove those lines. Bibliography style ACM-Reference-Format."),
    "springer-lncs": ("llncs", "\\documentclass[runningheads]{llncs}. \\author{A\\inst{1} \\and B\\inst{2}}, \\institute{}, keywords as \\keywords{A \\and B} inside the abstract. llncs defines theorem environments: remove duplicates. Bibliography style splncs04."),
    "elsevier": ("elsarticle", "\\documentclass[preprint,12pt]{elsarticle}. Everything up to the keywords sits in \\begin{frontmatter}...\\end{frontmatter}; \\author[label]{}, \\affiliation[label]{}; no \\maketitle; keywords in \\begin{keyword} with \\sep. Bibliography style elsarticle-num."),
    "aps": ("revtex4-2", "\\documentclass[aps,prl,twocolumn]{revtex4-2}. \\author then \\affiliation after each author; the abstract comes before \\maketitle. Bibliography style apsrev4-2."),
    "article": ("article", "\\documentclass[11pt]{article} with \\title, \\author, \\date, \\maketitle and an abstract environment. Bibliography style plain."),
}

_TEMPLATE_SYSTEM = """You convert the FRONT of a LaTeX paper to another document class. You get everything before the first section: the preamble and the front matter. Return the converted version of exactly that span and nothing else: from \\documentclass to where the first section would begin, including \\begin{document}. No fence, no commentary.

- Keep every word of the title, authors, affiliations and abstract. Never invent an affiliation, email or keyword: if the new class requires one that is missing, write the placeholder TODO.
- Keep all custom macros, theorem definitions and packages the body may use, except those the new class already provides or conflicts with (geometry, titlesec, fancyhdr, times and other layout packages go).
- Do not include the body, the bibliography or \\end{document}."""


@tool
async def switch_template(target: Literal["ieee-conference", "ieee-journal", "acm", "springer-lncs", "elsevier", "aps", "article"]) -> str:
    """Convert the paper to another publisher's document class: preamble, title block, authors,
    abstract, keywords and bibliography style. The body stays as it is. It is compiled before
    the user sees it. NeurIPS, ICML, ICLR, ACL and CVPR ship their own yearly style files:
    ask the user to upload the official one, then edit the preamble with edit_file."""
    from app.services import tex_tools
    from app.services.compiler import _run_pdflatex, final_pass, parse_latex_log, parse_page_count
    from app.services.side_calls import ask_model, strip_fence

    owner, project, active = here()
    edit_id = stable_edit_id("switch_template", {"t": target})
    done = prepared(project)
    if edit_id not in done:
        if already_decided(project, edit_id):
            return _HANDLED
        if stop := over_budget(project, "switch_template", 2):
            return stop
        cls, notes = TEMPLATES[target]
        if not await tex_tools.installed_file(cls):
            return f"{cls}.cls is not installed on the server. Ask the user to upload it to the project."
        async with working_copy(owner, project) as base:
            root = root_of(base, active)
            rel = os.path.relpath(root, base)
            with open(root, encoding="utf-8", errors="replace") as f:
                old = f.read()
            start = old.find("\\begin{document}")
            if start < 0:
                return f"{rel} has no \\begin{{document}}, so there is nothing to convert."
            m = re.compile(r"\\(?:section|chapter|part|input|include|subfile)\*?\s*[\[{]").search(old, start)
            if not m:
                return f"No first section was found in {rel}. Convert it by hand with edit_file."
            front, body = old[:m.start()], old[m.start():]
            style = re.search(r"Bibliography style (\S+?)\.$", notes)
            if style:
                body = re.sub(r"\\bibliographystyle\s*\{[^}]*\}", lambda _: f"\\bibliographystyle{{{style.group(1)}}}", body)
            await _emit_status("Template", f"Converting to {target}", _BUSY)
            ask, new, problems = f"TARGET: {target}\nWHAT IT NEEDS: {notes}\n\nCONVERT THIS:\n{front}", "", ["no attempt"]
            pages = None
            for _ in range(2):
                head = strip_fence(await ask_model(
                    _TEMPLATE_SYSTEM, ask, source="switch_template", model=approval._run_model_ctx.get(), max_tokens=16_000))
                if "\\documentclass" not in head or "\\begin{document}" not in head or "\\end{document}" in head:
                    ask += "\n\nYour last answer was not the converted front of the document. Return only that span."
                    problems = ["the conversion was incomplete"]
                    continue
                new = head.rstrip() + "\n\n" + body
                await asyncio.to_thread(_write_text, root, new)
                _, log = await keep_alive(_run_pdflatex(base, root))
                errors, _ = parse_latex_log(final_pass(log))
                problems = [f"{e.file or ''}:{e.line or ''} {e.message}" for e in errors[:6]]
                pages = parse_page_count(log)
                if not problems and pages:
                    break
                ask += "\n\nYour last answer gave these LaTeX errors. Return the whole span again, corrected:\n" + "\n".join(problems)
            if not new or not pages:
                return f"The conversion to {target} did not compile ({'; '.join(problems[:3])}). Nothing was changed."
        done[edit_id] = {"path": rel, "old": old, "new": new, "problems": problems, "pages": pages}
    got: dict = done[edit_id]  # type: ignore[assignment]
    note = f"Converted to {target}: {got['pages']} page(s). The text of the paper is unchanged."
    if got["problems"]:
        note += " LaTeX still reports: " + "; ".join(got["problems"][:3])
    review = card("switch_template", edit_id, got["path"], diff=compute_diff(got["old"], got["new"]),
                  original=got["old"], proposed=got["new"], note=note)

    async def _apply() -> str:
        now = await approval._read_current_text(owner, project, got["path"])
        if now != got["old"]:
            return f"{got['path']} was edited while this was being reviewed, so nothing was changed. Run switch_template again."
        await _apply_changes(owner, project, {got["path"]: (got["old"], got["new"])})
        return (f"Converted {got['path']} to {target}. Now run compile_check and read_pdf: wide tables and figures often need "
                "resizing in a new layout. Tell the user about any TODO placeholder in the author block.")

    return await _gated(review, _apply)


_BUILD_FILES = (".cls", ".sty", ".bst", ".bib", ".tikz", ".pgf", ".def", ".cfg", ".clo", ".bbx", ".cbx")


@tool
async def build_submission_zip(path: str = "submission.zip") -> str:
    """Package the paper's source for arXiv or a journal: only the files the build really
    used, plus the .bbl arXiv needs, with the archive test-compiled first. The user approves
    it. Run submission_check before this."""
    from app.services.compiler import _run_pdflatex, final_pass, parse_latex_log

    owner, project, active = here()
    path = clean_path(path) or "submission.zip"
    if not path.endswith(".zip"):
        path += ".zip"
    edit_id = stable_edit_id("build_submission_zip", {"p": path})
    done = prepared(project)
    if edit_id not in done:
        if already_decided(project, edit_id):
            return _HANDLED
        if stop := over_budget(project, "build_submission_zip", 2):
            return stop
        await _emit_status("Package", "Building the submission archive", _BUSY)
        async with working_copy(owner, project) as base:
            root = root_of(base, active)
            sources = {os.path.relpath(os.path.join(d, n), base) for d, _, ns in os.walk(base) for n in ns}
            _, log = await keep_alive(_run_pdflatex(base, root))
            stem = os.path.splitext(root)[0]
            if not os.path.exists(stem + ".pdf"):
                return "The paper does not compile, so there is nothing to submit yet. Run compile_check."
            used = await asyncio.to_thread(_files_read, stem + ".fls", base)
            keep = {p for p in sources if p in used or (p.lower().endswith(_BUILD_FILES) and "/" not in p)}
            keep.add(os.path.relpath(root, base))
            keep.discard(os.path.relpath(stem + ".pdf", base))
            if os.path.exists(stem + ".bbl"):
                keep.add(os.path.relpath(stem + ".bbl", base))
            blob = await asyncio.to_thread(_zip, base, sorted(keep))
        async with _unpacked(blob) as test:
            test_root = os.path.join(test, os.path.relpath(root, base))
            _, log = await keep_alive(_run_pdflatex(test, test_root))
            errors, _ = parse_latex_log(final_pass(log))
            if not os.path.exists(os.path.splitext(test_root)[0] + ".pdf"):
                return "The packaged files do not compile on their own, so a needed file is outside the project. Nothing was saved."
        done[edit_id] = {"zip": blob, "files": sorted(keep), "left": sorted(sources - keep), "errors": len(errors)}
    got: dict = done[edit_id]  # type: ignore[assignment]
    listing = "\n".join(got["files"])
    note = (f"{len(got['files'])} files, {len(got['zip']) // 1024}KB. It compiles on its own"
            + (f", with {got['errors']} LaTeX error(s)" if got["errors"] else "") + "."
            + (f" Left out as unused: {', '.join(got['left'][:12])}." if got["left"] else ""))
    review = card("build_submission_zip", edit_id, path, diff=compute_diff("", listing), is_new=True, note=note)

    async def _apply() -> str:
        await _save(owner, project, path, got["zip"])
        return f"Saved {path} with: {', '.join(got['files'])}. LaTeX comments are still in the sources; arXiv publishes them."

    return await _gated(review, _apply)


def _files_read(fls: str, base: str) -> set[str]:
    """Project files TeX opened, from the .fls record latexmk keeps."""
    out: set[str] = set()
    cwd = os.path.dirname(fls)
    try:
        with open(fls, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("INPUT "):
                    full = os.path.realpath(os.path.join(cwd, line[6:].strip()))
                    if full.startswith(base + os.sep):
                        out.add(os.path.relpath(full, base))
    except OSError:
        pass
    return out


def _zip(base: str, names: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(os.path.join(base, n), n)
    return buf.getvalue()


class _unpacked:
    """A zip we just made, extracted to a directory that is removed afterwards."""

    def __init__(self, blob: bytes) -> None:
        self.blob = blob

    async def __aenter__(self) -> str:
        import tempfile

        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="submission-"))
        with zipfile.ZipFile(io.BytesIO(self.blob)) as z:
            await asyncio.to_thread(z.extractall, self.dir)
        return self.dir

    async def __aexit__(self, *exc) -> None:
        import shutil

        await asyncio.to_thread(shutil.rmtree, self.dir, True)


WRITE_TOOLS = [
    manage_files, rename_symbol, restore_version, run_python, create_table,
    create_scientific_image, latex_diff, switch_template, build_submission_zip,
]
