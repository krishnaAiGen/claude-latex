from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage

from app.agent.state import AgentState
from app.config import settings
from app.services.diff import compute_diff
from app.services.udiff import (
    ApplyResult,
    Hunk,
    apply_udiff,
    parse_udiff,
    render_hunks,
)
from app.utils.section_extractor import (
    extract_sections,
    extract_full_document,
    extract_comment_context,
)


def _resolve_model(state: AgentState) -> str:
    """state.model → settings.editor_model → settings.heavy_model."""
    return state.get("model") or settings.editor_model or settings.heavy_model


def _build_llm(model: str, max_tokens: int = 32_768, reasoning: bool | None = None) -> ChatOpenAI:
    from app.services.openrouter_extras import openrouter_extra_body

    extras = openrouter_extra_body(model, reasoning=reasoning)
    kwargs: dict = {}
    if extras:
        kwargs["extra_body"] = extras
    return ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=max_tokens,
        **kwargs,
    )


SYSTEM_PROMPT = """You are an expert LaTeX editor. Output your edits as unified diffs.

Format each edit as a hunk:
--- main.tex
+++ main.tex
@@ ... @@
 context line above
 another context line
-line to remove
+line to add (or modify)
 context line below
 another context line below

Rules:
1. Provide 3+ unchanged context lines above and below each change, each prefixed with a single space.
2. Mark deletions with `-`, additions with `+`.
3. Use `@@ ... @@` as the hunk header — do NOT include line numbers; they will be ignored.
4. Output multiple hunks separated by blank lines for multiple changes.
5. Preserve LaTeX line content exactly inside `-` and `+` lines (math, braces, backslashes).
6. For pure insertions, include unchanged context above and below so the location is unambiguous.
7. When introducing a new theorem/lemma/etc. environment, also emit a hunk that adds the corresponding \\newtheorem declaration to the preamble if missing.
8. Do NOT output the full document or wrap your response in extra prose — only the diff hunks."""


# ---------------------------------------------------------------------------
# Apply pipeline
# ---------------------------------------------------------------------------


def apply_response(original: str, response_text: str) -> tuple[ApplyResult, list[Hunk]]:
    """Parse a udiff response and apply via the tolerant cascade.

    Returns (apply_result, parsed_hunks). The caller uses parsed_hunks to count
    truncation and apply_result.failed to drive Strategy 2 fallback.
    """
    hunks = parse_udiff(response_text)
    result = apply_udiff(original, hunks)
    return result, hunks


def _build_fallback_prompt(
    original_instruction: str,
    post_partial_doc: str,
    failed_hunks: list[Hunk],
) -> str:
    """Sonnet retry prompt — anchors against post-application doc state."""
    return (
        f"The user's instruction: {original_instruction}\n\n"
        "The document currently looks like this (other edits from your previous "
        "response have already been applied):\n"
        "```\n"
        f"{post_partial_doc}\n"
        "```\n\n"
        "The following edits failed to apply against this document. Regenerate "
        "them as valid unified-diff hunks that anchor against the CURRENT document "
        "state above — not against the original document. Some of your context "
        "lines may need updating because other edits have already landed.\n\n"
        "Failed hunks:\n"
        "```\n"
        f"{render_hunks(failed_hunks)}\n"
        "```"
    )


# ---------------------------------------------------------------------------
# Main node
# ---------------------------------------------------------------------------


async def modify_latex(state: AgentState) -> dict:
    from app.agent.session_logger import get_session_logger

    instruction = state["user_instruction"]
    latex = state["latex_content"]
    classification = state.get("classification") or {}
    actions = classification.get("actions", [{}])

    first_action = actions[0] if actions else {}
    scope = first_action.get("scope", "global")
    target_sections = first_action.get("sections", [])
    include_preamble = first_action.get("include_preamble", False)

    # Request-scoped unified logger (owned by _drive_run). node() marks this segment;
    # all the rich elog.* calls below write into logs/editor/{project_id}.log.
    elog = get_session_logger()
    elog.node("modify_latex")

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

    elog.log_scope(scope, target_sections, include_preamble, doc_context)

    from app.agent.graph import _build_conv_context

    conversation_context = _build_conv_context(state, max_messages=5)
    if conversation_context:
        conversation_context += "\n\n"
        msg_count = len(
            [m for m in state.get("messages", []) if hasattr(m, "type") and m.type in ("human", "ai")]
        )
        print(
            f"[MODIFY] Including conversation context ({msg_count} total messages, "
            f"summary: {'yes' if state.get('conversation_summary') else 'no'})"
        )

    user_msg = (
        f"{conversation_context}{annotation}Document {context_note}:\n"
        f"```\n{doc_context}\n```\n\nInstruction: {instruction}"
    )

    prior_papers = state.get("search_papers") or []
    if prior_papers:
        top = sorted(prior_papers, key=lambda p: p.get("citations", 0) or 0, reverse=True)[:15]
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

    is_continuation = (state.get("classification") or {}).get("is_continuation")
    prior_partial = state.get("truncated_response")
    if is_continuation and prior_partial:
        user_msg = (
            "CONTINUATION MODE — your prior response was cut off at the token "
            "limit. Here's everything you produced so far (some hunks may be "
            "complete, the last one is likely cut mid-stream):\n\n"
            f"```\n{prior_partial}\n```\n\n"
            "Emit ONLY the remaining unified-diff hunks needed to finish the "
            "original instruction. Do NOT repeat any hunk that was already "
            "complete. If the partial output ended mid-hunk, restart that hunk "
            "cleanly with a full `--- / +++ / @@ ... @@` block.\n\n"
            f"Original instruction (for reference): {instruction}\n\n"
            f"Original document:\n```\n{doc_context}\n```"
        )
        print(
            f"[MODIFY] Continuation mode — re-prompting with {len(prior_partial)} chars of prior partial"
        )

    if state.get("selected_text"):
        user_msg += f"\n\nSelected text to modify:\n```latex\n{state['selected_text']}\n```"

    if state.get("selection_range"):
        r = state["selection_range"]
        user_msg += f"\n(Lines {r.get('start_line', '?')}-{r.get('end_line', '?')})"

    attachments = state.get("attachments") or []
    for att in attachments:
        if att.get("file_type") == "pdf":
            user_msg += (
                f"\n\nAttached PDF ({att.get('filename', 'document')}):\n"
                f"```\n{att.get('content', '')[:8000]}\n```"
            )
        elif att.get("file_type") == "image":
            user_msg += (
                f"\n\nAttached image: {att.get('filename', 'image')} (see image content below)"
            )
    if attachments:
        print(f"[MODIFY] {len(attachments)} attachment(s) injected into prompt")

    primary_model = _resolve_model(state)
    input_tokens_approx = len(user_msg) // 4
    elog.log_llm_call(primary_model, is_continuation=bool(is_continuation and prior_partial), has_papers=bool(prior_papers))
    print(f"[MODIFY] Primary model: {primary_model}")
    print(
        f"[MODIFY] Scope: {scope} | Sections: {target_sections} | Preamble: {include_preamble}"
    )
    print(
        f"[MODIFY] Context: {len(doc_context)} chars (~{input_tokens_approx} tokens est.) "
        f"vs full doc {len(latex)} chars"
    )

    # Writing-mode skill (precedence-wrapped server-side) appended after the base
    # system prompt. None → _sys is exactly SYSTEM_PROMPT (unchanged behaviour).
    _skill = state.get("active_skill_prompt")
    _sys = f"{SYSTEM_PROMPT}\n\n{_skill}" if _skill else SYSTEM_PROMPT

    # Build multimodal message if images attached
    image_attachments = [
        a for a in attachments if a.get("file_type") == "image" and a.get("content")
    ]
    if image_attachments:
        content_parts: list = [{"type": "text", "text": user_msg}]
        for img in image_attachments:
            content_parts.append(
                {"type": "image_url", "image_url": {"url": img["content"]}}
            )
        msgs = [
            SystemMessage(content=_sys),
            HumanMessage(content=content_parts),
        ]
    else:
        msgs = [
            SystemMessage(content=_sys),
            HumanMessage(content=user_msg),
        ]

    from app.services.usage_tracker import stream_with_tracking

    llm = _build_llm(primary_model)
    try:
        response = await stream_with_tracking(
            llm, msgs, "writing", "modify_latex", primary_model
        )
        response_text = (getattr(response, "content", "") or "").strip()
        if not response_text:
            raise ValueError("Empty response")
    except Exception as e:
        print(f"[FALLBACK] {primary_model} failed in modify_latex: {e}")
        print(f"[FALLBACK] Retrying with {settings.fallback_model}...")
        elog.log_error(f"{primary_model} failed: {e} — retrying with {settings.fallback_model}")
        fallback_llm = _build_llm(settings.fallback_model)
        response = await stream_with_tracking(
            fallback_llm, msgs, "writing", "modify_latex", settings.fallback_model
        )
        response_text = (getattr(response, "content", "") or "").strip()

    usage = getattr(response, "usage_metadata", None) or {}
    print(
        f"[MODIFY] Tokens (primary): input={usage.get('input_tokens', '?')} "
        f"output={usage.get('output_tokens', '?')} total={usage.get('total_tokens', '?')}"
    )

    finish_reason = ""
    try:
        finish_reason = (
            getattr(response, "response_metadata", None) or {}
        ).get("finish_reason", "")
    except AttributeError:
        pass
    was_truncated = finish_reason == "length"
    if was_truncated:
        print(f"[MODIFY] ⚠️ finish_reason=length — output truncated at max_tokens")

    elog.log_llm_response(response_text, usage, finish_reason)

    # --- Primary pass: parse + cascade-apply against the FULL document ---
    primary_result, primary_hunks = apply_response(latex, response_text)
    primary_doc = primary_result.document

    elog.log_parsed_hunks(primary_hunks)
    elog.log_apply_result(primary_result, pass_name="primary")

    tier_counts_primary = primary_result.tier_counts
    print(
        f"[MODIFY] Primary hunks: {len(primary_hunks)} parsed, "
        f"{len(primary_result.applied)} applied, {len(primary_result.failed)} failed "
        f"(tiers: {tier_counts_primary})"
    )

    # --- Strategy 2: Sonnet retry only the failed hunks against post-partial doc ---
    fallback_fired = False
    fallback_result: ApplyResult | None = None
    final_doc = primary_doc
    if (
        primary_result.failed
        and primary_model != settings.editor_fallback_model
        and not was_truncated  # truncation has its own resume flow
    ):
        fallback_fired = True
        fallback_user_msg = _build_fallback_prompt(
            original_instruction=instruction,
            post_partial_doc=primary_doc,
            failed_hunks=primary_result.failed,
        )
        fallback_msgs = [
            SystemMessage(content=_sys),
            HumanMessage(content=fallback_user_msg),
        ]
        print(
            f"[MODIFY] Sonnet fallback fired: {len(primary_result.failed)} failed hunks → "
            f"retry on {settings.editor_fallback_model}"
        )
        elog.log_fallback_start(settings.editor_fallback_model, len(primary_result.failed), primary_doc)
        fallback_llm = _build_llm(settings.editor_fallback_model)
        try:
            fb_response = await stream_with_tracking(
                fallback_llm,
                fallback_msgs,
                "writing",
                "modify_latex_fallback",
                settings.editor_fallback_model,
            )
            fb_text = (getattr(fb_response, "content", "") or "").strip()
        except Exception as e:
            print(f"[MODIFY] Sonnet fallback call failed: {e}")
            elog.log_error(f"Fallback LLM call failed: {e}")
            fb_text = ""

        if fb_text:
            fb_usage = getattr(fb_response, "usage_metadata", None) or {}
            elog.log_fallback_response(fb_text, fb_usage)
            fallback_result, _ = apply_response(primary_doc, fb_text)
            elog.log_apply_result(fallback_result, pass_name="fallback")
            final_doc = fallback_result.document
            print(
                f"[MODIFY] Fallback hunks: {len(fallback_result.applied)} applied, "
                f"{len(fallback_result.failed)} still failed "
                f"(tiers: {fallback_result.tier_counts})"
            )

    # --- Telemetry summary ---
    hunks_applied_primary = len(primary_result.applied)
    hunks_applied_fallback = len(fallback_result.applied) if fallback_result else 0
    hunks_failed_final = (
        len(fallback_result.failed) if fallback_result else len(primary_result.failed)
    )
    print(
        f"[MODIFY] Final tally: primary_applied={hunks_applied_primary} "
        f"fallback_applied={hunks_applied_fallback} failed_final={hunks_failed_final} "
        f"fallback_fired={fallback_fired}"
    )

    # --- Truncation path: surface the resume notice (unchanged behavior) ---
    if was_truncated:
        applied_str = (
            f"Applied **{hunks_applied_primary}** edit(s) so far. "
            if hunks_applied_primary > 0
            else "No complete edits could be applied from the partial output. "
        )
        notice = (
            "⚠️ **Edit incomplete — output cut off at the 32K-token ceiling.**\n\n"
            f"{applied_str}The rest of my response was truncated mid-generation. "
            "Reply **`continue`** and I'll pick up where I stopped and finish the remaining edits."
        )
        changed = final_doc != latex
        elog.log_result(changed, hunks_applied_primary, 0, 0, fallback_fired)
        return {
            "modified_latex": final_doc if changed else None,
            "diff": compute_diff(latex, final_doc) if changed else None,
            "raw_patches": response_text,
            "response_message": notice,
            "truncated_response": response_text,
            "messages": [AIMessage(content=notice)],
        }

    # --- Two-strike escalation: surface the still-failed hunks to the user ---
    if hunks_failed_final > 0:
        failed_for_user: list[Hunk]
        if fallback_result is not None:
            failed_for_user = fallback_result.failed
        else:
            failed_for_user = primary_result.failed
        fail_block = render_hunks(failed_for_user)
        partial_msg = (
            (
                f"I applied {hunks_applied_primary + hunks_applied_fallback} of "
                f"{hunks_applied_primary + hunks_applied_fallback + hunks_failed_final} "
                "proposed edits. The following could not be anchored against the document — "
                "could you re-describe what they should do, or point me to the exact section?\n\n"
                "```diff\n"
                f"{fail_block}\n"
                "```"
            )
        )
        changed = final_doc != latex
        elog.log_two_strike(hunks_failed_final, partial_msg)
        elog.log_result(changed, hunks_applied_primary, hunks_applied_fallback, hunks_failed_final, fallback_fired)
        return {
            "modified_latex": final_doc if changed else None,
            "diff": compute_diff(latex, final_doc) if changed else None,
            "raw_patches": response_text,
            "response_message": partial_msg,
            "truncated_response": None,
            "messages": [AIMessage(content=partial_msg)],
        }

    # --- Mode 2: auto-paraphrase the newly added prose (precise second pass) ---
    # Only the added delta is rewritten, and only on the happy path (no failed/
    # truncated hunks). Disabled → this is skipped entirely (zero overhead).
    pp = state.get("paraphrase") or {}
    if pp.get("enabled") and final_doc != latex:
        from app.agent.nodes.paraphrase import paraphrase_added_blocks
        try:
            final_doc = await paraphrase_added_blocks(
                latex, final_doc, pp.get("params") or {}, primary_model
            )
            print(f"[MODIFY] Mode 2 paraphrase second pass applied to added prose (model={primary_model})")
        except Exception as e:
            print(f"[MODIFY] paraphrase second pass skipped: {e}")

    # --- Happy path ---
    changed = final_doc != latex
    diff = compute_diff(latex, final_doc) if changed else None
    print(f"[MODIFY] Applied: {'YES' if changed else 'NO'} | Diff entries: {len(diff or [])}")

    elog.log_result(changed, hunks_applied_primary, hunks_applied_fallback, hunks_failed_final, fallback_fired)
    return {
        "modified_latex": final_doc if changed else None,
        "diff": diff,
        "raw_patches": response_text,
        "truncated_response": None,
    }
