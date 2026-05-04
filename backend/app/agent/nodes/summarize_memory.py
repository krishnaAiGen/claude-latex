"""Rolling memory summarization node.

Every 5 turns, Gemini Flash reads the full messages and produces a ~200-word
summary capturing key decisions, preferences, and actions. The summary is
injected into every node's prompt for context continuity.
"""
from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

from app.agent.state import AgentState
from app.config import settings

SUMMARY_PROMPT = """You are a conversation summarizer for a LaTeX paper editing session.

Given the previous summary (if any) and recent conversation messages, produce an updated summary in ~200 words.

Capture:
- What the user asked to do and what was done (sections edited, content added/removed)
- User preferences discovered (writing style, citation format, venue, tone)
- Key decisions made (e.g., "user wants survey-style related work", "all algorithms in one table")
- Papers discussed or cited (just the key/name, not full details)
- Any pending tasks the user mentioned but weren't completed yet

Do NOT include:
- Raw LaTeX code or SEARCH/REPLACE patches
- Technical details of how changes were applied
- Repetitive information already in the previous summary

Output ONLY the summary text, no headers or formatting."""


SUMMARY_TRIGGER = 5  # Summarize every N turns


async def summarize_memory(state: AgentState) -> dict:
    """Summarize recent conversation into rolling memory."""
    turn_count = state.get("turn_count", 0)

    # Only summarize every SUMMARY_TRIGGER turns
    if turn_count < SUMMARY_TRIGGER:
        return {"turn_count": turn_count + 1}

    print(f"[MEMORY] Summarizing conversation (turn {turn_count})...")

    existing_summary = state.get("conversation_summary") or ""
    messages = state.get("messages", [])

    # Get the last N*2 messages (N turns = N user + N AI messages)
    recent_msgs = messages[-(SUMMARY_TRIGGER * 2):]

    # Build conversation text from full messages (NO truncation)
    conv_parts = []
    for m in recent_msgs:
        if not hasattr(m, "type"):
            continue
        role = "User" if m.type == "human" else "AI"
        # Keep full content for summarization — this is the whole point
        content = m.content if len(m.content) <= 2000 else m.content[:2000] + "... [truncated for summary]"
        conv_parts.append(f"{role}: {content}")

    if not conv_parts:
        return {"turn_count": 0}

    conv_text = "\n\n".join(conv_parts)

    # Build summarization prompt
    user_content = ""
    if existing_summary:
        user_content += f"Previous summary:\n{existing_summary}\n\n"
    user_content += f"Recent conversation (last {len(conv_parts)} messages):\n{conv_text}"

    llm = ChatOpenAI(
        model=settings.light_model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=400,
    )

    try:
        response = await llm.ainvoke([
            SystemMessage(content=SUMMARY_PROMPT),
            HumanMessage(content=user_content),
        ])
        new_summary = (response.content or "").strip()
        usage = response.usage_metadata or {}
        print(f"[MEMORY] Summary generated ({len(new_summary)} chars) | Tokens: in={usage.get('input_tokens', '?')} out={usage.get('output_tokens', '?')}")
        print(f"[MEMORY] Summary: {new_summary[:150]}...")

        from app.services.usage_tracker import track_llm_response
        await track_llm_response("writing", "summarize_memory", settings.light_model, response)
    except Exception as e:
        print(f"[MEMORY] Summarization failed: {e} — keeping existing summary")
        new_summary = existing_summary

    return {
        "conversation_summary": new_summary,
        "turn_count": 0,  # Reset counter
    }
