"""Research-mode skills — catalog integrity, precedence wrapper, planner skip.

A research skill replaces the planner meta-prompt for the turn, so the catalog
entries ARE the methodology users get: every prompt must carry the full
skeleton (METHOD → OUTPUT CONTRACT → ANTI-PATTERNS) and the wrapper must keep
the grounding invariants a skill can never relax.

Run:
    cd backend && python -m pytest tests/test_research_skills.py
"""
import inspect
import os
import sys

import pytest
from pydantic import ValidationError

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services import skills_catalog as cat  # noqa: E402


# ─── Catalog integrity ────────────────────────────────────────────────────────


def test_research_catalog_shape():
    assert len(cat.GLOBAL_RESEARCH_SKILLS) == 8
    ids = [s["id"] for s in cat.GLOBAL_RESEARCH_SKILLS]
    assert len(set(ids)) == len(ids), "duplicate research skill ids"
    for s in cat.GLOBAL_RESEARCH_SKILLS:
        assert s["id"].startswith(cat.GLOBAL_PREFIX)
        assert s["mode"] == "research"
        assert s["name"] and s["description"] and s["prompt"]


def test_research_and_writing_ids_do_not_collide():
    writing = {s["id"] for s in cat.GLOBAL_SKILLS}
    research = {s["id"] for s in cat.GLOBAL_RESEARCH_SKILLS}
    assert not writing & research


def test_every_research_skill_resolves_via_get_global():
    for s in cat.GLOBAL_RESEARCH_SKILLS:
        g = cat.get_global(s["id"])
        assert g is s
        assert g["mode"] == "research"


def test_writing_globals_are_marked_writing():
    for s in cat.GLOBAL_SKILLS:
        assert s["mode"] == "writing"


def test_every_research_prompt_carries_the_full_skeleton():
    """The skeleton is the product: a skill without an output contract degrades
    into a vague style hint and loses to the static prompt."""
    for s in cat.GLOBAL_RESEARCH_SKILLS:
        p = s["prompt"]
        assert "METHOD" in p, f"{s['id']} lacks METHOD"
        assert "OUTPUT CONTRACT" in p, f"{s['id']} lacks OUTPUT CONTRACT"
        assert "ANTI-PATTERNS" in p, f"{s['id']} lacks ANTI-PATTERNS"
        assert "[n]" in p, f"{s['id']} never mentions [n] citations"


# ─── Precedence wrapper ───────────────────────────────────────────────────────


def test_research_wrapper_keeps_grounding_invariants():
    wrapped = cat.wrap_research_skill_prompt("BODY")
    assert wrapped.endswith("BODY")
    low = wrapped.lower()
    assert "never" in low and "fabricate" in low
    assert "[n]" in wrapped
    # The header must assert precedence over generic structure guidance.
    assert "skill wins" in low


def test_research_wrapper_differs_from_writing_wrapper():
    """The writing header talks about diffs and edit approval — meaningless in
    research mode; leaking it would instruct the agent about tools it lacks."""
    research = cat.wrap_research_skill_prompt("X")
    writing = cat.wrap_skill_prompt("X")
    assert research != writing
    assert "unified-diff" not in research


# ─── Router schema gates ──────────────────────────────────────────────────────


def test_skill_schemas_validate_mode():
    from app.routers.skills import ActiveSkillUpdate, GenerateRequest, SkillCreate

    assert SkillCreate(name="n", prompt="p").mode == "writing"
    assert SkillCreate(name="n", prompt="p", mode="research").mode == "research"
    with pytest.raises(ValidationError):
        SkillCreate(name="n", prompt="p", mode="bogus")

    assert ActiveSkillUpdate().mode == "writing"
    with pytest.raises(ValidationError):
        ActiveSkillUpdate(mode="bogus")

    assert GenerateRequest(prompt="x", mode="research").mode == "research"


# ─── Planner skip ─────────────────────────────────────────────────────────────


def test_active_skill_skips_the_planner_meta_prompt():
    """The core design decision: a skill and the planner are exclusive — both
    prescribe search strategy + structure, and running both dilutes the skill.
    Pinned at the source level (the agent is too heavy to run in a unit test)."""
    from app.agent.nodes.research_agent import run_research_agent

    src = inspect.getsource(run_research_agent)
    assert "and not skill_prompt" in src, (
        "generate_response_spec must be gated on the active skill"
    )
    sig = inspect.signature(run_research_agent)
    assert "skill_prompt" in sig.parameters and "skill_name" in sig.parameters
