"""One implementation of "read inside a paper".

`paper_indexer` provides the primitives — extract, chunk, embed, hybrid-retrieve,
rerank. This module is the *pipeline* built from them: given a paper and a
question, hand back the passages that answer it.

It existed twice before this, copy-pasted between `research.ask_paper` (SSE) and
`research.py`'s Ask-with-AI endpoint, identical down to the fallback branch on a
rerank failure and differing only in log prefix, whether a selected passage joins
the query text, and whether a PDF page is pinned. The `deep_read` agent tool would
have made three. Now there is one, and a fix to retrieval reaches every caller.

Progress is reported through an optional async `on_step(label, message, color)`
callback rather than by yielding, so the same coroutine serves a socket handler
(which awaits a send), an SSE generator (which drains a queue), and an agent tool
(which passes nothing at all).
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.research import ResearchPaper
from app.services.paper_indexer import (
    _embed_texts,
    get_or_build_sections,
    get_or_build_text_sections,
    rerank_chunks,
    retrieve_sections,
    session_lock,
)
from app.services.s3_store import aget_object_bytes

logger = logging.getLogger("services.deep_read")

# (label, message, css-color) — matches the tool_status shape both chat UIs render.
StepFn = Callable[[str, str, str], Awaitable[None]]


def pdf_key(paper_id: str) -> str:
    """S3 key for a paper's PDF. Single definition — `research._pdf_key` and the
    inline f-string in `ws` were two spellings of this."""
    return f"research/pdfs/{paper_id}.pdf"


async def _noop_step(label: str, message: str, color: str) -> None:
    return None


async def load_stored_text(paper: ResearchPaper, db: AsyncSession) -> str | None:
    """The scraped body for a source with no PDF (patents), or None.

    Fetched as a scalar because `full_text` is a deferred column: touching
    `paper.full_text` directly would trigger a lazy load, which raises
    MissingGreenlet under async SQLAlchemy. Returns None when the paper has a PDF
    or was never scraped, so callers can treat it as "is there a text body".
    """
    if paper.has_pdf or not paper.full_text_source:
        return None
    return (
        await db.execute(select(ResearchPaper.full_text).where(ResearchPaper.id == paper.id))
    ).scalar()


def is_readable(paper: ResearchPaper) -> bool:
    """Whether this paper has a body to retrieve over at all (PDF or scraped text).

    Cheap — reads only already-loaded columns, no query. Callers use it to skip
    abstract-only papers before paying for anything.
    """
    return bool(paper.has_pdf or paper.full_text_source)


def is_indexed(paper: ResearchPaper) -> bool:
    """Whether chunks are already cached, i.e. a deep read costs no indexing.

    The tiering rule keys off this: an already-indexed paper is nearly free to
    read (local cosine + one rerank call), so any effort tier may do it, while
    first-time indexing is what the Max tier / explicit triggers gate.
    """
    return bool(paper.sections_json)


# Finding a free copy means several lookups on slow third-party sites per paper.
_PDF_FETCH_PARALLEL = 4
_PDF_FETCH_TIMEOUT_S = 40.0


async def ensure_readable(
    papers: list[ResearchPaper],
    db: AsyncSession,
    *,
    on_step: StepFn | None = None,
) -> list[str]:
    """Give abstract-only papers a body to read, so a deep read isn't wasted.

    A paper added from a Scholar/OpenAlex search carries metadata and an abstract but
    usually no PDF. Without this it fails `is_readable`, gets skipped, and the answer
    comes out abstract-level — the wrong outcome when someone explicitly named that
    paper. One fetch attempt (OpenAlex OA copy, then an arXiv title match) turns most
    of them into a real read, and it is paid once: the PDF is stored, and the next
    read only pays indexing.

    Note this does NOT index — `load_payload` still does that lazily on first read,
    so a PDF that exists but was never indexed already worked and is untouched here.

    Bounded deliberately:
      * only papers with no body at all — never a re-fetch of a stored PDF;
      * only while the owner has PDF slots left, through the SAME helper the upload
        and fetch endpoints use, so this cannot quietly mint free quota;
      * failure is not an error — the paper stays abstract-only and the caller
        reports it in `skipped`.

    Returns the titles still unreadable afterwards.
    """
    step = on_step or _noop_step
    missing = [p for p in papers if not is_readable(p)]
    if not missing:
        return []

    from app.services.arxiv_pdf import download_arxiv_pdf, resolve_arxiv_pdf
    from app.services.openalex_pdf import (
        download_pdf, is_openalex_content_url, resolve_pdf_url,
    )
    from app.services.pdf_quota import pdf_slot_available
    from app.services.s3_store import aput_object_bytes

    # Look the papers up together, and with no transaction open. One at a time it took
    # minutes for a handful, all inside the caller's transaction, which Postgres kills
    # after 60s idle — losing the entire answer, not just the PDFs.
    allowed, plan, limit = await pdf_slot_available(db, str(missing[0].project_id))
    await db.commit()
    if not allowed:
        logger.info("[deep-read] pdf quota reached (%s, limit=%s) — not fetching", plan, limit)
        return [p.title or "?" for p in missing]

    sem = asyncio.Semaphore(_PDF_FETCH_PARALLEL)

    async def _fetch(paper: ResearchPaper) -> bytes | None:
        title = paper.title or "?"
        async with sem:
            await step("Fetching", f"Looking for the full text of “{title[:60]}”", "var(--accent-3)")
            try:
                async with asyncio.timeout(_PDF_FETCH_TIMEOUT_S):
                    url = await resolve_pdf_url(paper.doi, paper.title) or await resolve_arxiv_pdf(paper.title)
                    if not url:
                        return None
                    return await (download_pdf(url) if is_openalex_content_url(url)
                                  else download_arxiv_pdf(url))
            except Exception:
                logger.warning("[deep-read] on-demand PDF fetch failed for %s", paper.id, exc_info=True)
                return None

    fetched = await asyncio.gather(*(_fetch(p) for p in missing))

    still_missing: list[str] = []
    for paper, data in zip(missing, fetched):
        title = paper.title or "?"
        # A paywall page returns 200 with HTML — the magic bytes are the check.
        if not data or data[:5] != b"%PDF-":
            still_missing.append(title)
            continue
        # Again per paper: each one stored uses up a slot.
        allowed, plan, limit = await pdf_slot_available(db, str(paper.project_id))
        if not allowed:
            logger.info("[deep-read] pdf quota reached (%s, limit=%s) — not fetching", plan, limit)
            still_missing.extend(
                p.title or "?" for p in missing
                if not p.has_pdf and (p.title or "?") not in still_missing
            )
            break
        try:
            await aput_object_bytes(pdf_key(str(paper.id)), data, "application/pdf")
            paper.has_pdf = True
            await db.commit()
            await step("Fetched", f"Full text ready for “{title[:60]}”", "var(--ok)")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("[deep-read] could not store the PDF for %s", paper.id, exc_info=True)
            # Rolling back expires every loaded row, and touching an expired one
            # raises under async — so reload what the caller goes on to use.
            await db.rollback()
            for p in papers:
                await db.refresh(p)
            still_missing.append(title)
    return still_missing


async def load_payload(
    paper: ResearchPaper,
    db: AsyncSession,
    *,
    stored_text: str | None = None,
    on_step: StepFn | None = None,
) -> tuple[dict, bytes | None]:
    """Index-or-load this paper's chunk payload.

    Returns ``(payload, pdf_bytes)``. `pdf_bytes` is None for text-backed sources,
    which is also the signal that page anchors are unavailable — scraped text has
    no page rectangles to point at.

    Indexing happens once per paper and is cached in `sections_json`, invalidated
    only by INDEX_VERSION / embed_model. Every call after the first is free.
    """
    step = on_step or _noop_step
    needs_index = not paper.sections_json

    if paper.has_pdf:
        if needs_index:
            await step("Indexing PDF", "Extracting and embedding sections for the first time…", "var(--warn)")
        # Async fetch — the socket path used to do this with a blocking boto3
        # get_object on the event loop.
        pdf_bytes = await aget_object_bytes(pdf_key(str(paper.id)))
        payload = await get_or_build_sections(paper, pdf_bytes, db)
    else:
        if needs_index:
            await step("Indexing text", "Chunking and embedding the stored text for the first time…", "var(--warn)")
        pdf_bytes = None
        payload = await get_or_build_text_sections(paper, stored_text or "", db)

    if needs_index:
        await step("Indexed", f"{payload.get('chunk_count', 0)} sections extracted", "var(--ok)")
    return payload, pdf_bytes


async def retrieve_context(
    payload: dict,
    question: str,
    *,
    query_text: str | None = None,
    page: int | None = None,
    question_vector: list[float] | None = None,
    on_step: StepFn | None = None,
    log_prefix: str = "deep-read",
) -> list[dict]:
    """Hybrid retrieve + rerank over an already-built payload.

    ``query_text`` defaults to ``question``; the Ask-with-AI path widens it with
    the user's selected passage. ``question_vector`` lets a caller reuse a vector
    it already embedded — the deep_read tool embeds every sub-question in ONE
    batch and then fans out across papers, so it must not re-embed per paper.

    Rerank failure is never fatal: it falls back to hybrid ordering, so retrieval
    keeps working when the rerank provider is down.
    """
    step = on_step or _noop_step
    query_text = query_text or question

    if question_vector is None:
        await step("Embedding question", "Computing semantic vector…", "var(--accent-2)")
        vectors = await _embed_texts([question])
        question_vector = vectors[0] if vectors else []

    rerank_on = settings.rerank_enabled and bool(settings.rerank_api_key)
    candidate_k = settings.rerank_candidates if rerank_on else 3
    await step("Retrieving context", "Hybrid cosine + BM25 search…", "var(--accent-2)")
    pinned, candidates = await asyncio.to_thread(
        retrieve_sections, payload, question_vector, query_text, page, candidate_k
    )
    logger.info(
        "[%s] rerank_enabled=%s key_set=%s candidate_k=%d pinned=%d candidates=%d",
        log_prefix, settings.rerank_enabled, bool(settings.rerank_api_key),
        candidate_k, len(pinned), len(candidates),
    )

    if rerank_on and candidates:
        await step("Reranking", f"Scoring {len(candidates)} passages with cross-encoder…", "var(--accent-2)")
        try:
            candidates = await rerank_chunks(query_text, candidates, settings.rerank_top_k)
        except Exception as rr_err:
            logger.warning("[%s] rerank failed, using hybrid order: %r", log_prefix, rr_err)
            candidates = candidates[: settings.rerank_top_k]

    sections = pinned + candidates
    logger.info(
        "[%s] final context chunks=%d (pinned=%d + selected=%d)",
        log_prefix, len(sections), len(pinned), len(candidates),
    )
    await step("Context ready", f"Using: {', '.join(s['name'] for s in sections) or 'none'}", "var(--ok)")
    return sections


async def retrieve_paper_context(
    paper: ResearchPaper,
    db: AsyncSession,
    question: str,
    *,
    selected_text: str | None = None,
    page: int | None = None,
    stored_text: str | None = None,
    question_vector: list[float] | None = None,
    on_step: StepFn | None = None,
    log_prefix: str = "deep-read",
) -> tuple[list[dict], bytes | None]:
    """Whole single-paper pipeline: index-or-load → retrieve → rerank.

    Returns ``(chunks, pdf_bytes)``; `pdf_bytes` feeds `build_answer_sources` for
    page anchoring and is None for text-backed sources.
    """
    payload, pdf_bytes = await load_payload(paper, db, stored_text=stored_text, on_step=on_step)
    chunks = await retrieve_context(
        payload,
        question,
        query_text=f"{question} {selected_text or ''}".strip(),
        page=page,
        question_vector=question_vector,
        on_step=on_step,
        log_prefix=log_prefix,
    )
    return chunks, pdf_bytes


def _dedupe_key(paper_id: str, chunk: dict) -> tuple:
    """Identity for a retrieved chunk. Chunks carry no id, and the same passage is
    routinely surfaced by several sub-questions, so key on the text itself."""
    return (paper_id, chunk.get("name", ""), (chunk.get("text") or "")[:120])


# ── Per-turn retrieval budget ────────────────────────────────────────────────
#
# Characters of retrieved passage text spent per turn, keyed by run. Module-level
# for the same reason as research_agent's _citation_registry: a LangChain tool
# returns a string and has no other channel to carry state across calls, and this
# must survive an interrupt/resume within one turn.
#
# It exists because of how a ReAct loop bills. Every LLM call re-sends the entire
# message list, and no node trims history, so the k-th read is still being paid
# for on call 40. Capping *content per turn* rather than calls per turn is what
# bounds that: accumulated passages can never exceed the budget, so the cumulative
# cost is (calls × budget) instead of (calls² / 2 × payload).
_turn_spend: dict[str, int] = {}

# Serialized bytes a chunk carries beyond its text — UUID, title, section, page
# span, sub-question, JSON punctuation. Measured at ~310; used only to size the
# per-call floor and the "reads remaining" estimate, never to charge (that uses
# the real serialized length).
_CHUNK_META_CHARS = 310


def _paper_cost() -> int:
    """Serialized cost of reading one paper to its per-paper cap."""
    return settings.deep_read_chunks_per_paper * (settings.deep_read_chunk_chars + _CHUNK_META_CHARS)


def reset_turn_budget(key: str | None) -> None:
    """Start a fresh turn. Called from the run-completion / run-start hooks that
    already mark a turn boundary — approval.clear_resolved (writing) and
    _reset_citation_registry (research) — never from a node, which re-runs on
    every interrupt resume and would hand out an unlimited budget."""
    if key:
        _turn_spend.pop(key, None)


def turn_budget_remaining(key: str | None) -> int:
    """Characters of passage text still available this turn."""
    if not key:
        return settings.deep_read_turn_char_budget
    return max(0, settings.deep_read_turn_char_budget - _turn_spend.get(key, 0))


def _charge_turn_budget(key: str | None, chars: int) -> None:
    if key:
        _turn_spend[key] = _turn_spend.get(key, 0) + chars


def budget_note(key: str | None) -> str:
    """The sentence appended to a tool result telling the model what it has left.

    Deliberately in the tool RESULT rather than the system prompt: a number in the
    prompt is stale the moment it is written, costs tokens on every one of the
    loop's re-sends, and asks the model to track spend by arithmetic across dozens
    of steps. Here it is computed at call time, costs nothing extra, and arrives
    exactly when the next read is being decided.
    """
    left = turn_budget_remaining(key)
    if left <= 0:
        return (
            " That was the last passage budget available this turn — further reads will "
            "return nothing. Write the answer from what you already have, and say plainly "
            "where the detail is only abstract-level. Do NOT fill gaps from memory."
        )
    papers = max(1, left // max(1, _paper_cost()))
    return (
        f" About {papers} more paper(s) can be read this turn. Reading is ordered by "
        "relevance to what you asked for, so name the papers that matter most to the "
        "claim you are making rather than reading broadly and hoping."
    )


async def deep_read_papers(
    papers: list[ResearchPaper],
    task: str,
    db: AsyncSession,
    *,
    questions: list[str] | None = None,
    max_papers: int | None = None,
    on_step: StepFn | None = None,
    budget_key: str | None = None,
) -> dict:
    """Read INSIDE several papers to serve one task.

    The multi-paper counterpart to `retrieve_paper_context`. Decomposes the task
    into sub-questions, retrieves against every (paper × question) pair, then
    merges, deduplicates and reranks ONCE across the whole pool.

    Cost shape, which drives the design:
      - questions       → 1 LLM call, then 1 embedding call for ALL of them
      - retrieval       → pure local numpy per pair; free, so the pairs multiply harmlessly
      - rerank          → 1 hosted call over merged candidates, NOT one per pair
      - indexing        → 1 embedding call per PAPER, once ever, cached in sections_json

    Abstract chunks are deliberately NOT pinned here (unlike the single-paper chat
    path). The agent already has every abstract from the collection; the entire
    point of a deep read is the material the abstract doesn't cover.

    Budget is a three-tier cascade (see config): `chunks_per_query` bounds one
    retrieval, `chunks_per_paper` bounds a paper across all its sub-questions, and
    the call cap scales with the number of papers actually read rather than being
    a flat constant — so a single attached PDF gets a real read instead of the
    per-paper share of a pool-sized ceiling. `budget_key` adds the fourth bound,
    across every call in the turn.

    Returns ``{questions, papers_read, skipped, chunks, budget_remaining,
    budget_exhausted}``. Never raises for a single bad paper — that paper lands in
    `skipped` with a reason.
    """
    step = on_step or _noop_step
    limit = max(1, min(max_papers or settings.deep_read_max_papers, settings.deep_read_max_papers))

    # Try to give abstract-only papers a body before deciding what's readable. A
    # paper reaches this function only because someone NAMED it — the caller's own
    # triage query already filters to readable papers when it is choosing for itself
    # — so a fetch here is always answering an explicit request, never speculation.
    await db.commit()  # close the caller's read transaction before any slow work
    await ensure_readable(papers, db, on_step=step)

    readable = [p for p in papers if is_readable(p)]
    skipped = [
        {"title": p.title, "reason": "no PDF or stored text — abstract only"}
        for p in papers if not is_readable(p)
    ]
    if not readable:
        return {"questions": [], "papers_read": [], "skipped": skipped, "chunks": [],
                "budget_remaining": turn_budget_remaining(budget_key), "budget_exhausted": False}

    # Turn budget checked BEFORE any work: indexing a paper is an embedding call
    # per paper, and there is no point paying for one whose passages can't be
    # returned. An exhausted budget is reported as such rather than as an empty
    # result, so the model can tell "ran out" from "nothing relevant exists" —
    # confusing the two is what drives it to fill the gap from memory.
    remaining = turn_budget_remaining(budget_key)
    if remaining <= 0:
        return {
            "questions": [], "papers_read": [], "skipped": skipped, "chunks": [],
            "budget_remaining": 0, "budget_exhausted": True,
        }

    # Prefer already-indexed papers when trimming to the cap: they cost nothing to
    # read, so a call that must drop papers should drop the expensive ones.
    readable.sort(key=lambda p: (not is_indexed(p), p.title or ""))
    if len(readable) > limit:
        skipped += [
            {"title": p.title, "reason": f"over the {limit}-paper limit for one read"}
            for p in readable[limit:]
        ]
        readable = readable[:limit]

    if questions is None:
        await step("Planning", "Working out what to look up in the papers…", "var(--accent-2)")
        from app.services.question_gen import generate_questions
        questions = await generate_questions(
            task, context="\n".join(f"- {p.title}" for p in readable)
        )
    questions = [q for q in (questions or []) if q.strip()] or [task]

    await step(
        "Reading",
        f"Opening {len(readable)} paper(s) for {len(questions)} question(s)…",
        "var(--accent-2)",
    )

    # One embedding call for every sub-question, then fan out locally.
    question_vectors = await _embed_texts(questions)

    # Index/load papers concurrently but bounded — first-read indexing is an
    # embedding call per paper and we don't want N of them in flight at once.
    sem = asyncio.Semaphore(3)

    async def _load(paper: ResearchPaper):
        async with sem:
            async with session_lock(db):
                stored = await load_stored_text(paper, db)
                await db.commit()  # don't sit in a transaction while embedding
            return await load_payload(paper, db, stored_text=stored, on_step=on_step)

    loaded = await asyncio.gather(*[_load(p) for p in readable], return_exceptions=True)

    pool: list[dict] = []
    seen: set[tuple] = set()
    papers_read: list[dict] = []

    for paper, result in zip(readable, loaded):
        if isinstance(result, BaseException):
            logger.warning("[deep-read] %s failed to index: %r", paper.id, result)
            skipped.append({"title": paper.title, "reason": "could not be read"})
            continue
        payload, _ = result
        papers_read.append({"id": str(paper.id), "title": paper.title})

        # Tier 2. Round-robin over questions rather than draining question 1 first,
        # so the per-paper cap is spent evenly across what was asked instead of
        # letting the first sub-question consume the whole paper's allowance.
        per_question: list[list[dict]] = []
        for question, qvec in zip(questions, question_vectors):
            _, candidates = await asyncio.to_thread(
                retrieve_sections, payload, qvec, question, None,
                settings.deep_read_chunks_per_query,   # tier 1
            )
            per_question.append([{**c, "_question": question} for c in candidates])

        taken = 0
        for rank in range(settings.deep_read_chunks_per_query):
            if taken >= settings.deep_read_chunks_per_paper:
                break
            for candidates in per_question:
                if taken >= settings.deep_read_chunks_per_paper:
                    break
                if rank >= len(candidates):
                    continue
                chunk = candidates[rank]
                key = _dedupe_key(str(paper.id), chunk)
                if key in seen:
                    continue
                seen.add(key)
                pool.append({**chunk, "_paper_id": str(paper.id),
                             "_paper_title": paper.title})
                taken += 1

    if not pool:
        return {"questions": questions, "papers_read": papers_read,
                "skipped": skipped, "chunks": [],
                "budget_remaining": remaining, "budget_exhausted": False}

    # Tier 3. Scales with the papers actually read instead of a flat constant: 12
    # was the right ceiling for a 5-paper pool and the wrong one for a single
    # attached PDF, which used to compete for a budget meant to be split five ways.
    call_cap = min(settings.deep_read_max_chunks,
                   settings.deep_read_chunks_per_paper * max(1, len(papers_read)))

    # ONE rerank over the merged pool, scored against the task rather than any
    # single sub-question — the task is what the caller is actually serving, and
    # per-question reranking would be one hosted call per question per paper.
    if settings.rerank_enabled and settings.rerank_api_key and len(pool) > call_cap:
        await step("Reranking", f"Scoring {len(pool)} passages against the task…", "var(--accent-2)")
        try:
            pool = await rerank_chunks(task, pool, call_cap)
        except Exception as e:
            logger.warning("[deep-read] rerank failed, using hybrid order: %r", e)
            pool = pool[:call_cap]
    else:
        pool = pool[:call_cap]

    built = [
        {
            "paper_id": c["_paper_id"],
            "paper_title": c["_paper_title"],
            "section": c.get("name", ""),
            "pages": [c.get("page_start"), c.get("page_end")],
            "answers": c["_question"],
            "text": (c.get("text") or "")[: settings.deep_read_chunk_chars],
        }
        for c in pool
    ]

    # Tier 4. Trim to what this call may take, highest-ranked first, so a
    # partially-funded read returns its best passages rather than failing whole.
    #
    # Two bounds apply. `remaining` is the turn's; `allowance` reserves room for
    # the reads that come after this one — without it the first broad call can
    # swallow the turn and every follow-up comes back empty, which is exactly when
    # a model starts answering from memory. Floored at one paper's worth so a late
    # call is never too small to be worth making.
    allowance = min(remaining,
                    max(_paper_cost(), int(remaining * settings.deep_read_call_budget_fraction)))

    kept: list[dict] = []
    spent = 0
    for c in built:
        # Charge the SERIALIZED chunk: the UUID, title, section, page span and
        # sub-question are ~11% of what actually goes on the wire, and metering
        # only `text` understated every read by that much.
        size = len(json.dumps(c))
        # Always keep at least one passage: a read that indexed a paper and paid
        # for a rerank should never come back empty over a few hundred characters.
        if kept and spent + size > allowance:
            break
        kept.append(c)
        spent += size
    truncated_by_budget = len(kept) < len(built)
    chunks = kept
    _charge_turn_budget(budget_key, spent)
    await step("Read", f"{len(chunks)} passage(s) from {len(papers_read)} paper(s)", "var(--ok)")
    logger.info(
        "[deep-read] task=%r papers=%d questions=%d pool=%d returned=%d "
        "cap=%d spent=%d left=%d%s",
        task[:120], len(papers_read), len(questions), len(seen), len(chunks),
        call_cap, spent, turn_budget_remaining(budget_key),
        " TRUNCATED-BY-BUDGET" if truncated_by_budget else "",
    )
    return {"questions": questions, "papers_read": papers_read,
            "skipped": skipped, "chunks": chunks,
            "budget_remaining": turn_budget_remaining(budget_key),
            "budget_exhausted": truncated_by_budget}


async def stream_steps(coro):
    """Run a deep-read coroutine, yielding its progress steps as they happen.

    Bridges the callback-style `on_step` to a generator, for SSE endpoints that
    must `yield` progress downstream and so cannot pass a callback that awaits a
    send. Yields ``(label, message, color)`` tuples, then finally
    ``("__result__", value)`` carrying the coroutine's return value.

    `coro` is a one-argument callable taking the `on_step` to use, e.g.::

        async for label, message, color in stream_steps(
            lambda step: retrieve_paper_context(paper, db, q, on_step=step)
        ):
            ...

    Exceptions from the coroutine propagate at the final await, so a caller's
    existing try/except keeps working unchanged.
    """
    queue: asyncio.Queue = asyncio.Queue()

    async def on_step(label: str, message: str, color: str) -> None:
        await queue.put((label, message, color))

    task = asyncio.ensure_future(coro(on_step))
    try:
        while True:
            getter = asyncio.ensure_future(queue.get())
            done, _ = await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED)
            if getter in done:
                yield getter.result()
                continue
            # The pipeline finished; stop waiting on a step that may never come.
            getter.cancel()
            break
        # Flush steps queued between the last drain and completion.
        while not queue.empty():
            yield queue.get_nowait()
        yield ("__result__", await task)
    finally:
        # A consumer that breaks out early (client disconnect) must not leave the
        # pipeline running detached.
        if not task.done():
            task.cancel()


def format_context(chunks: list[dict]) -> tuple[str, dict[int, dict]]:
    """Label passages ``[S1] [S2] …`` for citation, returning ``(text, by_n)``.

    The numbering is load-bearing: the client turns each [Sn] marker in the answer
    into a jump-to-passage click, and `build_answer_sources` resolves markers back
    through this same map. Both chat paths built it inline and had to agree; now
    they can't drift.
    """
    by_n = {i: s for i, s in enumerate(chunks, 1)}
    text = "\n\n---\n\n".join(
        f"[S{i} · {s['name'].upper()}]\n{s['text']}" for i, s in by_n.items()
    )
    return text, by_n
