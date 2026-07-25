# Research A/B — ReAct vs LLMCompiler (curated results)

Live run, model `deepseek/deepseek-v4-flash`, 5 queries × 2 modes, LLM judge (flash, 0–10).
Raw report: `bench_ab_full.md` / `.json`. Harness: `scripts/bench_ab_full.py`.
ReAct paused (hit the 50-paper budget) on all 5 → its numbers include the "Write analysis"
synthesis step (fair end-to-end comparison). Tokens captured by wrapping
`usage_tracker.record_usage` (the single billing sink for planner/joiner/Stage-2/synthesis/ReAct).

## Per-query

| Q | Query | Mode | Time | Tokens | Papers | Cites | Judge |
|---|-------|------|-----:|-------:|-------:|------:|:-----:|
| 1 | gradient-leakage attacks | ReAct | 77.7s | 18,770 | 99 | 25 | **8** |
|   |                          | Compiler | 84.0s | 21,838 | 83 | 83 | 7 |
| 2 | poisoning defenses (compare) | ReAct | 66.3s | 20,628 | 100 | 25 | 7 |
|   |                              | Compiler | 67.9s | 11,843 | 29 | 29 | **8** |
| 3 | client-selection survey | ReAct | 59.9s | 11,748 | 71 | 51 | 2 |
|   |                         | Compiler | 98.1s | 14,189 | 33 | 33 | **8** |
| 4 | comm-efficient SOTA + gaps | ReAct | 73.1s | 19,320 | 99 | 25 | tie |
|   |                            | Compiler | 98.1s | 22,446 | 54 | 54 | tie |
| 5 | >100-cite, top-venue, ≥2022 | ReAct | 117.9s | 16,969 | 82 | 17 | **9** |
|   |                             | Compiler | 108.3s | 24,397 | 27 | 27 | 6 |

## Totals

| | ReAct | Compiler |
|---|------:|---------:|
| Total time | 395s | 456s |
| Avg time/query | **79.0s** | 91.3s |
| Total tokens | 87,435 | 94,713 |
| Avg tokens/query | **17,487** | 18,943 |
| Judge avg (0–10) | 6.5 | **7.25** |
| Wins | 2 (Q1, Q5) | 2 (Q2, Q3) · 1 tie |

## Interpretation

- **Quality → Compiler wins narrowly and is more consistent** (7.25 vs 6.5; never collapsed).
  Standout Q3: ReAct's answer failed ("papers lack client-selection strategies", judge 2) while
  the compiler's Stage-2 selection produced a grounded taxonomy (8). Compiler **cites everything
  it selects** (papers == cites) — the LLM title-filter → synthesis pipeline at work.
- **ReAct won the precision/constraint cases** (Q1 metrics; Q5 the `>100-cite / top-venue / ≥2022`
  filter). Judge dinged the compiler on Q5 for generic abstracts and a misattributed citation count.
  → the compiler's constraint handling (venue/citation filters) needs work.
- **Speed/tokens → Compiler was slower & slightly heavier here**, contrary to "compiler is faster":
  1. **Semantic Scholar was 500-erroring the whole run** → both fell back to OpenAlex, masking the
     compiler's core advantage (concurrent SS+OpenAlex). Parallelism buys little when search is down.
  2. **The relevance funnel adds LLM stages** — `research_planner` (planner + joiner + Stage-2 filter)
     ate 6k–14k tokens before synthesis. The precision-for-speed trade, now measured.

## Caveats
- SS outage skews speed/paper numbers — rerun under healthy SS to isolate the parallelism gain.
- Judge is same-tier (flash); Q4 returned no scores; n=5 single-run → directional, not definitive.

## Verdict
Compiler = more consistent, better-grounded answers; ReAct = faster and better on tightly-filtered
queries. Action items: (1) fix compiler constraint handling (Q5 venue/citation filters + citation
accuracy); (2) re-benchmark under healthy Semantic Scholar.
