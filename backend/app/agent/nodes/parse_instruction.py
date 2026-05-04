import json

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

from app.agent.state import AgentState
from app.config import settings

llm = ChatOpenAI(
    model=settings.light_model,
    api_key=settings.openrouter_api_key,
    base_url=settings.openrouter_base_url,
    max_tokens=512,
)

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
- Use "cite" when the user asks to: find papers, cite a claim, add references, find related work, write with citations, search for academic papers, look up a paper's abstract/details/results/methodology, describe a specific paper, or find information about a paper. If the user mentions @google_scholar anywhere, always use "cite"."""


async def parse_instruction(state: AgentState) -> dict:
    skeleton = state.get("skeleton") or "No skeleton available"
    ref_map = state.get("ref_map_summary") or "No references"
    instruction = state["user_instruction"]

    context_parts = []

    # Inject conversation summary for follow-up understanding
    summary = state.get("conversation_summary")
    if summary:
        context_parts.append(f"Conversation history summary:\n{summary}\n")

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

    return {
        "classification": classification,
        "parsed_intent": intent,
    }
