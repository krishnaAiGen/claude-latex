import re

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

from app.agent.state import AgentState
from app.config import settings
from app.services.diff import compute_diff
from app.utils.section_extractor import extract_sections, extract_full_document, extract_comment_context


def _get_llm(state: AgentState, max_tokens: int = 32_768) -> ChatOpenAI:
    model = state.get("model") or settings.heavy_model
    kwargs: dict = {}
    # Enable reasoning for DeepSeek V4 Pro, Gemini 3.1 Pro Preview, and Gemini 3.5 Flash
    ml = model.lower()
    if ("v4" in ml and "deepseek" in ml) or "gemini-3.1-pro" in ml or "gemini-3.5-flash" in ml:
        kwargs["model_kwargs"] = {"extra_body": {"reasoning": {"enabled": True}}}
    return ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=max_tokens,
        **kwargs,
    )


SYSTEM_PROMPT = """You are an expert LaTeX editor. Modify the document using SEARCH/REPLACE blocks.

For each change, output a block in this exact format:

<<<SEARCH
exact lines from the original document to find
>>>REPLACE
the new lines to replace them with
<<<END

Rules:
1. The SEARCH block must match the original document EXACTLY (including whitespace)
2. Only include the minimal lines needed for each change
3. You can output multiple SEARCH/REPLACE blocks for multiple changes
4. Do NOT output the full document — only the changes
5. Add a brief one-line explanation before each block
6. If adding new content, use a SEARCH block that matches the line BEFORE where you want to insert
7. Do NOT include line numbers in SEARCH blocks — they are for reference only
8. When adding new LaTeX environments (theorem, lemma, etc.), also add required \\newtheorem declarations to the preamble if they are missing"""


def apply_patches(original: str, response_text: str) -> str:
    """Apply SEARCH/REPLACE blocks to the original document."""
    result = original

    pattern = r"<<<SEARCH\n(.*?)>>>REPLACE\n(.*?)<<<END"
    blocks = re.findall(pattern, response_text, re.DOTALL)

    applied = 0
    for search, replace in blocks:
        search = search.rstrip("\n")
        replace = replace.rstrip("\n")

        if search in result:
            result = result.replace(search, replace, 1)
            applied += 1
        else:
            print(f"[MODIFY] WARN: SEARCH block not found ({len(search)} chars): {search[:60]}...")

    print(f"[MODIFY] Patches: {len(blocks)} total, {applied} applied, {len(blocks) - applied} failed")
    return result


async def modify_latex(state: AgentState) -> dict:
    instruction = state["user_instruction"]
    latex = state["latex_content"]
    classification = state.get("classification") or {}
    actions = classification.get("actions", [{}])

    # Determine scope and target sections from classification
    first_action = actions[0] if actions else {}
    scope = first_action.get("scope", "global")
    target_sections = first_action.get("sections", [])
    include_preamble = first_action.get("include_preamble", False)

    # Build the document context based on scope
    annotation = ""
    if state.get("comment_line"):
        line_num = state["comment_line"]
        comment_txt = state.get("comment_text") or ""
        doc_context, win_start, win_end = extract_comment_context(latex, line_num)
        context_note = f"(lines {win_start}–{win_end}, comment targets line {line_num})"
        annotation = f'Comment on line {line_num}: "{comment_txt}"\n\n'
    elif scope == "local" and target_sections:
        doc_context = extract_sections(latex, target_sections, include_preamble)
        context_note = f"(showing only relevant sections: {', '.join(target_sections)})"
    else:
        doc_context = extract_full_document(latex)
        context_note = "(full document)"

    # Build conversation context from summary + recent full messages
    from app.agent.graph import _build_conv_context
    conversation_context = _build_conv_context(state, max_messages=5)
    if conversation_context:
        conversation_context += "\n\n"
        msg_count = len([m for m in state.get("messages", []) if hasattr(m, "type") and m.type in ("human", "ai")])
        print(f"[MODIFY] Including conversation context ({msg_count} total messages, summary: {'yes' if state.get('conversation_summary') else 'no'})")

    user_msg = f"{conversation_context}{annotation}Document {context_note}:\n```\n{doc_context}\n```\n\nInstruction: {instruction}"

    # Inject papers collected by a prior tool_agent turn so the A-path of the
    # HITL pause card ("write with what I have") has citation material in scope.
    prior_papers = state.get("search_papers") or []
    if prior_papers:
        top = sorted(
            prior_papers, key=lambda p: p.get("citations", 0) or 0, reverse=True
        )[:15]
        paper_lines = []
        for i, p in enumerate(top, 1):
            line = (
                f"[P{i}] {p.get('title','?')} — {p.get('authors','?')} "
                f"({p.get('venue','?')}, {p.get('year','?')})"
            )
            abstract = (p.get("abstract") or "").strip()
            if abstract:
                line += f"\n  Abstract: {abstract[:400]}"
            paper_lines.append(line)
        user_msg += (
            "\n\nAvailable papers from prior search (cite with \\cite{authorYear}; "
            "generate matching BibTeX entries):\n" + "\n\n".join(paper_lines)
        )
        print(f"[MODIFY] Injected {len(top)} prior-search papers into prompt")

    # Continuation: if the prior turn was truncated and the user replied
    # "continue", parse_instruction set classification.is_continuation=True
    # and we kept truncated_response in state. Re-prompt the model with the
    # partial output and instruct it to emit only the remaining edits.
    is_continuation = (state.get("classification") or {}).get("is_continuation")
    prior_partial = state.get("truncated_response")
    if is_continuation and prior_partial:
        user_msg = (
            "CONTINUATION MODE — your prior response was cut off at the token "
            "limit. Here's everything you produced so far (some SEARCH/REPLACE "
            "blocks may be complete, the last one is likely cut mid-stream):\n\n"
            f"```\n{prior_partial}\n```\n\n"
            "Emit ONLY the remaining SEARCH/REPLACE blocks needed to finish the "
            "original instruction. Do NOT repeat any block that was already "
            "complete (look for matching `<<<END` markers above). If the "
            "partial output ended mid-block, restart that block cleanly with a "
            "full `<<<SEARCH ... >>>REPLACE ... <<<END`.\n\n"
            f"Original instruction (for reference): {instruction}\n\n"
            f"Original document:\n```\n{doc_context}\n```"
        )
        print(f"[MODIFY] Continuation mode — re-prompting with {len(prior_partial)} chars of prior partial")

    if state.get("selected_text"):
        user_msg += f"\n\nSelected text to modify:\n```latex\n{state['selected_text']}\n```"

    if state.get("selection_range"):
        r = state["selection_range"]
        user_msg += f"\n(Lines {r.get('start_line', '?')}-{r.get('end_line', '?')})"

    # Inject attachment content (PDF text or image reference)
    attachments = state.get("attachments") or []
    for att in attachments:
        if att.get("file_type") == "pdf":
            user_msg += f"\n\nAttached PDF ({att.get('filename', 'document')}):\n```\n{att.get('content', '')[:8000]}\n```"
        elif att.get("file_type") == "image":
            user_msg += f"\n\nAttached image: {att.get('filename', 'image')} (see image content below)"
    if attachments:
        print(f"[MODIFY] {len(attachments)} attachment(s) injected into prompt")

    llm = _get_llm(state)
    model_name = state.get("model") or settings.heavy_model
    input_tokens_approx = len(user_msg) // 4  # rough estimate
    print(f"[MODIFY] Using model: {model_name}")
    print(f"[MODIFY] Scope: {scope} | Sections: {target_sections} | Preamble: {include_preamble}")
    print(f"[MODIFY] Context: {len(doc_context)} chars (~{input_tokens_approx} tokens est.) vs full doc {len(latex)} chars")

    # Build message — use multimodal content if images are attached
    image_attachments = [a for a in attachments if a.get("file_type") == "image" and a.get("content")]
    if image_attachments:
        # Multimodal message: text + images
        content_parts: list = [{"type": "text", "text": user_msg}]
        for img in image_attachments:
            content_parts.append({"type": "image_url", "image_url": {"url": img["content"]}})
        msgs = [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=content_parts),
        ]
    else:
        msgs = [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=user_msg),
        ]

    # See graph.py answer_question — stream_with_tracking ensures partial usage
    # is billed on cancel/disconnect via a finally-block insert.
    from app.services.usage_tracker import stream_with_tracking

    try:
        response = await stream_with_tracking(llm, msgs, "writing", "modify_latex", model_name)
        response_text = (getattr(response, "content", "") or "").strip()
        if not response_text:
            raise ValueError("Empty response")
    except Exception as e:
        print(f"[FALLBACK] {model_name} failed in modify_latex: {e}")
        print(f"[FALLBACK] Retrying with {settings.fallback_model}...")
        fallback_llm = ChatOpenAI(
            model=settings.fallback_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=32_768,
        )
        response = await stream_with_tracking(
            fallback_llm, msgs, "writing", "modify_latex", settings.fallback_model
        )
        response_text = (getattr(response, "content", "") or "").strip()
    usage = getattr(response, "usage_metadata", None) or {}
    print(f"[MODIFY] Tokens: input={usage.get('input_tokens', '?')} output={usage.get('output_tokens', '?')} total={usage.get('total_tokens', '?')}")

    # Detect truncation: OpenRouter sets finish_reason="length" when the
    # response hit max_tokens before the model finished generating. We use
    # this to gate the "continue" resume flow (Steps 3-6 of the plan).
    finish_reason = ""
    try:
        finish_reason = (getattr(response, "response_metadata", None) or {}).get("finish_reason", "")
    except AttributeError:
        pass
    was_truncated = finish_reason == "length"
    if was_truncated:
        print(f"[MODIFY] ⚠️ finish_reason=length — output truncated at max_tokens")

    # Apply patches to the FULL document (not the extracted section)
    modified = apply_patches(latex, response_text)

    # Fallback: if no patches applied and response looks like a full document
    if modified == latex and "<<<SEARCH" not in response_text:
        fallback = response_text
        if fallback.startswith("```"):
            lines = fallback.split("\n")
            lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            fallback = "\n".join(lines)
        if len(fallback) > 50:
            modified = fallback
            print(f"[MODIFY] Used fallback (full doc response)")

    changed = modified != latex
    diff = compute_diff(latex, modified)
    print(f"[MODIFY] Applied: {'YES' if changed else 'NO'} | Diff entries: {len(diff)}")

    # Truncation path: emit a user-facing notice + persist the partial output so
    # the next "continue" reply can resume from where we stopped.
    if was_truncated:
        from langchain_core.messages import AIMessage as _AI
        patches_extracted = response_text.count("<<<END")
        applied_str = (
            f"Applied **{patches_extracted}** complete edit(s) so far. "
            if patches_extracted > 0
            else "No complete edits could be applied from the partial output. "
        )
        notice = (
            "⚠️ **Edit incomplete — output cut off at the 32K-token ceiling.**\n\n"
            f"{applied_str}The rest of my response was truncated mid-generation. "
            "Reply **`continue`** and I'll pick up where I stopped and finish the remaining edits."
        )
        return {
            "modified_latex": modified if changed else None,
            "diff": diff if changed else None,
            "raw_patches": response_text,
            "response_message": notice,
            "truncated_response": response_text,
            "messages": [_AI(content=notice)],
        }

    return {
        "modified_latex": modified,
        "diff": diff,
        "raw_patches": response_text,
        # Clear any prior truncation state — this turn completed cleanly
        "truncated_response": None,
    }
