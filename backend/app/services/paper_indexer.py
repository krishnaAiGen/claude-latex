"""Lazy PDF section indexer for "Ask with AI" feature.

Extracts named sections from a PDF, embeds each section with text-embedding-3-small,
and stores the result as JSON in research_papers.sections_json.

Reuses section detection and embedding logic from app.review.knowledge_base.
Uses hybrid retrieval (cosine similarity + BM25) like the review system.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import pickle

import fitz  # PyMuPDF
import numpy as np
from openai import AsyncOpenAI
from rank_bm25 import BM25Okapi
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.research import ResearchPaper
from app.review.knowledge_base import _detect_sections_pdf, _unwrap_pdf_lines
from app.services.executors import run_cpu

logger = logging.getLogger("paper_indexer")
logger.setLevel(logging.INFO)


async def _embed_texts(texts: list[str]) -> list[list[float]]:
    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    all_embeddings: list[list[float]] = []
    for i in range(0, len(texts), 100):
        batch = texts[i : i + 100]
        response = await client.embeddings.create(model="openai/text-embedding-3-small", input=batch)
        all_embeddings.extend([e.embedding for e in response.data])
    return all_embeddings


def _extract_sections(pdf_bytes: bytes) -> list[dict]:
    """Extract named sections from PDF bytes with approximate page ranges."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    num_pages = len(doc)

    page_texts = [page.get_text() for page in doc]
    full_text = "\n".join(page_texts)

    unwrapped = _unwrap_pdf_lines(full_text)
    lines = unwrapped.split("\n")
    total_lines = max(len(lines), 1)

    raw_sections = _detect_sections_pdf(unwrapped)

    logger.info(
        "[CHUNKING] pdf pages=%d total_lines=%d raw_sections=%d full_chars=%d",
        num_pages, total_lines, len(raw_sections), len(full_text),
    )

    def line_to_page(line_num: int) -> int:
        return max(1, min(num_pages, int(line_num / total_lines * num_pages) + 1))

    if not raw_sections:
        logger.warning(
            "[CHUNKING] no sections detected — using whole paper as one chunk (chars=%d)",
            len(full_text),
        )
        return [{"name": "paper", "text": full_text, "page_start": 1, "page_end": num_pages}]

    # Assign end lines
    for i, sec in enumerate(raw_sections):
        sec["end_line"] = raw_sections[i + 1]["start_line"] - 1 if i + 1 < len(raw_sections) else total_lines - 1

    sections = []
    for sec in raw_sections:
        sec_lines = lines[sec["start_line"] + 1 : sec["end_line"] + 1]
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text or len(sec_text.split()) < 8:
            logger.info(
                "[CHUNKING]   skip '%s' — too short (words=%d)",
                sec["title"], len(sec_text.split()),
            )
            continue
        page_start = line_to_page(sec["start_line"])
        page_end = line_to_page(sec["end_line"])
        logger.info(
            "[CHUNKING]   section name='%s' pages=%d-%d words=%d chars=%d",
            sec["title"].lower(), page_start, page_end, len(sec_text.split()), len(sec_text),
        )
        sections.append({
            "name": sec["title"].lower(),
            "text": sec_text,
            "page_start": page_start,
            "page_end": page_end,
        })

    total_chars = sum(len(s["text"]) for s in sections)
    logger.info("[CHUNKING] DONE sections=%d total_chars=%d", len(sections), total_chars)
    return sections


def _build_bm25_b64(texts: list[str]) -> str:
    """Pure-CPU: build + pickle + base64 a BM25 index. Sync (no async/DB) so it can
    be offloaded via asyncio.to_thread."""
    bm25 = BM25Okapi([t.lower().split() for t in texts])
    return base64.b64encode(pickle.dumps(bm25)).decode("ascii")


async def get_or_build_sections(paper: ResearchPaper, pdf_bytes: bytes, db: AsyncSession) -> dict:
    """Return sections payload for a paper, building and persisting lazily on first call."""
    if paper.sections_json:
        return json.loads(paper.sections_json)

    logger.info("Indexing paper %s — extracting sections and embedding", paper.id)
    # PyMuPDF parsing is CPU-bound — run it off the event loop.
    sections = await asyncio.to_thread(_extract_sections, pdf_bytes)

    if sections:
        embeddings = await _embed_texts([s["text"] for s in sections])
        for sec, emb in zip(sections, embeddings):
            sec["vector"] = emb

    # Build BM25 index over section texts (same pattern as review knowledge_base).
    # Construction + pickle is CPU-bound — run it off the event loop.
    texts = [s["text"] for s in sections]
    bm25_b64 = await run_cpu(_build_bm25_b64, texts) if texts else None

    payload = {"sections": sections, "bm25_index": bm25_b64, "chunk_count": len(sections)}
    paper.sections_json = json.dumps(payload)
    await db.commit()

    logger.info("Indexed %d sections for paper %s", len(sections), paper.id)
    return payload


def retrieve_sections(payload: dict, question_vector: list[float], query_text: str, page: int | None) -> list[dict]:
    """Build context using abstract anchoring + hybrid retrieval (cosine + BM25).

    Always includes:
    - The abstract (if found)
    - The section containing the selected page (if page provided)

    Then fills remaining budget with top-3 hybrid-scored sections so that
    keyword-specific matches (e.g. a symbol like β defined in a setup section)
    are found even when semantic similarity alone misses them.
    """
    sections = payload.get("sections", [])
    bm25_b64 = payload.get("bm25_index")

    logger.info(
        "[RETRIEVAL] query=%r page=%s candidates=%d",
        query_text[:200], page, len(sections),
    )

    if not sections:
        logger.warning("[RETRIEVAL] no sections in payload — returning empty")
        return []

    pinned: list[dict] = []
    pinned_names: set[str] = set()

    # Always include abstract
    for sec in sections:
        if "abstract" in sec["name"]:
            pinned.append(sec)
            pinned_names.add(sec["name"])
            logger.info(
                "[RETRIEVAL]   PIN-abstract '%s' (pages %d-%d, %d chars)",
                sec["name"], sec["page_start"], sec["page_end"], len(sec["text"]),
            )
            break

    # Include section covering the selected page
    if page is not None:
        for sec in sections:
            if sec["name"] not in pinned_names and sec["page_start"] <= page <= sec["page_end"]:
                pinned.append(sec)
                pinned_names.add(sec["name"])
                logger.info(
                    "[RETRIEVAL]   PIN-page=%d '%s' (pages %d-%d, %d chars)",
                    page, sec["name"], sec["page_start"], sec["page_end"], len(sec["text"]),
                )
                break

    # Hybrid retrieval over remaining sections
    remaining = [s for s in sections if s["name"] not in pinned_names]
    if not remaining:
        logger.info(
            "[RETRIEVAL] DONE final_sections=%s (only pinned)",
            [s["name"] for s in pinned],
        )
        return pinned

    n = len(remaining)

    # Cosine similarity
    if question_vector and any(s.get("vector") for s in remaining):
        q = np.array(question_vector, dtype=np.float32)
        q = q / (np.linalg.norm(q) + 1e-9)
        vecs = np.array([s.get("vector") or [0.0] * len(question_vector) for s in remaining], dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1
        cosine_scores = (vecs / norms) @ q
    else:
        cosine_scores = np.zeros(n)
        logger.warning("[RETRIEVAL] cosine disabled — no question_vector or section vectors")

    # BM25 keyword scores
    if bm25_b64 and query_text:
        try:
            bm25 = pickle.loads(base64.b64decode(bm25_b64))
            # Score only the remaining (non-pinned) sections
            remaining_names = {s["name"] for s in remaining}
            all_sections = payload.get("sections", [])
            remaining_indices_in_all = [i for i, s in enumerate(all_sections) if s["name"] in remaining_names]
            all_scores = np.array(bm25.get_scores(query_text.lower().split()), dtype=np.float32)
            bm25_scores = all_scores[remaining_indices_in_all]
            bm25_max = bm25_scores.max()
            if bm25_max > 0:
                bm25_scores = bm25_scores / bm25_max
        except Exception as e:
            logger.warning("[RETRIEVAL] BM25 scoring failed: %s", e)
            bm25_scores = np.zeros(n)
    else:
        bm25_scores = np.zeros(n)

    # Hybrid combination — same weights as review system (0.6 cosine + 0.4 BM25)
    final_scores = 0.6 * cosine_scores + 0.4 * bm25_scores

    # Log every candidate, sorted descending by hybrid
    order = np.argsort(final_scores)[::-1]
    for rank, i in enumerate(order):
        marker = " ← PICK" if rank < 3 else ""
        logger.info(
            "[RETRIEVAL]   rank=%d '%s' cosine=%.3f bm25=%.3f hybrid=%.3f%s",
            rank + 1, remaining[i]["name"],
            float(cosine_scores[i]), float(bm25_scores[i]), float(final_scores[i]),
            marker,
        )

    top_indices = order[:3]
    for i in top_indices:
        pinned.append(remaining[i])

    logger.info(
        "[RETRIEVAL] DONE final_sections=%s",
        [(s["name"], len(s["text"])) for s in pinned],
    )
    return pinned
