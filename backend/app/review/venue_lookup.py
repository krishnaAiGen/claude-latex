"""Lookup venue metrics from ScimagoJR data (32K journals/conferences)."""
from __future__ import annotations

import csv
from pathlib import Path

from rapidfuzz import fuzz, process

_CSV_PATH = Path(__file__).resolve().parents[2] / "data" / "scimagojr_2025.csv"

# Loaded once at import time
_VENUE_DB: dict[str, dict] = {}


def _load_db() -> None:
    if _VENUE_DB or not _CSV_PATH.exists():
        return
    with open(_CSV_PATH, encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter=";"):
            title = row.get("Title", "").strip()
            if not title:
                continue
            _VENUE_DB[title.lower()] = {
                "title": title,
                "sjr": row.get("SJR", ""),
                "quartile": row.get("SJR Best Quartile", ""),
                "h_index": row.get("H index", ""),
                "citations_per_doc": row.get("Citations / Doc. (2years)", ""),
                "categories": row.get("Categories", ""),
                "type": row.get("Type", ""),
            }


_load_db()


def lookup_venue(name: str) -> dict | None:
    """Lookup venue in ScimagoJR data using fuzzy matching.

    Returns dict with sjr, quartile, h_index, citations_per_doc, categories or None.
    """
    if not _VENUE_DB or not name:
        return None

    key = name.strip().lower()

    # Exact match first
    if key in _VENUE_DB:
        return _VENUE_DB[key]

    # Fuzzy match (threshold 85)
    match = process.extractOne(key, _VENUE_DB.keys(), scorer=fuzz.token_sort_ratio, score_cutoff=85)
    if match:
        return _VENUE_DB[match[0]]

    return None


def format_venue_profile(name: str) -> str:
    """Build a short venue profile string for agent context. Returns empty string if not found."""
    info = lookup_venue(name)
    if not info:
        return ""

    quartile = info["quartile"] or "?"
    sjr = info["sjr"] or "?"
    h_index = info["h_index"] or "?"
    cit_doc = info["citations_per_doc"] or "?"
    categories = info["categories"] or "?"

    # Derive expectation level from quartile
    if quartile == "Q1":
        expectation = "High — Q1 venues expect rigorous statistical validation, comprehensive baselines, reproducibility, and polished writing."
    elif quartile == "Q2":
        expectation = "Moderate — Q2 venues expect solid methodology and reasonable baselines but are somewhat more lenient on exhaustive comparisons."
    elif quartile in ("Q3", "Q4"):
        expectation = "Standard — lower-tier venues focus on correctness and clarity over exhaustive benchmarking."
    else:
        expectation = "Unknown quartile — apply general academic standards."

    return (
        f"VENUE PROFILE: {info['title']}\n"
        f"  SJR: {sjr} ({quartile}) | H-index: {h_index} | Citations/Doc (2yr): {cit_doc}\n"
        f"  Categories: {categories}\n"
        f"  Expectation: {expectation}"
    )
