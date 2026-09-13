"""Durable per-project writing constraints — this project's CLAUDE.md.

The problem
-----------
"Keep the whole paper under six pages, IEEE style" is a property of the PROJECT,
not of a conversation. Before this it lived only in the chat transcript, which
meant it competed for space with everything else said: the old 5-message window
dropped it after two and a half turns, and even the rolling summary gave it no
special status among "papers discussed" and "pending tasks".

S0.3 widened the window so a constraint survives far longer, but widening a
window is not the same as making something permanent. A page limit should
outlive the conversation entirely — including a new chat tab tomorrow.

The store
---------
A plain `CONSTRAINTS.md` at the project root. Deliberately a project FILE rather
than a new table:

* no migration, and the alembic discipline in this repo is strict;
* it shows up in the existing file tree, so the user can read, edit and delete
  it without any new UI;
* the user can see exactly what the agent believes the rules are, which matters
  more for trust than any amount of prompt engineering.

It is injected verbatim into the system prompt AND restated immediately before
the instruction (recency), because a rule stated once at the top of a long
context is the rule most likely to be ignored.
"""
from __future__ import annotations

import logging

CONSTRAINTS_PATH = "CONSTRAINTS.md"

# Bounded so a runaway `remember_constraint` loop cannot turn the prompt into a
# constraints document. Well above any plausible real list.
MAX_CHARS = 4_000
MAX_ENTRIES = 40

# Prose lines are markdown BLOCKQUOTES so they are strippable structurally.
# Plain prose would be indistinguishable from a hand-written constraint in a
# file that has no bullets yet.
_HEADER = """# Project constraints

> Standing rules for this paper. The AI reads this file on every turn and must
> follow it. Edit or delete lines freely — it is a normal project file.
"""

logger = logging.getLogger("services.constraints")


async def load(owner_id: str, project_id: str) -> str:
    """The raw constraints text, or "" when there is none."""
    from app.services import file_store

    try:
        text = await file_store.aread_file(owner_id, project_id, CONSTRAINTS_PATH)
    except Exception:
        return ""
    return (text or "").strip()


def entries(text: str) -> list[str]:
    """The individual constraint lines, header and prose stripped.

    Parsed STRUCTURALLY rather than by matching the header's words: the header
    is wrapped prose, so a prefix check misses its continuation lines and the
    explanatory text leaks into the prompt as a "constraint". So:

    * `#` headings and `>` blockquotes are never entries (the generated header
      uses both, so it is stripped whatever else the file contains);
    * if the file contains any bullet (`- ` / `* `), ONLY bullets are entries —
      anything else is the user's own commentary;
    * if it contains none, every remaining non-blank line is an entry, so a
      hand-written plain-text file still works.
    """
    lines = [l.strip() for l in (text or "").splitlines()]
    lines = [l for l in lines if l and not l.startswith(("#", ">"))]
    bullets = [l for l in lines if l.startswith(("- ", "* "))]
    if bullets:
        return [l[2:].strip() for l in bullets if l[2:].strip()]
    return lines


# Injected when the file is empty. Silence was worse than a line of prompt: with
# nothing injected the model had no signal about what is actually recorded, so on
# a long thread it would answer "already noted" from CONVERSATION MEMORY while
# CONSTRAINTS.md was in fact empty — observed live, a 1-call 18-token turn that
# called no tool. Same failure class the observation policy fixes for files:
# trusting memory over actual state. State the state.
_NONE_RECORDED = (
    "PROJECT CONSTRAINTS: none recorded yet — CONSTRAINTS.md is empty. Whatever "
    "earlier turns in this conversation may say, NOTHING is currently saved. If "
    "the user states a standing rule (a page limit, a venue, a citation style, an "
    "always/never), call remember_constraint for it even if you believe you "
    "already did — the file is the only record that counts."
)


def format_block(text: str) -> str:
    """The prompt block. Never empty — see `_NONE_RECORDED`.

    Phrased as binding rules rather than context: this is the one part of the
    prompt the user has explicitly asked to be permanent.
    """
    items = entries(text)
    if not items:
        return _NONE_RECORDED
    body = "\n".join(f"- {i}" for i in items[:MAX_ENTRIES])
    return (
        "PROJECT CONSTRAINTS (standing rules the user set for this paper — they "
        "apply to every edit you make, and they outrank your own stylistic "
        "preferences. If a request would breach one, say so before doing it):\n"
        f"{body}"
    )


async def append(owner_id: str, project_id: str, constraint: str) -> tuple[bool, str]:
    """Add one constraint. Returns (changed, message).

    Idempotent on exact duplicates so an agent that re-remembers the same rule
    across turns does not grow the file.
    """
    from app.services import file_store

    constraint = " ".join((constraint or "").split()).strip().rstrip(".")
    if not constraint:
        return False, "Nothing to remember — the constraint was empty."

    current = await load(owner_id, project_id)
    existing = entries(current)
    if any(constraint.lower() == e.lower().rstrip(".") for e in existing):
        return False, f"Already recorded: “{constraint}”."
    if len(existing) >= MAX_ENTRIES:
        return False, (
            f"The project already has {MAX_ENTRIES} constraints, which is the cap. "
            f"Ask the user to prune {CONSTRAINTS_PATH} before adding more."
        )
    if len(current) + len(constraint) + 4 > MAX_CHARS:
        return False, (
            f"{CONSTRAINTS_PATH} is at its size limit. Ask the user to prune it."
        )

    body = current if current else _HEADER.strip()
    new_text = f"{body}\n- {constraint}\n"
    try:
        await file_store.awrite_file(owner_id, project_id, CONSTRAINTS_PATH, new_text)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("could not write %s: %s", CONSTRAINTS_PATH, e)
        return False, f"Could not save the constraint: {e}"
    return True, (
        f"Recorded in {CONSTRAINTS_PATH}: “{constraint}”. It now applies to every "
        "turn in this project, including future chats."
    )
