"""ChatOpenAI with a stall limit that recovers instead of just failing."""
from __future__ import annotations

import logging
from typing import Any

from langchain_openai import ChatOpenAI
from langchain_openai.chat_models._client_utils import StreamChunkTimeoutError

from app.config import settings

logger = logging.getLogger("services.llm")


class StreamingChatOpenAI(ChatOpenAI):
    """Retries ONCE when the provider accepts a request and then sends nothing.

    OpenRouter holds such a connection open with keep-alive comments, so neither the
    client's read timeout nor its connection retries notice; the chunk timeout does,
    but only by raising. Before the first chunk a retry is invisible to the user and
    usually lands on a healthy provider. After it, text is already on screen and a
    retry would repeat it, so the error stands.

    With `keep_reasoning`, the thinking OpenRouter sends beside the answer is kept in
    `additional_kwargs["reasoning_content"]`. LangChain drops that field otherwise.
    """

    keep_reasoning: bool = False

    def _convert_chunk_to_generation_chunk(self, chunk: dict, *args: Any, **kwargs: Any):
        out = super()._convert_chunk_to_generation_chunk(chunk, *args, **kwargs)
        if out is not None and self.keep_reasoning:
            choices = chunk.get("choices") or [{}]
            said = (choices[0].get("delta") or {}).get("reasoning")
            if isinstance(said, str) and said:
                out.message.additional_kwargs["reasoning_content"] = said
        return out

    async def _astream(self, *args: Any, **kwargs: Any):
        for attempt in (1, 2):
            started = False
            try:
                async for chunk in super()._astream(*args, **kwargs):
                    started = True
                    yield chunk
                return
            except StreamChunkTimeoutError:
                if started or attempt == 2:
                    raise
                logger.warning("[llm] %s sent nothing for %.0fs, retrying once",
                               self.model_name, settings.llm_stall_timeout_s)


def build_chat_llm(
    model: str, *, max_tokens: int, reasoning: bool | None = None, callbacks: list | None = None,
    keep_reasoning: bool = False,
) -> ChatOpenAI:
    """The agents' streaming chat client: provider routing + stall handling."""
    from app.services.openrouter_extras import openrouter_extra_body

    extras = openrouter_extra_body(model, reasoning=reasoning)
    return StreamingChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=max_tokens,
        stream_chunk_timeout=settings.llm_stall_timeout_s,
        callbacks=callbacks,
        keep_reasoning=keep_reasoning,
        **({"extra_body": extras} if extras else {}),
    )
