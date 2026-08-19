"""Route-resolution guard for the Skills router.

The reported "Failed to set active skill" was pure route ordering: FastAPI matches
routes in declaration order, so `PATCH /skills/{skill_id}` declared above
`PATCH /skills/active` swallowed the literal path — "active" was read as a skill id,
`_looks_uuid` rejected it, and every selection 404'd. The selection therefore never
persisted, so the writing agent never saw the skill prompt.

This sweeps ALL literal segments in the router rather than just /skills/active, so a
future `/skills/export` (or similar) added below a parameterised sibling fails here
instead of in production.

Run:
    pytest backend/tests/test_skills_routes.py
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.routers.skills import router  # noqa: E402

PARAM_SEG = re.compile(r"\{[^}]+\}")


def _routes():
    """(path, methods, endpoint-name) for every route on the skills router."""
    return [(r.path, set(r.methods or ()), r.name) for r in router.routes]


def _first_match(path: str, method: str):
    """Endpoint name FastAPI would dispatch `method path` to — first declared wins."""
    for rpath, methods, name in _routes():
        if method not in methods:
            continue
        pattern = "^" + "/".join(
            r"[^/]+" if seg.startswith("{") and seg.endswith("}") else re.escape(seg)
            for seg in rpath.split("/")
        ) + "$"
        if re.match(pattern, path):
            return name
    return None


def test_patch_skills_active_reaches_the_active_selection_endpoint():
    """The exact failure: this used to resolve to update_skill and 404."""
    assert _first_match("/skills/active", "PATCH") == "set_active_skill"


def test_literal_routes_are_not_shadowed_by_parameterised_siblings():
    """Every literal path must dispatch to its own endpoint, not a {param} sibling."""
    shadowed = []
    for path, methods, name in _routes():
        if PARAM_SEG.search(path):
            continue  # only literal paths can be shadowed
        for method in methods & {"GET", "POST", "PATCH", "PUT", "DELETE"}:
            winner = _first_match(path, method)
            if winner != name:
                shadowed.append(f"{method} {path} -> {winner} (expected {name})")
    assert not shadowed, "literal routes shadowed by a parameterised route: " + "; ".join(shadowed)


@pytest.mark.parametrize("value", ["active", "generate", "not-a-uuid"])
def test_looks_uuid_rejects_non_uuid_segments(value):
    """Why shadowing 404s rather than silently mutating the wrong row."""
    from app.routers.skills import _looks_uuid

    assert _looks_uuid(value) is False
