from typing import Annotated, Sequence, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph import add_messages


class AgentState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    latex_content: str
    user_instruction: str
    selected_text: str | None
    selection_range: dict | None
    selection_context: str | None  # ±N words around the selection (PDF page text or .tex source)
    user_id: str
    project_id: str
    model: str | None
    edit_mode: str | None       # "manual" (vanilla ReAct, per-edit accept) | "autonomous" (ReWOO, auto-apply)
    # PLAN MODE: investigate and propose, change nothing. Enforced by binding no
    # mutating tool, not by prompt instruction. Ignored in autonomous mode (the
    # two are contradictory). None/False → normal editing.
    plan_mode: bool | None
    # Depth tier. In WRITING mode: "min" (chat + LaTeX editing, routed straight to
    # editor_agent with NO literature tool bound) | "medium" (abstracts only) |
    # "max" (deep_read bound — retrieval INSIDE paper PDFs). Research mode's "min"
    # is stricter still: pure chat, no loop at all. Every deep read costs seconds,
    # so depth is chosen rather than inferred. None → medium.
    effort: str | None
    reasoning: str | None        # 3-state reasoning control: "on" | "off" | "hybrid" (default hybrid)

    # Stage 1 classification result
    classification: dict | None  # {actions, confidence, clarification}
    skeleton: str | None         # document structure summary
    ref_map_summary: str | None  # reference dependency summary (verbose; classifier)
    # Compact issues-first cross-reference report (cite keys in use, dangling
    # \ref, unreferenced \label) built by analyze_latex and injected into the
    # editing loop's prompt. None → omitted, prior behaviour.
    ref_health: str | None

    # Comment-targeted context
    comment_line: int | None
    comment_text: str | None

    # AI Paraphraser (Mode 2: auto-paraphrase generated text). When `enabled`,
    # writing nodes run their generated delta through the shared paraphraser as a
    # precise second pass. Absent/None → disabled (zero-overhead bypass, today's
    # behavior). `params` carries {intensity, register, reading_level, preserve_terms}.
    paraphrase: dict | None  # {enabled: bool, params: {...}}

    # Writing-mode Skill: the user's active skill, already resolved + precedence-wrapped
    # server-side (app.services.skills_catalog.resolve_active_skill_prompt). Injected into
    # the writing system prompt. None → no skill (zero-overhead bypass, prior behaviour).
    active_skill_prompt: str | None

    # Attachments (PDF text or image base64)
    attachments: list[dict] | None  # [{id, filename, file_type, content}]

    # Whether the CALLER's plan includes AI image generation (entitlements
    # "image_generation", Plus+). Resolved at the transport, not in the node, so
    # the node stays free of DB access — and checkpointed, so an Accept/Reject
    # resume re-binds the same toolset it started with. None/False → generate_figure
    # is simply not bound, and the prompt never mentions it.
    can_generate_images: bool | None

    # Tool agent fields
    search_papers: list[dict] | None     # Papers found by citation search
    search_queries: list[str] | None     # Queries used for search
    venue_preference: str | None         # User's preferred venue/field
    tool_shortcut: str | None            # "@scholar" etc — skip classification

    # /research/<project>[/<paper>] mentions resolved server-side from the WS payload.
    # Each entry: {project_id, project_name, papers: [paper_row_dict, ...], is_full_collection: bool}
    # Plain dicts so LangGraph checkpoints stay JSON-serializable.
    collection_refs: list[dict] | None

    # Rolling memory
    conversation_summary: str | None  # Compressed summary of past turns (updated every 5 turns)
    turn_count: int                   # Counts turns since last summary

    # HITL pause card persistence. Written by tool_agent when it emits the
    # A/B/C sufficiency-or-recursion-limit card. Consumed and cleared by
    # parse_instruction on the next turn when the user replies.
    search_session_summary: str | None

    # Set by modify_latex / tool_agent when an LLM response hit max_tokens
    # mid-output. parse_instruction reads this on the next turn — if the user
    # replies "continue"/"keep going", we route back to modify_latex with the
    # partial text injected as continuation context. Cleared after the resume
    # turn completes.
    truncated_response: str | None

    # Stage 2 results
    modified_latex: str | None
    raw_patches: str | None
    diff: list[dict] | None
    compilation_result: dict | None
    response_message: str | None
    # The model's working-out for this turn, shown collapsed above the answer.
    response_reasoning: str | None
    # Pictures the answer refers to as ![..](preview:N): data: URLs, in order.
    response_previews: list[str] | None
    retry_count: int

    # Multi-file editing (file_editor_agent path)
    active_file_path: str | None      # open file in the editor at send time
    mentioned_file_path: str | None   # project file named in the instruction, if any
    pending_file_edits: dict | None   # {file_path: new_full_content} — applied post-run
    created_files: list[str] | None   # newly created file paths — triggers file_created events

    # ── Autonomous end-of-turn verification ──────────────────────────────────
    # Files this turn actually WROTE, recorded by the tools at the moment bytes
    # land rather than taken from the model's account of itself. Carried in state
    # because `clear_resolved` drops the tool-side record when the node finishes.
    applied_files: list[str] | None
    # Compile/reference verdict handed BACK to the loop for one repair pass. None
    # on a normal turn; set only when the mechanical check found the document
    # broken after the edits were applied.
    verify_feedback: str | None
    # Repair passes spent. Bounds the verify → edit → verify cycle at one; see
    # `route_after_verify`.
    verify_attempts: int | None
    # The turn's summary as it stood BEFORE a repair pass. The repair run writes
    # its own (narrow) response_message over the original, so without this the
    # user is told "fixed the missing brace" and never sees the account of the
    # work the turn actually did.
    pre_repair_summary: str | None
