"""Context retriever for review chatbot.

Hybrid search: embedding cosine similarity + BM25 keyword matching.
Category-diverse selection: top-3 paragraphs + top-2 findings + top-2 benchmarks.
"""
from __future__ import annotations

import base64
import json
import logging
import pickle
import re

import numpy as np
from openai import AsyncOpenAI

from app.config import settings
from app.services.executors import run_cpu

logger = logging.getLogger("review.context_retriever")

# Weights for hybrid scoring
COSINE_WEIGHT = 0.6
BM25_WEIGHT = 0.4

# How many chunks to retrieve per category
TOP_PARAGRAPHS = 3
TOP_FINDINGS = 2
TOP_BENCHMARKS = 2


def _compute_hybrid_scores(
    n: int,
    query_vector: list[float] | None,
    vectors: list,
    bm25_b64: str | None,
    search_query: str,
) -> np.ndarray:
    """Pure-CPU hybrid scoring (cosine + BM25). Kept sync (no async/DB) so it can
    be offloaded via asyncio.to_thread — NumPy ops + BM25 unpickle/score block the
    event loop otherwise."""
    # Cosine similarity
    if query_vector and vectors and len(vectors) == n:
        vectors_np = np.array(vectors, dtype=np.float32)
        query_np = np.array(query_vector, dtype=np.float32)
        norms = np.linalg.norm(vectors_np, axis=1, keepdims=True)
        norms[norms == 0] = 1
        vectors_norm = vectors_np / norms
        query_norm = query_np / (np.linalg.norm(query_np) + 1e-9)
        cosine_scores = vectors_norm @ query_norm
    else:
        cosine_scores = np.zeros(n)

    # BM25 keyword scores
    if bm25_b64:
        try:
            bm25 = pickle.loads(base64.b64decode(bm25_b64))
            tokenized_query = search_query.lower().split()
            bm25_scores = np.array(bm25.get_scores(tokenized_query), dtype=np.float32)
            bm25_max = bm25_scores.max()
            if bm25_max > 0:
                bm25_scores = bm25_scores / bm25_max  # normalize to 0-1
        except Exception as e:
            logger.warning("BM25 scoring failed: %s", e)
            bm25_scores = np.zeros(n)
    else:
        bm25_scores = np.zeros(n)

    return COSINE_WEIGHT * cosine_scores + BM25_WEIGHT * bm25_scores


async def retrieve_context(
    query: str,
    knowledge_base: dict,
    review_data: dict | None = None,
) -> list[dict]:
    """Retrieve the most relevant chunks for a chat query.

    Args:
        query: user's question text (or F1.body for @mentions)
        knowledge_base: the stored knowledge base dict from reviews table
        review_data: parsed review JSON (findings, benchmarks) for @mention direct lookup

    Returns:
        List of chunk dicts with full text, sorted by relevance.
    """
    chunks = knowledge_base.get("chunks", [])
    vectors = knowledge_base.get("vectors", [])
    bm25_b64 = knowledge_base.get("bm25_index")

    if not chunks:
        return []

    # ── Step 1: Check for explicit @mentions ─────────────────────────────────
    mention_chunks, mention_query = _resolve_mentions(query, review_data or {})

    # Use mention content as search query if @mentions found
    search_query = mention_query if mention_query else query

    # ── Step 2: Embed query ──────────────────────────────────────────────────
    try:
        query_vector = await _embed_query(search_query)
    except Exception as e:
        logger.error("Failed to embed query: %s — falling back to BM25 only", e)
        query_vector = None

    # ── Step 3: Compute hybrid scores ────────────────────────────────────────
    # NumPy cosine + BM25 unpickle/score are CPU-bound; run them off the event
    # loop so a chat query can't freeze the server for other users.
    n = len(chunks)
    final_scores = await run_cpu(
        _compute_hybrid_scores, n, query_vector, vectors, bm25_b64, search_query
    )

    # ── Step 4: Category-diverse top-K selection ─────────────────────────────
    selected = _select_diverse(chunks, final_scores, review_data)

    # ── Step 5: Add @mention direct lookups (if any) ─────────────────────────
    selected_ids = {c["id"] for c in selected}
    for mc in mention_chunks:
        if mc["id"] not in selected_ids:
            selected.insert(0, mc)

    logger.info(
        "Retrieved %d chunks for query: '%s' (mentions=%d, search=%d)",
        len(selected), query[:80], len(mention_chunks), len(selected) - len(mention_chunks),
    )

    return selected


def _select_diverse(chunks: list[dict], scores: np.ndarray, review_data: dict | None) -> list[dict]:
    """Select top chunks with category diversity."""
    # Group indices by type
    para_indices = []
    finding_indices = []
    benchmark_indices = []
    other_indices = []

    for i, chunk in enumerate(chunks):
        ctype = chunk.get("type", "")
        if ctype == "paper_paragraph":
            para_indices.append(i)
        elif ctype == "finding":
            finding_indices.append(i)
        elif ctype == "benchmark":
            benchmark_indices.append(i)
        else:
            other_indices.append(i)

    selected = []

    # Top paragraphs
    if para_indices:
        para_scores = [(i, scores[i]) for i in para_indices]
        para_scores.sort(key=lambda x: x[1], reverse=True)
        for i, _ in para_scores[:TOP_PARAGRAPHS]:
            selected.append(chunks[i])

    # Top findings
    if finding_indices:
        finding_scores = [(i, scores[i]) for i in finding_indices]
        finding_scores.sort(key=lambda x: x[1], reverse=True)
        for i, _ in finding_scores[:TOP_FINDINGS]:
            c = chunks[i]
            selected.append(c)
            # Chain resolution: include relatedBenchmarks
            if review_data:
                _add_chain_benchmarks(c, selected, chunks, review_data)

    # Top benchmarks
    if benchmark_indices:
        bench_scores = [(i, scores[i]) for i in benchmark_indices]
        bench_scores.sort(key=lambda x: x[1], reverse=True)
        selected_ids = {c["id"] for c in selected}
        count = 0
        for i, _ in bench_scores:
            if chunks[i]["id"] not in selected_ids and count < TOP_BENCHMARKS:
                selected.append(chunks[i])
                count += 1

    # Top meta/other (1 max)
    if other_indices:
        other_scores = [(i, scores[i]) for i in other_indices]
        other_scores.sort(key=lambda x: x[1], reverse=True)
        if other_scores and other_scores[0][1] > 0.3:
            selected.append(chunks[other_scores[0][0]])

    return selected


def _add_chain_benchmarks(
    finding_chunk: dict,
    selected: list[dict],
    all_chunks: list[dict],
    review_data: dict,
) -> None:
    """Add relatedBenchmarks for a finding (chain resolution)."""
    related_ids = finding_chunk.get("related_benchmarks", [])
    if not related_ids:
        return

    selected_ids = {c["id"] for c in selected}
    for bid in related_ids[:2]:  # max 2 chain benchmarks
        bench_id = f"benchmark:{bid}"
        if bench_id not in selected_ids:
            for chunk in all_chunks:
                if chunk["id"] == bench_id:
                    selected.append(chunk)
                    break


def _resolve_mentions(query: str, review_data: dict) -> tuple[list[dict], str]:
    """Resolve @F1, @B3, @S2 mentions into direct lookup chunks.

    Returns:
        (mention_chunks, search_query)
        - mention_chunks: directly looked up chunks for @mentions
        - search_query: the finding body text to use as search query (for paragraph retrieval)
    """
    mention_pattern = re.compile(r"@(F\d+|B\d+|PL\d+|PG\d+|PM\d+|NL\d+|S\d+)", re.IGNORECASE)
    matches = mention_pattern.findall(query)

    if not matches:
        return [], ""

    mention_chunks = []
    search_texts = []

    findings = review_data.get("findings", [])
    benchmarks = review_data.get("benchmarks", [])
    strengths = review_data.get("strengths", [])

    for mention_id in matches:
        mid = mention_id.upper()

        # Finding mention (@F1)
        if mid.startswith("F"):
            for f in findings:
                if f.get("id", "").upper() == mid:
                    text = f"{f.get('title', '')}. {f.get('body', '')} Fix: {f.get('fix', '')}"
                    mention_chunks.append({
                        "id": f"finding:{mid}",
                        "type": "finding",
                        "section": f.get("section", ""),
                        "severity": f.get("severity", ""),
                        "fixability": f.get("fixability", ""),
                        "text": text,
                        "related_benchmarks": f.get("relatedBenchmarks", []),
                    })
                    search_texts.append(f.get("body", ""))
                    break

        # Benchmark mention (@B3, @PL1, etc.)
        elif mid.startswith(("B", "PL", "PG", "PM", "NL")):
            for b in benchmarks:
                if b.get("id", "").upper() == mid:
                    abstract = b.get("abstract", "")
                    text = f"{b.get('title', '')} ({b.get('authors', '')}, {b.get('venue', '')} {b.get('year', '')})"
                    if abstract:
                        text += f". {abstract[:300]}"
                    mention_chunks.append({
                        "id": f"benchmark:{mid}",
                        "type": "benchmark",
                        "text": text,
                        "link": b.get("link", ""),
                    })
                    break

        # Strength mention (@S1)
        elif mid.startswith("S"):
            idx = int(mid[1:]) - 1
            if 0 <= idx < len(strengths):
                s = strengths[idx]
                text = f"{s.get('title', '')}. {s.get('body', '')}"
                mention_chunks.append({
                    "id": f"strength:{mid}",
                    "type": "strength",
                    "text": text,
                })

    # Use finding body as search query for paragraph retrieval
    search_query = " ".join(search_texts) if search_texts else ""
    return mention_chunks, search_query


async def _embed_query(text: str) -> list[float]:
    """Embed a single query text."""
    client = AsyncOpenAI(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
    )
    response = await client.embeddings.create(
        model="openai/text-embedding-3-small",
        input=[text[:8000]],  # cap at ~2K tokens
    )
    return response.data[0].embedding
