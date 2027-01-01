"""Knowledge base builder for review chatbot.

Parses paper into paragraph-level chunks, collects review findings/strengths/benchmarks,
embeds everything with text-embedding-3-small, builds BM25 index.
Stored as JSONB on the reviews table.
"""
from __future__ import annotations

import base64
import json
import logging
import pickle
import re
from typing import Any

import numpy as np
from openai import AsyncOpenAI
from rank_bm25 import BM25Okapi

from app.config import settings
from app.services.executors import run_cpu

logger = logging.getLogger("review.knowledge_base")

# ── Known academic section names ──────────────────────────────────────────────

KNOWN_SECTIONS = {
    # Core structure
    "abstract", "introduction", "background",
    "related work", "literature review", "prior work", "state of the art",
    "preliminary", "preliminaries", "problem statement", "problem formulation",
    "motivation",
    # Methodology
    "method", "methods", "methodology", "approach", "proposed method",
    "proposed approach", "proposed framework", "proposed system",
    "system model", "system design", "framework", "model",
    "algorithm", "algorithms", "technique", "techniques",
    "theoretical framework", "formulation",
    # Implementation
    "implementation", "implementation details", "setup",
    "experimental setup", "experimental design", "experimental settings",
    "data", "dataset", "datasets", "data collection",
    "features", "feature engineering", "feature extraction",
    "preprocessing", "data preprocessing",
    # Results
    "experiment", "experiments", "experimental results",
    "result", "results", "results and discussion",
    "evaluation", "performance evaluation", "performance analysis",
    "analysis", "empirical analysis", "comparative analysis",
    "ablation", "ablation study", "ablation studies",
    "comparison", "baselines", "baseline comparison",
    # Discussion
    "discussion", "findings", "interpretation",
    "limitations", "threats to validity",
    "future work", "future directions",
    # Conclusion
    "conclusion", "conclusions", "concluding remarks",
    "summary", "summary and conclusion",
    # Supplementary
    "references", "bibliography",
    "acknowledgements", "acknowledgments", "acknowledgement",
    "appendix", "appendices", "supplementary material",
    "proof", "proofs", "derivation", "derivations",
    "notation", "definitions",
    # Domain-specific
    "training", "training procedure", "training details",
    "inference", "deployment",
    "architecture", "network architecture", "model architecture",
    "loss function", "objective function", "optimization",
    "hyperparameters", "hyperparameter tuning",
    "convergence", "convergence analysis",
    "privacy", "security", "threat model",
    "case study", "case studies", "use case",
    "user study", "clinical study",
    "ethical considerations", "broader impact",
}


# ── LaTeX section parser ──────────────────────────────────────────────────────

def _parse_latex_sections(latex: str) -> list[dict]:
    """Parse LaTeX into sections using \\section{}, \\subsection{} markers."""
    lines = latex.split("\n")
    sections: list[dict] = []
    section_pattern = re.compile(r"\\(?:section|subsection|subsubsection)\*?\{(.+?)\}")

    for i, line in enumerate(lines):
        m = section_pattern.search(line)
        if m:
            sections.append({"title": m.group(1).strip(), "start_line": i})

    # Assign end lines
    for i, sec in enumerate(sections):
        sec["end_line"] = sections[i + 1]["start_line"] - 1 if i + 1 < len(sections) else len(lines) - 1

    # Extract text per section and split into paragraphs
    chunks = []
    for sec in sections:
        sec_lines = lines[sec["start_line"] + 1: sec["end_line"] + 1]
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text:
            continue
        paragraphs = _split_paragraphs(sec_text)
        for j, para in enumerate(paragraphs):
            if len(para.split()) < 10:  # skip very short fragments
                continue
            chunks.append({
                "id": f"para:{sec['title']}:{j}",
                "type": "paper_paragraph",
                "section": sec["title"],
                "text": para.strip(),
            })

    return chunks


# ── PDF section parser (smart heuristic) ──────────────────────────────────────

def _unwrap_pdf_lines(text: str) -> str:
    """Rejoin wrapped lines in PDF-extracted text."""
    lines = text.split("\n")
    result = []
    for i, line in enumerate(lines):
        stripped = line.rstrip()
        if not stripped:
            result.append("")
            continue
        # If line doesn't end with sentence-ending punctuation
        # and next line starts with lowercase → join
        if (
            i + 1 < len(lines)
            and stripped
            and not stripped[-1] in ".!?:;)"
            and lines[i + 1].strip()
            and lines[i + 1].strip()[0].islower()
        ):
            result.append(stripped + " ")
        else:
            result.append(stripped + "\n")
    return "".join(result)


def _detect_sections_pdf(text: str) -> list[dict]:
    """Detect section headings in PDF-extracted text using smart heuristics."""
    lines = text.split("\n")
    sections: list[dict] = []

    numbered_re = re.compile(r"^(\d+\.?\d*\.?\d*)\s+(.+)")
    roman_re = re.compile(r"^([IVX]+)\.?\s+(.+)")

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or len(stripped) > 80:
            continue

        is_numbered = bool(numbered_re.match(stripped))
        is_roman = bool(roman_re.match(stripped))
        is_allcaps = stripped.isupper() and len(stripped) > 3
        is_known = stripped.lower().rstrip(".").rstrip(":") in KNOWN_SECTIONS
        is_short = len(stripped) < 60
        is_sentence = len(stripped) > 30 and stripped.endswith(".")

        # Check if followed by a blank line (heading pattern)
        has_break_after = (i + 1 >= len(lines)) or not lines[i + 1].strip()

        if (is_numbered or is_roman or is_allcaps or is_known) and is_short and not is_sentence:
            if has_break_after or is_known or is_allcaps:
                sections.append({"title": stripped, "start_line": i})

    return sections


def _parse_pdf_sections(text: str) -> list[dict]:
    """Parse PDF-extracted text into paragraph chunks."""
    text = _unwrap_pdf_lines(text)
    lines = text.split("\n")
    sections = _detect_sections_pdf(text)

    # Assign end lines
    for i, sec in enumerate(sections):
        sec["end_line"] = sections[i + 1]["start_line"] - 1 if i + 1 < len(sections) else len(lines) - 1

    chunks = []

    if not sections:
        # Fallback: fixed-size chunking (~300 words)
        words = text.split()
        for i in range(0, len(words), 250):
            chunk_text = " ".join(words[i:i + 300])
            if len(chunk_text.split()) < 10:
                continue
            chunks.append({
                "id": f"para:chunk:{i // 250}",
                "type": "paper_paragraph",
                "section": "Unknown",
                "text": chunk_text,
            })
        return chunks

    for sec in sections:
        sec_lines = lines[sec["start_line"] + 1: sec["end_line"] + 1]
        sec_text = "\n".join(sec_lines).strip()
        if not sec_text:
            continue
        paragraphs = _split_paragraphs(sec_text)
        for j, para in enumerate(paragraphs):
            if len(para.split()) < 10:
                continue
            chunks.append({
                "id": f"para:{sec['title']}:{j}",
                "type": "paper_paragraph",
                "section": sec["title"],
                "text": para.strip(),
            })

    return chunks


def _split_paragraphs(text: str) -> list[str]:
    """Split text into paragraphs by blank lines or double newlines."""
    # Split on double newlines
    paragraphs = re.split(r"\n\s*\n", text)
    result = []
    for p in paragraphs:
        p = p.strip()
        if not p:
            continue
        # If paragraph is too long (>500 words), split further
        words = p.split()
        if len(words) > 500:
            for i in range(0, len(words), 300):
                sub = " ".join(words[i:i + 300])
                if sub.strip():
                    result.append(sub)
        else:
            result.append(p)
    return result


# ── Chunk collectors ──────────────────────────────────────────────────────────

def _collect_finding_chunks(findings_json: str | None) -> list[dict]:
    """Collect review finding chunks."""
    if not findings_json:
        return []
    findings = json.loads(findings_json)
    chunks = []
    for f in findings:
        text = f"{f.get('title', '')}. {f.get('body', '')} Fix: {f.get('fix', '')}"
        chunks.append({
            "id": f"finding:{f.get('id', '')}",
            "type": "finding",
            "section": f.get("section", ""),
            "severity": f.get("severity", ""),
            "fixability": f.get("fixability", "moderate"),
            "text": text,
            "related_benchmarks": f.get("relatedBenchmarks", []),
        })
    return chunks


def _collect_strength_chunks(strengths_json: str | None) -> list[dict]:
    """Collect review strength chunks."""
    if not strengths_json:
        return []
    strengths = json.loads(strengths_json)
    chunks = []
    for i, s in enumerate(strengths):
        text = f"{s.get('title', '')}. {s.get('body', '')}"
        chunks.append({
            "id": f"strength:S{i + 1}",
            "type": "strength",
            "significance": s.get("significance", "minor"),
            "text": text,
            "related_benchmarks": s.get("relatedBenchmarks", []),
        })
    return chunks


def _collect_benchmark_chunks(benchmarks_json: str | None) -> list[dict]:
    """Collect benchmark paper chunks."""
    if not benchmarks_json:
        return []
    benchmarks = json.loads(benchmarks_json)
    chunks = []
    for b in benchmarks:
        abstract = b.get("abstract", "")
        text = f"{b.get('title', '')} ({b.get('authors', '')}, {b.get('venue', '')} {b.get('year', '')})"
        if abstract:
            text += f". {abstract[:300]}"
        chunks.append({
            "id": f"benchmark:{b.get('id', '')}",
            "type": "benchmark",
            "text": text,
            "link": b.get("link", ""),
        })
    return chunks


def _collect_meta_chunks(meta_json: str | None) -> list[dict]:
    """Collect meta-review chunks."""
    if not meta_json:
        return []
    meta = json.loads(meta_json)
    chunks = []
    # Summary
    if meta.get("summary"):
        chunks.append({
            "id": "meta:summary",
            "type": "meta",
            "text": f"Meta-review summary: {meta['summary']}",
        })
    # Acceptance criteria
    criteria = meta.get("acceptance_criteria", [])
    if criteria:
        text = "What's needed to get accepted: " + " | ".join(f"{i + 1}. {c}" for i, c in enumerate(criteria))
        chunks.append({
            "id": "meta:criteria",
            "type": "meta",
            "text": text,
        })
    for r in meta.get("reviewers") or []:
        chunks.append({
            "id": f"meta:{r['id']}",
            "type": "meta",
            "text": f"Reviewer {r['id']} ({r['role']}), score {r['score']}/5: {r['summary']} "
                    f"For: {r['accept_because']} Against: {r['reject_because']} "
                    f"Questions: {' | '.join(r['questions'])}",
        })
    return chunks


# ── Embedding ─────────────────────────────────────────────────────────────────

async def _embed_chunks(texts: list[str]) -> list[list[float]]:
    """Embed texts using OpenAI text-embedding-3-small."""
    client = AsyncOpenAI(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
    )
    # Batch in groups of 100 (API limit)
    all_embeddings: list[list[float]] = []
    for i in range(0, len(texts), 100):
        batch = texts[i:i + 100]
        response = await client.embeddings.create(
            model="openai/text-embedding-3-small",
            input=batch,
        )
        all_embeddings.extend([e.embedding for e in response.data])
    return all_embeddings


# ── Review summary builder ────────────────────────────────────────────────────

def _build_review_summary(
    meta_json: str | None,
    findings_json: str | None,
    strengths_json: str | None,
    venue: str,
    topic: str,
) -> str:
    """Build condensed review summary for system prompt (~1.5K tokens)."""
    meta = json.loads(meta_json) if meta_json else {}
    findings = json.loads(findings_json) if findings_json else []
    strengths = json.loads(strengths_json) if strengths_json else []

    # Count severities
    sev_counts: dict[str, int] = {}
    for f in findings:
        sev = f.get("severity", "minor")
        sev_counts[sev] = sev_counts.get(sev, 0) + 1

    sig_counts: dict[str, int] = {}
    for s in strengths:
        sig = s.get("significance", "minor")
        sig_counts[sig] = sig_counts.get(sig, 0) + 1

    sev_str = ", ".join(f"{v} {k}" for k, v in sorted(sev_counts.items()))
    sig_str = ", ".join(f"{v} {k}" for k, v in sorted(sig_counts.items()))

    summary = (
        f"REVIEW SUMMARY:\n"
        f"Paper: \"{topic}\"\n"
        f"Venue: {venue}\n"
        f"Score: {meta.get('overall', '?')}/5 — {meta.get('verdict', '?').replace('_', ' ').title()}\n"
        f"Findings: {len(findings)} ({sev_str})\n"
        f"Strengths: {len(strengths)} ({sig_str})\n"
    )

    if meta.get("summary"):
        summary += f"Summary: {meta['summary']}\n"
    for r in meta.get("reviewers") or []:
        summary += f"Reviewer {r['id']}, {r['role']}: {r['score']}/5. Against: {r['reject_because']}\n"

    summary += "\nFINDINGS INDEX:\n"
    for f in findings:
        fid = f.get("id", "?")
        sev = f.get("severity", "?")
        fix = f.get("fixability", "?")
        summary += f"  {fid} [{sev}, {fix}] {f.get('title', '')}\n"

    summary += "\nSTRENGTHS INDEX:\n"
    for i, s in enumerate(strengths):
        sig = s.get("significance", "?")
        summary += f"  S{i + 1} [{sig}] {s.get('title', '')}\n"

    return summary


# ── Main builder ──────────────────────────────────────────────────────────────

def _build_bm25_b64(texts: list[str]) -> tuple[str, int]:
    """Pure-CPU: tokenize, build the BM25 index, pickle + base64-encode it.

    Kept sync (no async/DB/Redis) so it can be offloaded via asyncio.to_thread —
    BM25Okapi construction + pickle.dumps over hundreds of chunks blocks the loop.
    """
    tokenized = [text.lower().split() for text in texts]
    bm25 = BM25Okapi(tokenized)
    bm25_bytes = pickle.dumps(bm25)
    return base64.b64encode(bm25_bytes).decode("ascii"), len(bm25_bytes)


async def build_knowledge_base(
    latex: str,
    findings_json: str | None,
    strengths_json: str | None,
    benchmarks_json: str | None,
    meta_json: str | None,
    venue: str,
    topic: str,
) -> dict[str, Any]:
    """Build the complete knowledge base for review chatbot.

    Returns a dict to be stored as JSONB on the reviews table.
    """
    logger.info("Building knowledge base for review chatbot...")

    # 1. Detect if LaTeX or PDF-extracted text
    is_latex = "\\begin{document}" in latex or "\\section" in latex

    # 2. Parse into paragraph chunks — regex over the whole document is CPU-bound,
    #    so run it off the event loop (keeps the server responsive during a review).
    if is_latex:
        paper_chunks = await run_cpu(_parse_latex_sections, latex)
        logger.info("Parsed LaTeX: %d paragraph chunks", len(paper_chunks))
    else:
        paper_chunks = await run_cpu(_parse_pdf_sections, latex)
        logger.info("Parsed PDF text: %d paragraph chunks", len(paper_chunks))

    # 3. Collect review chunks
    finding_chunks = _collect_finding_chunks(findings_json)
    strength_chunks = _collect_strength_chunks(strengths_json)
    benchmark_chunks = _collect_benchmark_chunks(benchmarks_json)
    meta_chunks = _collect_meta_chunks(meta_json)

    all_chunks = paper_chunks + finding_chunks + strength_chunks + benchmark_chunks + meta_chunks
    logger.info(
        "Total chunks: %d (paper=%d, findings=%d, strengths=%d, benchmarks=%d, meta=%d)",
        len(all_chunks), len(paper_chunks), len(finding_chunks),
        len(strength_chunks), len(benchmark_chunks), len(meta_chunks),
    )

    if not all_chunks:
        logger.warning("No chunks to embed — empty knowledge base")
        return {"chunks": [], "review_summary": "", "bm25_index": None}

    # 4. Embed all chunks
    texts = [c["text"] for c in all_chunks]
    try:
        embeddings = await _embed_chunks(texts)
        for chunk, emb in zip(all_chunks, embeddings):
            chunk["vector"] = emb
        logger.info("Embedded %d chunks", len(embeddings))
    except Exception as e:
        logger.error("Embedding failed: %s — knowledge base will have no vectors", e)
        for chunk in all_chunks:
            chunk["vector"] = []

    # 5. Build BM25 index — construction + pickle is CPU-bound (this was a primary
    #    event-loop blocker that hung POST /review); run it on a worker thread.
    bm25_b64, bm25_len = await run_cpu(_build_bm25_b64, texts)
    logger.info("Built BM25 index (%d bytes serialized)", bm25_len)

    # 6. Build review summary
    review_summary = _build_review_summary(meta_json, findings_json, strengths_json, venue, topic)

    # 7. Strip vectors from chunks for JSON storage (store separately as numpy-friendly)
    vectors = [c.pop("vector", []) for c in all_chunks]

    return {
        "chunks": all_chunks,
        "vectors": vectors,  # list of lists, stored as JSON array
        "bm25_index": bm25_b64,
        "review_summary": review_summary,
        "chunk_count": len(all_chunks),
    }
