"""Clarity dimension agent — evaluates writing quality strengths AND weaknesses."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from langchain_core.messages import SystemMessage, HumanMessage

from app.review.schemas import AtomicFinding, AtomicStrength, BenchmarkPaper
from app.review.agents.base import get_llm, safe_parse_json, stream_llm, AgentEventCallback, TokenTracker

if TYPE_CHECKING:
    from app.review.review_logger import ReviewLogger

SYSTEM_PROMPT = """You are a specialist peer reviewer focused on CLARITY.
Evaluate the paper's writing quality — BOTH strengths AND weaknesses.

Output a single JSON object:

{
  "strengths": [
    {
      "significance": "groundbreaking|major|minor",
      "title": "one-line headline (max 80 chars)",
      "body": "2-3 sentence explanation.",
      "relatedBenchmarks": []
    }
  ],
  "weaknesses": [
    {
      "severity": "critical|major|minor|nit",
      "title": "one-line headline (max 80 chars)",
      "section": "section name",
      "line": null or integer,
      "body": "2-3 sentence explanation",
      "fix": "concrete rewrite or structural suggestion",
      "fixability": "easy|moderate|hard",
      "relatedBenchmarks": [],
      "confidence": 0.0-1.0,
      "auto_fix_possible": true or false,
      "fix_category": "paraphrase|equation|citation|section_expand|formatting|null"
    }
  ]
}

Rules:
- Output ONLY the JSON object, no prose, no markdown fences.
- strengths: 2-7 findings (find as many genuine strengths as the paper deserves — do NOT pad with trivial observations).
  - groundbreaking: exceptionally clear writing (textbook-quality exposition, outstanding figures that advance understanding)
  - major: well-written paper meeting venue expectations (clear abstract, logical flow, consistent notation, well-labeled figures)
  - minor: acceptable clarity (readable but could be improved, adequate structure)
  - Be specific: "The mathematical notation is consistent throughout, using standard conventions"
- weaknesses: 2-7 findings (find as many genuine weaknesses as exist — do NOT fabricate issues). Flag undefined acronyms, ambiguous notation, poor structure.
- Set auto_fix_possible=true for paraphrases, formatting fixes, and citation additions.
"""


async def run_clarity_agent(
    latex: str,
    benchmarks: list[BenchmarkPaper],
    mode: str,
    rlog: ReviewLogger | None = None,
    on_event: AgentEventCallback | None = None,
    tracker: TokenTracker | None = None,
    context: str = "",
) -> tuple[list[AtomicStrength], list[AtomicFinding]]:
    async def emit(msg: str) -> None:
        print(f"[clarity] {msg}")
        if on_event:
            await on_event({"type": "agent_progress", "agent": "clarity", "message": msg})

    paper_excerpt = latex
    system_prompt = SYSTEM_PROMPT
    user_prompt = f"CONTEXT:\n{context}\n\nPAPER (full content):\n{paper_excerpt}"

    await emit(f"Analyzing paper clarity ({len(paper_excerpt):,} chars)")
    if rlog:
        rlog.log_agent_start("clarity", len(paper_excerpt), 0)
        rlog.log_agent_prompt("clarity", system_prompt, user_prompt)

    await emit("Sending to AI for clarity analysis…")
    llm = get_llm()
    t0 = time.monotonic()
    full_text = await stream_llm(
        llm, [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)],
        agent_name="clarity", on_event=on_event, tracker=tracker,
    )
    elapsed = time.monotonic() - t0

    await emit(f"AI responded in {elapsed:.1f}s — parsing…")
    if rlog:
        rlog.log_agent_response("clarity", full_text, elapsed)

    raw = safe_parse_json(full_text, expect_array=False)

    strengths = []
    for s in (raw.get("strengths", []) if isinstance(raw, dict) else []):
        if isinstance(s, dict):
            strengths.append(AtomicStrength(agent="clarity", significance=s.get("significance", "minor"), title=s.get("title", ""), body=s.get("body", ""), relatedBenchmarks=s.get("relatedBenchmarks", [])))
        elif isinstance(s, str):
            strengths.append(AtomicStrength(agent="clarity", significance="minor", title=s, body=s))

    weakness_list = raw.get("weaknesses", raw if isinstance(raw, list) else [])
    findings = []
    for i, f in enumerate(weakness_list, start=1):
        if not isinstance(f, dict):
            continue
        findings.append(AtomicFinding(id=f"clarity-{i}", agent="clarity", severity=f.get("severity", "minor"), title=f.get("title", "Untitled"), section=f.get("section", "Unknown"), line=f.get("line"), body=f.get("body", ""), fix=f.get("fix", ""), fixability=f.get("fixability", "moderate"), relatedBenchmarks=f.get("relatedBenchmarks", []), confidence=float(f.get("confidence", 0.7)), auto_fix_possible=bool(f.get("auto_fix_possible", False)), fix_category=f.get("fix_category")))

    sev = {}
    for f in findings:
        sev[f.severity] = sev.get(f.severity, 0) + 1
    sig = {}
    for s in strengths:
        sig[s.significance] = sig.get(s.significance, 0) + 1
    await emit(f"Strengths: {len(strengths)} ({', '.join(f'{v} {k}' for k,v in sig.items()) or 'none'}) | Weaknesses: {len(findings)} ({', '.join(f'{v} {k}' for k,v in sev.items()) or 'none'})")
    if rlog:
        rlog._write(f"\n  Strengths ({len(strengths)}):")
        for s in strengths:
            rlog._write(f"    + [{s.significance}] {s.title}")
        rlog.log_agent_findings("clarity", findings)
    return strengths, findings
