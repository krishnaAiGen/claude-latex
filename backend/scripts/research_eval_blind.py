"""Emit a BLIND grading sheet from a research_eval run, plus the key to score it.

The run report labels every answer with the arm that produced it
(`### def_pvalue · none · planner_on`). Grading from that is grading while
knowing the answer — the same defect the validity layer in `academic-paper`
guards against by barring the generating model from its own judge panel.

So: one file with the answers, stripped of arm labels and shuffled within each
query; one file with the mapping, not to be opened until the scores are written.
Deterministic shuffle (seeded by query id) so the sheet is reproducible.

Usage:
    python -m scripts.research_eval_blind research_eval_baseline.json
    # grade blind.md, record scores against the opaque ids, THEN read key.json
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict


def _opaque(query_id: str, config: str) -> str:
    """Stable per-(query, arm) id that leaks nothing about the arm."""
    return hashlib.sha1(f"{query_id}:{config}".encode()).hexdigest()[:8]


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else "research_eval_baseline.json"
    with open(path) as f:
        rows = json.load(f)

    by_query: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_query[r["query_id"]].append(r)

    key: dict[str, dict] = {}
    out: list[str] = [
        "# Blind grading sheet",
        "",
        "Each block is one query. The answers under it are the different arms in an",
        "order that does not reveal which is which. Score each answer, then open",
        "key.json. Routing (over-searched / missed) is machine-decided and lives in",
        "the run report — do not re-derive it here; grade only the ANSWER.",
        "",
        "Per answer, record: (a) does it actually answer the question asked?",
        "(b) is the form right for the question — a definition answered as a",
        "definition, a survey as a survey? (c) anything fabricated or unsupported?",
        "",
    ]

    for qid in sorted(by_query):
        group = by_query[qid]
        corpus = group[0]["corpus"]
        # Deterministic, arm-independent ordering.
        group = sorted(group, key=lambda r: _opaque(r["query_id"], r["config"]))
        out += [f"## {qid}  ·  should need: {corpus}", ""]
        for r in group:
            oid = _opaque(r["query_id"], r["config"])
            key[oid] = {
                "query_id": r["query_id"],
                "config": r["config"],
                "verdict": r["verdict"],
                "seconds": r["seconds"],
                "tools": r["tools"],
            }
            body = r.get("error") or (r.get("answer") or "").strip() or "_(empty)_"
            out += [f"### answer `{oid}`", "", body[:3000], ""]

    with open("blind.md", "w") as f:
        f.write("\n".join(out))
    with open("key.json", "w") as f:
        json.dump(key, f, indent=2)
    print(f"wrote blind.md ({len(key)} answers over {len(by_query)} queries) and key.json")
    print("grade blind.md FIRST; key.json maps the opaque ids back to arms")


if __name__ == "__main__":
    main()
