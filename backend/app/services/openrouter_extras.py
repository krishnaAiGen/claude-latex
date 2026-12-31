"""OpenRouter `extra_body` builder — reasoning toggle + per-model provider routing.

Keeping this in one place so every invocation site (research RAG, research
agent, writing tool agent, modify_latex, answer_question, paper chat) sends
the same routing/reasoning preferences for a given model id. Without this,
the inline `"v4" in model and "deepseek" in model` reasoning checks drift
across files and provider order can't be applied consistently.

Returns an empty dict when no extras are needed so callers can conditionally
spread the value.
"""

# Routing preference for deepseek-v4-flash-0731. Entries are OpenRouter endpoint
# SLUGS, not display names: the previous list used display names, and two of its four
# providers don't host this model, so every request landed on the last entry.
#
# Order from a tool-calling benchmark on 2026-12-31 (12k-token prompt, median total
# seconds / tok/s): baseten 1.9/315, coreweave 3.4/176, deepinfra 5.6/241, against
# siliconflow 16.7/49 (worst 64.7s). All are fp8, all cache prompts, and all cost less
# than siliconflow. allow_fallbacks lets OpenRouter go outside the list if all are down.
_DEEPSEEK_V4_FLASH_PROVIDERS = [
    "baseten/fp8",
    "coreweave/fp8",
    "deepinfra/fp8",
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
      • None  → auto: reasoning ON for reasoning-capable models, at low effort for
                deepseek-v4.
      • True  → force reasoning ON   (only emitted for reasoning-capable models), at
                medium effort for deepseek-v4.
      • False → force reasoning OFF  (explicitly disabled for capable models, e.g. to
                speed up the editor loop; no-op for models that don't reason anyway).

    Pass to AsyncOpenAI as `chat.completions.create(..., extra_body=<this>)`
    or to LangChain's ChatOpenAI as `model_kwargs={"extra_body": <this>}`.
    """
    body: dict = {}
    # deepseek-v4 needs an effort level: plain {"enabled": true} (and "high") let it
    # think without limit. Measured: 11,000 tokens (250s) to choose the next search, and
    # 20,000 — the whole output allowance, so no answer at all — after 150-180s.
    deepseek = "deepseek" in model.lower()
    capable = _wants_reasoning(model)  # the reasoning-capable set (also default-on)
    if reasoning is None:
        if capable:
            body["reasoning"] = {"effort": "low"} if deepseek else {"enabled": True}
    elif capable:
        body["reasoning"] = {"effort": "medium"} if deepseek and reasoning else {"enabled": bool(reasoning)}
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
