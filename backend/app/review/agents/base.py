"""Shared LLM setup and utilities for review agents."""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable

from langchain_core.messages import SystemMessage, HumanMessage
from langchain_openai import ChatOpenAI

from app.config import settings

AgentEventCallback = Callable[[dict], Awaitable[None]]


def get_llm(model: str | None = None, max_tokens: int = 4096) -> ChatOpenAI:
    resolved = model or settings.agent_model
    kwargs: dict = {
        "model": resolved,
        "api_key": settings.openrouter_api_key,
        "base_url": settings.openrouter_base_url,
        "max_tokens": max_tokens,
    }
    if settings.local_provider == "ollama":
        # The reviewers start together, and a local model answers them one by one.
        kwargs["stream_chunk_timeout"] = settings.llm_stall_timeout_s
    return ChatOpenAI(**kwargs)


def extract_content(response) -> str:
    """Extract text from LLM response, handling reasoning models that put output in additional_kwargs."""
    if response.content:
        return response.content
    ak = getattr(response, "additional_kwargs", {}) or {}
    for key in ("reasoning_content", "reasoning"):
        val = ak.get(key)
        if val:
            return val if isinstance(val, str) else str(val)
    return ""


def _json_only(llm: ChatOpenAI) -> ChatOpenAI:
    """Hold a local model to JSON. Small ones otherwise write down their thinking
    first, even when told not to, and run out of room before the answer."""
    if settings.local_provider != "ollama":
        return llm
    return llm.model_copy(update={"model_kwargs": {**llm.model_kwargs, "response_format": {"type": "json_object"}}})


async def invoke_with_fallback(
    llm: ChatOpenAI,
    messages: list,
    source_name: str,
    tracker: "TokenTracker | None" = None,
    json_object: bool = False,
) -> object:
    """Try primary model, fall back to Sonnet on failure or empty response."""
    if json_object:
        llm = _json_only(llm)
    try:
        response = await llm.ainvoke(messages)
        content = extract_content(response)
        if not content.strip():
            raise ValueError("Empty response from primary model")
        if tracker:
            tracker.track(source_name, response, model=getattr(llm, "model_name", ""))
        return response
    except Exception as e:
        print(f"[{source_name}] Primary model failed: {e} — retrying with fallback (Sonnet 5)")
        fallback = get_llm(model=settings.fallback_model)
        if json_object:
            fallback = _json_only(fallback)
        response = await fallback.ainvoke(messages)
        if tracker:
            tracker.track(f"{source_name}_fallback", response, model=settings.fallback_model)
        return response


async def stream_llm(
    llm: ChatOpenAI,
    messages: list,
    agent_name: str,
    on_event: AgentEventCallback | None = None,
    tracker: "TokenTracker | None" = None,
    chunk_size: int = 200,
) -> str:
    """Stream LLM output, emitting agent_reasoning events, return full text.

    If the streamed output fails JSON parsing, retries with fallback model (Sonnet 5).
    """
    llm = _json_only(llm)
    chunks: list[str] = []
    buffer = ""
    last_chunk = None

    try:
        async for chunk in llm.astream(messages):
            last_chunk = chunk
            delta = chunk.content or ""
            if not delta:
                continue
            chunks.append(delta)
            buffer += delta
            if on_event and len(buffer) >= chunk_size:
                await on_event({
                    "type": "agent_reasoning",
                    "agent": agent_name,
                    "chunk": buffer,
                })
                buffer = ""
    except Exception as e:
        print(f"[{agent_name}] Streaming failed: {e} — retrying with fallback")
        chunks = []

    # Flush remaining buffer
    if on_event and buffer:
        await on_event({
            "type": "agent_reasoning",
            "agent": agent_name,
            "chunk": buffer,
        })

    # Track token usage from the last chunk's metadata
    if tracker and last_chunk:
        tracker.track(agent_name, last_chunk, model=getattr(llm, "model_name", ""))

    full_text = "".join(chunks)

    # Validate JSON — if parsing fails, retry with fallback model
    parsed = safe_parse_json(full_text, expect_array=False)
    if not parsed and full_text.strip():
        print(f"[{agent_name}] Primary model returned invalid JSON — retrying with fallback (Sonnet 5)")
        if on_event:
            await on_event({
                "type": "agent_reasoning",
                "agent": agent_name,
                "chunk": "\n\n[Retrying with fallback model...]\n",
            })
        fallback = _json_only(get_llm(model=settings.fallback_model))
        response = await fallback.ainvoke(messages)
        full_text = extract_content(response)
        if tracker:
            tracker.track(f"{agent_name}_fallback", response, model=settings.fallback_model)

    return full_text


def strip_json_fences(content: str) -> str:
    """Strip markdown code fences (```json ... ```) from LLM output."""
    content = content.strip()
    content = re.sub(r"^```(?:json)?\s*\n?", "", content)
    content = re.sub(r"\n?```\s*$", "", content)
    return content.strip()


def safe_parse_json(content: str, expect_array: bool = True):
    """Parse JSON from LLM output, handling common issues like trailing commas."""
    content = strip_json_fences(content)

    # Strip control characters that break JSON parsing
    content = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", content)

    # Try direct parse first
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        first_error = str(e)

    # Extract the JSON structure
    if expect_array:
        start = content.find("[")
        end = content.rfind("]") + 1
    else:
        start = content.find("{")
        end = content.rfind("}") + 1

    if start == -1 or end <= start:
        print(f"[json] ✗ No JSON structure found. First error: {first_error}")
        return [] if expect_array else {}

    extracted = content[start:end]

    # Fix trailing commas: ,] or ,}
    extracted = re.sub(r",\s*([}\]])", r"\1", extracted)

    try:
        return json.loads(extracted)
    except json.JSONDecodeError as e2:
        pass

    # Try replacing single quotes
    try:
        fixed = extracted.replace("'", '"')
        return json.loads(fixed)
    except json.JSONDecodeError:
        pass

    # Last resort: try to find and fix the specific error location
    try:
        # Sometimes LLM puts unescaped newlines in strings
        cleaned = re.sub(r'(?<!\\)\n', '\\n', extracted)
        return json.loads(cleaned)
    except json.JSONDecodeError as e3:
        print(f"[json] ✗ All parsing attempts failed.")
        print(f"[json]   First error: {first_error}")
        print(f"[json]   Last error: {e3}")
        print(f"[json]   First 300 chars: {extracted[:300]}")
        print(f"[json]   Last 200 chars: ...{extracted[-200:]}")
        return [] if expect_array else {}


def format_benchmarks_split(benchmarks: list) -> str:
    """Format benchmarks as digest sections + citation tables grouped by context_type."""
    # Group papers by context type
    groups: dict[str, list] = {}
    for b in benchmarks:
        ct = getattr(b, "context_type", "paper_global")
        groups.setdefault(ct, []).append(b)

    labels = {
        "paper_local": "PAPER_LOCAL (same topic in same venue — venue bar for this topic)",
        "paper_global": "PAPER_GLOBAL (same topic across venues — field standard)",
        "paper_methodology": "PAPER_METHODOLOGY (same method across venues — technique expectations)",
        "not_paper_local": "NOT_PAPER_LOCAL (different topics in same venue — venue general standards)",
    }

    sections = []
    for ct in ["paper_local", "paper_global", "paper_methodology", "not_paper_local"]:
        papers = groups.get(ct, [])
        if not papers:
            continue
        label = labels.get(ct, ct)
        # Citation table (compact — ID + title + authors + venue + link)
        citations = []
        for b in papers:
            line = f"  [{b.id}] \"{b.title}\" ({b.authors}, {b.venue} {b.year}) — {b.citations} citations"
            if b.link:
                line += f" — {b.link}"
            citations.append(line)
        sections.append(f"{label}:\n" + "\n".join(citations))

    return "\n\n" + "\n\n".join(sections) if sections else "(no benchmarks available)"


async def digest_benchmarks(
    benchmarks: list,
    paper_title: str,
    venue: str,
    tracker: "TokenTracker | None" = None,
) -> dict[str, str]:
    """Run one LLM call per context type to extract structured insights from paper abstracts.

    Returns dict like {"paper_local": "insights...", "paper_global": "insights...", ...}
    """
    from app.config import settings as _settings

    groups: dict[str, list] = {}
    for b in benchmarks:
        ct = getattr(b, "context_type", "paper_global")
        groups.setdefault(ct, []).append(b)

    digest_prompts = {
        "paper_local": (
            "These papers are on the SAME topic published in the SAME venue ({venue}).\n"
            "Extract:\n- Typical datasets used (count, names, public/private)\n"
            "- Typical baselines compared (count, which methods)\n"
            "- Statistical methods (CV folds, significance tests)\n"
            "- Ablation/analysis depth\n- Key findings and SOTA results"
        ),
        "paper_global": (
            "These papers are on the SAME topic but from DIFFERENT venues.\n"
            "Extract:\n- State-of-the-art results and benchmarks\n"
            "- Common methods and architectures used\n"
            "- Standard evaluation metrics\n"
            "- Key datasets in this field\n- Research gaps identified"
        ),
        "paper_methodology": (
            "These papers use the SAME METHOD/TECHNIQUE.\n"
            "Extract:\n- Typical experimental setup when using this method\n"
            "- Expected comparisons (e.g., ensemble vs single models)\n"
            "- Method-specific ablations expected\n"
            "- Common hyperparameter reporting\n- Reproducibility standards"
        ),
        "not_paper_local": (
            "These papers are from the SAME VENUE but on DIFFERENT topics.\n"
            "Extract:\n- Venue's typical page count and structure\n"
            "- Code/data availability expectations\n"
            "- Presentation standards (figures, tables count)\n"
            "- Statistical rigor expected\n- Reproducibility expectations"
        ),
    }

    digests: dict[str, str] = {}

    for ct, papers in groups.items():
        if not papers:
            continue
        prompt_template = digest_prompts.get(ct, "Summarize key insights from these papers.")
        prompt = prompt_template.format(venue=venue)

        # Build paper list with abstracts
        paper_list = []
        for p in papers:
            abstract = getattr(p, "abstract", "") or ""
            entry = f"- \"{p.title}\" ({getattr(p, 'authors', '')}, {getattr(p, 'venue', '')} {getattr(p, 'year', '')})"
            if abstract:
                entry += f"\n  Abstract: {abstract[:400]}"
            paper_list.append(entry)

        user_msg = (
            f"Paper under review: \"{paper_title}\"\n"
            f"Venue: {venue}\n\n"
            f"Papers to analyze:\n" + "\n".join(paper_list) + "\n\n"
            f"{prompt}\n\n"
            f"Return a concise bullet-point summary (5-8 bullets). No JSON, just text."
        )

        print(f"[digest] Sending {ct} digest request ({len(papers)} papers, {len(user_msg)} chars)...")
        llm = get_llm(model=_settings.light_model, max_tokens=512)
        try:
            messages = [
                SystemMessage(content="You are a research analyst. Extract structured insights from academic papers for peer review purposes."),
                HumanMessage(content=user_msg),
            ]
            response = await invoke_with_fallback(llm, messages, f"digest_{ct}", tracker=tracker)
            digests[ct] = extract_content(response).strip()
            print(f"[digest] ✓ {ct}: {len(digests[ct])} chars")
        except Exception as e:
            import traceback
            print(f"[digest] ✗ {ct} FAILED: {type(e).__name__}: {e}")
            traceback.print_exc()
            digests[ct] = f"(digest extraction failed: {e})"

    return digests


# ─── Deduplication of findings across agents ─────────────────────────────────

_DEDUP_SYSTEM = """You are a senior academic review editor.
You have received strengths and weaknesses from 4 specialist reviewers (novelty, soundness, rigor, clarity).
Many findings describe the SAME issue from different perspectives — these must be merged.

Your tasks:
1. MERGE duplicate weaknesses: if multiple agents flagged the same underlying issue, keep ONE entry with the best/most comprehensive explanation and the highest severity. Set agent to "merged". Combine relatedBenchmarks from all duplicates.
2. MERGE duplicate strengths: same logic — keep the best version of each unique strength.
3. For each weakness, assess fixability:
   - "easy": can be fixed by adding text, statistics, or minor experiments (e.g., add cross-validation, add confidence intervals, cite missing work)
   - "moderate": requires new experiments or significant rewriting (e.g., run on more datasets, redesign evaluation protocol)
   - "hard": fundamental flaw in approach or data that cannot be easily addressed (e.g., flawed core method, irreproducible data)

Return a JSON object:
{
  "strengths": [
    {"significance": "groundbreaking|major|minor", "title": "...", "body": "...", "relatedBenchmarks": [...]}
  ],
  "weaknesses": [
    {"severity": "critical|major|minor|nit", "title": "...", "section": "...", "body": "...", "fix": "...", "relatedBenchmarks": [...], "confidence": 0.0-1.0, "fixability": "easy|moderate|hard"}
  ]
}

Output ONLY the JSON object, no prose, no markdown fences."""


async def deduplicate_findings(
    all_strengths: list,
    all_findings: list,
    tracker: "TokenTracker | None" = None,
    rlog=None,
) -> tuple[list, list]:
    """Deduplicate and merge findings from multiple agents into unique issues."""
    from app.config import settings as _settings

    # Format strengths for LLM
    s_lines = []
    for s in all_strengths:
        s_lines.append(f"[{s.agent.upper()}] [{s.significance}] {s.title}\n  {s.body}")

    # Format weaknesses for LLM
    w_lines = []
    for f in all_findings:
        fix_str = f.fix[:200] if f.fix else ""
        w_lines.append(f"[{f.id}] [{f.agent.upper()}] [{f.severity}] {f.title}\n  Section: {f.section}\n  {f.body}\n  Fix: {fix_str}\n  Benchmarks: {', '.join(f.relatedBenchmarks)}")

    user_msg = (
        f"STRENGTHS ({len(all_strengths)} from 4 agents):\n" + "\n\n".join(s_lines) +
        f"\n\nWEAKNESSES ({len(all_findings)} from 4 agents):\n" + "\n\n".join(w_lines)
    )

    print(f"\n[dedup] Deduplicating {len(all_strengths)} strengths + {len(all_findings)} weaknesses...")
    if rlog:
        rlog._write(f"\n{'─'*78}\n[{rlog._ts()}] DEDUPLICATION — {len(all_strengths)} strengths + {len(all_findings)} weaknesses")

    llm = get_llm(model=_settings.dedup_model, max_tokens=16384)
    try:
        messages = [SystemMessage(content=_DEDUP_SYSTEM), HumanMessage(content=user_msg)]
        response = await invoke_with_fallback(llm, messages, "deduplication", tracker=tracker, json_object=True)

        raw = safe_parse_json(extract_content(response), expect_array=False)

        # Parse deduplicated strengths
        from app.review.schemas import AtomicStrength, AtomicFinding
        dedup_strengths = []
        for s in raw.get("strengths", []):
            if isinstance(s, dict):
                dedup_strengths.append(AtomicStrength(
                    agent="merged", significance=s.get("significance", "minor"),
                    title=s.get("title", ""), body=s.get("body", ""),
                    relatedBenchmarks=s.get("relatedBenchmarks", []),
                ))

        # Parse deduplicated weaknesses
        dedup_findings = []
        for i, f in enumerate(raw.get("weaknesses", []), 1):
            if isinstance(f, dict):
                dedup_findings.append(AtomicFinding(
                    id=f"F{i}", agent="merged",
                    severity=f.get("severity", "minor"),
                    title=f.get("title", ""),
                    section=f.get("section", ""),
                    body=f.get("body", ""),
                    fix=f.get("fix", ""),
                    relatedBenchmarks=f.get("relatedBenchmarks", []),
                    confidence=float(f.get("confidence", 0.7)),
                    fixability=f.get("fixability", "moderate"),
                ))

        print(f"[dedup] ✓ Merged: {len(all_strengths)} → {len(dedup_strengths)} strengths, {len(all_findings)} → {len(dedup_findings)} weaknesses")

        # If dedup returned empty results (JSON parse failed silently), fall back to originals
        if not dedup_strengths and not dedup_findings and (all_strengths or all_findings):
            print(f"[dedup] ⚠ Dedup returned 0 results but originals exist — falling back to originals")
            if rlog:
                rlog._write(f"  WARNING: Dedup returned empty — using original {len(all_strengths)} strengths + {len(all_findings)} findings")
            return all_strengths, all_findings

        if rlog:
            rlog._write(f"  Result: {len(dedup_strengths)} unique strengths, {len(dedup_findings)} unique weaknesses")
            for s in dedup_strengths:
                rlog._write(f"    + [{s.significance}] {s.title}")
            for f in dedup_findings:
                rlog._write(f"    - [{f.severity}] [{f.fixability}] {f.title}")

        return dedup_strengths, dedup_findings
    except Exception as e:
        print(f"[dedup] ✗ Deduplication failed: {e} — using original findings")
        if rlog:
            rlog._write(f"  FAILED: {e} — using original findings")
        return all_strengths, all_findings


def format_context_for_agent(digests: dict[str, str], benchmarks: list) -> str:
    """Format pre-digested insights + citation tables for agent prompts."""
    groups: dict[str, list] = {}
    for b in benchmarks:
        ct = getattr(b, "context_type", "paper_global")
        groups.setdefault(ct, []).append(b)

    labels = {
        "paper_local": "PAPER_LOCAL INSIGHTS (same topic in same venue)",
        "paper_global": "PAPER_GLOBAL INSIGHTS (same topic across venues)",
        "paper_methodology": "PAPER_METHODOLOGY INSIGHTS (same method/technique)",
        "not_paper_local": "NOT_PAPER_LOCAL INSIGHTS (same venue, general standards)",
    }

    citation_labels = {
        "paper_local": "PAPER_LOCAL CITATIONS",
        "paper_global": "PAPER_GLOBAL CITATIONS",
        "paper_methodology": "PAPER_METHODOLOGY CITATIONS",
        "not_paper_local": "NOT_PAPER_LOCAL CITATIONS",
    }

    sections = []
    for ct in ["paper_local", "paper_global", "paper_methodology", "not_paper_local"]:
        digest = digests.get(ct)
        papers = groups.get(ct, [])

        if not digest and not papers:
            continue

        # Insights
        if digest:
            sections.append(f"{labels.get(ct, ct)}:\n{digest}")

        # Citation table
        if papers:
            cites = []
            for b in papers:
                line = f"  [{b.id}] \"{b.title}\" ({getattr(b, 'authors', '')}, {getattr(b, 'venue', '')} {getattr(b, 'year', '')})"
                if getattr(b, "link", ""):
                    line += f" — {b.link}"
                cites.append(line)
            sections.append(f"{citation_labels.get(ct, ct)}:\n" + "\n".join(cites))

    return "\n\n" + "\n\n".join(sections) if sections else "(no context available)"


_CALIBRATOR_SYSTEM = """You are a score calibration reviewer (like an area chair at a top venue).
A meta-reviewer has scored this paper. Your job is to verify the score is consistent with the actual findings.

CALIBRATION GUIDELINES:
- ≥2 critical (hard-to-fix): should not exceed 2.0
- ≥1 critical (hard): should not exceed 2.5
- ≥1 critical (moderate/easy): should not exceed 3.5
- ≥3 major (hard): should not exceed 2.5
- ≥3 major (moderate): should not exceed 3.0-3.2
- ≥3 major (easy/fixable): can go up to 3.5 if strengths are strong
- 1-2 major only: can reach 3.8 if strengths outweigh
- No major, only minor/nit: can reach 4.0-4.5
- Max score is 4.5 (no paper is perfect)
- Min score is 1.0

Consider: are the weaknesses fundamental flaws or addressable methodology gaps?
If the meta-reviewer's score is reasonable given the issues, keep it.
If inflated given the weaknesses, lower it.
If too harsh given fixable issues + strong contributions, raise it slightly.

Return ONLY a JSON object: {"score": X.X, "reasoning": "one sentence justification"}
No markdown fences, no prose."""


async def calibrate_score(
    strengths: list,
    findings: list,
    meta_score: float,
    meta_summary: str,
    tracker: "TokenTracker | None" = None,
) -> dict:
    """LLM-based score calibration — verifies meta-reviewer's score against findings."""
    from app.config import settings as _settings

    # Build strengths summary with full titles
    s_lines = []
    for s in strengths:
        s_lines.append(f"- [{s.significance}] {s.title}")

    # Build weaknesses summary with full titles + fixability
    w_lines = []
    for f in findings:
        w_lines.append(f"- [{f.severity}, {f.fixability}] {f.title}")

    user_msg = (
        f"STRENGTHS ({len(strengths)}):\n" + ("\n".join(s_lines) or "- (none)") +
        f"\n\nWEAKNESSES ({len(findings)}):\n" + ("\n".join(w_lines) or "- (none)") +
        f"\n\nMETA-REVIEWER SCORE: {meta_score}/5"
        f"\nMETA-REVIEWER SUMMARY: {meta_summary}"
    )

    print(f"\n[calibrator] Calibrating meta score {meta_score}/5 with {len(strengths)} strengths + {len(findings)} weaknesses...")

    llm = get_llm(model=_settings.meta_model, max_tokens=256)
    try:
        response = await invoke_with_fallback(
            llm,
            [SystemMessage(content=_CALIBRATOR_SYSTEM), HumanMessage(content=user_msg)],
            "calibrator", tracker=tracker, json_object=True,
        )
        raw = safe_parse_json(extract_content(response), expect_array=False)
        score = float(raw.get("score", meta_score))
        reasoning = raw.get("reasoning", "")
        # Enforce hard bounds
        score = round(max(1.0, min(4.5, score)), 1)
        print(f"[calibrator] Meta: {meta_score}/5 → Calibrated: {score}/5 — {reasoning}")
        return {"score": score, "reasoning": reasoning}
    except Exception as e:
        print(f"[calibrator] Failed: {e} — keeping meta score {meta_score}")
        return {"score": round(max(1.0, min(4.5, meta_score)), 1), "reasoning": "calibration failed, using meta score"}


class TokenTracker:
    """Accumulates token usage across all LLM calls in a review pipeline."""

    # Per-million-token pricing (OpenRouter)
    MODEL_PRICING: dict[str, tuple[float, float]] = {
        "deepseek/deepseek-v3.2": (0.25, 0.38),
        "deepseek/deepseek-v4-flash-0731": (0.20, 0.80),
        "deepseek/deepseek-v4-flash": (0.20, 0.80),  # retired id, kept for old runs
        "anthropic/claude-sonnet-5": (2.0, 10.0),
        "google/gemini-3-flash-preview": (0.50, 3.00),
    }

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def track(self, source: str, response: object, model: str = "") -> None:
        metadata = getattr(response, "response_metadata", {}) or {}
        usage = metadata.get("token_usage") or metadata.get("usage") or {}
        self.calls.append({
            "source": source,
            "model": model,
            "prompt_tokens": usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
        })

    def _cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        pricing = self.MODEL_PRICING.get(model)
        if not pricing:
            return 0.0
        return (prompt_tokens * pricing[0] + completion_tokens * pricing[1]) / 1_000_000

    def summary(self) -> dict:
        total_in = sum(c["prompt_tokens"] for c in self.calls)
        total_out = sum(c["completion_tokens"] for c in self.calls)
        total_cost = sum(self._cost(c["model"], c["prompt_tokens"], c["completion_tokens"]) for c in self.calls)
        return {
            "prompt_tokens": total_in,
            "completion_tokens": total_out,
            "total_tokens": total_in + total_out,
            "total_cost": total_cost,
            "calls": len(self.calls),
        }

    def by_source(self) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for c in self.calls:
            src = c["source"]
            if src not in result:
                result[src] = {"prompt": 0, "completion": 0, "cost": 0.0, "calls": 0}
            result[src]["prompt"] += c["prompt_tokens"]
            result[src]["completion"] += c["completion_tokens"]
            result[src]["cost"] += self._cost(c["model"], c["prompt_tokens"], c["completion_tokens"])
            result[src]["calls"] += 1
        return result

    def print_summary(self) -> None:
        s = self.summary()
        print(f"\n{'='*60}")
        print(f"TOKEN USAGE SUMMARY")
        print(f"  Total calls    : {s['calls']}")
        print(f"  Prompt tokens  : {s['prompt_tokens']:,}")
        print(f"  Output tokens  : {s['completion_tokens']:,}")
        print(f"  Total tokens   : {s['total_tokens']:,}")
        print(f"  Estimated cost : ${s['total_cost']:.4f}")
        for src, d in sorted(self.by_source().items()):
            total = d["prompt"] + d["completion"]
            print(f"  {src:20s}: {total:>8,} tokens ({d['calls']} calls, ${d['cost']:.4f})")
        print(f"{'='*60}")
