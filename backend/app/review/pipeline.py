"""Async review pipeline — 6-stage DAG that streams granular events via Redis."""
import asyncio
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path

import redis.asyncio as aioredis

from app.config import settings
from app.db import AsyncSessionLocal
from app.models.review import Review
from app.review.schemas import AtomicFinding, AtomicStrength, BenchmarkPaper, DimensionScore, MetaRecommendation
from app.review.benchmark_fetch import fetch_benchmarks, fetch_venue_benchmarks
from app.review.agents.novelty import run_novelty_agent
from app.review.agents.soundness import run_soundness_agent
from app.review.agents.rigor import run_rigor_agent
from app.review.agents.clarity import run_clarity_agent
from app.review.agents.meta_reviewer import run_meta_reviewer
from app.review.review_logger import ReviewLogger
from app.review.speed_review import run_speed_review
from app.review.agents.base import TokenTracker, digest_benchmarks, format_context_for_agent, deduplicate_findings, calibrate_score

logger = logging.getLogger("review.pipeline")

CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "reviews"


def _extract_abstract(text: str) -> str:
    """Extract abstract from LaTeX or plain text (PDF-extracted), capped at 2000 chars."""
    # LaTeX pattern
    match = re.search(r'\\begin\{abstract\}(.*?)\\end\{abstract\}', text, re.DOTALL)
    if match:
        return match.group(1).strip()[:2000]
    # Plain text pattern (PDF): "Abstract" heading → next section heading
    match = re.search(
        r'(?:^|\n)\s*(?:ABSTRACT|Abstract)\s*\n(.*?)'
        r'(?=\n\s*(?:1[\.\s]|I[\.\s]|Introduction|INTRODUCTION|Keywords|Index [Tt]erms|CCS Concepts))',
        text, re.DOTALL,
    )
    if match:
        return match.group(1).strip()[:2000]
    return ""


def _cache_slug(topic: str, venue: str) -> str:
    """Create a filesystem-safe slug from topic + venue."""
    text = f"{topic}-{venue}".lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    return text[:120]


async def run_review_pipeline(
    review_id: str,
    project_id: str,
    user_id: str,
    latex: str,
    venue: str,
    topic: str,
    mode: str,
) -> None:
    redis = await aioredis.from_url(settings.redis_url)
    rlog = ReviewLogger(review_id, venue=venue)
    tracker = TokenTracker()
    pipeline_t0 = time.monotonic()

    async def publish_event(event: dict) -> None:
        payload = json.dumps(event)
        await redis.publish(f"review:{review_id}", payload)
        # Skip DB update for terminal events — pipeline handles final DB write itself
        stage = event.get("stage", "")
        if stage in ("done", "error"):
            return
        async with AsyncSessionLocal() as db:
            review = await db.get(Review, review_id)
            if review:
                review.progress_pct = event.get("pct", 0)
                review.status = "running"
                await db.commit()

    try:
        logger.info("[review:%s] pipeline started  venue=%s topic=%s mode=%s  doc_len=%d",
                     review_id, venue, topic, mode, len(latex))
        rlog.log_pipeline_start(venue, topic, mode, len(latex))

        # Extract abstract for better keyword/query generation
        paper_abstract = _extract_abstract(latex)
        if paper_abstract:
            print(f"[pipeline] Extracted abstract: {len(paper_abstract)} chars")
        else:
            print("[pipeline] No abstract found in LaTeX")

        # Wait for frontend WebSocket to connect before streaming events
        await asyncio.sleep(1.5)

        if mode == "speed":
            await publish_event({"type": "pipeline", "stage": "start", "pct": 5,
                                 "message": f"Reading the paper against the bar for {venue}…"})
            result = await run_speed_review(latex, venue, topic, publish_event, tracker, _verdict_from_score)
            meta = result.meta
            await publish_event({
                "type": "meta_done", "stage": "meta_review", "pct": 96,
                "verdict": meta.verdict, "overall": meta.overall,
                "message": f"Meta-review complete: {VERDICT_LABELS[meta.verdict]} ({meta.overall:.1f}/5)",
            })
            # After the last progress event: each one marks the review as running.
            await _save_result(review_id, result.findings, result.strengths, result.scores, meta, [])
            await _build_chat_index(review_id, latex, result.findings, result.strengths, [], meta, venue, topic)
            rlog.log_pipeline_complete(len(result.findings), meta.verdict, meta.overall, time.monotonic() - pipeline_t0)
            rlog.log_token_summary(tracker)
            await publish_event({"type": "done", "stage": "done", "pct": 100,
                                 "message": f"Review complete — {len(result.findings)} findings, verdict: {meta.verdict}"})
            return

        # ── Check cache ──────────────────────────────────────────────────
        cache_slug = _cache_slug(topic, venue)
        cache_path = CACHE_DIR / f"{cache_slug}.json"

        if settings.use_existing_cache and cache_path.exists():
            print(f"[pipeline] Cache HIT: {cache_path.name}")
            logger.info("[review:%s] using cached results from %s", review_id, cache_path.name)
            rlog._write(f"\n[{rlog._ts()}] CACHE HIT — loading from {cache_path.name}")

            # Disk read + big json.loads is blocking — run it off the event loop.
            cached = await asyncio.to_thread(
                lambda: json.loads(cache_path.read_text(encoding="utf-8"))
            )

            await publish_event({"type": "pipeline", "stage": "start", "pct": 2, "message": "Loading cached review results…"})
            await publish_event({"type": "benchmark_progress", "stage": "benchmark_fetch", "pct": 10, "message": f"Using {len(cached.get('benchmarks', []))} cached benchmark papers"})

            benchmarks = [BenchmarkPaper(**b) for b in cached.get("benchmarks", [])]
            for b in benchmarks:
                await publish_event({
                    "type": "benchmark_paper", "stage": "benchmark_fetch", "pct": 12,
                    "paper_id": b.id, "title": b.title, "authors": b.authors,
                    "venue": b.venue, "year": b.year, "citations": b.citations,
                    "message": f"Cached {b.id}: {b.title}",
                })

            await publish_event({"type": "benchmark", "stage": "benchmark_fetch", "pct": 15,
                                 "count": len(benchmarks), "source": "cache", "duration_ms": 0,
                                 "message": f"Loaded {len(benchmarks)} benchmark papers from cache"})

            # Load findings, strengths, scores, meta from cache
            final_findings = [AtomicFinding(**f) for f in cached.get("findings", [])]
            all_strengths = [AtomicStrength(**s) for s in cached.get("strengths", [])]
            dimension_scores = {k: DimensionScore(**v) for k, v in cached.get("scores", {}).items()}
            meta = MetaRecommendation(**cached.get("meta", {}))

            # Publish agent done events from cache
            for agent_name in ["novelty", "soundness", "rigor", "clarity"]:
                agent_findings = [f for f in final_findings if f.agent == agent_name]
                score = dimension_scores.get(agent_name, DimensionScore(score=5.0, label=agent_name.capitalize()))
                await publish_event({
                    "type": "agent_start", "stage": "agents", "pct": 30, "agent": agent_name,
                    "message": f"Loading cached {agent_name} results…",
                })
                await publish_event({
                    "type": "agent_done", "stage": "agents", "pct": 75, "agent": agent_name,
                    "finding_count": len(agent_findings),
                    "findings": [f.model_dump() for f in agent_findings],
                    "score": score.model_dump(), "duration_ms": 0,
                    "message": f"{agent_name} (cached): {len(agent_findings)} findings",
                })

            await publish_event({"type": "meta_start", "stage": "meta_review", "pct": 78, "message": "Loading cached meta-review…"})
            await publish_event({
                "type": "meta_done", "stage": "meta_review", "pct": 90,
                "verdict": meta.verdict, "overall": meta.overall, "duration_ms": 0,
                "message": f"Meta-review (cached): {meta.verdict} ({meta.overall:.1f}/5)",
            })

            # Persist to DB
            async with AsyncSessionLocal() as db:
                review = await db.get(Review, review_id)
                if review:
                    review.status = "done"
                    review.progress_pct = 100
                    review.completed_at = datetime.utcnow()
                    review.findings_json = json.dumps([f.model_dump() for f in final_findings])
                    review.strengths_json = json.dumps([s.model_dump() for s in all_strengths])
                    review.scores_json = json.dumps({k: v.model_dump() for k, v in dimension_scores.items()})
                    review.meta_json = json.dumps(meta.model_dump())
                    review.benchmarks_json = json.dumps([b.model_dump() for b in benchmarks])
                    await db.commit()

            await publish_event({"type": "done", "stage": "done", "pct": 100,
                                 "message": f"Review loaded from cache — {len(final_findings)} findings, verdict: {meta.verdict}"})
            rlog.log_pipeline_complete(len(final_findings), meta.verdict, meta.overall, 0)
            rlog.close()
            await redis.aclose()
            return

        print(f"[pipeline] Cache MISS: {cache_slug}")

        await publish_event({
            "type": "pipeline", "stage": "start", "pct": 2,
            "message": "Starting review pipeline…",
        })

        # ── Stage 1: benchmark fetch (0 → 15%) ─────────────────────────────
        await publish_event({
            "type": "pipeline", "stage": "benchmark_fetch", "pct": 3,
            "message": f"Searching for benchmark papers on '{topic}'…",
        })

        bench_t0 = time.monotonic()
        benchmarks = await fetch_benchmarks(
            venue, topic, mode=mode, rlog=rlog,
            on_event=publish_event, tracker=tracker,
            abstract=paper_abstract,
        )
        bench_elapsed = int((time.monotonic() - bench_t0) * 1000)

        logger.info("[review:%s] benchmarks fetched: %d papers in %dms",
                     review_id, len(benchmarks), bench_elapsed)

        # Emit per-paper events for the live stream
        for b in benchmarks:
            await publish_event({
                "type": "benchmark_paper", "stage": "benchmark_fetch", "pct": 10,
                "paper_id": b.id,
                "title": b.title,
                "authors": b.authors,
                "venue": b.venue,
                "year": b.year,
                "citations": b.citations,
                "message": f"Found {b.id}: {b.title} ({b.authors}, {b.year}) — {b.citations} citations",
            })

        await publish_event({
            "type": "benchmark", "stage": "benchmark_fetch", "pct": 15,
            "count": len(benchmarks), "source": "multi_source", "duration_ms": bench_elapsed,
            "message": f"Fetched {len(benchmarks)} benchmark papers in {bench_elapsed/1000:.1f}s",
        })

        # ── Stage 1b: venue benchmarks (Pass 4) ─────────────────────────────
        venue_benchmarks = await fetch_venue_benchmarks(
            venue, topic, benchmarks, rlog=rlog, on_event=publish_event, tracker=tracker,
            abstract=paper_abstract,
        )
        if venue_benchmarks:
            benchmarks = benchmarks + venue_benchmarks
            logger.info("[review:%s] venue benchmarks: %d papers", review_id, len(venue_benchmarks))
            for vb in venue_benchmarks:
                await publish_event({
                    "type": "benchmark_paper", "stage": "benchmark_fetch", "pct": 18,
                    "paper_id": vb.id, "title": vb.title, "authors": vb.authors,
                    "venue": vb.venue, "year": vb.year, "citations": vb.citations,
                    "message": f"Venue {vb.id}: {vb.title} ({vb.authors}, {vb.year})",
                })

        # ── Stage 2: digest benchmark insights (15 → 25%) ────────────────
        await publish_event({
            "type": "pipeline", "stage": "digest", "pct": 20,
            "message": "Extracting insights from benchmark papers…",
        })

        # Log paper classification summary
        classification: dict[str, list] = {}
        for b in benchmarks:
            ct = getattr(b, "context_type", "paper_global")
            classification.setdefault(ct, []).append(b)

        print(f"\n[pipeline] Paper classification ({len(benchmarks)} total):")
        for ct, papers in sorted(classification.items()):
            print(f"  {ct}: {len(papers)} papers")
            for p in papers:
                print(f"    {p.id}: \"{p.title}\"")

        if rlog:
            rlog._write(f"\n{'─'*78}\n[{rlog._ts()}] PAPER CLASSIFICATION — {len(benchmarks)} papers total")
            for ct, papers in sorted(classification.items()):
                rlog._write(f"\n  {ct.upper()} ({len(papers)} papers):")
                for p in papers:
                    rlog._write(f"    {p.id}: \"{p.title}\" ({p.authors}, {p.venue} {p.year})")

        print(f"\n[pipeline] Digesting {len(benchmarks)} benchmark papers into context insights...")
        digests = await digest_benchmarks(benchmarks, topic, venue, tracker)
        context_text = format_context_for_agent(digests, benchmarks)

        # Prepend venue metrics + reviewer persona from ScimagoJR
        from app.review.venue_lookup import format_venue_profile, lookup_venue
        venue_profile = format_venue_profile(venue)
        venue_info = lookup_venue(venue)
        venue_categories = venue_info.get("categories", "") if venue_info else ""

        persona = (
            f"You are a senior reviewer for {venue} with deep expertise in "
            f"{venue_categories or 'this field'}. "
            f"You calibrate your standards to this venue's tier and expectations."
        )
        context_text = persona + "\n\n" + (venue_profile + "\n\n" if venue_profile else "") + context_text

        if venue_profile:
            print(f"[pipeline] Venue profile + persona injected: {venue_profile.splitlines()[0]}")
        else:
            print(f"[pipeline] Venue '{venue}' not found in ScimagoJR data — using generic persona")

        print(f"[pipeline] Context digest: {len(context_text)} chars across {len(digests)} categories")

        if rlog:
            rlog._write(f"\n[{rlog._ts()}] CONTEXT DIGEST — {len(digests)} categories")
            for ct, d in digests.items():
                rlog._write(f"\n  {ct.upper()}:\n    " + d.replace("\n", "\n    "))

        await publish_event({
            "type": "pipeline", "stage": "digest_done", "pct": 28,
            "message": f"Extracted insights for {len(digests)} context categories",
        })

        # ── Stage 3: deterministic checks (28 → 30%) ───────────────────────
        await publish_event({
            "type": "pipeline", "stage": "deterministic", "pct": 30,
            "message": "Preparing agent analysis…",
        })

        # ── Stage 4: 4 dimension agents in parallel (30 → 75%) ─────────────
        agent_specs = [
            ("novelty",   run_novelty_agent),
            ("soundness", run_soundness_agent),
            ("rigor",     run_rigor_agent),
            ("clarity",   run_clarity_agent),
        ]

        # Publish agent_start for all four
        for name, _ in agent_specs:
            await publish_event({
                "type": "agent_start", "stage": "agents", "pct": 32,
                "agent": name,
                "message": f"Starting {name} analysis…",
            })

        logger.info("[review:%s] launching 4 agents in parallel", review_id)

        agents_done = 0
        agent_results: dict[str, list[AtomicFinding]] = {}
        agent_strengths: dict[str, list[AtomicStrength]] = {}

        async def run_agent_with_events(name: str, fn, latex_doc, benchmarks_list, review_mode, review_logger, event_cb, ctx_text):
            nonlocal agents_done
            t0 = time.monotonic()
            try:
                strengths, findings = await fn(latex_doc, benchmarks_list, review_mode, rlog=review_logger, on_event=event_cb, tracker=tracker, context=ctx_text)
            except Exception as exc:
                logger.exception("[review:%s] agent %s failed: %s", review_id, name, exc)
                strengths = []
                findings = []
                rlog.log_agent_error(name, exc)
                await publish_event({
                    "type": "agent_error", "stage": "agents", "pct": 32,
                    "agent": name,
                    "message": f"{name} agent failed: {exc}",
                })

            elapsed = int((time.monotonic() - t0) * 1000)
            agent_results[name] = findings
            agent_strengths[name] = strengths

            agents_done += 1
            pct = 32 + int((agents_done / 4) * 43)

            score = DimensionScore(
                score=round(_score_agent_simple(strengths, findings), 1),
                label=name.capitalize(),
            )

            severities = {}
            for f in findings:
                severities[f.severity] = severities.get(f.severity, 0) + 1

            logger.info("[review:%s] agent %s completed: %d strengths, %d findings (%s) in %dms",
                         review_id, name, len(strengths), len(findings), severities, elapsed)

            await publish_event({
                "type": "agent_done", "stage": "agents", "pct": pct,
                "agent": name,
                "finding_count": len(findings),
                "findings": [f.model_dump() for f in findings],
                "strengths": [s.model_dump() for s in strengths],
                "score": score.model_dump(),
                "duration_ms": elapsed,
                "message": f"{name} done: {len(strengths)} strengths, {len(findings)} findings in {elapsed/1000:.1f}s",
            })

        await asyncio.gather(*(
            run_agent_with_events(name, fn, latex, benchmarks, mode, rlog, publish_event, context_text)
            for name, fn in agent_specs
        ))

        all_findings: list[AtomicFinding] = []
        for name, _ in agent_specs:
            all_findings.extend(agent_results.get(name, []))

        logger.info("[review:%s] all agents done: %d total findings", review_id, len(all_findings))

        # Save per-agent dimension scores (before dedup — after dedup agents are "merged")
        agent_dim_scores: dict[str, DimensionScore] = {}
        for name, _ in agent_specs:
            s = agent_strengths.get(name, [])
            f = agent_results.get(name, [])
            agent_dim_scores[name] = DimensionScore(
                score=round(_score_agent_simple(s, f), 1),
                label=name.capitalize(),
            )

        # Collect all strengths across agents
        all_strengths: list[AtomicStrength] = []
        for name, _ in agent_specs:
            all_strengths.extend(agent_strengths.get(name, []))

        # ── Stage 5: deduplicate findings (75 → 80%) ─────────────────────
        await publish_event({
            "type": "pipeline", "stage": "dedup", "pct": 76,
            "message": f"Deduplicating {len(all_strengths)} strengths + {len(all_findings)} weaknesses…",
        })

        all_strengths, all_findings = await deduplicate_findings(
            all_strengths, all_findings, tracker=tracker, rlog=rlog,
        )

        await publish_event({
            "type": "pipeline", "stage": "dedup_done", "pct": 80,
            "message": f"Deduplicated: {len(all_strengths)} unique strengths + {len(all_findings)} unique weaknesses",
        })

        # The meta-reviewer's action plan names findings by id, so they need their final ids now.
        all_findings = _assign_ids_and_sort(all_findings)

        # ── Stage 6: scoring + meta-reviewer (80 → 90%) ──────────────────
        await publish_event({
            "type": "meta_start", "stage": "meta_review", "pct": 82,
            "message": "Meta-reviewer synthesizing findings…",
        })

        # Score after deduplication (uses fixability-aware weights)
        dimension_scores = _compute_overall_score(all_strengths, all_findings)
        dimension_scores.update(agent_dim_scores)  # Add per-agent scores

        meta_t0 = time.monotonic()
        meta = await run_meta_reviewer(all_findings, dimension_scores, benchmarks, rlog=rlog, on_event=publish_event, tracker=tracker, all_strengths=all_strengths, venue_context=venue_profile)
        meta_elapsed = int((time.monotonic() - meta_t0) * 1000)

        # Calibrate score — LLM-based area chair verifying meta-reviewer's score
        meta_raw_overall = meta.overall  # LLM's suggested score (for logging)
        calibrated = await calibrate_score(
            all_strengths, all_findings, meta.overall, meta.summary, tracker=tracker,
        )
        meta.overall = calibrated["score"]
        meta.verdict = _verdict_from_score(meta.overall)

        # Update the "overall" dimension score to match calibrated value
        dimension_scores["overall"] = DimensionScore(score=meta.overall, label="Overall")

        logger.info("[review:%s] meta-reviewer done: verdict=%s overall=%.1f/5 (meta=%.1f, calibrated=%.1f) in %dms",
                     review_id, meta.verdict, meta.overall, meta_raw_overall, calibrated["score"], meta_elapsed)
        print(f"[pipeline] Meta: {meta_raw_overall:.1f}/5 → Calibrated: {meta.overall}/5 → Verdict: {VERDICT_LABELS.get(meta.verdict, meta.verdict)}")

        await publish_event({
            "type": "meta_done", "stage": "meta_review", "pct": 90,
            "verdict": meta.verdict,
            "overall": meta.overall,
            "duration_ms": meta_elapsed,
            "message": f"Meta-review complete: {meta.verdict} (overall {meta.overall:.1f}/10)",
        })

        # ── Stage 6: assign sequential IDs, sort by severity (90 → 100%) ───
        await publish_event({
            "type": "pipeline", "stage": "section_synth", "pct": 95,
            "message": "Sorting and assigning finding IDs…",
        })
        final_findings = _assign_ids_and_sort(all_findings)
        await _save_result(review_id, final_findings, all_strengths, dimension_scores, meta, benchmarks)

        pipeline_elapsed = int((time.monotonic() - pipeline_t0) * 1000)
        logger.info("[review:%s] pipeline completed: %d findings, verdict=%s in %.1fs",
                     review_id, len(final_findings), meta.verdict, pipeline_elapsed / 1000)
        rlog.log_pipeline_complete(len(final_findings), meta.verdict, meta.overall, pipeline_elapsed / 1000)
        rlog.log_token_summary(tracker)

        await _build_chat_index(review_id, latex, final_findings, all_strengths, benchmarks, meta, venue, topic)

        # ── Save to cache ────────────────────────────────────────────────
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_data = {
                "created_at": datetime.utcnow().isoformat(),
                "topic": topic,
                "venue": venue,
                "mode": mode,
                "benchmarks": [b.model_dump() for b in benchmarks],
                "findings": [f.model_dump() for f in final_findings],
                "strengths": [s.model_dump() for s in all_strengths],
                "scores": {k: v.model_dump() for k, v in dimension_scores.items()},
                "meta": meta.model_dump(),
            }
            cache_path.write_text(json.dumps(cache_data, indent=2), encoding="utf-8")
            print(f"[pipeline] Cache saved: {cache_path.name}")
            rlog._write(f"\n[{rlog._ts()}] CACHE SAVED — {cache_path.name}")
        except Exception as cache_err:
            logger.warning("[review:%s] Failed to save cache: %s", review_id, cache_err)

        # ── Token usage summary ────────────────────────────────────────────
        tracker.print_summary()

        await publish_event({
            "type": "done", "stage": "done", "pct": 100,
            "message": f"Review complete — {len(final_findings)} findings, verdict: {meta.verdict}",
        })

    except asyncio.CancelledError:
        logger.info("[review:%s] pipeline cancelled by user", review_id)
        async with AsyncSessionLocal() as db:
            review = await db.get(Review, review_id)
            if review and review.status in ("pending", "running"):
                review.status = "cancelled"
                await db.commit()
        await redis.publish(
            f"review:{review_id}",
            json.dumps({"type": "error", "stage": "cancelled", "pct": 0, "message": "Review cancelled"}),
        )

    except Exception as exc:
        logger.exception("[review:%s] pipeline failed: %s", review_id, exc)
        rlog.log_pipeline_error(exc)
        async with AsyncSessionLocal() as db:
            review = await db.get(Review, review_id)
            if review:
                review.status = "error"
                review.error_message = str(exc)
                await db.commit()
        await redis.publish(
            f"review:{review_id}",
            json.dumps({"type": "error", "stage": "error", "pct": 0, "message": str(exc)}),
        )
    finally:
        # Always record token usage — even on cancel/error
        tracker.print_summary()
        from app.services.usage_tracker import record_usage
        for call in tracker.calls:
            try:
                await record_usage(
                    user_id, project_id, "review", call.get("source", "review_agent"),
                    call.get("model", ""), call.get("prompt_tokens", 0), call.get("completion_tokens", 0),
                )
            except Exception:
                pass  # don't let usage recording failure break cleanup

        rlog.close()
        await redis.aclose()


async def _save_result(review_id, findings, strengths, scores, meta, benchmarks) -> None:
    async with AsyncSessionLocal() as db:
        review = await db.get(Review, review_id)
        if review:
            review.status = "done"
            review.progress_pct = 100
            review.completed_at = datetime.utcnow()
            review.findings_json = json.dumps([f.model_dump() for f in findings])
            review.strengths_json = json.dumps([s.model_dump() for s in strengths])
            review.scores_json = json.dumps({k: v.model_dump() for k, v in scores.items()})
            review.meta_json = json.dumps(meta.model_dump())
            review.benchmarks_json = json.dumps([b.model_dump() for b in benchmarks])
            await db.commit()


async def _build_chat_index(review_id, latex, findings, strengths, benchmarks, meta, venue, topic) -> None:
    """What the review chat searches. The review stands without it."""
    try:
        from app.review.knowledge_base import build_knowledge_base
        kb = await build_knowledge_base(
            latex=latex,
            findings_json=json.dumps([f.model_dump() for f in findings]),
            strengths_json=json.dumps([s.model_dump() for s in strengths]),
            benchmarks_json=json.dumps([b.model_dump() for b in benchmarks]),
            meta_json=json.dumps(meta.model_dump()),
            venue=venue,
            topic=topic,
        )
        async with AsyncSessionLocal() as db:
            review = await db.get(Review, review_id)
            if review:
                review.knowledge_base_json = json.dumps(kb)
                await db.commit()
        print(f"[pipeline] Knowledge base built: {kb.get('chunk_count', 0)} chunks")
    except Exception as kb_err:
        logger.warning("[review:%s] Knowledge base build failed: %s", review_id, kb_err)


# ── Helpers ─────────────────────────────────────────────────────────────────

_SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "nit": 3}

VERDICT_LABELS = {
    "strong_accept": "Strong Accept",
    "accept": "Accept",
    "minor_revision": "Minor Revision",
    "borderline": "Borderline",
    "major_revision": "Major Revision",
    "weak_reject": "Weak Reject",
    "strong_reject": "Strong Reject",
}


def _verdict_from_score(score: float) -> str:
    """Derive verdict from computed score — prevents LLM hallucination of verdict."""
    if score >= 4.2:
        return "strong_accept"
    if score >= 3.8:
        return "accept"
    if score >= 3.2:
        return "minor_revision"
    if score >= 2.5:
        return "borderline"
    if score >= 1.8:
        return "major_revision"
    if score >= 1.3:
        return "weak_reject"
    return "strong_reject"


def _assign_ids_and_sort(findings: list[AtomicFinding]) -> list[AtomicFinding]:
    """Sort by severity then re-assign sequential F1, F2, ... IDs."""
    sorted_f = sorted(findings, key=lambda f: _SEVERITY_ORDER.get(f.severity, 4))
    result = []
    for i, f in enumerate(sorted_f, start=1):
        result.append(f.model_copy(update={"id": f"F{i}"}))
    return result


def _score_agent_simple(strengths: list[AtomicStrength], findings: list[AtomicFinding]) -> float:
    """Simple per-agent score (before dedup) — used for live display only."""
    strength_weights = {"groundbreaking": 1.5, "major": 1.0, "minor": 0.4}
    weakness_weights = {"critical": 1.5, "major": 0.8, "minor": 0.2, "nit": 0.05}
    s_bonus = sum(strength_weights.get(s.significance, 0.4) for s in strengths)
    w_penalty = sum(weakness_weights.get(f.severity, 0.3) for f in findings)
    return max(1.0, min(4.5, 2.5 + s_bonus - w_penalty))


def _score_deduplicated(strengths: list[AtomicStrength], findings: list[AtomicFinding]) -> float:
    """Fixability-aware scoring out of 4.5, with severity ceiling. Uses deduplicated findings."""
    strength_weights = {"groundbreaking": 1.5, "major": 1.0, "minor": 0.4}
    weakness_weights = {
        ("critical", "easy"): 0.6,   ("critical", "moderate"): 0.9,   ("critical", "hard"): 1.3,
        ("major", "easy"): 0.3,      ("major", "moderate"): 0.5,      ("major", "hard"): 0.7,
        ("minor", "easy"): 0.05,     ("minor", "moderate"): 0.1,      ("minor", "hard"): 0.15,
        ("nit", "easy"): 0.01,       ("nit", "moderate"): 0.02,       ("nit", "hard"): 0.03,
    }

    # Cap strength bonus to prevent many strengths from inflating score
    s_bonus = min(2.0, sum(strength_weights.get(s.significance, 0.4) for s in strengths))
    w_penalty = sum(
        weakness_weights.get((f.severity, f.fixability), 0.5)
        for f in findings
    )

    # Base at 3.0 (assume paper is decent), max 4.5 (no paper is perfect)
    score = round(max(1.0, min(4.5, 3.0 + s_bonus - w_penalty)), 1)

    # Severity ceiling — major/critical weaknesses cap the max achievable score
    n_critical = sum(1 for f in findings if f.severity == "critical")
    n_major = sum(1 for f in findings if f.severity == "major")

    if n_critical >= 2:
        score = min(score, 2.0)    # Major Revision
    elif n_critical == 1:
        score = min(score, 2.5)    # Borderline
    elif n_major >= 3:
        score = min(score, 2.8)    # Borderline
    elif n_major >= 2:
        score = min(score, 3.2)    # Minor Revision
    elif n_major == 1:
        score = min(score, 3.8)    # Accept (not Strong Accept)

    print(f"[scoring] Strengths bonus: +{s_bonus:.1f} | Weakness penalty: -{w_penalty:.1f} | "
          f"Critical: {n_critical} | Major: {n_major} | Score: {score}/5")
    return score


def _compute_overall_score(
    all_strengths: list[AtomicStrength],
    all_findings: list[AtomicFinding],
) -> dict[str, DimensionScore]:
    """Compute a single overall score from deduplicated strengths/weaknesses."""
    overall = _score_deduplicated(all_strengths, all_findings)
    return {
        "overall": DimensionScore(score=overall, label="Overall"),
    }
