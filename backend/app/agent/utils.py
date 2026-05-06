"""Shared agent utilities."""


def extract_chunk_text(content) -> str:
    """Extract plain text from a LangChain streaming chunk's content field.

    Claude returns content in two formats:
      - str: simple text generation
      - list[dict]: e.g. [{"type": "text", "text": "..."}] — used during/after tool calls in ReAct loops
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            item.get("text", "") if isinstance(item, dict) else ""
            for item in content
        )
    return ""
