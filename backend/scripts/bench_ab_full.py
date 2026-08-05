"""Full A/B benchmark: ReAct vs LLMCompiler on the same 5 queries.

Measures, per query per mode: wall-clock, LLM tokens (in/out, captured by wrapping
usage_tracker.record_usage — the single billing sink for planner/joiner/Stage-2/
synthesis/ReAct), papers indexed, citations, and answer text. Then an LLM judge
scores both answers (relevance / grounding / coverage) and picks a winner.

Creates a DISPOSABLE project (own rows only) and deletes it at the end, so no real
project is touched. Writes an incremental report so progress is watchable.

    cd backend && python -m scripts.bench_ab_full --model deepseek/deepseek-v4-flash-0731
"""
import argparse
import asyncio
import json
import time

from sqlalchemy import delete, select, func, text

from app.config import settings
from app.db import AsyncSessionLocal, with_deadlock_retry
from app.models.research import ResearchPaper
import app.agent.nodes.research_agent as ragent
import app.services.usage_tracker as ut
from app.services.usage_tracker import (
    usage_user_id_ctx, usage_project_id_ctx, usage_billed_user_id_ctx,
)
from openai import AsyncOpenAI

QUERIES = [
    "recent methods for gradient leakage attacks in federated learning",
    "compare defenses against data poisoning in federated learning: robust aggregation vs anomaly detection vs differential privacy",
    "survey client-selection strategies in federated learning",
    "what's the state of the art on communication-efficient federated learning, and what open problems do recent papers point to?",
    "highly-cited (>100) federated learning privacy papers from top venues since 2022",
]

# ── token accumulator: wrap the single billing sink ──────────────────────────
_ACC = {"in": 0, "out": 0, "calls": 0, "by_source": {}}
_orig_record = ut.record_usage


async def _patched_record(*a, **k):
    it = k.get("input_tokens", a[5] if len(a) > 5 else 0) or 0
    ot = k.get("output_tokens", a[6] if len(a) > 6 else 0) or 0
    src = k.get("source", a[3] if len(a) > 3 else "?")
    _ACC["in"] += int(it); _ACC["out"] += int(ot); _ACC["calls"] += 1
    _ACC["by_source"][src] = _ACC["by_source"].get(src, 0) + int(it) + int(ot)
    return 0.0


ut.record_usage = _patched_record  # covers track_llm_response, stream_with_tracking, _bill_planner


def _reset_acc():
    _ACC["in"] = 0; _ACC["out"] = 0; _ACC["calls"] = 0; _ACC["by_source"] = {}


async def _drain():
    """Let the previous run's fire-and-forget embed/backfill tasks finish before we
    DELETE the rows they're still UPDATE-ing (that overlap is what deadlocked)."""
    pending = [t for t in (list(ragent._backfill_tasks) + list(ragent._embed_tasks)) if not t.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def _clear(project_id: str) -> int:
    async def _do():
        async with AsyncSessionLocal() as db:
            await db.execute(text("SET LOCAL lock_timeout = '10s'"))
            r = await db.execute(delete(ResearchPaper).where(
                ResearchPaper.project_id == project_id, ResearchPaper.added_by == "ai"))
            await db.commit()
            return r.rowcount or 0
    return await with_deadlock_retry(_do)


async def _run_once(project_id, query, model, compiler) -> dict:
    settings.research_compiler_enabled = compiler
    _reset_acc()
    paused = False
    t0 = time.monotonic()
    err, result = None, {}
    try:
        result = await ragent.run_research_agent(project_id, query, model=model)
        # ReAct pauses at the 50-paper budget → its "answer" is a pause card. Mirror
        # the user's "Write the analysis" click so BOTH modes yield a real final
        # answer; time + tokens of both steps are summed (accumulator not reset).
        if (result or {}).get("paused"):
            paused = True
            result = await ragent.synthesize_from_collection(project_id, query, model=model)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
    secs = time.monotonic() - t0
    async with AsyncSessionLocal() as db:
        n_papers = (await db.execute(select(func.count()).select_from(ResearchPaper)
                    .where(ResearchPaper.project_id == project_id))).scalar() or 0
    ans = (result or {}).get("response_message", "") or ""
    return {
        "mode": "compiler" if compiler else "react",
        "seconds": round(secs, 2),
        "tokens_in": _ACC["in"], "tokens_out": _ACC["out"],
        "tokens_total": _ACC["in"] + _ACC["out"], "llm_calls": _ACC["calls"],
        "by_source": dict(_ACC["by_source"]),
        "papers_indexed": n_papers, "n_citations": len((result or {}).get("citations", []) or []),
        "answer_chars": len(ans), "answer": ans, "error": err, "paused": paused,
    }


async def _judge(query, a_ans, b_ans, a_label, b_label, model) -> dict:
    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    prompt = (
        f"You are grading two research answers to the SAME query. Score each 0-10 on: "
        f"relevance to the query, grounding (cites specific real papers, avoids vagueness), "
        f"and coverage/depth. Then pick the better overall.\n\n"
        f"QUERY: {query}\n\n"
        f"--- ANSWER A ---\n{(a_ans or '(empty)')[:6000]}\n\n"
        f"--- ANSWER B ---\n{(b_ans or '(empty)')[:6000]}\n\n"
        f'Output ONLY JSON: {{"a_score": <0-10>, "b_score": <0-10>, "winner": "A"|"B"|"tie", "reason": "<one sentence>"}}'
    )
    try:
        resp = await client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": prompt}],
            max_tokens=300, temperature=0)
        raw = resp.choices[0].message.content or "{}"
        s = raw[raw.find("{"): raw.rfind("}") + 1]
        j = json.loads(s)
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
    # map A/B back to mode labels
    return {
        a_label: j.get("a_score"), b_label: j.get("b_score"),
        "winner": {"A": a_label, "B": b_label}.get(j.get("winner"), "tie"),
        "reason": j.get("reason", ""),
    }


def _write_report(rows, model, project_id, out):
    L = ["# Research A/B — ReAct vs LLMCompiler (full: time · tokens · quality)", "",
         f"model: `{model}` · project: `{project_id}` (disposable)", "",
         "| # | Query | mode | s | tok in | tok out | tok tot | LLM calls | papers | cites | judge |",
         "|---|-------|------|--:|-------:|--------:|--------:|----------:|-------:|------:|------:|"]
    for i, row in enumerate(rows, 1):
        jd = row.get("judge", {})
        for mode in ("react", "compiler"):
            r = row.get(mode)
            if not r:
                continue
            L.append(f"| {i if mode=='react' else ''} | {row['query'][:34] if mode=='react' else ''} "
                     f"| {mode} | {r['seconds']:.1f} | {r['tokens_in']} | {r['tokens_out']} | {r['tokens_total']} "
                     f"| {r['llm_calls']} | {r['papers_indexed']} | {r['n_citations']} | {jd.get(mode, '-')} |"
                     + (f"  ERR {r['error']}" if r.get('error') else ''))
    # aggregates
    def agg(mode, key):
        return sum(row[mode][key] for row in rows if row.get(mode))
    L += ["", "## Totals", "",
          "| mode | total s | total tokens | avg tokens/query | judge avg |",
          "|------|--------:|-------------:|-----------------:|----------:|"]
    for mode in ("react", "compiler"):
        present = [row for row in rows if row.get(mode)]
        if not present:
            continue
        tt = agg(mode, "tokens_total"); ts = agg(mode, "seconds")
        js = [row["judge"].get(mode) for row in rows if row.get("judge") and isinstance(row["judge"].get(mode), (int, float))]
        javg = f"{sum(js)/len(js):.1f}" if js else "-"
        L.append(f"| {mode} | {ts:.1f} | {tt} | {tt//max(1,len(present))} | {javg} |")
    L += ["", "---", "## Answers", ""]
    for i, row in enumerate(rows, 1):
        L.append(f"### Q{i}: {row['query']}")
        jd = row.get("judge", {})
        L.append(f"_judge: winner **{jd.get('winner','-')}** — {jd.get('reason','')}_\n")
        for mode in ("react", "compiler"):
            r = row.get(mode)
            if not r:
                continue
            L.append(f"#### {mode} · {r['seconds']}s · {r['tokens_total']} tok · {r['n_citations']} cites"
                     + (f" · ERR {r['error']}" if r.get("error") else ""))
            L.append("\n" + (r["answer"] or "_(no answer)_") + "\n")
    with open(out, "w") as f:
        f.write("\n".join(L))
    with open(out.rsplit(".", 1)[0] + ".json", "w") as f:
        json.dump(rows, f, indent=2)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="deepseek/deepseek-v4-flash-0731")
    ap.add_argument("--judge-model", default="deepseek/deepseek-v4-flash-0731")
    ap.add_argument("--queries", nargs="*", default=QUERIES)
    ap.add_argument("--out", default="bench_ab_full.md")
    args = ap.parse_args()

    settings.research_planner_enabled = True  # compiler needs the search_plan

    # disposable project owned by an existing user
    async with AsyncSessionLocal() as db:
        uid = (await db.execute(text("SELECT id FROM users LIMIT 1"))).scalar()
        pid = str((await db.execute(text(
            "INSERT INTO projects (user_id, name, source) VALUES (:u, :n, 'writing') RETURNING id"),
            {"u": uid, "n": "[BENCH] ab throwaway"})).scalar())
        await db.commit()
    usage_user_id_ctx.set(str(uid)); usage_project_id_ctx.set(pid); usage_billed_user_id_ctx.set(str(uid))
    print(f"disposable project {pid} (owner {uid})")

    rows = []
    try:
        for i, q in enumerate(args.queries, 1):
            print(f"\n=== [{i}/{len(args.queries)}] {q[:64]} ===", flush=True)
            pair = {"query": q}
            for compiler in (False, True):
                await _drain()   # let prior run's background tasks finish
                await _clear(pid)
                r = await _run_once(pid, q, args.model, compiler)
                pair[r["mode"]] = r
                print(f"  {'COMPILER' if compiler else 'ReAct   '}: {r['seconds']:>6.1f}s  "
                      f"{r['tokens_total']:>7} tok ({r['llm_calls']} calls)  {r['papers_indexed']:>3} papers  "
                      f"{r['n_citations']:>2} cites  {r['answer_chars']:>5} chars"
                      f"{'  ERR '+r['error'] if r['error'] else ''}", flush=True)
            # judge (alternate A/B by query index to blunt positional bias)
            if i % 2 == 1:
                pair["judge"] = await _judge(q, pair["react"]["answer"], pair["compiler"]["answer"], "react", "compiler", args.judge_model)
            else:
                pair["judge"] = await _judge(q, pair["compiler"]["answer"], pair["react"]["answer"], "compiler", "react", args.judge_model)
            print(f"  JUDGE: winner={pair['judge'].get('winner')} react={pair['judge'].get('react')} compiler={pair['judge'].get('compiler')}", flush=True)
            rows.append(pair)
            _write_report(rows, args.model, pid, args.out)  # incremental flush
    finally:
        await _drain()
        async def _cleanup():
            async with AsyncSessionLocal() as db:  # cleanup disposable project
                await db.execute(text("SET LOCAL lock_timeout = '10s'"))
                await db.execute(delete(ResearchPaper).where(ResearchPaper.project_id == pid))
                await db.execute(text("DELETE FROM projects WHERE id = :p"), {"p": pid})
                await db.commit()
        try:
            await with_deadlock_retry(_cleanup)
        except Exception as e:  # noqa: BLE001
            print(f"cleanup failed (manual delete may be needed for {pid}): {e}")
        print(f"\ncleaned up disposable project {pid}. report → {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
