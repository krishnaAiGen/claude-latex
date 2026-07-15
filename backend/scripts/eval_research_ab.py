"""A/B the LLMCompiler research path against the sequential ReAct path.

Runs the SAME queries through research mode twice — once with the ReAct loop
(``research_compiler_enabled=False``) and once with the LLMCompiler path
(``=True``) — captures each answer, its citation count, and wall-clock, and
writes a side-by-side Markdown + JSON report you can eyeball / hand to a judge.

Run:
    cd backend && python -m scripts.eval_research_ab --project <PROJECT_UUID>
    # optional: --queries "q1" "q2"   (defaults to the 5-query spectrum below)
    #           --model <model_id>     (defaults to settings.research_tool_model)
    #           --out report.md

Requires OPENROUTER_API_KEY + SEMANTIC_SCHOLAR_API_KEY + a reachable Postgres in
the environment / .env. Forces ``research_planner_enabled`` on for the run (the
compiler needs the planner's search_plan).

IMPORTANT — this makes REAL API calls and MUTATES the given project's collection.
Use a DISPOSABLE project. Each run clears the project's AI-added papers first so
both modes start from the same clean slate (pass --no-clear to disable).

The 5 default queries deliberately span the width spectrum so the A/B stresses
where quality would degrade (query 4, exploratory, is the known risk case).
"""
import argparse
import asyncio
import json
import time

from sqlalchemy import delete

from app.config import settings
from app.db import AsyncSessionLocal
from app.models.research import ResearchPaper
from app.agent.nodes.research_agent import run_research_agent

DEFAULT_QUERIES = [
    # 1. Narrow / single-topic — control case (~parity, low speedup).
    "recent methods for gradient leakage attacks in federated learning",
    # 2. Medium / decomposable — the compiler's sweet spot.
    "compare defenses against data poisoning in federated learning: robust aggregation vs anomaly detection vs differential privacy",
    # 3. Wide survey — max fan-out; tests throttle floor + coverage breadth.
    "survey client-selection strategies in federated learning",
    # 4. Exploratory / thread-following — THE RISK CASE for up-front planning.
    "what's the state of the art on communication-efficient federated learning, and what open problems do recent papers point to?",
    # 5. Constrained / filtered — tests venue/year/citation filters through the plan.
    "highly-cited (>100) federated learning privacy papers from top venues since 2022",
]


async def _clear_ai_papers(project_id: str) -> int:
    async with AsyncSessionLocal() as db:
        res = await db.execute(
            delete(ResearchPaper).where(
                ResearchPaper.project_id == project_id,
                ResearchPaper.added_by == "ai",
            )
        )
        await db.commit()
        return res.rowcount or 0


async def _run_once(project_id: str, query: str, model: str, compiler: bool) -> dict:
    settings.research_compiler_enabled = compiler
    t0 = time.monotonic()
    err = None
    result = {}
    try:
        result = await run_research_agent(project_id, query, model=model)
    except Exception as e:  # noqa: BLE001 — capture for the report, keep going
        err = f"{type(e).__name__}: {e}"
    secs = time.monotonic() - t0
    answer = (result or {}).get("response_message", "") or ""
    citations = (result or {}).get("citations", []) or []
    return {
        "mode": "compiler" if compiler else "react",
        "seconds": round(secs, 2),
        "answer": answer,
        "answer_chars": len(answer),
        "n_citations": len(citations),
        "error": err,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True, help="Disposable project UUID (rows get cleared).")
    ap.add_argument("--queries", nargs="*", default=DEFAULT_QUERIES)
    ap.add_argument("--model", default=settings.research_tool_model)
    ap.add_argument("--out", default="research_ab_report.md")
    ap.add_argument("--no-clear", action="store_true", help="Don't clear AI papers between runs.")
    args = ap.parse_args()

    settings.research_planner_enabled = True  # compiler needs the search_plan

    rows: list[dict] = []
    for i, q in enumerate(args.queries, 1):
        print(f"\n=== [{i}/{len(args.queries)}] {q[:70]} ===")
        pair = {}
        for compiler in (False, True):
            if not args.no_clear:
                cleared = await _clear_ai_papers(args.project)
                print(f"  cleared {cleared} AI papers")
            r = await _run_once(args.project, q, args.model, compiler)
            pair[r["mode"]] = r
            tag = "COMPILER" if compiler else "ReAct   "
            print(f"  {tag}: {r['seconds']:>6.2f}s  {r['n_citations']:>3} cites  "
                  f"{r['answer_chars']:>5} chars  {('ERR: ' + r['error']) if r['error'] else ''}")
        rows.append({"query": q, **pair})

    # ── Markdown report ──
    lines = ["# Research A/B: ReAct vs LLMCompiler", "",
             f"model: `{args.model}` · project: `{args.project}`", "",
             "| # | Query | ReAct s | Comp s | Speedup | ReAct cites | Comp cites |",
             "|---|-------|--------:|-------:|--------:|------------:|-----------:|"]
    for i, row in enumerate(rows, 1):
        rc, cp = row.get("react", {}), row.get("compiler", {})
        rs, cs = rc.get("seconds", 0), cp.get("seconds", 0)
        speed = f"{rs / cs:.2f}x" if cs else "—"
        lines.append(f"| {i} | {row['query'][:48]} | {rs:.2f} | {cs:.2f} | {speed} "
                     f"| {rc.get('n_citations', 0)} | {cp.get('n_citations', 0)} |")
    lines += ["", "---", "## Answers (for the quality diff)", ""]
    for i, row in enumerate(rows, 1):
        lines.append(f"### Q{i}: {row['query']}\n")
        for mode in ("react", "compiler"):
            r = row.get(mode, {})
            lines.append(f"#### {mode} — {r.get('seconds', 0)}s · {r.get('n_citations', 0)} citations"
                         + (f" · ERROR {r['error']}" if r.get("error") else ""))
            lines.append("")
            lines.append(r.get("answer", "") or "_(no answer)_")
            lines.append("")

    with open(args.out, "w") as f:
        f.write("\n".join(lines))
    with open(args.out.rsplit(".", 1)[0] + ".json", "w") as f:
        json.dump(rows, f, indent=2)
    print(f"\nWrote {args.out} (+ .json). Hand both answers per query to the judge/rubric.")


if __name__ == "__main__":
    asyncio.run(main())
