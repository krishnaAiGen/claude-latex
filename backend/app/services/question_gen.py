"""Turn a task into the questions you'd need answered to do it.

Retrieval has always been driven by the user's raw instruction used as a single
query. That works for "what learning rate did they use" and fails for everything
people actually ask an editor agent: "write the related-work section", "make a
deck from this paper". Those are tasks, not queries — embedding them retrieves
passages about the *shape* of the request rather than its subject matter.

So: one cheap LLM call decomposes the task into the sub-questions that would have
to be answered to carry it out, and each becomes its own retrieval query. Every
question is embedded in ONE batch by the caller and fanned out across papers, so
the marginal cost of a question is a local cosine pass, not an API call.

Never fatal. Any failure — bad JSON, timeout, no key — falls back to the raw task
as a single question, which is exactly the previous behaviour.
"""
from __future__ import annotations

import json
import logging
import re

from app.config import settings

logger = logging.getLogger("services.question_gen")

_SYSTEM = """You turn a writing or research TASK into the specific questions that must be answered to carry it out, so each can be looked up in the source papers.

Rules:
- Return questions you would need ANSWERED FROM THE PAPERS. Not questions about how to write, structure or format anything.
- Each question must stand alone as a search query — no "it", "this paper", "the above". Name the subject.
- Cover DIFFERENT facets. Two rephrasings of the same question waste a retrieval.
- Prefer concrete over abstract: "what datasets were used for evaluation" beats "what about the experiments".
- If the task names specific things (a method, a metric, a dataset), put them in the questions verbatim — retrieval is lexical as well as semantic.

Return ONLY a JSON object: {"questions": ["...", "..."]}"""


def _fallback(task: str) -> list[str]:
    """Previous behaviour: the raw task as one query."""
    cleaned = (task or "").strip()
    return [cleaned] if cleaned else []


def _parse(raw: str, limit: int) -> list[str]:
    """Pull the question list out of a model response, tolerating fenced JSON."""
    txt = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    if "{" in txt:  # tolerate prose around the JSON
        txt = txt[txt.index("{"): txt.rindex("}") + 1]
    data = json.loads(txt)
    out: list[str] = []
    seen: set[str] = set()
    for q in data.get("questions") or []:
        if not isinstance(q, str):
            continue
        q = q.strip()
        key = q.lower()
        if q and key not in seen:
            seen.add(key)
            out.append(q)
    return out[:limit]


async def generate_questions(
    task: str,
    *,
    context: str = "",
    max_questions: int | None = None,
    model: str | None = None,
) -> list[str]:
    """Sub-questions to retrieve for, to accomplish `task`.

    `context` is optional grounding — the titles of the candidate papers, the
    section being written — which keeps questions on-subject rather than generic.
    Always returns at least one question; on any failure that is `task` itself.
    """
    task = (task or "").strip()
    if not task:
        return []

    limit = max(1, min(max_questions or settings.deep_read_max_questions,
                       settings.deep_read_max_questions))
    model = model or settings.light_model

    try:
        # Imported lazily: this module is pulled in by agent nodes at import time
        # and shouldn't drag the LLM stack along with it.
        from langchain_core.messages import HumanMessage, SystemMessage
        from app.agent.nodes.modify_latex import _build_llm
        from app.services.usage_tracker import track_llm_response

        prompt = f"TASK:\n{task}"
        if context.strip():
            prompt += f"\n\nAVAILABLE SOURCES:\n{context.strip()}"
        prompt += f"\n\nReturn at most {limit} questions."

        llm = _build_llm(model, reasoning=False)
        resp = await llm.ainvoke(
            [SystemMessage(content=_SYSTEM), HumanMessage(content=prompt)]
        )
        await track_llm_response("research", "deep_read_questions", model, resp)
        questions = _parse(getattr(resp, "content", "") or "", limit)
        if questions:
            logger.info("[question-gen] %d questions for task=%r", len(questions), task[:120])
            return questions
        logger.warning("[question-gen] model returned no usable questions — using raw task")
    except Exception as e:
        logger.warning("[question-gen] failed (%r) — using raw task", e)

    return _fallback(task)
