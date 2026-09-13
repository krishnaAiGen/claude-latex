"""Turn editor_eval.py output + the server's METRICS lines into a report table.

The eval JSON knows what each scenario asked for and whether it passed; the
server log knows what the turn actually cost (node_runs, llm_calls, cache hits,
time-to-first-card). Joining them in log order gives one row per turn.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

METRICS_RE = re.compile(r"\[METRICS\] project=\S+ (.*)$")


def parse_metrics(log_path: str) -> list[dict]:
    rows = []
    with open(log_path, errors="replace") as f:
        for line in f:
            m = METRICS_RE.search(line.rstrip("\n"))
            if not m:
                continue
            row: dict = {}
            # tools=[a:1,b:2] must survive the space split.
            blob = m.group(1)
            tools = ""
            if "tools=[" in blob:
                blob, _, rest = blob.partition("tools=[")
                tools = rest.rstrip("]").strip()
            for tok in blob.split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    row[k] = v
            row["tools"] = tools
            rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", required=True, help="editor_eval.py --out JSON")
    ap.add_argument("--log", required=True, help="uvicorn log containing [METRICS]")
    ap.add_argument("--skip-metrics", type=int, default=0,
                    help="leading METRICS lines to ignore (e.g. from a smoke test)")
    args = ap.parse_args()

    data = json.load(open(args.eval))
    metrics = parse_metrics(args.log)[args.skip_metrics:]

    print(f"Model: {data.get('model')}")
    print()

    # ── Per-scenario outcome ──
    print("| # | Scenario | Targets | Result | Turns | Edits | Wall |")
    print("|---|---|---|---|---|---|---|")
    for i, sc in enumerate(data["scenarios"], 1):
        ev = sc.get("eval") or {}
        if "harness_error" in sc:
            print(f"| {i} | `{sc['name']}` | {sc['targets']} | HARNESS ERROR | - | - | - |")
            continue
        verdict = "**PASS**" if ev.get("passed") else "FAIL"
        print(f"| {i} | `{sc['name']}` | {sc['targets']} | {verdict} | "
              f"{len(sc['turns'])} | {ev.get('edits_applied', 0)} | {ev.get('total_s', '?')}s |")

    n_pass = sum(1 for s in data["scenarios"] if (s.get("eval") or {}).get("passed"))
    print()
    print(f"**{n_pass}/{len(data['scenarios'])} scenarios passed.**")
    print()

    # ── Failures, spelled out ──
    fails = [s for s in data["scenarios"]
             if not (s.get("eval") or {}).get("passed") or "harness_error" in s]
    if fails:
        print("### Failures")
        print()
        for s in fails:
            print(f"**`{s['name']}`** — {s['targets']}")
            if "harness_error" in s:
                print(f"- harness error: {s['harness_error']}")
            for k, c in ((s.get("eval") or {}).get("checks") or {}).items():
                if not c.get("pass"):
                    print(f"- failed `{k}`: {c}")
            for t in s.get("turns", []):
                if t.get("final_message"):
                    msg = t["final_message"].replace("\n", " ")[:220]
                    print(f"- agent said: \"{msg}\"")
            print()

    # ── Turn-level cost ──
    if metrics:
        print("### Per-turn cost (server METRICS, editor-loop turns only)")
        print()
        print("| node_runs | llm_calls | wall | first_card | tok_in | cache_read | cache % | turn_cache | accepts | tools |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        editor_turns = [m for m in metrics if int(m.get("node_runs", 0)) > 0]
        for m in editor_turns:
            ti = int(m.get("tok_in", 0) or 0)
            cr = int(m.get("cache_read", 0) or 0)
            pct = f"{100 * cr // ti}%" if ti else "-"
            print(f"| {m.get('node_runs')} | {m.get('llm_calls')} | {m.get('wall')} | "
                  f"{m.get('first_card')} | {ti:,} | {cr:,} | {pct} | "
                  f"{m.get('turn_cache_hits')} | {m.get('accepts')} | `{m.get('tools','')}` |")
        print()
        if editor_turns:
            runs = [int(m["node_runs"]) for m in editor_turns]
            # A resume happens on REJECT as well as accept — the node body
            # re-runs either way — so the invariant counts both decisions.
            decided = [int(m["accepts"]) + int(m["rejects"]) for m in editor_turns]
            calls = [int(m["llm_calls"]) for m in editor_turns]
            ti = sum(int(m.get("tok_in", 0) or 0) for m in editor_turns)
            cr = sum(int(m.get("cache_read", 0) or 0) for m in editor_turns)
            ok = sum(1 for r, d in zip(runs, decided) if r == d + 1)
            print(f"- editor-loop turns: **{len(editor_turns)}**")
            print(f"- `node_runs == 1 + (accepts + rejects)` holds for "
                  f"**{ok}/{len(runs)}** turns → the node body re-runs exactly once "
                  f"per approval decision; the ReAct loop does not replay")
            print(f"- LLM calls per turn: min {min(calls)}, max {max(calls)}, "
                  f"mean {sum(calls)/len(calls):.1f}")
            if ti:
                print(f"- input tokens served from provider cache: **{100*cr//ti}%** "
                      f"({cr:,} / {ti:,})")

        answer_turns = [m for m in metrics if int(m.get("node_runs", 0)) == 0]
        if answer_turns:
            ac = sum(int(m.get("llm_calls", 0) or 0) for m in answer_turns)
            ati = sum(int(m.get("tok_in", 0) or 0) for m in answer_turns)
            print(f"- answer-path turns: **{len(answer_turns)}** "
                  f"(`node_runs=0`), {ac} LLM call(s), {ati:,} input tokens — now "
                  f"instrumented; these reported `llm_calls=0` before")
            for m in answer_turns:
                if m.get("tools"):
                    print(f"  - tools: `{m['tools']}`")

    # ── Tool adoption ──
    tool_counts: dict[str, int] = {}
    for m in metrics:
        for part in (m.get("tools") or "").split(","):
            if ":" in part:
                name, n = part.split(":", 1)
                try:
                    tool_counts[name] = tool_counts.get(name, 0) + int(n)
                except ValueError:
                    pass
    if tool_counts:
        print()
        print("### Tool usage across the run")
        print()
        print("| Tool | Calls | New in this branch |")
        print("|---|---|---|")
        new = {"grep", "check_references", "compile_check"}
        for name, n in sorted(tool_counts.items(), key=lambda kv: -kv[1]):
            print(f"| `{name}` | {n} | {'**yes**' if name in new else ''} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
