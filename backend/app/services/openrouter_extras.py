"""OpenRouter `extra_body` builder — reasoning toggle + per-model provider routing.

Keeping this in one place so every invocation site (research RAG, research
agent, writing tool agent, modify_latex, answer_question, paper chat) sends
the same routing/reasoning preferences for a given model id. Without this,
the inline `"v4" in model and "deepseek" in model` reasoning checks drift
across files and provider order can't be applied consistently.

Returns an empty dict when no extras are needed so callers can conditionally
spread the value.
"""

# Routing preference for deepseek-v4-flash-0731, as chosen by the user. Order is
# tried top-to-bottom; allow_fallbacks=True lets OpenRouter fall back to
# providers outside this list rather than failing the request if all four are
# unavailable. (OpenRouter rejects `strict` — it's not part of their schema.)
_DEEPSEEK_V4_FLASH_PROVIDERS = [
    "Alibaba Cloud Int.",
    "AtlasCloud",
    "NovitaAI",
    "SiliconFlow",
]


def _wants_reasoning(model: str) -> bool:
    ml = model.lower()
    return (
        ("v4" in ml and "deepseek" in ml)
        or "gemini-3.1-pro" in ml
        or "gemini-3.5-flash" in ml
        or "glm-5.2" in ml
    )


def openrouter_extra_body(model: str, reasoning: bool | None = None) -> dict:
    """Build the `extra_body` dict for an OpenRouter request.

    `reasoning`:
      • None  → auto (today's behavior): reasoning ON for reasoning-capable models.
      • True  → force reasoning ON   (only emitted for reasoning-capable models).
      • False → force reasoning OFF  (explicitly disabled for capable models, e.g. to
                speed up the editor loop; no-op for models that don't reason anyway).

    Pass to AsyncOpenAI as `chat.completions.create(..., extra_body=<this>)`
    or to LangChain's ChatOpenAI as `model_kwargs={"extra_body": <this>}`.
    """
    body: dict = {}
    capable = _wants_reasoning(model)  # the reasoning-capable set (also default-on)
    if reasoning is None:
        if capable:
            body["reasoning"] = {"enabled": True}
    elif capable:
        body["reasoning"] = {"enabled": bool(reasoning)}
    if model == "deepseek/deepseek-v4-flash-0731":
        body["provider"] = {
            "order": list(_DEEPSEEK_V4_FLASH_PROVIDERS),
            "allow_fallbacks": True,
        }
    return body


def resolve_reasoning(control: str | None, *, decide: bool) -> bool | None:
    """Map the editor's 3-state reasoning control to a per-call override for
    `openrouter_extra_body(..., reasoning=)`.

    on     → True               (reason on every call)
    off    → False              (reason on no call)
    hybrid → True for decide-steps (plan / synthesis / edit), else None
    None / unknown → None       (auto-detect, today's behavior)
    """
    if control == "on":
        return True
    if control == "off":
        return False
    if control == "hybrid":
        return True if decide else None
    return None
