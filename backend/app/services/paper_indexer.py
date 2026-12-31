"""Lazy PDF chunk indexer for the "Ask with AI" feature.

Extracts named sections from a PDF, splits each section into overlapping chunks,
embeds each chunk with a hosted embedding model (OpenRouter), and stores the
result as JSON in research_papers.sections_json.

Retrieval is a two-stage funnel:
  1. hybrid candidate generation (cosine similarity + BM25) — runs on-box, cheap;
  2. optional cross-encoder reranking via a hosted reranker API (Cohere/Voyage/Jina)
     — runs off-box, behind a config-driven interface so a self-hosted SIE score
     endpoint could replace it later without code changes.

All ML inference (embeddings, reranking) is off-box; the host only parses/chunks
PDFs and runs numpy/BM25 scoring.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import pickle
import re
from weakref import WeakKeyDictionary

import fitz  # PyMuPDF
import httpx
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

# Bump when the chunking/embedding scheme changes so cached payloads are lazily
# rebuilt on the next "Ask" instead of serving stale (or wrong-dimension) vectors.
INDEX_VERSION = 2


async def _embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed texts via the hosted embedding model (OpenRouter). Used for both
    chunk indexing and question embedding — must use the same model so vectors
    are comparable."""
    client = AsyncOpenAI(api_key=settings.openrouter_api_key, base_url=settings.openrouter_base_url)
    all_embeddings: list[list[float]] = []
    for i in range(0, len(texts), 100):
        batch = texts[i : i + 100]
        response = await client.embeddings.create(model=settings.embed_model, input=batch)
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
            "[CHUNKING] no sections detected — using whole paper as one section (chars=%d)",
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


def _chunk_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split text into overlapping windows, preferring paragraph/sentence breaks.

    Smaller chunks make both embedding and retrieval more precise: a question
    matches a focused passage instead of an averaged-over whole section vector.
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    n = len(text)
    start = 0
    half = max_chars // 2
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            window = text[start:end]
            # Prefer a paragraph break in the back half of the window; else a
            # sentence end; else a hard cut at max_chars.
            brk = window.rfind("\n\n")
            if brk < half:
                brk = max(
                    window.rfind(". "), window.rfind(".\n"),
                    window.rfind("? "), window.rfind("! "),
                )
            if brk >= half:
                end = start + brk + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


# ── Citation anchors for "Ask with AI" ────────────────────────────────────────
# Turns an answer's [Sn] markers into {page, quote} targets the PDF viewer can jump
# to and highlight. Two problems to solve:
#
#  1. A chunk is up to `chunk_max_chars` long — highlighting all of it is useless for
#     verification. So we pick the ONE sentence in the chunk that best matches the
#     answer sentence carrying the marker.
#  2. Chunk `page_start` is INTERPOLATED (see `line_to_page`), so it drifts. We locate
#     the chosen sentence in the real PDF to get a true page, and only fall back to the
#     estimate when the text can't be found.

_MARKER_RE = re.compile(r"\[S(\d{1,3})\]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"[a-z0-9]+")
# PyMuPDF's search_for degrades on long strings (line wraps, hyphenation), and an
# over-long highlight defeats the purpose. Keep anchors to about one sentence.
_ANCHOR_MAX_CHARS = 180
_MIN_ANCHOR_WORDS = 4


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text or "") if s.strip()]


def _overlap_score(a: str, b: str) -> float:
    """Fraction of the answer sentence's content words present in a chunk sentence.

    Containment rather than Jaccard: the answer sentence is usually a compressed
    paraphrase, so penalising the source sentence for being longer would bias every
    pick toward short fragments.
    """
    aw = {w for w in _WORD_RE.findall(a.lower()) if len(w) > 3}
    bw = {w for w in _WORD_RE.findall(b.lower()) if len(w) > 3}
    if not aw:
        return 0.0
    return len(aw & bw) / len(aw)


def _answer_sentence_for(answer: str, marker: str) -> str:
    """The answer sentence containing `marker` (first occurrence), marker stripped."""
    idx = answer.find(marker)
    if idx < 0:
        return ""
    # Walk out to sentence bounds around the marker rather than splitting the whole
    # answer, so markers inside lists/headings still yield their local context.
    start = max(
        answer.rfind(". ", 0, idx), answer.rfind("\n", 0, idx),
        answer.rfind("! ", 0, idx), answer.rfind("? ", 0, idx),
    )
    start = 0 if start < 0 else start + 1
    tail = answer[idx + len(marker):]
    end_rel = min(
        [p for p in (tail.find(". "), tail.find("\n"), tail.find("! "), tail.find("? ")) if p >= 0],
        default=len(tail),
    )
    span = answer[start: idx + len(marker) + end_rel]
    return _MARKER_RE.sub("", span).strip()


def _first_substantive(sentences: list[str]) -> str:
    """First sentence long enough to locate in the PDF, else the longest available.

    Chunking regularly makes the section heading its own "sentence" ("Methodology."),
    which is both useless as a highlight and too short for search_for to place — so
    anchoring on sentences[0] would silently drop back to the interpolated page.
    """
    for s in sentences:
        if len(_WORD_RE.findall(s.lower())) >= _MIN_ANCHOR_WORDS:
            return s
    return max(sentences, key=len) if sentences else ""


def _shorten_anchor(sentence: str) -> str:
    """Trim to a searchable length on a word boundary."""
    s = " ".join((sentence or "").split())
    if len(s) <= _ANCHOR_MAX_CHARS:
        return s
    cut = s.rfind(" ", 0, _ANCHOR_MAX_CHARS)
    return s[: cut if cut > 40 else _ANCHOR_MAX_CHARS].strip()


def _find_page(doc, quote: str, near: int | None) -> int | None:
    """1-indexed page containing `quote`, searching outward from `near` first.

    Tries the full quote, then a shorter prefix — PDF text extraction inserts line
    breaks and hyphenation that can defeat an exact match on a long string.
    """
    if not quote:
        return None
    candidates = [quote]
    words = quote.split()
    if len(words) > 8:
        candidates.append(" ".join(words[:8]))
    if len(words) > 5:
        candidates.append(" ".join(words[:5]))

    n = doc.page_count
    order = list(range(n))
    if near and 1 <= near <= n:
        # Nearest-first: the estimate is usually close, so this avoids scanning a
        # 30-page PDF three times over for the common case.
        order.sort(key=lambda p: abs(p - (near - 1)))
    for cand in candidates:
        if len(_WORD_RE.findall(cand.lower())) < _MIN_ANCHOR_WORDS:
            continue
        for pno in order:
            try:
                if doc[pno].search_for(cand):
                    return pno + 1
            except Exception:
                continue
    return None


def build_answer_sources(
    pdf_bytes: bytes,
    chunks_by_n: dict[int, dict],
    answer_text: str,
) -> list[dict]:
    """Resolve the [Sn] markers an answer actually used into jump-and-highlight targets.

    Only markers present in `answer_text` are returned, in first-use order, so the
    client never renders a link the model didn't cite. CPU-bound (PyMuPDF) — call via
    asyncio.to_thread.
    """
    used: list[int] = []
    for m in _MARKER_RE.finditer(answer_text or ""):
        n = int(m.group(1))
        if n in chunks_by_n and n not in used:
            used.append(n)
    if not used:
        return []

    doc = None
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as e:  # a broken PDF must not fail the answer
        logger.warning("[ANCHOR] could not open PDF: %r", e)

    sources: list[dict] = []
    try:
        for n in used:
            chunk = chunks_by_n[n]
            marker = f"[S{n}]"
            chunk_sentences = _sentences(chunk.get("text", ""))
            ctx = _answer_sentence_for(answer_text, marker)

            best, best_score = "", 0.0
            for s in chunk_sentences:
                if len(_WORD_RE.findall(s.lower())) < _MIN_ANCHOR_WORDS:
                    continue
                sc = _overlap_score(ctx, s)
                if sc > best_score:
                    best, best_score = s, sc

            # 0.25 keeps a weak lexical coincidence from beating "just show me the
            # start of the passage", which is at least honest about being approximate.
            exact = best_score >= 0.25
            fallback = _shorten_anchor(_first_substantive(chunk_sentences))
            quote = _shorten_anchor(best) if exact else fallback

            est_page = int(chunk.get("page_start") or 1)
            page = _find_page(doc, quote, est_page) if doc else None
            if page is None and doc and fallback and fallback != quote:
                # The chosen sentence wasn't locatable; try the passage's opening text so
                # the jump still lands on the right page even if the highlight misses.
                page = _find_page(doc, fallback, est_page)

            sources.append({
                "n": n,
                "marker": marker,
                "page": page or est_page,
                "page_exact": page is not None,
                "quote": quote,
                "section": chunk.get("name") or "",
                "match": "sentence" if exact else "passage-start",
            })
    finally:
        if doc is not None:
            doc.close()

    logger.info(
        "[ANCHOR] resolved %d source(s): %s",
        len(sources),
        ", ".join(f"S{s['n']}→p{s['page']}{'' if s['page_exact'] else '~'}({s['match']})" for s in sources),
    )
    return sources


def _sections_to_chunks(sections: list[dict], max_chars: int, overlap: int) -> list[dict]:
    """Expand each section into one or more overlapping chunks, inheriting the
    parent section's name and page range."""
    chunks: list[dict] = []
    for sec in sections:
        pieces = _chunk_text(sec["text"], max_chars, overlap)
        for piece in pieces:
            chunks.append({
                "name": sec["name"],
                "text": piece,
                "page_start": sec["page_start"],
                "page_end": sec["page_end"],
            })
    logger.info(
        "[CHUNKING] expanded %d sections → %d chunks (max_chars=%d overlap=%d)",
        len(sections), len(chunks), max_chars, overlap,
    )
    return chunks


def _build_bm25_b64(texts: list[str]) -> str:
    """Pure-CPU: build + pickle + base64 a BM25 index. Sync (no async/DB) so it can
    be offloaded via asyncio.to_thread."""
    bm25 = BM25Okapi([t.lower().split() for t in texts])
    return base64.b64encode(pickle.dumps(bm25)).decode("ascii")


async def get_or_build_sections(paper: ResearchPaper, pdf_bytes: bytes, db: AsyncSession) -> dict:
    """Return the chunk payload for a paper, building and persisting lazily on first
    call. Rebuilds when the cached payload predates the current chunking/embedding
    scheme (index_version) or was embedded with a different model."""
    if paper.sections_json:
        cached = json.loads(paper.sections_json)
        if cached.get("index_version") == INDEX_VERSION and cached.get("embed_model") == settings.embed_model:
            return cached
        logger.info(
            "Re-indexing paper %s — stale payload (index_version=%s embed_model=%s)",
            paper.id, cached.get("index_version"), cached.get("embed_model"),
        )

    logger.info("Indexing paper %s — extracting sections, chunking and embedding", paper.id)
    # PyMuPDF parsing is CPU-bound — run it off the event loop.
    sections = await asyncio.to_thread(_extract_sections, pdf_bytes)
    return await _index_sections(paper, sections, db)


_session_locks: WeakKeyDictionary = WeakKeyDictionary()


def session_lock(db: AsyncSession) -> asyncio.Lock:
    """Serialises use of one AsyncSession by coroutines running in parallel.

    A session is not concurrency-safe. Several papers are indexed at once against the
    caller's session, and two commits that overlapped raised — which surfaced as a
    paper that "could not be read".
    """
    return _session_locks.setdefault(db, asyncio.Lock())


async def _index_sections(paper: ResearchPaper, sections: list[dict], db: AsyncSession) -> dict:
    """Chunk → embed → BM25 → persist. The half of indexing that doesn't care
    where the sections came from (PDF pages or scraped markdown)."""
    chunks = _sections_to_chunks(sections, settings.chunk_max_chars, settings.chunk_overlap_chars)

    if chunks:
        embeddings = await _embed_texts([c["text"] for c in chunks])
        for chunk, emb in zip(chunks, embeddings):
            chunk["vector"] = emb

    # Build BM25 index over chunk texts. Construction + pickle is CPU-bound —
    # run it off the event loop.
    texts = [c["text"] for c in chunks]
    bm25_b64 = await run_cpu(_build_bm25_b64, texts) if texts else None

    payload = {
        "chunks": chunks,
        "bm25_index": bm25_b64,
        "chunk_count": len(chunks),
        "index_version": INDEX_VERSION,
        "embed_model": settings.embed_model,
    }
    async with session_lock(db):
        paper.sections_json = json.dumps(payload)
        await db.commit()

    logger.info("Indexed %d chunks for paper %s", len(chunks), paper.id)
    return payload


# Headings in stored full_text ("## Abstract"), written by services.firecrawl.
_MD_SECTION_RE = re.compile(r"^\s{0,3}#{1,6}\s*(.+?)\s*#*\s*$")


def _sections_from_markdown(text: str) -> list[dict]:
    """Split stored full_text into indexer sections.

    Page numbers are meaningless for a scraped document, so every section is
    pinned to page 0 — the same "page 0 = not a PDF page" convention Read Mode
    already uses for abstract highlights.
    """
    sections: list[dict] = []
    name: str | None = None
    body: list[str] = []

    def _flush():
        if name and (joined := "\n".join(body).strip()):
            sections.append({"name": name, "text": joined, "page_start": 0, "page_end": 0})

    for line in text.split("\n"):
        m = _MD_SECTION_RE.match(line)
        if m:
            _flush()
            name, body = m.group(1).strip(), []
        else:
            body.append(line)
    _flush()

    if not sections and text.strip():
        # No headings at all — index it as one unnamed block rather than nothing.
        sections = [{"name": "Text", "text": text.strip(), "page_start": 0, "page_end": 0}]
    return sections


async def get_or_build_text_sections(paper: ResearchPaper, text: str, db: AsyncSession) -> dict:
    """`get_or_build_sections` for sources with no PDF — patents scraped into
    ``research_papers.full_text``. Same payload shape, same cache-invalidation
    rules, so retrieval and reranking are untouched."""
    if paper.sections_json:
        cached = json.loads(paper.sections_json)
        if cached.get("index_version") == INDEX_VERSION and cached.get("embed_model") == settings.embed_model:
            return cached
        logger.info(
            "Re-indexing text paper %s — stale payload (index_version=%s embed_model=%s)",
            paper.id, cached.get("index_version"), cached.get("embed_model"),
        )

    logger.info("Indexing paper %s from stored text (%d chars)", paper.id, len(text or ""))
    sections = _sections_from_markdown(text or "")
    return await _index_sections(paper, sections, db)


def retrieve_sections(
    payload: dict,
    question_vector: list[float],
    query_text: str,
    page: int | None,
    candidate_k: int = 3,
) -> tuple[list[dict], list[dict]]:
    """Hybrid candidate generation. Returns ``(pinned, candidates)``:

    - ``pinned``     — the abstract chunk + the chunk covering the selected page,
      always kept (callers place these ahead of everything else).
    - ``candidates`` — the top ``candidate_k`` non-pinned chunks by hybrid score
      (0.6·cosine + 0.4·BM25). When reranking is enabled the caller passes a wider
      ``candidate_k`` and reranks this list; otherwise it uses it directly.

    Callers build the final context as ``pinned + candidates`` (after any rerank).
    """
    chunks = payload.get("chunks", [])
    bm25_b64 = payload.get("bm25_index")

    logger.info(
        "[RETRIEVAL] query=%r page=%s candidate_k=%d chunks=%d",
        query_text[:200], page, candidate_k, len(chunks),
    )

    if not chunks:
        logger.warning("[RETRIEVAL] no chunks in payload — returning empty")
        return [], []

    pinned: list[dict] = []
    pinned_idx: set[int] = set()

    # Always include the abstract (first abstract chunk).
    for i, c in enumerate(chunks):
        if "abstract" in c["name"]:
            pinned.append(c)
            pinned_idx.add(i)
            logger.info(
                "[RETRIEVAL]   PIN-abstract '%s' (pages %d-%d, %d chars)",
                c["name"], c["page_start"], c["page_end"], len(c["text"]),
            )
            break

    # Include the chunk covering the selected page.
    if page is not None:
        for i, c in enumerate(chunks):
            if i not in pinned_idx and c["page_start"] <= page <= c["page_end"]:
                pinned.append(c)
                pinned_idx.add(i)
                logger.info(
                    "[RETRIEVAL]   PIN-page=%d '%s' (pages %d-%d, %d chars)",
                    page, c["name"], c["page_start"], c["page_end"], len(c["text"]),
                )
                break

    remaining_idx = [i for i in range(len(chunks)) if i not in pinned_idx]
    if not remaining_idx:
        logger.info("[RETRIEVAL] DONE pinned=%d candidates=0 (only pinned)", len(pinned))
        return pinned, []

    n = len(remaining_idx)

    # Cosine similarity over remaining chunks.
    if question_vector and any(chunks[i].get("vector") for i in remaining_idx):
        q = np.array(question_vector, dtype=np.float32)
        q = q / (np.linalg.norm(q) + 1e-9)
        vecs = np.array(
            [chunks[i].get("vector") or [0.0] * len(question_vector) for i in remaining_idx],
            dtype=np.float32,
        )
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1
        cosine_scores = (vecs / norms) @ q
    else:
        cosine_scores = np.zeros(n)
        logger.warning("[RETRIEVAL] cosine disabled — no question_vector or chunk vectors")

    # BM25 keyword scores over remaining chunks.
    if bm25_b64 and query_text:
        try:
            bm25 = pickle.loads(base64.b64decode(bm25_b64))
            all_scores = np.array(bm25.get_scores(query_text.lower().split()), dtype=np.float32)
            bm25_scores = all_scores[remaining_idx]
            bm25_max = bm25_scores.max()
            if bm25_max > 0:
                bm25_scores = bm25_scores / bm25_max
        except Exception as e:
            logger.warning("[RETRIEVAL] BM25 scoring failed: %s", e)
            bm25_scores = np.zeros(n)
    else:
        bm25_scores = np.zeros(n)

    # Hybrid combination — same weights as the review system (0.6 cosine + 0.4 BM25).
    final_scores = 0.6 * cosine_scores + 0.4 * bm25_scores

    order = np.argsort(final_scores)[::-1]
    for rank, j in enumerate(order):
        marker = " ← PICK" if rank < candidate_k else ""
        ci = remaining_idx[j]
        logger.info(
            "[RETRIEVAL]   rank=%d '%s' cosine=%.3f bm25=%.3f hybrid=%.3f%s",
            rank + 1, chunks[ci]["name"],
            float(cosine_scores[j]), float(bm25_scores[j]), float(final_scores[j]),
            marker,
        )

    candidates = [chunks[remaining_idx[j]] for j in order[:candidate_k]]
    logger.info(
        "[RETRIEVAL] DONE pinned=%d candidates=%d",
        len(pinned), len(candidates),
    )
    return pinned, candidates


async def rerank_chunks(query: str, candidates: list[dict], top_k: int) -> list[dict]:
    """Rerank candidate chunks with a hosted cross-encoder and keep the top_k.

    Provider is config-driven (Cohere by default; Voyage/Jina drop-in). On any
    error the caller falls back to the hybrid ordering — chat never breaks if the
    reranker API is down. Returns chunks ordered by descending relevance.
    """
    if not candidates:
        return []
    docs = [c["text"] for c in candidates]
    provider = (settings.rerank_provider or "cohere").lower()

    if provider == "voyage":
        url = settings.rerank_base_url or "https://api.voyageai.com/v1/rerank"
        body = {"query": query, "documents": docs, "model": settings.rerank_model, "top_k": top_k}
    elif provider == "jina":
        url = settings.rerank_base_url or "https://api.jina.ai/v1/rerank"
        body = {"model": settings.rerank_model, "query": query, "documents": docs, "top_n": top_k}
    else:  # cohere (default)
        url = settings.rerank_base_url or "https://api.cohere.com/v2/rerank"
        body = {"model": settings.rerank_model, "query": query, "documents": docs, "top_n": top_k}

    headers = {
        "Authorization": f"Bearer {settings.rerank_api_key}",
        "Content-Type": "application/json",
    }
    print(f"[RERANK] → provider={provider} model={settings.rerank_model} candidates={len(candidates)} top_k={top_k} url={url}")
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(url, json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()

    # Cohere/Jina → "results"; Voyage → "data". Both carry {index, relevance_score}.
    results = data.get("results") or data.get("data") or []
    ranked: list[dict] = []
    for r in results:
        idx = r.get("index")
        if isinstance(idx, int) and 0 <= idx < len(candidates):
            ranked.append(candidates[idx])
        if len(ranked) >= top_k:
            break

    if not ranked:
        print(f"[RERANK] ✗ empty/unrecognized response — falling back to hybrid order (kept {min(top_k, len(candidates))})")
        logger.warning("[RERANK] empty/unrecognized response — falling back to hybrid order")
        return candidates[:top_k]

    print(f"[RERANK] ✓ {provider}/{settings.rerank_model} reranked {len(candidates)}→{len(ranked)}")
    logger.info(
        "[RERANK] provider=%s model=%s reranked %d→%d",
        provider, settings.rerank_model, len(candidates), len(ranked),
    )
    return ranked
