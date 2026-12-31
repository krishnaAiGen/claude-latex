import asyncio

from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, SystemMessage
from langgraph.graph import StateGraph, END

from app.agent import repeats, thinking
from app.agent.attachments import format_attachment_blocks, image_content_parts
from app.agent.state import AgentState
from app.agent.nodes.parse_instruction import parse_instruction
from app.agent.nodes.analyze_latex import analyze_latex
from app.agent.nodes.modify_latex import modify_latex
from app.agent.nodes.validate_latex import validate_latex
from app.agent.nodes.compile_pdf import compile_pdf
from app.agent.nodes.tool_agent import tool_agent
from app.agent.nodes.file_editor_agent import file_editor_agent
from app.agent.nodes.editor_agent import editor_agent, autonomous_gather, autonomous_verify
from app.config import settings


def _message_text(m) -> str:
    """Plain text of a message. Multimodal content arrives as a list of parts;
    `len(m.content)` on that is a part COUNT, which used to make a long image
    message look 2 characters wide and slip past every truncation check."""
    content = getattr(m, "content", "") or ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for part in content:
            if isinstance(part, dict):
                if part.get("type") == "text":
                    out.append(part.get("text") or "")
                elif part.get("type") in ("image_url", "image"):
                    out.append("[image attachment]")
            elif isinstance(part, str):
                out.append(part)
        return "\n".join(p for p in out if p)
    return str(content)


# Characters of verbatim conversation history carried into a prompt. ~4 chars per
# token, so 40k chars ≈ 10k tokens — a rounding error against a 200k+ window and
# roughly 5x what the old scheme allowed.
#
# It replaces a 5-message window with each message cut at 1500 chars. Since a
# turn is one human + one AI message, five messages was TWO AND A HALF TURNS:
# anything said three turns ago was simply gone, which is precisely the "I tell
# it to keep the paper to six pages and it forgets by turn three" report. The
# 1500-char cut made it worse by dropping instructions that were still inside the
# window but buried in a long message.
CONV_CHAR_BUDGET = 40_000

# Safety rail only — the budget above is what normally binds. Stops a
# thousand-turn thread from building a huge list just to discard it.
CONV_MAX_MESSAGES = 80


def _build_conv_context(
    state: dict,
    max_messages: int = CONV_MAX_MESSAGES,
    char_budget: int = CONV_CHAR_BUDGET,
    truncate_chars: int | None = None,
) -> str:
    """Build conversation context from summary + recent messages.

    Messages are carried VERBATIM, newest-first, until `char_budget` is spent.
    Nothing is cut mid-message: a message that does not fit is dropped whole and
    reported in an elision note, so the model can tell "older turns exist and I
    cannot see them" from "that never happened".

    `truncate_chars` is accepted for the classifier call sites that still want a
    cheap gist (parse_instruction passes 400). When set it caps each message as
    before; leave it None for the full-fidelity path.
    """
    parts = []
    summary = state.get("conversation_summary")
    if summary:
        parts.append(f"Conversation summary (earlier turns):\n{summary}\n")

    messages = state.get("messages", [])
    chat_history = [m for m in messages if hasattr(m, "type") and m.type in ("human", "ai")]
    # Exclude the final message: it is the instruction for THIS turn, which every
    # caller renders separately.
    history = chat_history[:-1] if len(chat_history) > 1 else []

    # Messages the count rail removes before the budget is even consulted. Counted
    # so they land in the elision note too — a silent drop here would recreate the
    # original bug on a long thread, just further out.
    dropped = 0
    if max_messages > 0 and len(history) > max_messages:
        dropped = len(history) - max_messages
        history = history[-max_messages:]

    if history:
        kept: list[str] = []
        spent = 0
        # Walk backwards so the most recent turns survive. Index-based, not
        # `history.index(m)` — that matches by equality and would report the wrong
        # count as soon as two messages have identical content.
        for i in range(len(history) - 1, -1, -1):
            m = history[i]
            role = "User" if m.type == "human" else "AI"
            text = _message_text(m)
            if truncate_chars is not None and len(text) > truncate_chars:
                text = text[:truncate_chars] + "..."
            line = f"{role}: {text}"
            # `and kept` keeps one oversized message rather than returning nothing.
            if spent + len(line) > char_budget and kept:
                dropped += i + 1
                break
            kept.append(line)
            spent += len(line)
        kept.reverse()

        block = "Recent messages:\n" + "\n".join(kept)
        if dropped:
            note = (
                f"[{dropped} earlier message(s) omitted for length"
                + (" — see the conversation summary above]" if summary else "]")
            )
            block = f"{note}\n{block}"
        parts.append(block)

    return "\n\n".join(parts) if parts else ""


_MIN_ANSWER_SYSTEM_PROMPT = (
    "You are a knowledgeable, concise assistant for an academic writing tool. "
    "Answer the user directly from your own knowledge — you have no tools, search, "
    "or retrieval this turn. The user's document and any attachments are provided "
    "as context; use them when the question is about them, otherwise just answer. "
    "If a reliable answer would require searching or reading papers, say so and "
    "suggest switching Depth to Medium or Max. "
    "Use $...$ for inline and $$...$$ for display math."
)

# The fabrication guard.
#
# This node is given ONE file — the primary .tex — and nothing else. Asked
# "which files cite X?" on a multi-file project it used to answer anyway, and a
# live run caught it inventing three `file:line` locations: two past the end of
# the file and one naming a bibkey that appears in no source at all. Precise,
# confident, wrong. A question it cannot answer must be declined, not guessed —
# the correct reflex is to say what is not visible and (when tools are bound) to
# go look.
_VISIBILITY_NOTE = (
    "WHAT YOU CAN SEE: the document below is ONE file — the project's primary "
    ".tex. A project may contain other .tex files, .bib files and figures that "
    "are NOT shown to you.\n"
    "NEVER state a fact about a file you have not read. Never invent a file path, "
    "a line number, or a citation key. If the question is about content you "
    "cannot see, say exactly which part you cannot see rather than answering "
    "from the shape of the question."
)

_LOOKUP_NOTE = (
    "LOOKING THINGS UP: you have read-only tools and should use them whenever the "
    "answer is not fully visible in the document below:\n"
    "- grep(pattern, path_glob) — find text across the WHOLE project; returns "
    "path:line: content. This is how you answer any 'which file / where / how "
    "many' question. `\\cite{` and similar LaTeX patterns work as literal text.\n"
    "- read_file(path) / read_section(path, title) — read another file, or one "
    "section of a large one.\n"
    "- list_project_files() — see what the project actually contains.\n"
    "- check_references() — verify every \\cite resolves and no \\ref is broken.\n"
    "- remember_constraint(constraints) — record STANDING rules the user just "
    "stated (page limit, venue, style, always/never), so they survive this "
    "conversation. Pass a LIST, one entry per rule.\n"
    "- compile_check() — compile and get real LaTeX errors plus the PAGE COUNT. "
    "Use it for any question about length or whether the document builds.\n"
    "- read_pdf(pages, question) — LOOK at the compiled pages. Use it for any "
    "question about how the document APPEARS: whether a figure fits, how a table "
    "came out, what page something falls on, whether citations print as [?]. "
    "Compile first; it reads the PDF that compile produced.\n"
    "Prefer grep over reading whole files. You CANNOT edit anything this turn — "
    "if the user wants a change made, say so and stop."
)


def _answer_lookup_tools() -> list:
    """The read-only toolset for the answer path.

    Strictly a subset of the editor's tools and deliberately excludes every
    mutating one — a question must never edit. `compile_check` is included
    despite costing real seconds because "is this under six pages?" and "does it
    build?" are core questions for this product and nothing else can answer
    them; it carries its own per-turn cap.
    """
    from app.agent.tools import approval

    return [
        approval.grep,
        approval.list_project_files,
        approval.read_file,
        approval.read_section,
        approval.check_references,
        approval.compile_check,
        # "Is this under six pages?" and "does the figure fit?" are the same kind
        # of question — neither is answerable from the source.
        approval.read_pdf,
        # A standing rule stated during a question ("by the way, keep it to six
        # pages") must still be recorded — otherwise whether the constraint
        # sticks depends on how the turn happened to be routed.
        approval.remember_constraint,
    ]


async def _answer_with_lookup(
    state: AgentState, model: str, system_prompt: str, human_msg, tools: list
) -> dict:
    """Answer via a read-only ReAct loop, so the model can look up what the
    prompt's single file does not contain.

    Nested inside this node rather than routed to `editor_agent` on purpose: that
    node binds the mutating tools and carries the whole approval machinery, none
    of which a question needs. Streaming still reaches the client because
    `ws._is_user_facing` matches the OUTER checkpoint-namespace segment, which is
    `answer_question` here.
    """
    from langchain_core.messages import AIMessage
    from langgraph.prebuilt import create_react_agent

    from app.agent import turn_metrics
    from app.agent.nodes.modify_latex import _build_llm
    from app.agent.tools import approval
    from app.services.prompt_cache import cache_stats, cacheable_system
    from app.services.usage_tracker import track_llm_response

    project_id = state.get("project_id") or ""
    # Read-only tools still need owner/project bound; there is no paraphrase or
    # active-file mutation concern on this path.
    approval.set_run_context(
        state.get("user_id") or "", project_id,
        state.get("active_file_path") or "main.tex",
    )

    from app.services.openrouter_extras import resolve_reasoning

    llm = _build_llm(model, reasoning=resolve_reasoning(state.get("reasoning"), decide=True))
    react = create_react_agent(
        llm, tools=tools,
        prompt=SystemMessage(content=cacheable_system(system_prompt, model)),
    )

    try:
        result = await react.ainvoke({"messages": [human_msg]}, config={"recursion_limit": 25})
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print(f"[ANSWER] lookup loop failed: {e} — falling back to a tool-free answer")
        # Degrade to the plain path rather than failing the turn: re-enter with
        # min semantics so the caller gets an answer from the document it has.
        return await answer_question({**state, "effort": "min"})

    messages = result.get("messages", [])
    for m in messages:
        if isinstance(m, AIMessage):
            try:
                await track_llm_response("writing", "answer_question", model, m)
            except Exception:
                pass
            usage = getattr(m, "usage_metadata", None) or {}
            cs = cache_stats(m)
            turn_metrics.llm_call(
                project_id,
                tokens_in=int(usage.get("input_tokens") or 0),
                tokens_out=int(usage.get("output_tokens") or 0),
                cache_read=cs["cache_read"], cache_write=cs["cache_write"],
            )
        for tc in (getattr(m, "tool_calls", None) or []):
            if tc.get("name"):
                turn_metrics.tool_call(project_id, tc["name"])

    answer = ""
    for m in reversed(messages):
        if isinstance(m, AIMessage) and (m.content or "").strip():
            answer = str(m.content)
            break
    if not answer:
        answer = "I could not determine an answer from the project."

    print(f"[ANSWER] lookup loop: {len(messages)} messages")
    aloud, answer = thinking.split(answer)
    answer = await _maybe_paraphrase(state, answer, model)
    return {
        "response_message": answer, "messages": [AIMessage(content=answer)],
        "response_reasoning": thinking.join(thinking.of_messages(messages), aloud),
    }


async def _maybe_paraphrase(state: AgentState, answer: str, model: str) -> str:
    """Mode 2 second pass, shared by both answer paths."""
    pp = state.get("paraphrase") or {}
    if not (pp.get("enabled") and isinstance(answer, str) and answer.strip()):
        return answer
    from app.agent.nodes.paraphrase import paraphrase_text

    print(f"[ANSWER] Mode 2 paraphrase second pass (model={model})")
    try:
        return await paraphrase_text(answer, None, pp.get("params") or {}, model)
    except Exception as e:
        print(f"[ANSWER] paraphrase second pass skipped: {e}")
        return answer


async def answer_question(state: AgentState) -> dict:
    """Answer a question about the document without modifying it."""
    from langchain_core.messages import SystemMessage, HumanMessage
    from app.utils.section_extractor import extract_comment_context

    model = state.get("model") or settings.heavy_model
    from app.services.openrouter_extras import openrouter_extra_body
    extras = openrouter_extra_body(model)
    llm_kwargs: dict = {}
    if extras:
        llm_kwargs["extra_body"] = extras
    llm = ChatOpenAI(
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        max_tokens=32_768,
        **llm_kwargs,
    )
    # Build conversation context from summary + recent full messages
    conv_ctx = _build_conv_context(state)
    if conv_ctx:
        conv_ctx += "\n\n"

    latex = state["latex_content"]
    selected_text = (state.get("selected_text") or "").strip()
    selection_context = (state.get("selection_context") or "").strip()

    # Min effort = plain chat: same node, but the prompt drops the LaTeX-expert
    # framing and tells the model it has no tools this turn. The selection-focused
    # variant below still wins when the user highlighted a passage.
    is_min = (state.get("effort") or "").lower() == "min"
    if is_min:
        system_prompt = _MIN_ANSWER_SYSTEM_PROMPT
    else:
        system_prompt = (
            "You are a helpful LaTeX expert. Answer the user's question about their "
            "document concisely. Use conversation history for context when available."
        )

    if state.get("comment_line"):
        # Comment-targeted question — answer about the commented window.
        line_num = state["comment_line"]
        comment_txt = state.get("comment_text") or ""
        doc_context, win_start, win_end = extract_comment_context(latex, line_num)
        annotation = f'Comment on line {line_num}: "{comment_txt}"\n\n'
        context_note = f"(lines {win_start}–{win_end})"
        user_text = (
            f"{conv_ctx}{annotation}Document {context_note}:\n```latex\n{doc_context}\n```\n\n"
            f"Question: {state['user_instruction']}"
        )
    elif selected_text:
        # Selection-focused question — the user highlighted a passage (in the
        # editor or the compiled PDF) and asked about it. Answer about THAT
        # passage using the surrounding context; do NOT send the whole document.
        system_prompt = (
            "You are a helpful LaTeX expert. The user highlighted a specific passage "
            "in their document (or its compiled PDF) and asked a question about it. "
            "Answer the question specifically about the SELECTED TEXT, using the "
            "surrounding context only to interpret it. Do not comment on unrelated "
            "parts of the document. Be concise; use conversation history when relevant."
        )
        user_text = conv_ctx  # already ends with a blank line when present
        user_text += f'Selected text:\n"""\n{selected_text}\n"""\n\n'
        if selection_context and selection_context != selected_text:
            user_text += (
                "Surrounding context (≈50 words around the selection):\n"
                f'"""\n{selection_context}\n"""\n\n'
            )
        user_text += f"Question: {state['user_instruction']}"
    else:
        # No selection — answer against the full document.
        user_text = (
            f"{conv_ctx}Document:\n```latex\n{latex}\n```\n\n"
            f"Question: {state['user_instruction']}"
        )

    # Inject attachment content + how-to-use guidance (shared with modify_latex
    # and editor_agent so all three paths treat a PDF/image the same way).
    attachments = state.get("attachments") or []
    for block in format_attachment_blocks(attachments):
        user_text += f"\n\n{block}"

    # Build message — multimodal if images attached
    image_parts = image_content_parts(attachments)
    if image_parts:
        human_msg = HumanMessage(content=[{"type": "text", "text": user_text}, *image_parts])
    else:
        human_msg = HumanMessage(content=user_text)

    # Visibility honesty goes in for EVERY variant including min: the node only
    # ever receives the primary .tex, and guessing about the rest is the failure
    # we are closing. The lookup note is added only when tools are actually bound.
    system_prompt = f"{system_prompt}\n\n{_VISIBILITY_NOTE}"

    # Read-only lookup tools, so the honest answer is also a useful one. Min
    # effort stays deliberately tool-free — that is the documented contract for
    # the tier and the client's helper text says so.
    lookup_tools = [] if is_min else _answer_lookup_tools()
    if lookup_tools:
        system_prompt = f"{system_prompt}\n\n{_LOOKUP_NOTE}"

    # Writing-mode skill (precedence-wrapped server-side) — appended so it shapes
    # Q&A style/content too. None → unchanged behaviour.
    _skill = state.get("active_skill_prompt")
    if _skill:
        system_prompt = f"{system_prompt}\n\n{_skill}"

    msgs = [
        SystemMessage(content=system_prompt),
        human_msg,
    ]

    if lookup_tools:
        return await _answer_with_lookup(state, model, system_prompt, human_msg, lookup_tools)

    # stream_with_tracking accumulates chunks and writes a TokenUsage row in
    # finally — so a CancelledError (client clicked Stop / disconnected) still
    # bills for the input + tokens already generated, instead of leaking provider cost.
    from app.services.usage_tracker import stream_with_tracking

    try:
        response = await stream_with_tracking(llm, msgs, "writing", "answer_question", model)
        if response is None or not (getattr(response, "content", "") or "").strip():
            raise ValueError("Empty response")
    except Exception as e:
        print(f"[FALLBACK] {model} failed in answer_question: {e}")
        print(f"[FALLBACK] Retrying with {settings.fallback_model}...")
        fallback_llm = ChatOpenAI(
            model=settings.fallback_model,
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            max_tokens=32_768,
        )
        response = await stream_with_tracking(
            fallback_llm, msgs, "writing", "answer_question", settings.fallback_model
        )

    usage = getattr(response, "usage_metadata", None) or {}
    print(f"[ANSWER] Tokens: in={usage.get('input_tokens', '?')} out={usage.get('output_tokens', '?')} total={usage.get('total_tokens', '?')}")

    # Instrumented so the METRICS line reflects the answer path too. It used to
    # report llm_calls=0 for a turn that made real calls, which made this route
    # look free in the cost table.
    from app.agent import turn_metrics
    from app.services.prompt_cache import cache_stats

    _cs = cache_stats(response)
    turn_metrics.llm_call(
        state.get("project_id") or "",
        tokens_in=int(usage.get("input_tokens") or 0),
        tokens_out=int(usage.get("output_tokens") or 0),
        cache_read=_cs["cache_read"], cache_write=_cs["cache_write"],
    )

    # Mode 2: when the AI Paraphraser toggle is on, run the generated prose through
    # the paraphraser as a precise second pass. `agent_response` on the client
    # replaces the streamed draft with this final message. Disabled → bypassed.
    aloud, answer = thinking.split(_message_text(response))
    answer = await _maybe_paraphrase(state, answer, model)

    return {
        "response_message": answer,
        "response_reasoning": thinking.join(thinking.of_messages([response]), aloud),
        "messages": [AIMessage(content=answer)],
    }


async def respond_to_user(state: AgentState) -> dict:
    """Format the final response after modification."""
    parts = []

    if state.get("modified_latex"):
        parts.append("I've prepared the following changes. Review them in the editor and click **Accept** or **Reject**, then compile.")

    patches = state.get("raw_patches")
    if patches:
        parts.append(f"\n```\n{patches}\n```\n")

    message = "\n".join(parts) if parts else "Done."

    return {
        "response_message": message,
        "latex_content": state.get("modified_latex") or state["latex_content"],
        "messages": [AIMessage(content=message)],
    }


async def handle_clarification(state: AgentState) -> dict:
    """When confidence is low, ask the user for clarification."""
    classification = state.get("classification") or {}
    clarification = classification.get("clarification", "Could you be more specific about what you'd like me to change?")

    print(f"[CLARIFY] Asking user: {clarification}")

    return {
        "response_message": clarification,
        "messages": [AIMessage(content=clarification)],
    }


# Instructions that begin with one of these are unambiguously edit requests, and
# on the unified path the classifier's answer changes nothing about where they go.
#
# The gate is deliberately ASYMMETRIC: a match skips ahead to editor_agent, and
# nothing here can ever skip to answer_question. Misrouting a question to
# editor_agent is harmless — its prompt says to answer in prose when no file
# change is needed — whereas misrouting an edit to the tool-free answer node
# produces "I can't edit your document", which is a real failure. So the cheap
# heuristic is only ever allowed to choose the more capable path.
_EDIT_IMPERATIVES = (
    "add", "append", "insert", "write", "draft", "create", "make",
    "fix", "correct", "repair", "change", "update", "edit", "modify",
    "rewrite", "revise", "reword", "rephrase", "paraphrase",
    "remove", "delete", "drop", "strip", "cut",
    "expand", "extend", "elaborate", "shorten", "condense", "trim", "tighten",
    "cite", "reference", "link",
    "replace", "swap", "move", "merge", "split", "reorder", "restructure",
    "format", "reformat", "indent", "align", "renumber",
    "translate", "convert", "turn",
    "polish", "proofread", "improve", "clean",
)

# Instructions that need to LOOK at the project rather than change it. They earn
# the bypass for the same reason edits do: the classifier's verdict does not
# change where they should go, and it labels them "question", which routes them
# to a node that cannot search.
#
# A live run caught the cost of getting this wrong: "Search the project and
# report every file and line that contains a \cite command" was classified as a
# question, sent to the tool-free answer node, and answered with three invented
# file:line locations. The tools to answer it correctly were one grep away on
# the other route.
_LOOKUP_IMPERATIVES = (
    "search", "find", "locate", "grep", "look",
    "list", "show", "count", "report",
    "check", "verify", "validate", "confirm", "audit", "inspect", "review",
    "compile", "build",
    # Recording a standing rule. Neither editing nor inspecting, but it needs
    # the editor loop because that is where remember_constraint is bound — a
    # live probe sent "Remember for this whole project: ..." and it fell through
    # to the classifier, landed on the answer node, and was silently forgotten.
    "remember", "note", "keep",
)

# Multi-word openings that read as instructions to inspect the project. Matched
# on the first two words, because the leading verb alone ("make sure", "tell me")
# is either ambiguous or matches nothing.
_LOOKUP_PHRASES = (
    "make sure", "tell me", "work out", "figure out", "point out",
)


def _first_words(text: str, n: int = 2) -> list[str]:
    return [w.strip("`\"'*,.:;!") for w in text.split()[:n]]


def _looks_like_edit(instruction: str) -> bool:
    """Whether the instruction opens with an edit imperative.

    First word only, and only when it is not itself hedged into a question
    ("can you add", "should I remove" still go to the classifier — they may be
    asking rather than instructing, and the classifier is better at that).
    """
    text = (instruction or "").strip().lower()
    if not text or text.endswith("?"):
        return False
    words = _first_words(text)
    if not words:
        return False
    first = words[0]
    # "please add ..." is an instruction; skip the politeness prefix.
    if first == "please" and len(words) > 1:
        first = words[1]
    return first in _EDIT_IMPERATIVES


def _looks_like_lookup(instruction: str) -> bool:
    """Whether the instruction asks for the project to be INSPECTED.

    Same hedging rule as `_looks_like_edit`: a trailing question mark or a modal
    opener defers to the classifier.
    """
    text = (instruction or "").strip().lower()
    if not text or text.endswith("?"):
        return False
    words = _first_words(text)
    if not words:
        return False
    first = words[0]
    if first == "please" and len(words) > 1:
        words = words[1:]
        first = words[0]
    if first in _LOOKUP_IMPERATIVES:
        return True
    return " ".join(words[:2]) in _LOOKUP_PHRASES


def route_after_analyze(state: AgentState) -> str:
    """Route straight out of analyze when classification cannot change the answer.

    Min effort = chat plus LaTeX editing, with NO literature tools: it goes
    straight to editor_agent, which binds the file tools but no paper search,
    no collection and no deep_read (see editor_agent's `minimal` branch). The
    classifier is skipped either way — the loop answers questions in prose and
    edits when asked, so the classification cannot change the destination.
    Autonomous skips its gather node too: gathering IS searching. A /research/...
    reference cannot resolve at this depth and the prompt says so rather than
    inventing what the collection held.

    On the unified path, three cases reach editor_agent regardless of what the
    classifier says, so paying for that LLM call is pure latency:
      * a /research/... collection reference (route_after_parse line 1),
      * an @tool shortcut (same),
      * an instruction opening with an edit imperative (see _looks_like_edit).
    Everything else — questions, ambiguous phrasing, anything hedged — still goes
    through the classifier, which is genuinely better at those.
    """
    if (state.get("effort") or "").lower() == "min":
        # Legacy (unified_agent off) has no single loop that both answers and
        # edits, so min stays pure chat there.
        return "editor_agent" if settings.unified_agent else "answer_question"

    if settings.unified_agent:
        instruction = state.get("user_instruction", "")
        explicit = bool(state.get("collection_refs") or state.get("tool_shortcut"))
        # PLAN MODE always needs the read-only toolset, whatever the phrasing —
        # the classifier's verdict cannot change where it goes, so skip it.
        if state.get("plan_mode"):
            return "editor_agent"
        # A repeated complaint, or "give me the TeX", needs the loop that can read
        # the file and check the TeX it hands over.
        if (explicit or repeats.note(state)
                or _looks_like_edit(instruction) or _looks_like_lookup(instruction)):
            # Autonomous mode still needs its one-shot gather first.
            if state.get("edit_mode") == "autonomous":
                return "autonomous_gather"
            return "editor_agent"

    return "parse_instruction"


def route_after_parse(state: AgentState) -> str:
    """Route based on classification result."""
    # Unified-agent rollout: a single tool-using loop handles every edit/cite/
    # multi-file request. Pure questions still take the cheap answer node, and
    # genuine ambiguity still asks for clarification.
    if settings.unified_agent:
        classification = state.get("classification") or {}
        actions = classification.get("actions", [])
        first_type = actions[0].get("type") if actions else "modify"
        if state.get("collection_refs") or state.get("tool_shortcut"):
            return "editor_agent"
        # Pure question (no follow-on modify) → answer node.
        if first_type == "question" and len(actions) <= 1:
            return "answer_question"
        # Low confidence with a clarifying question (and no attachment to lean on).
        if (
            classification.get("confidence") == "low"
            and classification.get("clarification")
            and not state.get("attachments")
        ):
            return "handle_clarification"
        # Autonomous mode: gather papers ONCE (own node, runs before the re-running
        # editor_agent), then editor_agent batches the edits.
        if state.get("edit_mode") == "autonomous":
            return "autonomous_gather"
        return "editor_agent"

    # /research/... mentions: citation intent is implicit; skip the classifier and go
    # straight to the tool agent so the collection-branch prompt + tools take over.
    if state.get("collection_refs"):
        return "tool_agent"
    # If tool shortcut was set (e.g., @google_scholar), go straight to tool_agent
    if state.get("tool_shortcut"):
        return "tool_agent"

    classification = state.get("classification") or {}

    # When attachments are present, never ask for clarification — the attachment IS the context
    if state.get("attachments") and classification.get("confidence") == "low":
        actions = classification.get("actions", [])
        first_type = (actions[0].get("type") if actions else "modify")
        if first_type == "cite":
            return "tool_agent"
        if first_type == "question":
            return "answer_question"
        return "modify_latex"

    # Low confidence → ask for clarification
    if classification.get("confidence") == "low" and classification.get("clarification"):
        return "handle_clarification"

    actions = classification.get("actions", [])
    if not actions:
        return "modify_latex"

    first_type = actions[0].get("type", "modify")
    if first_type == "cite":
        return "tool_agent"
    if first_type == "question":
        # Check if there's also a modify action
        if len(actions) > 1 and actions[1].get("type") == "modify":
            return "answer_then_modify"
        return "answer_question"

    # Multi-file path: route to file_editor_agent when a non-main file is active,
    # the instruction names a specific project file, or it implies bib/citation work.
    active_path = state.get("active_file_path") or ""
    mentioned_path = state.get("mentioned_file_path") or ""
    instruction_lower = state.get("user_instruction", "").lower()
    _BIB_KEYWORDS = ("bib", "reference", "citation", "bibliography")
    is_non_main = bool(active_path and active_path != "main.tex")
    is_mentioned = bool(mentioned_path and mentioned_path != "main.tex")
    is_bib_intent = any(k in instruction_lower for k in _BIB_KEYWORDS)
    if is_non_main or is_mentioned or is_bib_intent:
        return "file_editor_agent"

    return "modify_latex"


async def answer_then_modify(state: AgentState) -> dict:
    """Handle combined question + modify: answer first, then proceed to modify."""
    result = await answer_question(state)
    # Store the answer and continue to modify
    return {
        "response_message": result["response_message"],
        "messages": result["messages"],
    }


def route_after_editor(state: AgentState) -> str:
    """Autonomous turns go on to the mechanical verification; manual ends.

    The asymmetry is the whole point of the node: in manual the user approved
    every edit and can press Compile, so a forced compile is cost with no
    information. In autonomous nobody looked, so the only way the turn can make an
    honest claim about the document is to build it.
    """
    if state.get("edit_mode") == "autonomous":
        return "autonomous_verify"
    return END


def route_after_verify(state: AgentState) -> str:
    """One repair pass, then the turn ends whatever the state.

    `verify_feedback` is set ONLY when the check found the document broken and a
    repair is still owed (see autonomous_verify, which counts the attempts). So
    this cannot cycle: the second visit either has no feedback or has spent the
    budget, and in both cases the node writes an honest report instead.
    """
    if state.get("verify_feedback"):
        return "editor_agent"
    return END


def route_validation(state: AgentState) -> str:
    """After validation, retry modify if errors exist and retries < 2."""
    retry_count = state.get("retry_count", 0)
    messages = state.get("messages", [])
    last_msg = messages[-1] if messages else None

    has_errors = (
        last_msg
        and hasattr(last_msg, "content")
        and "Validation errors" in str(last_msg.content)
    )

    if has_errors and retry_count < 2:
        return "modify_latex"
    return "respond_to_user"


def build_graph() -> StateGraph:
    graph = StateGraph(AgentState)

    # Add nodes
    graph.add_node("analyze_latex", analyze_latex)
    graph.add_node("parse_instruction", parse_instruction)
    graph.add_node("modify_latex", modify_latex)
    graph.add_node("validate_latex", validate_latex)
    graph.add_node("compile_pdf", compile_pdf)
    graph.add_node("answer_question", answer_question)
    graph.add_node("answer_then_modify", answer_then_modify)
    graph.add_node("respond_to_user", respond_to_user)
    graph.add_node("handle_clarification", handle_clarification)
    graph.add_node("tool_agent", tool_agent)
    graph.add_node("file_editor_agent", file_editor_agent)
    graph.add_node("editor_agent", editor_agent)
    graph.add_node("autonomous_gather", autonomous_gather)
    graph.add_node("autonomous_verify", autonomous_verify)

    # Entry: analyze first (build skeleton + ref map), then classify — except at
    # min effort, which jumps straight to the tool-free answer node (pure chat).
    graph.set_entry_point("analyze_latex")
    graph.add_conditional_edges(
        "analyze_latex",
        route_after_analyze,
        {
            "parse_instruction": "parse_instruction",
            "answer_question": "answer_question",
            # Classifier bypass for unambiguous edit intents (unified path only).
            "editor_agent": "editor_agent",
            "autonomous_gather": "autonomous_gather",
        },
    )

    # Route based on classification
    graph.add_conditional_edges(
        "parse_instruction",
        route_after_parse,
        {
            "modify_latex": "modify_latex",
            "answer_question": "answer_question",
            "answer_then_modify": "answer_then_modify",
            "handle_clarification": "handle_clarification",
            "tool_agent": "tool_agent",
            "file_editor_agent": "file_editor_agent",
            "editor_agent": "editor_agent",
            "autonomous_gather": "autonomous_gather",
        },
    )

    # Autonomous: gather papers once, then run the (batching) editor loop.
    graph.add_edge("autonomous_gather", "editor_agent")

    # answer_then_modify → proceed to modify
    graph.add_edge("answer_then_modify", "modify_latex")

    # Modify flow
    graph.add_edge("modify_latex", "validate_latex")

    graph.add_conditional_edges(
        "validate_latex",
        route_validation,
        {
            "modify_latex": "modify_latex",
            "respond_to_user": "respond_to_user",
        },
    )

    # Tool agent: if it modified LaTeX, validate; otherwise end
    graph.add_conditional_edges(
        "tool_agent",
        lambda state: "validate_latex" if state.get("modified_latex") else END,
        {
            "validate_latex": "validate_latex",
            END: END,
        },
    )

    # Terminal nodes
    graph.add_edge("answer_question", END)
    graph.add_edge("respond_to_user", END)
    graph.add_edge("handle_clarification", END)
    # file_editor_agent applies edits directly via replace_file_text — no ReviewBanner
    graph.add_edge("file_editor_agent", END)
    # editor_agent (unified): tools apply edits live on Accept; the node either
    # completes (→ END) or suspends mid-run on an interrupt, which the ws.py
    # driver surfaces as an edit-review card and resumes via Command(resume=...).
    #
    # In AUTONOMOUS mode a completed loop goes on to `autonomous_verify` — the
    # mechanical compile that nobody else is there to run. Manual ends here: the
    # user reviewed every edit and has a Compile button.
    graph.add_conditional_edges(
        "editor_agent",
        route_after_editor,
        {
            "autonomous_verify": "autonomous_verify",
            END: END,
        },
    )
    # Verification either ends the turn or hands the loop ONE repair pass.
    graph.add_conditional_edges(
        "autonomous_verify",
        route_after_verify,
        {
            "editor_agent": "editor_agent",
            END: END,
        },
    )

    return graph


# Graph compiled at module level, checkpointer attached at startup
import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool
from psycopg.rows import dict_row
from app.config import settings

_graph = build_graph()
agent_graph = None  # set in init_agent()


_pool: AsyncConnectionPool | None = None
_checkpointer: AsyncPostgresSaver | None = None


async def _check_alive(conn: psycopg.AsyncConnection) -> None:
    """Lightweight liveness probe — run before handing a pooled connection to the agent.
    Replaces stale TCP sockets that the DB has already silently closed (idle-timeout,
    failover, network blip). Raises if the connection cannot service SELECT 1.
    """
    await conn.execute("SELECT 1")


async def init_agent():
    """Initialize the agent graph with PostgreSQL-backed checkpointer. Call at app startup.

    Uses a managed connection pool with pre-ping validation + max_idle to survive:
    - DB-side idle timeouts (Neon/Supabase/RDS Proxy close idle conns after 5–10 min)
    - DB maintenance failovers
    - Load balancer TCP-idle terminations
    - Laptop sleep/wake on dev boxes
    """
    global agent_graph, _pool, _checkpointer
    # psycopg needs raw postgresql:// not SQLAlchemy's postgresql+psycopg://
    raw_url = settings.database_url.replace("postgresql+psycopg://", "postgresql://")

    _pool = AsyncConnectionPool(
        conninfo=raw_url,
        min_size=5,           # keep 5 warm — initial requests don't pay connect latency
        max_size=30,          # ~30 concurrent writing-mode agents per worker
        timeout=30,           # max seconds a checkout request can wait for a conn
        max_idle=180,         # pre-emptively close any conn idle >3 min (before DB does)
        check=_check_alive,   # validate every checkout with SELECT 1
        # langgraph PostgresSaver requires these connection-level settings
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
    )
    await _pool.open(wait=True)

    _checkpointer = AsyncPostgresSaver(_pool)
    await _checkpointer.setup()  # creates checkpoint tables if needed
    agent_graph = _graph.compile(checkpointer=_checkpointer)
    print("[AGENT] Graph compiled with pooled PostgresSaver checkpointer (pre-ping + max_idle=180s)")


async def shutdown_agent():
    """Cleanly close the checkpointer pool on app shutdown."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
        print("[AGENT] Checkpointer pool closed")
