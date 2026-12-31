import json

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

from app.agent.state import AgentState
from app.config import settings
from app.services.openrouter_extras import openrouter_extra_body

# Reasoning OFF: this returns a small JSON routing verdict under a 512-token cap. With
# chain-of-thought on (deepseek-v4's default) the reasoning could use up the cap, the
# JSON arrived truncated, and the turn paid for a second, far dearer fallback call.
llm = ChatOpenAI(
    model=settings.light_model,
    api_key=settings.openrouter_api_key,
    base_url=settings.openrouter_base_url,
    max_tokens=512,
    extra_body=openrouter_extra_body(settings.light_model, reasoning=False) or None,
)

# Short replies that resume a HITL pause card. Only honored when
# state.search_session_summary is set AND the instruction is ≤ 3 words.
_PAUSE_A_KEYWORDS = {"a", "write", "write it", "go", "proceed", "ok", "yes"}
_PAUSE_B_KEYWORDS = {"b", "continue", "keep searching", "more", "search more"}

# Short replies that resume a truncated-output edit. Only honored when
# state.truncated_response is set AND the instruction is ≤ 3 words.
_CONTINUE_KEYWORDS = {"continue", "keep going", "go on", "resume", "finish it", "next"}


def _record_metrics(state: AgentState, response, label: str) -> None:
    """Fold a classifier call into the turn's METRICS line.

    Counted as a tool call under its own label as well as an LLM call, so the
    cost table shows how often the classifier ran at all and how often it needed
    the expensive Sonnet retry. Never raises — a metrics miss must not fail a turn.
    """
    try:
        from app.agent import turn_metrics
        from app.services.prompt_cache import cache_stats

        project_id = state.get("project_id") or ""
        usage = getattr(response, "usage_metadata", None) or {}
        cs = cache_stats(response)
        turn_metrics.llm_call(
            project_id,
            tokens_in=int(usage.get("input_tokens") or 0),
            tokens_out=int(usage.get("output_tokens") or 0),
            cache_read=cs["cache_read"], cache_write=cs["cache_write"],
        )
        turn_metrics.tool_call(project_id, label)
    except Exception:
        pass


async def _detect_mentioned_file(instruction: str, state: AgentState) -> str | None:
    """Return the project file whose path/basename is named in the instruction.

    Lets a user say "edit conference.tex" while a different file is active and
    still target the named file. Matching requires the extension (e.g.
    "conference.tex"), so a bare word like "references" won't match
    "references.bib" by accident. Longest match wins so a full relative path
    ("chapters/intro.tex") beats a basename ("intro.tex").
    """
    instr = (instruction or "").lower()
    if not instr:
        return None
    from app.services import file_store
    try:
        files = await file_store.alist_files(state["user_id"], state["project_id"])
    except Exception:
        return None

    best: str | None = None
    best_len = 0
    for f in files:
        path = f.get("path") if isinstance(f, dict) else None
        if not path:
            continue
        basename = path.rsplit("/", 1)[-1]
        for candidate in (path, basename):
            if candidate.lower() in instr and len(candidate) > best_len:
                best, best_len = path, len(candidate)
    return best

SYSTEM_PROMPT = """You are a LaTeX document editor assistant. Given a user instruction and the document's structure, classify the request.

Respond with ONLY a JSON object (no markdown, no explanation):

{
  "actions": [
    {
      "type": "modify" or "question" or "cite",
      "scope": "local" or "global",
      "sections": ["Section Name 1", "Section Name 2"],
      "include_preamble": true or false
    }
  ],
  "confidence": "high" or "low",
  "clarification": null or "question to ask the user"
}

Rules:
- "type": "modify" = user wants to change/add/remove content. "question" = user is asking about the document. "cite" = user wants to find papers, add citations, or write content with references.
- "scope": "local" = change affects specific sections only. "global" = change affects the whole document (e.g., renaming a variable everywhere, rewriting style).
- "sections": list the section TITLES that need to be read/modified. Use exact titles from the skeleton.
- "include_preamble": true if the change involves packages, \\newcommand, document class, or adding new environments.
- "confidence": "low" if the instruction is ambiguous (e.g., "remove that section" without specifying which one).
- "clarification": if confidence is low, write a short question to ask the user.
- An instruction can have multiple actions (e.g., "explain X and fix it" = question + modify).
- For "question" type, list the sections the user is asking about.
- If unsure which sections, set scope to "global".
- Use "cite" when the user asks to: find papers, cite a claim, add references, find related work, write with citations, search for academic papers, look up a paper's abstract/details/results/methodology, describe a specific paper, or find information about a paper. If the user mentions @google_scholar anywhere, always use "cite".
- If the instruction contains demonstratives like "that", "those", "the one above", "what you generated", "your previous response", "the one we discussed": resolve them against the most recent AI message in the conversation history. Do NOT mark these as low-confidence — confidence is "high" when the referent is clear from prior turns. If the user asks to add/include/use prior search results, classify as "cite" so the tool agent (which has the search_papers from the prior turn) handles it."""


async def parse_instruction(state: AgentState) -> dict:
    skeleton = state.get("skeleton") or "No skeleton available"
    ref_map = state.get("ref_map_summary") or "No references"
    instruction = state["user_instruction"]

    # ── Truncation-resume routing (Step 5 of the 32K plan) ────────────────
    # If the prior turn was cut off at max_tokens, state.truncated_response
    # carries the partial output. A short "continue"-style reply routes back
    # to modify_latex with the partial injected as continuation context;
    # longer replies fall through to normal classification.
    truncated = state.get("truncated_response")
    if truncated:
        instruction_lc = instruction.strip().lower()
        if len(instruction_lc.split()) <= 3 and instruction_lc in _CONTINUE_KEYWORDS:
            print(f"[PARSE] Truncation resume: continuing prior edit")
            return {
                "classification": {
                    "actions": [{
                        "type": "modify",
                        "scope": "global",
                        "sections": [],
                        "include_preamble": False,
                    }],
                    "confidence": "high",
                    "clarification": None,
                    # Signal to modify_latex that this is a continuation
                    "is_continuation": True,
                },
                "parsed_intent": "modify",
                # Keep truncated_response set — modify_latex reads it then clears it
            }

    # ── Step 3e: HITL pause-card resume routing ────────────────────────────
    # If the prior turn ended in a sufficiency / recursion-limit pause card,
    # state.search_session_summary will be hydrated from the checkpoint.
    # Short A/B replies bypass the classifier and route directly; longer
    # messages fall through to C (normal classification, summary cleared).
    pause_summary = state.get("search_session_summary")
    if pause_summary:
        instruction_lc = instruction.strip().lower()
        if len(instruction_lc.split()) <= 3:
            if instruction_lc in _PAUSE_A_KEYWORDS:
                print(f"[PARSE] Pause-card resume: A (write with current papers)")
                return {
                    "classification": {
                        "actions": [{
                            "type": "modify",
                            "scope": "global",
                            "sections": [],
                            "include_preamble": False,
                        }],
                        "confidence": "high",
                        "clarification": None,
                    },
                    "parsed_intent": "modify",
                    # Consumed — clear so the card doesn't re-fire
                    "search_session_summary": None,
                }
            if instruction_lc in _PAUSE_B_KEYWORDS:
                print(f"[PARSE] Pause-card resume: B (continue searching)")
                return {
                    "classification": {
                        "actions": [{
                            "type": "cite",
                            "scope": "global",
                            "sections": [],
                            "include_preamble": False,
                        }],
                        "confidence": "high",
                        "clarification": None,
                    },
                    "parsed_intent": "cite",
                    # Keep summary for one more turn so tool_agent can inject it,
                    # then tool_agent clears it on return (Step 3b/3c).
                }
        # C path: free-text. Clear the summary here so it doesn't leak across
        # unrelated turns; prior_papers / prior_queries are already injected
        # by tool_agent's Step 2 block if the C reply routes to citation.
        print(f"[PARSE] Pause-card resume: C (free-text — '{instruction[:40]}')")
        # Fall through to normal classifier below; clear via the return at end.

    context_parts = []

    # Conversation context for follow-up resolution. _build_conv_context handles
    # both the rolling summary (turn ≥ 5) and the sliding window of recent
    # messages. Tight truncation (400 chars/msg) keeps the gist for routing
    # decisions without exploding the classifier's input — generally follow-ups
    # only reference the last 2-3 turns.
    from app.agent.graph import _build_conv_context
    conv_ctx = _build_conv_context(state, max_messages=10, truncate_chars=400)
    if conv_ctx:
        context_parts.append(conv_ctx + "\n")

    context_parts.append(f"Document structure:\n{skeleton}")
    if ref_map and ref_map != "No references":
        context_parts.append(f"\n{ref_map}")
    if state.get("comment_line"):
        context_parts.append(
            f"\nComment on line {state['comment_line']}: \"{state.get('comment_text', '')}\""
        )
    elif state.get("selected_text"):
        context_parts.append(f"\nUser selected text:\n```\n{state['selected_text']}\n```")

    user_msg = "\n".join(context_parts) + f"\n\nInstruction: {instruction}"

    # Let classifier know attachments provide context (avoid low confidence)
    attachments = state.get("attachments") or []
    if attachments:
        att_desc = ", ".join(f"{a.get('file_type')}: {a.get('filename')}" for a in attachments)
        user_msg += f"\n\n[Attached: {att_desc}. Attachment provides visual context — treat instruction as high confidence.]"

    msgs = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=user_msg),
    ]

    response = await llm.ainvoke(msgs)
    raw = (response.content or "").strip()

    # Track usage
    from app.services.usage_tracker import track_llm_response
    await track_llm_response("writing", "parse_instruction", settings.light_model, response)
    _record_metrics(state, response, "parse_instruction")

    # Parse JSON
    classification = None
    def _try_parse(text: str) -> dict | None:
        t = text.strip()
        if t.startswith("```"):
            t = "\n".join(t.split("\n")[1:])
            if t.endswith("```"):
                t = t[:-3]
        try:
            return json.loads(t)
        except json.JSONDecodeError:
            pass
        # Tolerant: the model often wraps the JSON in prose ("Here's the JSON: {…}").
        # Pull the first balanced {…} object and retry before paying for a Sonnet fallback.
        if "{" in t and "}" in t:
            try:
                return json.loads(t[t.index("{"): t.rindex("}") + 1])
            except json.JSONDecodeError:
                return None
        return None

    classification = _try_parse(raw)

    # If JSON parse failed and model is DeepSeek, retry with Sonnet
    if classification is None:
        print(f"[PARSE] JSON parse failed with {settings.light_model}, retrying with {settings.fallback_model}...")
        fallback_llm = ChatOpenAI(
            model=settings.fallback_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=512,
        )
        try:
            response = await fallback_llm.ainvoke(msgs)
            raw = (response.content or "").strip()
            classification = _try_parse(raw)
            await track_llm_response("writing", "parse_instruction", settings.fallback_model, response)
            # The expensive half of the classifier. A live run measured this
            # retry at 5.26 credits against 0.63 for the first attempt — an 8x
            # spike on a routing call — and it was invisible in METRICS.
            _record_metrics(state, response, "parse_instruction_fallback")
        except Exception as e:
            print(f"[FALLBACK] Fallback also failed: {e}")

    # Final fallback: default to global modify
    if classification is None:
        print(f"[PARSE] JSON parse failed, falling back to global modify. Raw: {raw[:200]}")
        classification = {
            "actions": [{"type": "modify", "scope": "global", "sections": [], "include_preamble": False}],
            "confidence": "high",
            "clarification": None,
        }

    # Extract intent for backward compat
    actions = classification.get("actions", [])
    first_action = actions[0] if actions else {"type": "modify"}
    intent = first_action.get("type", "modify")

    usage = response.usage_metadata or {}
    print(f"[PARSE] Intent: {intent} | Scope: {first_action.get('scope', '?')} | Sections: {first_action.get('sections', [])} | Confidence: {classification.get('confidence', '?')} | Tokens: in={usage.get('input_tokens', '?')} out={usage.get('output_tokens', '?')}")

    # A filename named in the instruction (e.g. "edit conference.tex") steers
    # routing + the file editor agent even when a different file is active.
    mentioned_file_path = await _detect_mentioned_file(instruction, state)
    result: dict = {
        "classification": classification,
        "parsed_intent": intent,
        "mentioned_file_path": mentioned_file_path,
    }
    # C-path cleanup: if we were in a pause and the user typed free-text, clear
    # the summary so subsequent unrelated turns don't keep seeing it.
    if pause_summary:
        result["search_session_summary"] = None
    return result
