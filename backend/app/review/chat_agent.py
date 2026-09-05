"""Review chat agent — classify query, optionally retrieve context, answer.

Flow:
  1. Classify query (Gemini Flash): "general" vs "review"
  2. If "review": hybrid search for relevant chunks
  3. Build prompt with review summary + retrieved context (if any)
  4. Stream answer (DeepSeek V3.2 / configurable)
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, AIMessage
from langchain_openai import ChatOpenAI

from app.agent.attachments import format_attachment_blocks, image_content_parts
from app.config import settings
from app.review.context_retriever import retrieve_context

logger = logging.getLogger("review.chat_agent")

CHAT_LOGS_DIR = Path(__file__).resolve().parents[2] / "logs" / "review_chat"


class ChatLogger:
    """Appends chat interactions to a single log file per user+review."""

    def __init__(self, review_id: str, user_id: str):
        self.enabled = settings.debug_log
        self._fh = None
        if not self.enabled:
            return
        CHAT_LOGS_DIR.mkdir(parents=True, exist_ok=True)
        filename = f"{review_id[:12]}_{user_id[:8]}.log"
        self.path = CHAT_LOGS_DIR / filename
        self._fh = open(self.path, "a", encoding="utf-8")  # noqa: SIM115
        # Write header only if file is new
        if self.path.stat().st_size == 0:
            self._write(
                f"{'='*78}\n"
                f"REVIEW CHAT LOG\n"
                f"  Review ID : {review_id}\n"
                f"  User ID   : {user_id}\n"
                f"  Started   : {datetime.now(timezone.utc).isoformat()}\n"
                f"{'='*78}\n"
            )

    def _ts(self) -> str:
        return datetime.now(timezone.utc).strftime("%H:%M:%S")

    def _write(self, text: str) -> None:
        if self._fh:
            self._fh.write(text + "\n")
            self._fh.flush()

    def log_query(self, query: str, classification: str) -> None:
        self._write(
            f"\n{'─'*78}\n"
            f"[{self._ts()}] USER QUERY\n"
            f"  Classification: {classification}\n"
            f"  Query: {query}\n"
        )

    def log_retrieved_chunks(self, chunks: list[dict]) -> None:
        self._write(f"\n[{self._ts()}] RETRIEVED CONTEXT ({len(chunks)} chunks)")
        for c in chunks:
            ctype = c.get("type", "?")
            cid = c.get("id", "?")
            text = c.get("text", "")[:200]
            self._write(f"  [{ctype}] {cid}: {text}{'…' if len(c.get('text', '')) > 200 else ''}")

    def log_system_prompt(self, prompt: str) -> None:
        self._write(
            f"\n[{self._ts()}] SYSTEM PROMPT ({len(prompt)} chars)\n"
            f"  ┌{'─'*74}┐\n"
            + "\n".join(f"    {line}" for line in prompt[:2000].splitlines()) +
            f"\n  └{'─'*74}┘"
        )

    def log_history(self, messages: list[BaseMessage]) -> None:
        self._write(f"\n[{self._ts()}] CONVERSATION HISTORY ({len(messages)} messages)")
        for m in messages:
            role = "USER" if isinstance(m, HumanMessage) else "AI"
            content = m.content[:150] + "…" if len(m.content) > 150 else m.content
            self._write(f"  [{role}] {content}")

    def log_response(self, response: str, elapsed_s: float) -> None:
        self._write(
            f"\n[{self._ts()}] RESPONSE ({len(response)} chars, {elapsed_s:.1f}s)\n"
            f"  ┌{'─'*74}┐\n"
            + "\n".join(f"    {line}" for line in response[:3000].splitlines()) +
            f"\n  └{'─'*74}┘"
        )

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None

# ── System prompt (uses string concatenation, NOT .format(), to avoid LaTeX brace issues) ──

SYSTEM_BASE = """You are a review assistant for academic papers. You have access to a complete
peer review of the user's paper, including findings, benchmark papers, and venue expectations.

FORMATTING RULES (CRITICAL — follow exactly):
- ALWAYS respond in pure Markdown. NEVER output raw LaTeX commands in prose.
- For inline math: $x^2$, $\\sigma^2$, $\\mathcal{L}$
- For display math: $$E = mc^2$$ (on its own line)
- NEVER use \\[ \\], \\( \\), \\begin{equation}, \\textbf{}, \\emph{}, \\section{}, \\begin{itemize} in your response text.
- Use Markdown equivalents: **bold** not \\textbf{}, *italic* not \\emph{}, ## Heading not \\section{}, - bullet not \\item
- When showing LaTeX code that the user should copy into their paper, ALWAYS wrap it in a fenced code block:
  ```latex
  \\section{Threat Model}
  ...
  ```
- Tables: use Markdown tables with | column | headers |
- NEVER mix raw LaTeX commands with explanation text. Explanation = Markdown. Code to copy = fenced block.

Guidelines:
- Reference specific findings by ID (F1, F2, etc.) when relevant
- Cite benchmark papers by ID ([B3], [PL1]) when they support your answer
- Suggest concrete, actionable fixes — show what to write, not just what to do
- Calibrate suggestions to the venue's standards and expectations
- If the user asks about something not in the review, say so honestly
- Be specific — reference exact sections, equations, and tables from the paper
- When suggesting fixes, explain WHY the fix addresses the reviewer's concern
- For general greetings or non-review questions, respond naturally and briefly"""

CLASSIFIER_PROMPT = """Classify this user message as either "general" or "review".

"general" = greetings, thanks, small talk, off-topic questions (hello, thanks, how are you, what can you do)
"review" = anything about the paper, findings, benchmarks, methodology, fixes, sections, equations, scores

Respond with ONLY one word: general or review"""


# ── Query classifier ─────────────────────────────────────────────────────────

async def _classify_query(query: str) -> str:
    """Classify query as 'general' or 'review' using lightweight model."""
    llm = ChatOpenAI(
        model=settings.chat_router_model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=10,
    )
    try:
        response = await llm.ainvoke([
            SystemMessage(content=CLASSIFIER_PROMPT),
            HumanMessage(content=query),
        ])
        result = (response.content or "").strip().lower()
        classification = "general" if "general" in result else "review"
        logger.info("[review-chat] Classified '%s' as: %s", query[:50], classification)

        from app.services.usage_tracker import track_llm_response
        await track_llm_response("review", "review_chat_classify", settings.chat_router_model, response)

        return classification
    except Exception as e:
        logger.warning("[review-chat] Classification failed: %s — defaulting to 'review'", e)
        return "review"


# ── Post-processing: catch raw LaTeX in output ────────────────────────────────

import re as _re

_LATEX_BLOCK_PATTERNS = [
    _re.compile(r"(\\begin\{(?:equation|align|gather|itemize|enumerate|document|figure|table)\*?\}[\s\S]*?\\end\{(?:equation|align|gather|itemize|enumerate|document|figure|table)\*?\})", _re.MULTILINE),
    _re.compile(r"(\\(?:section|subsection|subsubsection)\{[^}]+\})", _re.MULTILINE),
]


def _postprocess_response(text: str) -> str:
    """Wrap any raw LaTeX blocks that escaped into prose as fenced code blocks."""
    # Don't touch text already inside code blocks
    parts = text.split("```")
    for i in range(0, len(parts), 2):  # only process non-code parts (even indices)
        if i >= len(parts):
            break
        segment = parts[i]
        for pattern in _LATEX_BLOCK_PATTERNS:
            segment = pattern.sub(r"\n```latex\n\1\n```\n", segment)
        # Convert stray \textbf{} and \emph{} to markdown
        segment = _re.sub(r"\\textbf\{([^}]+)\}", r"**\1**", segment)
        segment = _re.sub(r"\\emph\{([^}]+)\}", r"*\1*", segment)
        segment = _re.sub(r"\\item\s+", r"- ", segment)
        # Convert \[ \] to $$ $$
        segment = _re.sub(r"\\\[", r"$$", segment)
        segment = _re.sub(r"\\\]", r"$$", segment)
        # Convert \( \) to $ $
        segment = _re.sub(r"\\\(", r"$", segment)
        segment = _re.sub(r"\\\)", r"$", segment)
        parts[i] = segment
    return "```".join(parts)


# ── Context formatter ─────────────────────────────────────────────────────────

def _format_chunks(chunks: list[dict]) -> str:
    """Format retrieved chunks into a context string."""
    parts = []
    for c in chunks:
        ctype = c.get("type", "")
        if ctype == "paper_paragraph":
            parts.append(f"[Paper §{c.get('section', '?')}] {c['text']}")
        elif ctype == "finding":
            fid = c.get("id", "").replace("finding:", "")
            sev = c.get("severity", "")
            fix = c.get("fixability", "")
            parts.append(f"[{fid}, {sev}, {fix}] {c['text']}")
        elif ctype == "benchmark":
            bid = c.get("id", "").replace("benchmark:", "")
            parts.append(f"[{bid}] {c['text']}")
        elif ctype == "strength":
            sid = c.get("id", "").replace("strength:", "")
            parts.append(f"[{sid}] {c['text']}")
        elif ctype == "meta":
            parts.append(f"[Meta] {c['text']}")
    return "\n\n".join(parts) if parts else ""


def _build_system_prompt(review_summary: str, retrieved_context: str) -> str:
    """Build system prompt using string concatenation (safe for LaTeX braces)."""
    prompt = SYSTEM_BASE

    if review_summary:
        prompt += "\n\n--- REVIEW SUMMARY ---\n" + review_summary

    if retrieved_context:
        prompt += "\n\n--- RELEVANT CONTEXT (retrieved for this question) ---\n" + retrieved_context

    return prompt


# ── Main streaming function ───────────────────────────────────────────────────

async def run_review_chat_stream(
    review_id: str,
    user_id: str,
    user_message: str,
    knowledge_base: dict,
    review_data: dict,
    review_summary: str,
    history: list[BaseMessage] | None = None,
    on_token=None,
    attachments: list[dict] | None = None,
) -> str:
    """Run the review chat agent with token-by-token streaming.

    1. Classify query (Gemini Flash)
    2. If "review": retrieve context via hybrid search
    3. Build prompt and stream answer (Sonnet 5)

    ``attachments``: per-message file uploads (writing-chat wire shape, already
    retrieval-prepared by the transport). Transient — never persisted to
    ReviewChatMessage. An image forces the vision model (chat_answer_model
    rejects image input).
    """
    clog = ChatLogger(review_id, user_id)
    t0 = time.monotonic()

    try:
        # Step 1: Classify. An attachment-heavy message with thin text ("look at
        # this figure") would misclassify as "general" and skip KB retrieval —
        # give the classifier the filenames (only; they are never persisted).
        classify_input = user_message
        if attachments:
            names = ", ".join(a.get("filename", "file") for a in attachments)
            classify_input = f"{user_message}\n(User attached files: {names})"
        query_type = await _classify_query(classify_input)
        clog.log_query(user_message, query_type)

        # Step 2: Retrieve context (only for review queries)
        retrieved_context = ""
        chunks: list[dict] = []
        if query_type == "review" and knowledge_base.get("chunks"):
            chunks = await retrieve_context(user_message, knowledge_base, review_data)
            retrieved_context = _format_chunks(chunks)
            clog.log_retrieved_chunks(chunks)
            logger.info("[review-chat] Retrieved %d chunks", len(chunks))
        else:
            logger.info("[review-chat] Skipping retrieval for '%s' query", query_type)

        # Step 3: Build system prompt (string concatenation — safe for LaTeX braces)
        system = _build_system_prompt(
            review_summary if query_type == "review" else "",
            retrieved_context,
        )
        clog.log_system_prompt(system)

        # Build history
        history_messages: list[BaseMessage] = []
        for m in (history or [])[-8:]:
            if isinstance(m, HumanMessage):
                history_messages.append(m)
            elif isinstance(m, AIMessage):
                content = m.content[:500] + "..." if len(m.content) > 500 else m.content
                history_messages.append(AIMessage(content=content))

        clog.log_history(history_messages)

        # Per-message attachments: blocks appended to the user text; images ride
        # as multimodal parts. History stays untouched (attachments are per-turn).
        user_text = user_message
        for _att_block in format_attachment_blocks(attachments, flavor="chat"):
            user_text += f"\n\n{_att_block}"
        image_parts = image_content_parts(attachments or [])
        if image_parts:
            human_msg = HumanMessage(content=[{"type": "text", "text": user_text}, *image_parts])
        else:
            human_msg = HumanMessage(content=user_text)

        final_messages = [SystemMessage(content=system)] + history_messages + [human_msg]

        # Step 4: Stream LLM response. chat_answer_model (DeepSeek) rejects image
        # input — swap to the vision model when the turn carries images, and bill
        # under whichever model actually ran (see record_usage below).
        answer_model = settings.vision_model if image_parts else settings.chat_answer_model
        llm = ChatOpenAI(
            model=answer_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=2048,
        )

        full_response = ""
        async for chunk in llm.astream(final_messages):
            token = chunk.content or ""
            if token:
                full_response += token
                if on_token:
                    await on_token(token)

        # Post-process: fix any raw LaTeX that escaped the prompt instructions
        full_response = _postprocess_response(full_response)

        elapsed = time.monotonic() - t0
        clog.log_response(full_response, elapsed)

        # Track usage (estimate from text lengths — streaming doesn't provide exact counts)
        from app.services.usage_tracker import record_usage, usage_user_id_ctx
        uid = usage_user_id_ctx.get() or user_id
        input_est = sum(len(str(m.content)) for m in final_messages) // 4
        output_est = len(full_response) // 4
        await record_usage(uid, None, "review", "review_chat", answer_model, input_est, output_est)

        return full_response
    finally:
        clog.close()
