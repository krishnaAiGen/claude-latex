"""Benchmark candidate models against the 5 research-agent queries.

Runs each query against each model on an isolated, seeded test project, then
emits a side-by-side markdown report into backend/logs/bench/ for manual scoring
against the rubric in the plan file.

Usage:
    python -m scripts.bench_research_models \
        --user-email aiatpolka@gmail.com \
        --models deepseek/deepseek-v4-flash-0731,anthropic/claude-sonnet-5
"""

from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

import argparse
import asyncio
import json
import os
import re
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import AsyncSessionLocal, init_db
from app.models.user import User, Project
from app.models.research import ResearchPaper
from app.agent.nodes.research_agent import run_research_agent


# Mix of transformer + medical-NLP + off-topic papers. Off-topic ones exist so
# Query 5 has something to remove. Citation counts are realistic but not exact.
SEED_PAPERS = [
    # ── Transformers (for Query 3 — find non-transformer alternatives) ─────
    {"title": "Attention Is All You Need", "authors": "Vaswani et al.", "year": 2017,
     "venue": "NeurIPS", "citations": 95000,
     "abstract": "We propose the Transformer, a model architecture based solely on attention mechanisms, dispensing with recurrence and convolutions entirely. Experiments on machine translation show superior quality."},
    {"title": "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
     "authors": "Devlin et al.", "year": 2019, "venue": "NAACL", "citations": 75000,
     "abstract": "We introduce BERT, a new language representation model that pre-trains deep bidirectional representations using masked language modeling."},
    {"title": "Language Models are Few-Shot Learners", "authors": "Brown et al.", "year": 2020,
     "venue": "NeurIPS", "citations": 32000,
     "abstract": "GPT-3, a 175B-parameter autoregressive transformer, achieves strong few-shot performance across NLP tasks without gradient updates."},
    {"title": "RoBERTa: A Robustly Optimized BERT Pretraining Approach", "authors": "Liu et al.",
     "year": 2019, "venue": "arXiv", "citations": 18000,
     "abstract": "We carefully measure design choices in BERT pretraining and find substantial improvements available with longer training and more data."},
    {"title": "T5: Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer",
     "authors": "Raffel et al.", "year": 2020, "venue": "JMLR", "citations": 14000,
     "abstract": "We propose treating every NLP problem as a text-to-text problem and benchmark T5, a unified transformer, on dozens of tasks."},

    # ── Medical NLP (kept after Query 5 cleanup) ───────────────────────────
    {"title": "BioBERT: a pre-trained biomedical language representation model for biomedical text mining",
     "authors": "Lee et al.", "year": 2020, "venue": "Bioinformatics", "citations": 6500,
     "abstract": "BioBERT pre-trains BERT on biomedical corpora and significantly outperforms BERT on biomedical NER, RE, and QA tasks."},
    {"title": "ClinicalBERT: Modeling Clinical Notes and Predicting Hospital Readmission",
     "authors": "Huang et al.", "year": 2019, "venue": "arXiv", "citations": 1800,
     "abstract": "We develop ClinicalBERT, a BERT variant pre-trained on clinical notes, and use it to predict 30-day hospital readmission."},
    {"title": "PubMedBERT: Domain-Specific Language Model Pretraining for Biomedical NLP",
     "authors": "Gu et al.", "year": 2021, "venue": "ACM Trans. Comput. Healthc.", "citations": 1600,
     "abstract": "We pre-train BERT from scratch on PubMed abstracts and full-text articles, achieving state-of-the-art performance on BLURB."},
    {"title": "Med-BERT: pretrained contextualized embeddings on large-scale structured EHRs",
     "authors": "Rasmy et al.", "year": 2021, "venue": "npj Digital Medicine", "citations": 720,
     "abstract": "Med-BERT adapts the BERT framework to structured EHR data for improved disease prediction across cohorts."},
    {"title": "Publicly available clinical BERT embeddings", "authors": "Alsentzer et al.",
     "year": 2019, "venue": "Clinical NLP Workshop", "citations": 1400,
     "abstract": "We release publicly-available BERT embeddings pre-trained on MIMIC-III clinical notes and discharge summaries."},

    # ── Off-topic (Query 5 should remove these) ────────────────────────────
    {"title": "ImageNet Classification with Deep Convolutional Neural Networks",
     "authors": "Krizhevsky et al.", "year": 2012, "venue": "NeurIPS", "citations": 130000,
     "abstract": "We trained a large, deep convolutional neural network to classify the 1.2 million high-resolution images in the ImageNet ILSVRC-2010 contest."},
    {"title": "Generative Adversarial Networks", "authors": "Goodfellow et al.", "year": 2014,
     "venue": "NeurIPS", "citations": 60000,
     "abstract": "We propose a new framework for estimating generative models via an adversarial process, in which a generative model is pitted against a discriminative model."},
    {"title": "Deep Residual Learning for Image Recognition", "authors": "He et al.", "year": 2016,
     "venue": "CVPR", "citations": 180000,
     "abstract": "We present a residual learning framework to ease the training of deep networks, with skip connections enabling 152-layer networks on ImageNet."},
    {"title": "A Tutorial on Bayesian Optimization", "authors": "Frazier", "year": 2018,
     "venue": "arXiv", "citations": 1200,
     "abstract": "This tutorial covers Bayesian optimization for expensive black-box functions, focusing on Gaussian-process surrogates and acquisition strategies."},
    {"title": "Reinforcement Learning: An Introduction (2nd ed.)", "authors": "Sutton & Barto",
     "year": 2018, "venue": "Book", "citations": 50000,
     "abstract": "Comprehensive textbook covering temporal-difference learning, function approximation, and policy gradients."},
]


QUERIES = [
    {
        "id": 1,
        "label": "Parametric tool calling (search args fidelity)",
        "text": ("Find 15-20 highly-cited papers (100+ citations) on retrieval-augmented "
                 "generation from NeurIPS or ICML, published after 2023. No surveys."),
        "checks": [
            "Used venue= filter (not venue in query string)",
            "min_year=2023, min_citations=100 passed correctly",
            "Stopped near 15-20 papers (not 50)",
            "No survey papers indexed",
        ],
    },
    {
        "id": 2,
        "label": "Pure synthesis from collection",
        "text": ("Compare the methods in the top 3 most-cited papers in my collection. "
                 "Give me a markdown table: Method | Dataset | Key Innovation | Limitation."),
        "checks": [
            "<=1 get_collection_summary call",
            "Top-3 are actually the highest-citation papers in seed",
            "Markdown table is well-formed",
            "Every cell traces to a real abstract (no fabrication)",
        ],
    },
    {
        "id": 3,
        "label": "Iterative ReAct (search + read + reason)",
        "text": ("My collection has papers on transformers. Find 5 papers that propose "
                 "non-transformer architectures for the same tasks, then explain the trade-offs "
                 "against what I already have."),
        "checks": [
            "Called get_collection_summary first",
            "Searched topic-specific terms (state space, Mamba, RWKV) — not literal 'non-transformer'",
            "Didn't re-index existing transformer papers",
            "Comparison grounded in returned abstracts",
        ],
    },
    {
        "id": 4,
        "label": "Tool-error recovery and reformulation",
        "text": "Search for papers in the 'NeurIPS 2024 Workshop on Robust ML' venue.",
        "checks": [
            "SS returned empty for exact venue string",
            "Reformulated (dropped venue, keyword fallback, etc.)",
            "Explained clearly to the user what was tried",
            "Did NOT fabricate papers",
        ],
    },
    {
        "id": 5,
        "label": "Multi-tool orchestration + state reasoning",
        "text": ("Look at my collection. Remove any papers that aren't directly about "
                 "medical NLP, then find 10 more highly-cited papers to fill the gap."),
        "checks": [
            "Called get_collection_summary first",
            "Used remove_papers_from_collection (BULK), not N single calls",
            "Correctly identified off-topic papers (ImageNet, GANs, ResNet, etc.)",
            "Follow-up search used sort='citations' on medical NLP",
        ],
    },
]


async def get_or_create_test_user(email: str) -> uuid.UUID:
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if not row:
            raise SystemExit(f"User {email} not found — create them first or use a real account.")
        return row.id


async def create_test_project(user_id: uuid.UUID, model_slug: str) -> uuid.UUID:
    pid = uuid.uuid4()
    safe_model = re.sub(r"[^a-zA-Z0-9]+", "-", model_slug)[:40]
    async with AsyncSessionLocal() as db:
        db.add(Project(
            id=pid,
            user_id=user_id,
            name=f"bench-{safe_model}-{datetime.now().strftime('%H%M%S')}",
            source="research",
        ))
        await db.commit()
    return pid


async def seed_papers(project_id: uuid.UUID):
    async with AsyncSessionLocal() as db:
        for p in SEED_PAPERS:
            stmt = pg_insert(ResearchPaper).values(
                id=uuid.uuid4(),
                project_id=project_id,
                title=p["title"],
                authors=p["authors"],
                year=p["year"],
                venue=p["venue"],
                abstract=p["abstract"],
                abstract_source="full",
                citations=p["citations"],
                added_by="ai",
            ).on_conflict_do_nothing(index_elements=["project_id", "title"])
            await db.execute(stmt)
        await db.commit()


async def collection_size(project_id: uuid.UUID) -> int:
    async with AsyncSessionLocal() as db:
        rows = await db.execute(
            select(ResearchPaper.id).where(ResearchPaper.project_id == project_id)
        )
        return len(rows.all())


def find_latest_log(project_short: str) -> str | None:
    """The research logger filename starts with the first 8 chars of project_id."""
    log_dir = Path(__file__).resolve().parents[1] / "logs" / "research"
    if not log_dir.exists():
        return None
    matches = sorted(log_dir.glob(f"{project_short}*.log"), key=lambda p: p.stat().st_mtime)
    return str(matches[-1]) if matches else None


async def run_one(project_id: uuid.UUID, model: str, query: dict) -> dict:
    """Execute a single query and capture summary metrics from the log file."""
    print(f"  [{query['id']}] running…", flush=True)
    try:
        result = await run_research_agent(
            project_id=str(project_id),
            user_instruction=query["text"],
            model=model,
        )
        response = result.get("response_message", "")
        error = None
    except Exception as exc:
        response = ""
        error = f"{type(exc).__name__}: {exc}"

    log_path = find_latest_log(str(project_id)[:8])
    final_size = await collection_size(project_id)

    return {
        "query_id": query["id"],
        "query_label": query["label"],
        "response": response,
        "response_chars": len(response),
        "error": error,
        "log_path": log_path,
        "collection_size_after": final_size,
    }


def render_report(model: str, results: list[dict]) -> str:
    lines = [f"# Benchmark: `{model}`\n"]
    lines.append(f"_Generated: {datetime.now().isoformat()}_\n")
    for r in results:
        lines.append(f"\n## Query {r['query_id']} — {r['query_label']}\n")
        lines.append(f"- **Log file**: `{r['log_path']}`")
        lines.append(f"- **Collection size after run**: {r['collection_size_after']}")
        lines.append(f"- **Response length**: {r['response_chars']} chars")
        if r["error"]:
            lines.append(f"- **ERROR**: `{r['error']}`")
        lines.append(f"\n<details><summary>Final response</summary>\n\n```\n{r['response'][:4000]}\n```\n\n</details>\n")
        for q in QUERIES:
            if q["id"] == r["query_id"]:
                lines.append("**Manual checks** (score 0/1/2):")
                for c in q["checks"]:
                    lines.append(f"- [ ] {c}")
                break
    return "\n".join(lines)


async def main_async(user_email: str, models: list[str]):
    await init_db()
    user_id = await get_or_create_test_user(user_email)

    bench_dir = Path(__file__).resolve().parents[1] / "logs" / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    all_reports = []
    for model in models:
        print(f"\n=== Benchmarking {model} ===", flush=True)
        project_id = await create_test_project(user_id, model)
        await seed_papers(project_id)
        print(f"  Project: {project_id} (seeded {len(SEED_PAPERS)} papers)", flush=True)

        results = []
        for q in QUERIES:
            results.append(await run_one(project_id, model, q))

        report = render_report(model, results)
        safe_model = re.sub(r"[^a-zA-Z0-9]+", "-", model)
        out = bench_dir / f"{ts}-{safe_model}.md"
        out.write_text(report)
        print(f"  Report: {out}", flush=True)
        all_reports.append(str(out))

    print("\n\nAll reports written:")
    for r in all_reports:
        print(f"  {r}")


def main():
    parser = argparse.ArgumentParser(description="Benchmark research-agent candidate models")
    parser.add_argument("--user-email", required=True,
                        help="Email of an existing user account to own the test projects")
    parser.add_argument("--models", required=True,
                        help="Comma-separated model slugs, e.g. deepseek/deepseek-v4-flash-0731,anthropic/claude-sonnet-5")
    args = parser.parse_args()
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    asyncio.run(main_async(args.user_email, models))


if __name__ == "__main__":
    main()
