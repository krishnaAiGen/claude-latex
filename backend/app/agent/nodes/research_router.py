"""Decide WHICH CORPUS a research turn needs, before anything expensive happens.

The problem this solves, measured rather than assumed. Research mode asks the
user to pick min / medium / max, and the tiers conflate two independent axes:
which corpus the answer needs (none / the user's collection / the web / inside a
PDF) and how deep to read. There is consequently no setting that means "use my
papers, don't search the web" — `min` throws the collection away and `medium`
invites the web.

The consequence, from a 42-run battery over the live pipeline:

  * "thanks, that's helpful"      → 197s, searched the web, tried to delete papers
  * "put that into a table"       → 107s, three rounds of searching, no table
  * "what's a p-value?"           → 56s, live web search
  * 5 of 9 queries needing NO corpus at all reached Scholar/OpenAlex.

The cause is structural, not a bad prompt. The planner meta-prompt runs on every
turn and CANNOT say "no research needed": if the model omits a search plan,
`_plan_from_hints` derives one. So a conversational turn gets a research plan,
and the loop dutifully executes it.

So: route first, plan second. One cheap call classifies the corpus, and the
toolset is bound to that answer — `search_and_index` simply is not present on a
turn that needs no literature. Binding is the control; the prompt is not. The
expensive planner then runs only for the routes that involve searching.

Returns None on any failure, and every caller falls back to the user's explicit
tier — so a router outage degrades to today's behaviour rather than breaking.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from openai import AsyncOpenAI

from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body

logger = logging.getLogger("agent.research.router")

# The four corpora a research answer can come from.
NONE = "none"            # model knowledge; no retrieval of any kind
COLLECTION = "collection"  # the papers already indexed for this project
WEB = "web"              # new literature must be acquired
INSIDE = "inside"        # the answer is in the body of a paper we already hold
_ALLOWED = {NONE, COLLECTION, WEB, INSIDE}

ROUTER_PROMPT = """You decide what a research assistant needs in order to answer ONE message. Reply with JSON only.

{"corpus": "none" | "collection" | "web" | "inside", "why": "<one short clause>"}

- "none" — answerable from general knowledge, or it operates on THIS CONVERSATION rather than on literature. Definitions, concepts, explanations of how something works, writing advice, and every follow-up that reformats, shortens, extends or clarifies what was already said ("put that in a table", "shorten that", "what did you mean by X", "thanks"). If the user is reacting to the previous answer rather than asking for new material, it is "none".
- "collection" — answerable from papers already indexed for this project. Anything phrased about "my papers", "the collection", "what I've saved", "based on what I have", or a comparison/summary over papers already gathered.
- "web" — genuinely needs literature not yet held: a new topic, an explicit request to find/search for papers, or a question about what is recent, current, or state of the art.
- "inside" — needs specifics that live in the body of a paper rather than its abstract: exact numbers, datasets, hyperparameters, the steps of a method, what a table or figure reports.

Rules:
- Prefer the CHEAPEST corpus that can actually answer. Searching the web for something the user already has, or for a definition, wastes their time and money.
- A topic sounding academic does not make it "web". "How is federated learning different from distributed training?" is a definition: "none".
- If the message is short, social, or a reaction ("thanks", "great", "ok"), it is "none". Never search on a pleasantry.
- Choose "web" when the user asks for something recent/latest/current, even if the collection has related papers — recency needs fresh acquisition.
- When genuinely torn between "collection" and "web", choose "collection": the loop can escalate to a search if coverage comes back low, but a needless search cannot be undone."""


# Conversational reactions that need no model call at all. The classifier is
# cheap but not free, and "thanks" should not cost a round-trip.
_TRIVIAL_RE = re.compile(
    r"^\s*(thanks?|thank you|thx|ta|cheers|ok(ay)?|got it|great|nice|perfect|"
    r"cool|awesome|good|excellent|yes|no|yep|nope|sure|right|makes sense|"
    r"understood|appreciate it|much appreciated)"
    r"[\s,.!—-]*(that('s| is) (helpful|useful|great|good|clear))?[\s.!]*$",
    re.IGNORECASE,
)


def _trivial(user_instruction: str) -> bool:
    return bool(_TRIVIAL_RE.match(user_instruction or ""))


def _fallback_from_effort(effort: str | None) -> str | None:
    """The tier the user explicitly chose, expressed as a corpus."""
    e = (effort or "").lower()
    if e == "min":
        return NONE
    if e == "max":
        return INSIDE
    return None


async def classify_corpus(
    user_instruction: str,
    chat_history: list | None = None,
    collection_size: int = 0,
    model: str | None = None,
) -> tuple[str, str] | None:
    """(corpus, why) for this turn, or None if the router could not decide.

    `chat_history` matters more here than anywhere else in the pipeline: "put
    that into a table" is only classifiable if you can see that a "that" exists.
    """
    if not settings.research_auto_corpus:
        return None

    text = (user_instruction or "").strip()
    if not text:
        return None
    if _trivial(text):
        return NONE, "conversational reaction, nothing to retrieve"

    if not settings.openrouter_api_key:
        return None

    # Only the last couple of turns: the router decides what KIND of request this
    # is, and older turns push it toward whatever the conversation was about
    # rather than what is being asked now.
    convo = ""
    for m in (chat_history or [])[-2:]:
        role = "User" if m.get("role") == "user" else "Assistant"
        convo += f"{role}: {(m.get('content') or '')[:600]}\n"
    hint = f"\nThe project's collection holds {collection_size} papers." if collection_size else \
           "\nThe project's collection is empty."

    payload = (
        (f"Recent conversation:\n{convo}\n" if convo else "")
        + hint
        + f"\n\nThe message to route:\n{text}"
    )

    client = AsyncOpenAI(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_retries=1,
    )
    model = model or settings.research_router_model
    # Reasoning OFF. The cap is 200 tokens for a one-line JSON verdict; with
    # chain-of-thought on (the default for deepseek-v4) the reasoning ate the whole
    # allowance, the JSON came back cut off, and every turn silently fell back to the
    # full search path — including "what is a p-value?".
    extras = openrouter_extra_body(model, reasoning=False) or {}
    try:
        # wait_for, not the client timeout: OpenRouter sends keep-alive bytes while a
        # provider is queued, which resets a read timeout indefinitely.
        resp = await asyncio.wait_for(client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": ROUTER_PROMPT},
                {"role": "user", "content": payload},
            ],
            max_tokens=settings.research_router_max_tokens,
            temperature=0,
            response_format={"type": "json_object"},
            extra_body=extras or None,
        ), timeout=15)
        raw = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        logger.warning("[research-router] call failed: %s", e)
        return None

    try:
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
        if "{" in raw:
            raw = raw[raw.index("{"): raw.rindex("}") + 1]
        data = json.loads(raw)
    except Exception:
        logger.warning("[research-router] unparseable: %s", raw[:200])
        return None

    corpus = str(data.get("corpus") or "").strip().lower()
    if corpus not in _ALLOWED:
        logger.warning("[research-router] unknown corpus %r", corpus)
        return None
    why = str(data.get("why") or "")[:160]

    # An `inside` route is only meaningful when there is something to read into.
    if corpus == INSIDE and not collection_size:
        corpus = WEB
        why = "nothing indexed to read inside; acquiring first"

    try:
        from app.services.usage_tracker import (
            record_usage, usage_user_id_ctx, usage_project_id_ctx,
        )

        uid = usage_user_id_ctx.get()
        if uid and getattr(resp, "usage", None):
            await record_usage(
                uid, usage_project_id_ctx.get(), "research", "research_router", model,
                resp.usage.prompt_tokens or 0, resp.usage.completion_tokens or 0,
            )
    except Exception:  # billing must never break routing
        pass

    return corpus, why
