"""Novelty dimension agent — evaluates novelty strengths AND weaknesses."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from langchain_core.messages import SystemMessage, HumanMessage

from app.review.schemas import AtomicFinding, AtomicStrength, BenchmarkPaper
from app.review.agents.base import get_llm, safe_parse_json, stream_llm, AgentEventCallback, TokenTracker

if TYPE_CHECKING:
    from app.review.review_logger import ReviewLogger

SYSTEM_PROMPT = """You are a specialist peer reviewer focused on NOVELTY.
Evaluate the paper's novelty — BOTH what makes it original AND where it overlaps with prior work.

Output a single JSON object:

{
  "strengths": [
    {
      "significance": "groundbreaking|major|minor",
      "title": "one-line headline (max 80 chars)",
      "body": "2-3 sentence explanation. Cite benchmarks inline as [PL1] 'Title' (Authors, Year).",
      "relatedBenchmarks": ["PG3", "PL1"]
    }
  ],
  "weaknesses": [
    {
      "severity": "critical|major|minor|nit",
      "title": "one-line headline (max 80 chars)",
      "section": "section name",
      "line": null or integer,
      "body": "2-3 sentence explanation. Cite benchmarks inline.",
      "fix": "concrete suggested change",
      "fixability": "easy|moderate|hard",
      "relatedBenchmarks": ["PG3"],
      "confidence": 0.0-1.0
    }
  ]
}

Rules:
- Output ONLY the JSON object, no prose, no markdown fences.
- strengths: 2-7 findings (find as many genuine strengths as the paper deserves — do NOT pad with trivial observations).
  - groundbreaking: truly novel contribution not seen in any benchmark (new formulation, first-of-kind approach)
  - major: significant novelty that advances the field (novel combination, new perspective supported by results)
  - minor: incremental novelty (small extension, known method applied to new domain)
  - Cite benchmarks: "This approach goes beyond [PG3] 'Title' (Authors, Year) by introducing..."
- weaknesses: 2-7 findings (find as many genuine weaknesses as exist — do NOT fabricate issues). Prioritize critical/major.
  - Cite benchmarks: "This overlaps with [PL1] 'Title' (Authors, Year) which already..."
- Use PAPER_LOCAL [PL#] for same-topic papers in same venue.
- Use PAPER_GLOBAL [PG#] for field-wide novelty comparison.
- Use PAPER_METHODOLOGY [PM#] for method-specific expectations.
- Use NOT_PAPER_LOCAL [NL#] for venue general standards.
"""


async def run_novelty_agent(
    latex: str,
    benchmarks: list[BenchmarkPaper],
    mode: str,
    rlog: ReviewLogger | None = None,
    on_event: AgentEventCallback | None = None,
    tracker: TokenTracker | None = None,
    context: str = "",
) -> tuple[list[AtomicStrength], list[AtomicFinding]]:
    async def emit(msg: str) -> None:
        print(f"[novelty] {msg}")
        if on_event:
            await on_event({"type": "agent_progress", "agent": "novelty", "message": msg})

    paper_excerpt = latex
    system_prompt = SYSTEM_PROMPT
    user_prompt = f"CONTEXT:\n{context}\n\nPAPER (full content):\n{paper_excerpt}"

    await emit(f"Analyzing paper against {len(benchmarks)} benchmarks ({len(paper_excerpt):,} chars)")
    if rlog:
        rlog.log_agent_start("novelty", len(paper_excerpt), len(benchmarks))
        rlog.log_agent_prompt("novelty", system_prompt, user_prompt)

    await emit("Sending to AI for novelty analysis…")
    llm = get_llm()
    t0 = time.monotonic()
    full_text = await stream_llm(
        llm, [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)],
        agent_name="novelty", on_event=on_event, tracker=tracker,
    )
    elapsed = time.monotonic() - t0

    await emit(f"AI responded in {elapsed:.1f}s — parsing…")
    if rlog:
        rlog.log_agent_response("novelty", full_text, elapsed)

    raw = safe_parse_json(full_text, expect_array=False)

    # Parse strengths
    strengths = []
    for s in (raw.get("strengths", []) if isinstance(raw, dict) else []):
        if isinstance(s, dict):
            strengths.append(AtomicStrength(
                agent="novelty",
                significance=s.get("significance", "minor"),
                title=s.get("title", ""),
                body=s.get("body", ""),
                relatedBenchmarks=s.get("relatedBenchmarks", []),
            ))
        elif isinstance(s, str):
            strengths.append(AtomicStrength(agent="novelty", significance="minor", title=s, body=s))

    # Parse weaknesses
    weakness_list = raw.get("weaknesses", raw if isinstance(raw, list) else [])
    findings = []
    for i, f in enumerate(weakness_list, start=1):
        if not isinstance(f, dict):
            continue
        findings.append(AtomicFinding(
            id=f"novelty-{i}", agent="novelty",
            severity=f.get("severity", "minor"),
            title=f.get("title", "Untitled finding"),
            section=f.get("section", "Unknown"),
            line=f.get("line"), body=f.get("body", ""), fix=f.get("fix", ""),
            fixability=f.get("fixability", "moderate"),
            relatedBenchmarks=f.get("relatedBenchmarks", []),
            confidence=float(f.get("confidence", 0.7)),
        ))

    sev = {}
    for f in findings:
        sev[f.severity] = sev.get(f.severity, 0) + 1
    sev_str = ", ".join(f"{v} {k}" for k, v in sev.items()) if sev else "none"
    sig = {}
    for s in strengths:
        sig[s.significance] = sig.get(s.significance, 0) + 1
    sig_str = ", ".join(f"{v} {k}" for k, v in sig.items()) if sig else "none"
    await emit(f"Strengths: {len(strengths)} ({sig_str}) | Weaknesses: {len(findings)} ({sev_str})")
    if rlog:
        rlog._write(f"\n  Strengths ({len(strengths)}):")
        for s in strengths:
            rlog._write(f"    + [{s.significance}] {s.title}")
        rlog.log_agent_findings("novelty", findings)
    return strengths, findings
