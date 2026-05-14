"""Kebab-case slugifier shared with the frontend (frontend/src/lib/slug.ts).

Slugs are display-only — IDs are the source of truth in /research/... mention
payloads — but both sides must agree so what the user sees in the textarea
matches what the server emits in autocomplete responses.
"""
from __future__ import annotations

import re

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_MAX_LEN = 60


def slugify(name: str) -> str:
    s = _SLUG_RE.sub("-", (name or "").lower()).strip("-")
    return s[:_MAX_LEN].rstrip("-")
