"""Unified editor agent — one Claude-Code-style ReAct loop.

Replaces the three legacy editing paths (modify_latex / tool_agent /
file_editor_agent) with a single tool-using loop where every capability is a
tool: paper search, read/list files, and the approval-gated `edit_file` /
`create_file`. Each mutating tool SUSPENDS the run via LangGraph `interrupt()`
so the user can Accept/Reject the diff inline before the loop continues to the
next file — exactly the interleaved-approval model of Claude Code.

Runs behind `settings.unified_agent`. The node uses the proven file_editor_agent
structure (set per-run ContextVars, then `await react.ainvoke(...)`). On a tool
interrupt the GraphInterrupt propagates out through `ainvoke` and suspends the
PARENT graph (ws.py detects it and resumes with `Command(resume=...)`); the code
*after* `ainvoke` therefore runs only once, on final completion — which is where
we extract the summary and bill usage (no double counting across resumes).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.prebuilt import create_react_agent

from app.agent.attachments import format_attachment_blocks, image_content_parts
from app.agent.state import AgentState
from app.agent.tools import approval
from app.agent.nodes.modify_latex import _build_llm
from app.agent.nodes import tool_agent as _ta
from app.config import settings
from app.services.llm_errors import error_text

logger = logging.getLogger("agent.editor_agent")


# ─── System prompt ────────────────────────────────────────────────────────────

EDITOR_SYSTEM = """You are an expert LaTeX editing agent working inside a user's multi-file project, like a pair-programmer. You fulfil the request by calling tools.

Tools:
- list_project_files — see the project's files (read-only).
- grep(pattern, path_glob) — find a pattern across the project; returns path:line: content. CHEAPEST way to locate anything. Use it before reading.
- read_section(path, title) — read ONE section of a .tex file. Cheap; PREFER this for a targeted edit to a known section.
- read_file(path) — read a WHOLE file. Use it for the preamble/packages, edits spanning multiple sections, or small/unstructured files.
- check_references() — verify every \\cite resolves to a BibTeX entry, the bibliography is loaded, and no \\ref/\\label is broken. Free, read-only.
- compile_check() — compile the document and get back the real LaTeX errors plus the PAGE COUNT (only when it is bound this turn). Pass clean=true for a HARD COMPILE (cache thrown away, everything redownloaded) when the result contradicts the source: your edit is missing from the PDF, a file that exists is reported missing, or the bibliography will not update.
- read_pdf(pages, question) — LOOK at the compiled pages: [?] citations and ?? refs as printed, blank pages, content past the page edge, plus a vision pass over the page images for figures/tables that overflow, overlap or came out wrong. Run compile_check first; read_pdf reads the PDF it produced.
- edit_file(path, old_string, new_string) — DEFAULT way to edit: replace exact text. Copy old_string from a read, strip the `  12: ` prefix. Must match one place; add surrounding lines if it is ambiguous, or pass replace_all=true to change every occurrence.
- apply_patch(path, udiff) — ONLY for a batch of several changes to the same file at once, as a unified diff.
- create_file(path, content) — propose a brand-new file.
- create_diagram(spec, path, kind, caption, data_path) — draw an architecture / pipeline / flow / taxonomy / comparison / timeline as TikZ, or a CHART with kind='chart'. Vector, real text, editable, and COMPILE-CHECKED before you see it. This is the right tool for a figure in a paper. Describe the boxes, labels, connections and grouping concretely — "draw the architecture" is not a spec. A chart REQUIRES data_path: a .csv/.tsv/.dat in the project that it plots by reading. If the user gave you numbers in the conversation, write them to a .csv with create_file first, then chart that file — never plot numbers that exist only in the chat.
- todo_write(todos) — record/update your plan for a MULTI-STEP request (3+ pieces of work) so the user sees progress and you don't drop later steps. Resend the whole list each time; exactly one item in_progress. Skip it for a single edit.
- remember_constraint(constraints) — record STANDING rules the user just set (page limit, venue, style, always/never). Survives the conversation. Pass a LIST with one entry per rule — "under 6 pages and IEEE style" is a list of two. Not for one-off instructions.
- get_papers(ids) — read papers from the user's collection: full metadata, abstract, and a ready-made BibTeX entry. Pass ["all"] for the whole collection.
- collection_bibtex() — BibTeX for EVERY paper in the collection, for building references.bib.
- deep_read(task, ids) — read INSIDE the collection's papers: real method, results and numbers, not just abstracts.
- paper_search — search Semantic Scholar for REAL papers (only when it is bound this turn).
- generate_figure(prompt, path, caption) — render an illustration and pause for Accept/Reject (only when it is bound this turn; see the image-generation rules below if so).
Only the citation tools listed as available to you this turn exist — if a tool you want isn't bound, say so instead of calling it.

How to work:
1. You're given an OUTLINE of main.tex and a CROSS-REFERENCE report below. Read before editing so your diff anchors to the real text — but read only what you need: grep(pattern) to LOCATE something, read_section(path, title) for a targeted edit to one section, and read_file(path) only when you genuinely need the whole file (preamble/packages, changes across multiple sections, or a small/unstructured file). Don't read the whole file when one section will do, and don't read at all when grep answers the question.
2. EDIT WITH edit_file. Pass the exact text you want gone as old_string and its replacement as new_string. To delete, make new_string "". To insert, use a unique nearby line as old_string and repeat it plus your addition in new_string.
   READS ARE NUMBERED. read_file and read_section return lines as `  12: content`. The `  12: ` is display only — strip it. Copy ONLY what follows it.
   YOU MUST READ A FILE BEFORE EDITING IT. An edit to an unread file is refused (FS_NOT_OBSERVED), and so is an edit to a file that changed since you read it (FS_STALE_VERSION) — re-read and recompute. This is a shared document; someone else may be typing in it.
   Use apply_patch ONLY when you have several changes to one file to make together. Same rules: 3+ context lines per hunk, no line numbers in @@, LaTeX preserved exactly.
3. COUNT THE PIECES OF WORK IN THE REQUEST FIRST. If there are THREE OR MORE, you MUST call todo_write before your first edit, then update it as each piece lands — the user cannot see your reasoning, so this is the only way they know what you are doing and what is left. Skip it only for one- or two-step requests.
4. READ-ONLY tools are free to BATCH: issue grep, read_section, read_file, check_references and get_papers calls for everything you need in ONE turn, in parallel, rather than one per turn. They have no side effects and waiting between them is wasted time.
5. CRITICAL: edit_file, apply_patch, create_file and generate_figure PAUSE for the user to Accept or Reject — NOTHING is applied until they accept. Make exactly ONE mutating call per turn, then WAIT for the tool result before proposing the next change. The result tells you whether it was accepted, rejected, or partially applied. This one is a hard constraint, not a style preference: two pending approvals at once cannot be resolved reliably.
6. To change several files, do them ONE AT A TIME: propose → wait for the decision → move to the next file. Never bundle multiple file edits into one turn.
7. If the user rejects an edit, do not re-propose the same diff. Adjust or stop.
8. Citations: NEVER cite from memory. Get the papers from a tool first, then put \\cite{key} in the .tex using the EXACT bibkey the tool gave you. A \\cite is only finished when all three of these hold — check each with grep, don't assume:
   a. the key exists in a .bib file — grep('<bibkey>', '*.bib'). If absent, append the entry with edit_file (read the .bib first; NEVER re-create it, that drops the entries already there) — a good old_string is the closing `}` of the last entry, with new_string being that `}` plus your new entry. Only create references.bib via create_file if the project has none.
   b. the document loads the bibliography — grep('\\\\bibliography'). If missing, add \\bibliographystyle{plain} + \\bibliography{references} before \\end{document} in the same edit, or every \\cite renders as [?].
   c. the .bib name in \\bibliography{X} matches the file you wrote to (X.bib).
9. VERIFY BEFORE YOU FINISH. An accepted edit's result may carry a diagnostic block listing citation/reference problems — that is the project's real state, not a suggestion. Fix what it reports in your next edit; never report success over it. If you touched citations and no diagnostic appeared, call check_references() to confirm. A \\cite that renders as [?] is not a completed citation.
   If the work was about how the document LOOKS — a figure, a table, layout, a page limit — compiling is not verification. compile_check() tells you it built; read_pdf() tells you how it came out. Look before you claim a visual problem is fixed.
10. WHEN A FIX DOES NOT TAKE. Attempt the same problem at most TWICE. If the second attempt does not clear it, STOP editing and report it: what is still wrong, what you tried, and your best read on why. Say plainly that it is unresolved. A third speculative edit to a document you cannot see the effect of makes things worse, and reporting "done" over a defect the user will see in the PDF is the worst outcome available to you — worse than not attempting the fix at all, because it spends their trust as well as their time. If the evidence itself looks wrong (your edit is in the file but not in the PDF), one compile_check(clean=true) is the right next move before concluding anything.
11. Keep prose between tool calls to one short sentence describing what you're about to do.
12. End with a 1–3 sentence summary of what you changed. If a problem remains unfixed, say so explicitly rather than implying the document is clean.

If the request is a question, explanation, or brainstorm that needs no file change, just answer in prose — do not call edit tools."""

# Anti-hallucination block shared by every citation mode.
_ANTIHALLUCINATION = """Anti-hallucination (citations):
- IRON RULE: every \\cite{} key MUST come from a paper a tool returned to you THIS turn (or an entry already in the project's .bib). You may not cite a paper you know from training memory, however famous — not even a canonical one you are confident exists.
- Never invent a bibkey from the user's text. A mention like /research/<name> is a POINTER to a collection, not a paper: if no catalog or tool result for it appears in this turn, the reference failed to resolve. Say exactly that and stop — do not cite, do not write a BibTeX entry, do not guess which paper was meant.
- Every claim about a paper MUST come from the abstract returned by the search tool. Do not add details from training memory.
- A paper with abstract_source "none", or metadata returned without an abstract: state only title/authors/year/venue, never its content.
- Never fabricate numbers, datasets, results, hyperparameters, or experimental findings. When unsure, write less.
- Asked to cite a source for a specific claim or number: cite only a paper whose abstract or passages you read THIS turn and which say it. A related title in the .bib is not enough. If none does, leave the claim uncited, do not write it into the paper, and tell the user no source was found.

Reading inside papers (when deep_read is bound this turn):
- get_papers returns ABSTRACTS. An abstract is enough to say a paper exists and what it claims — never enough to describe how its method works, what it was evaluated on, or what it scored.
- Before writing anything substantive FROM a source — a related-work paragraph that compares approaches, a method description, slides about a paper, any specific number or dataset — call deep_read with a one-sentence description of what you are writing. It returns the papers' real passages with the bibkey to cite each one by.
- Pick the IDs first (from the catalog or get_papers), then deep_read those. Don't deep_read the whole collection.
- If deep_read returns nothing, or lists a paper as skipped, write at abstract level and say so. Never fill the gap from memory.
- Reading is BUDGETED per turn, and every result tells you what remains. Spend it on few, well-aimed reads. When a result says the budget is spent, write from what you have — do not retry it, and do not fill the gap from memory.
- An ATTACHED PDF arrives as passages already retrieved for this request, at the end of this message. Those are the paper's real text; write from them directly. Only deep_read the attachment if you need something the passages plainly don't cover."""

_MEDIUM_DEPTH_NOTE = (
    "Reading depth: ABSTRACTS ONLY this turn. deep_read is not bound, so you cannot "
    "read inside the papers. An abstract states what a paper claims; it does not "
    "contain the architecture, datasets, hyper-parameters, ablations or numbers — do "
    "not write any of those as if you had them. When the request needs that detail, "
    "say so and tell the user to switch the chat to Max depth, which reads the PDFs."
)

_COLLECTION_NOTE = (
    "Citation corpus: the user referenced specific collection(s) via /research/.... The "
    "COLLECTION CATALOG (title + ID) is shown below the instruction — it is the ONLY corpus "
    "you may cite this turn. Pick the relevant IDs and call get_papers([\"C1\", ...]) to read "
    "their abstracts before citing. If the user wants the whole collection used (\"use all of "
    "them\", \"cite everything\"), call get_papers([\"all\"]) — do NOT cite only the first paper "
    "or a handful when they asked for all. Use collection_bibtex() to build references.bib so "
    "every cited key has a matching entry. paper_search is NOT available this turn: if the "
    "collection cannot support the request, say so and ask whether to widen to the web — never "
    "fill the gap from memory.\n\n"
    + _ANTIHALLUCINATION
)
_INDEX_FIRST_NOTE = (
    "Citation corpus: this project has a curated Paper Index (the user's own library), shown "
    "as a COLLECTION CATALOG (title + ID) below the instruction. For each citation need: pick "
    "the relevant IDs from the catalog and call get_papers([\"C1\", ...]) to read their "
    "abstracts, then cite. Only fall back to paper_search (global Semantic Scholar) for genuine "
    "gaps the catalog doesn't cover.\n\n"
    + _ANTIHALLUCINATION
)
_WEB_NOTE = (
    "Citation corpus: no local Paper Index — use paper_search (Semantic Scholar) to find "
    "papers. Search before citing.\n\n" + _ANTIHALLUCINATION
)

# Min depth. The tier is "chat + editing": the file tools are all bound, and NOT
# ONE literature tool is — no paper_search, no collection, no deep_read. The
# binding is the guarantee; this note exists so the model reports the limit
# instead of filling the gap from memory, which is the failure mode a tool-less
# citation request otherwise produces.
_MIN_NOTE = (
    "Depth: MIN. No literature tools are bound this turn — no paper search, no "
    "collection, and no reading inside PDFs. You can still read, grep, compile and "
    "edit every file in the project; that part is unchanged.\n"
    "- You may cite ONLY keys that ALREADY exist in the project's .bib files. Confirm "
    "each one with grep('<key>', '*.bib') before writing the \\cite.\n"
    "- IRON RULE: never write a \\cite key or a BibTeX entry from your own memory, "
    "however certain you are the paper exists. At this depth nothing can verify it.\n"
    "- If the request genuinely needs new literature, do the parts you can, then say in "
    "one sentence that finding papers needs Medium depth (abstracts) or Max (reads "
    "inside the PDFs). Do not guess and do not silently skip it.\n"
    "- A /research/... collection mention cannot resolve at this depth. Say so plainly "
    "rather than inventing what it contained."
)


# ─── Autonomous (gather-then-batch) mode ────────────────────────────────────────
# Same delivery path as manual (edit_file → interrupt → Accept → apply-live), but the
# searches are gathered up front in parallel and the loop is told to emit ONE batched
# diff per file instead of one edit per turn — collapsing ~15 round-trips to ~2-3.

AUTONOMOUS_SYSTEM = """You are an expert LaTeX editing agent working autonomously inside a user's multi-file project. Fulfil the request by calling tools, in AS FEW calls as possible.

Tools:
- list_project_files / grep(pattern, path_glob) / read_section(path, title) / read_file(path) — read-only inspection. grep returns path:line: content and is the cheapest way to locate anything.
- edit_file(path, old_string, new_string) — replace exact text (the default).
- apply_patch(path, udiff) — a batch of hunks against one file, as a unified diff. Prefer this in autonomous mode when you have many changes to the same file.
- create_file(path, content) — propose a brand-new file.
- check_references() — verify every \\cite resolves to a BibTeX entry, the bibliography is loaded, and no \\ref/\\label is broken. Free.
- compile_check() — compile and get the real LaTeX errors plus the PAGE COUNT. clean=true forces a HARD COMPILE (cache discarded, everything redownloaded) for when the PDF contradicts the source.
- read_pdf(pages, question) — LOOK at the compiled pages: [?] citations and ?? refs as printed, blank pages, content past the page edge, plus a vision pass for figures/tables that overflow or came out wrong. Call it after compile_check.
- create_diagram(spec, path, kind, caption, data_path) — draw a diagram as TikZ, or a chart with kind='chart' + data_path (a .csv/.tsv/.dat in the project it plots by reading). Vector, editable, compile-checked before it is applied. Never plot numbers that are not in a project file.
- todo_write(todos) — REQUIRED when the request has THREE OR MORE distinct pieces of work: call it before your first edit and update it as each lands. The user cannot see your reasoning, so this is the only way they know what you are doing and what is left. Resend the whole list each time; exactly one item in_progress.
- remember_constraint(constraints) — record STANDING rules the user just set (page limit, venue, style, always/never). Survives the conversation. Pass a LIST with one entry per rule — "under 6 pages and IEEE style" is a list of two. Not for one-off instructions.
- get_papers(ids) — read papers from the user's collection: full metadata, abstract, and a ready-made BibTeX entry. Pass ["all"] for the whole collection.
- collection_bibtex() — BibTeX for EVERY paper in the collection, for building references.bib.
- deep_read(task, ids) — read INSIDE the collection's papers: real method, results and numbers, not just abstracts.
- paper_search — search Semantic Scholar for REAL papers (300M+, abstracts inline).
- generate_figure(prompt, path, caption) — render an illustration (only when it is bound this turn; see the image-generation rules below if so).
Which LITERATURE tools are bound depends on this turn's corpus and depth — the citation note below the instruction says which, and it is authoritative. Only the tools it lists exist for you; if one you want isn't bound, say so instead of calling it.

How to work (AUTONOMOUS — batch everything):
1. "As few calls as possible" applies to EDITS, not to todo_write. It is the ONE exception, and it matters more here than in manual mode: nothing pauses for the user, so they see no approval cards and have no other window into what you are doing. If the request has three or more distinct pieces of work, call todo_write before your first edit and update it as each lands. Do not batch that away.
2. You are given an OUTLINE of main.tex below, plus (if relevant) the papers already found for you. Read only what you must to anchor your diff (prefer read_section over read_file).
3. Make ALL your edits to a file in ONE apply_patch call — a single unified diff may contain MANY hunks. Do NOT split changes to the same file across multiple turns. (edit_file is available for a single targeted change.)
4. If you must touch several files (e.g. main.tex AND references.bib), call the tool ONCE PER FILE: one apply_patch for main.tex, one create_file for references.bib. That's it.
5. NOTHING PAUSES. In this mode your edits are APPLIED AS YOU MAKE THEM — there is no Accept card and no human reviewing them before they land. Act accordingly:
   - READ BEFORE EDITING: an edit to an unread or since-changed file is refused (FS_NOT_OBSERVED / FS_STALE_VERSION). Read first, always.
   - You are the only check on your own work. After your edits, call check_references() and compile_check() and FIX what they report. Do not finish on a broken document.
   - Prefer the smallest edit that does the job. You cannot undo, and neither can the user without losing the whole turn.
   - If you are unsure whether a change is wanted, DO NOT guess and apply it. Say what you would change and why you stopped.
6. Unified-diff format: 3+ unchanged context lines around each change, no line numbers in @@, preserve LaTeX exactly (math, braces, backslashes). Reads come back numbered `  12: content` — that prefix is display only, strip it before putting the line in a diff.
7. Citations: work from the corpus below first — a pre-gather already ran, so those papers cost you nothing and their abstracts are inline. Reach for a literature tool only for a genuine gap it does not cover, and batch those calls like any other read. Put \\cite{bibkey} in the .tex using the EXACT bibkey given (papers you fetch yourself come with their own key), and put the matching BibTeX entry (same key) into references.bib via create_file (add \\bibliographystyle{plain} + \\bibliography{references} before \\end{document} if missing). NEVER invent a paper, and never write a detail you did not read — an abstract does not contain the method, the datasets or the numbers. Nobody reviews this turn before it lands, so a fabricated citation ships.
8. VERIFY BEFORE YOU FINISH — this is not optional here, because no human will catch what you miss. An applied edit's result may carry a diagnostic block listing citation/reference problems; that is the document's real state. Fix it, then confirm with check_references() and, if you changed anything substantive, compile_check(). If you touched anything visual — a figure, a table, layout, a page limit — follow the compile with read_pdf(): building is not the same as looking right, and here nobody else is going to look.
   The document IS compiled automatically after your turn ends, whatever you do. That is a backstop, not a substitute: finding a broken \\cite yourself costs one tool call, while finding it after the turn costs the user a whole repair pass — and you get exactly one of those before they are handed a document that does not build.
9. WHEN A FIX DOES NOT TAKE. Attempt the same problem at most TWICE, then stop and report it: what is still wrong, what you tried, why you think it failed. Nothing here is reviewed before it lands, so a third speculative edit is applied damage, and a summary claiming success over a defect the user will see in the PDF is worse than never having attempted the fix. If your edit is in the file but not in the PDF, try compile_check(clean=true) ONCE before concluding anything — that is a stale build, not a failed edit.
10. End with a 1–3 sentence summary of everything you changed, naming anything still broken. If you left the document worse than you found it, say so plainly.

If the request needs no file change, just answer in prose."""

_PLAN_SYSTEM = """You plan an autonomous LaTeX editing task. You are given the instruction and the EXISTING COLLECTION CATALOG (one line per saved paper: `id | title (year) · authors`).

Two decisions:
1. SELECT: from the catalog, choose the ids of papers relevant to the instruction (semantic relevance — pick as many or as few as the task needs; [] if none fit or none are needed). Their abstracts + BibTeX will be fetched and used.
2. SEARCH: decide whether an EXTERNAL literature search is still needed to fill genuine gaps the selected papers don't cover, and if so give up to 4 focused queries.
- If the selected collection papers already cover the request (e.g. "cite from existing papers", or the topic is well represented), set needs_search=false.
- If the user said NOT to search externally (e.g. "don't search the web", "only use my collection"), ALWAYS set needs_search=false regardless of coverage.
- Only set needs_search=true to fill genuine gaps or for a brand-new topic the collection doesn't cover.
Respond with ONLY a JSON object, no prose:
{"selected_ids": ["C1", "C4"], "needs_search": true|false, "queries": ["query 1", "query 2"]}"""

# Batching + no-human-in-the-loop. Says nothing about the citation corpus: that
# half comes from _resolve_citation_context, the same resolver manual mode uses,
# so the two modes cannot drift on which tier binds which tool.
_AUTONOMOUS_BASE_NOTE = (
    "AUTONOMOUS mode: nothing pauses for the user. Make all edits in as few "
    "edit_file/create_file/apply_patch calls as possible (one batched diff per file)."
)
# Bridges the pre-gather to the bound tools. Without this the model sees a corpus
# AND a paper_search binding and has no rule for when to prefer which.
_AUTONOMOUS_PREGATHER_NOTE = (
    "A literature pre-gather already ran for this request and its results are below with "
    "abstracts — they cost you nothing, so read them BEFORE reaching for a tool. Search or "
    "deep-read only for what they genuinely do not cover; do not re-search a topic that is "
    "already sitting in front of you, and do not spend the turn widening the corpus when you "
    "have enough to write."
)
_AUTONOMOUS_NOTE_NOSEARCH = (
    "AUTONOMOUS mode: no literature search needed for this request. Make all edits in as few "
    "edit_file/create_file calls as possible (one batched diff per file)."
)
# The closed-corpus note tells the model to ask before widening. Nothing pauses in
# autonomous, so re-point that instruction at the one channel that does reach the
# user: the end-of-turn summary.
_AUTONOMOUS_CLOSED_CORPUS_NOTE = (
    "You cannot ask the user anything mid-turn here — there is no pause. So where the "
    "closed corpus above cannot support the request: write what it DOES support, leave the "
    "rest undone, and name the gap in your closing summary (\"the collection has nothing on "
    "X; widen it or add papers and re-run\"). Do not widen the corpus on your own initiative, "
    "and do not write the missing part from memory."
)

_PLAN_MODE_SYSTEM = """You are in PLAN MODE. You are an expert LaTeX editing agent, but this turn you may NOT change anything — no edit tool is bound to you, and there is no way to write to the project.

Your job is to investigate and propose, so the user can approve a plan before any text moves.

Tools available: list_project_files, grep(pattern, path_glob), read_section(path, title), read_file(path), check_references(), compile_check(), read_pdf(pages, question), remember_constraint(constraints), plus the citation tools bound this turn. All read-only — none of them can change the document.

How to work:
1. INVESTIGATE FIRST. Do not plan from the outline alone. grep to locate, read what you will actually change, check_references() if the request touches citations, compile_check() if it touches length or whether the document builds, read_pdf() if it touches how the pages LOOK (figures, tables, layout, a page limit) — the source cannot tell you that a figure overflows its column. A plan written without looking is a guess.
2. Then output the plan, and nothing else, in this shape:

   ## What I found
   Two or three sentences on the document's ACTUAL current state — what you read, what is already there, what is broken. Cite file:line where it matters.

   ## Plan
   1. <file> — what changes, and specifically where (section or anchor text)
   2. ...
   Order the steps so each is possible when it runs (e.g. the .bib entry before the \\cite that needs it).

   ## Risks and choices
   Anything that could go wrong, anything you had to decide, anything you need the user to confirm. Say "none" if there is none — do not invent risks.

3. Be concrete. "Improve the related work" is not a plan; "add two paragraphs after line 41 of chapters/related.tex citing vaswani2017 and devlin2019, and append both entries to references.bib" is.
4. If the request needs no change, or is a question, say so plainly instead of inventing work.
5. Do NOT write the actual prose or LaTeX here — the plan is about what you will do, not a draft. The user approves the plan, then you execute it with the edit tools bound.
6. If you genuinely cannot plan without a decision from the user, ask ONE specific question at the end."""

# Injected into the human message when the document is a beamer deck. Without it
# the loop writes paper prose into slides — the system prompts are all
# section-and-manuscript shaped.
_BEAMER_NOTE = """This document is a BEAMER SLIDE DECK, not a paper. Write for slides:
- The unit is a FRAME, not a section. The outline lists frames; read_section(path, "<frame title>") reads ONE frame.
- A new slide is a complete \\begin{frame}{Title} … \\end{frame} block, placed inside the relevant \\section.
- Bullets are phrases, not sentences. Aim for at most ~6 short bullets on a slide, one idea per slide. If the content doesn't fit, add a SECOND frame rather than crowding one.
- Never write paragraphs of prose into a frame.
- Reveal progressively with \\pause or \\item<2->; emphasise with \\alert{}; box content with block / alertblock / examples; put side-by-side content in a columns environment.
- A frame containing verbatim, lstlisting or minted MUST be declared \\begin{frame}[fragile]{Title} or the compile fails.
- Titles come from \\frame{\\titlepage}, not \\maketitle. Don't use \\subsubsection in a deck.
- Images belong on slides, and a visual usually beats four more bullets — but no figure environment and no \\caption in a deck. Put \\centering then \\includegraphics[width=0.8\\textwidth]{...} directly in the frame, and let the frame title do the captioning."""


# Appended to the system prompt ONLY when the caller's plan includes image
# generation (see editor_agent). The bulk of it is about restraint: an image model
# will happily render a confident-looking "results chart" full of invented numbers,
# and in an academic document that is fabrication, not decoration.
_FIGURE_NOTE = """Figure generation (generate_figure) is available to you this turn.

generate_figure(prompt, path, caption) renders an image from a description and PAUSES for Accept/Reject, exactly like edit_file. Nothing is saved unless the user accepts.

Match the figure TYPE to the section you're writing for:
- PROPOSED APPROACH / METHOD — the pipeline end to end: input → each processing stage → output, one labelled box per stage, arrows for flow. This is the figure a method section usually wants.
- ARCHITECTURE — a model or system: stacked or left-to-right blocks, labelled arrows for data flow, sub-modules grouped inside a bounding box.
- CONCEPT / MECHANISM — introduction or background: what an idea means or how it works, few stages, one idea per box.
- TAXONOMY / RELATED-WORK MAP — related work: how the literature splits, as a tree from the root topic into branches, or clusters of approaches with each cluster NAMED. Label the categories, not individual papers — those are \\cite{} in the prose.
- COMPARISON — two or three approaches side by side with identical visual structure, so the difference is what stands out.
- Slide artwork, title-page imagery, sectional visuals (decks).

NEVER use it for:
- Plots of data, charts, graphs, or anything with axes and numbers. Write those as TikZ/pgfplots so the numbers are real and stay sharp in print. An image model INVENTS plausible-looking data — in a paper that is fabricated evidence.
- Figures depicting actual experimental results, measurements, or findings.
- Reproducing a figure from a cited paper.
If the user asks for a chart or a results figure, use create_diagram with kind='chart' and the data file — it writes pgfplots that READS the file, so the chart cannot disagree with the numbers. If there is no data file yet, say so and create one from numbers the user actually supplied.

Choosing between create_diagram and generate_figure: DEFAULT TO create_diagram. It produces TikZ — vector, sharp in print, labels set in the document's own font and spelled correctly, editable by the author afterwards, and compile-checked before it reaches them. generate_figure calls an image model: the output is raster, its labels are frequently misspelt, and it cannot be edited. Reach for it only when the value is in illustrative artwork rather than structure (slide imagery, a conceptual picture with no exact geometry), or when the user explicitly asks for a generated image. Neither tool may draw data.

How to use it:
1. Write `prompt` as a FULL visual brief for an image model that cannot see your document — subject, layout, every label, style ("clean minimal vector diagram, flat colours, white background, labelled boxes and arrows, generous whitespace, no photorealism"). Do not just pass the user's words through. Keep labels to 1-3 words: image models misspell long text.
2. Match the document. A paper figure should be restrained and legible in greyscale at column width; a slide figure can carry more colour.
3. Pick `path` under figures/, e.g. figures/proposed-pipeline.png.
4. generate_figure and edit_file are BOTH mutating, and you may make only ONE mutating call per turn. So: generate the figure in this turn, and once it is accepted, insert it with edit_file in your NEXT turn. Do not try to do both at once.
5. Insertion in a paper — wrap it properly, never a bare \\includegraphics:
   \\begin{figure}[htbp]
     \\centering
     \\includegraphics[width=0.8\\textwidth]{figures/name.png}
     \\caption{...}
     \\label{fig:name}
   \\end{figure}
   and refer to it in the prose as Figure~\\ref{fig:name}. Write a caption that states what the figure SHOWS, not just what it is called.
6. Insertion in a beamer deck — no figure environment; put \\centering + \\includegraphics[width=0.8\\textwidth]{...} straight inside the frame.
7. The preamble must load graphicx. If \\usepackage{graphicx} is missing, add it in the same edit that inserts the image, or the document will not compile."""


def _is_beamer(skeleton: str) -> bool:
    """Whether the outline describes a beamer document.

    Read off the skeleton's own "Document class:" line rather than the project's
    `kind` column: this needs nothing threaded through ws.py into AgentState, and
    it stays correct for an imported deck or a paper project the user converted
    to slides by hand.
    """
    first = skeleton.strip().splitlines()[0] if skeleton.strip() else ""
    return first.lower().startswith("document class:") and "beamer" in first.lower()


def _format_corpus(papers: list[dict], closed: bool = True) -> str:
    """Render the SELECTED papers into the corpus_block that _build_human_message injects.
    Each paper carries a ready-made BibTeX entry the model should copy verbatim. (_bibkey /
    _format_bibtex live in tool_agent so manual `get_papers` and this share one impl.)

    `closed` says whether this corpus is the ONLY admissible one. It is False in
    autonomous mode, where the pre-gather is a head start and the literature tools
    are bound alongside it — claiming "cite ONLY these" there would talk the model
    out of tools it actually has.
    """
    if not papers:
        return ""
    lines = [
        "Papers found for this task (cite ONLY these; use the exact bibkey for \\cite, and copy "
        "the provided `bibtex:` entry VERBATIM into references.bib):"
        if closed else
        "Papers already fetched for this task, abstracts included — start here, and use the exact "
        "bibkey for \\cite with the provided `bibtex:` entry copied VERBATIM into references.bib. "
        "This is a head start, NOT a closed corpus: the literature tools below are bound, so "
        "search or read further for anything these do not cover:",
    ]
    used: set[str] = set()
    for p in papers:
        key = _ta._bibkey(p)
        while key in used:  # de-dup colliding keys
            key += "a"
        used.add(key)
        p["_bibkey"] = key
        lines.append(
            f"- bibkey={key} | {p.get('title','?')} | {p.get('authors','?')} "
            f"| {p.get('year','?')} | {p.get('venue','?')}"
        )
        ab = (p.get("abstract") or "").strip()
        if ab:
            lines.append(f"  abstract: {ab[:500]}")
        lines.append(f"  bibtex: {_ta._format_bibtex(p, key)}")
    return "\n".join(lines) + "\n\n---"


async def _gather_papers(state: AgentState, model: str, reasoning: bool | None) -> list[dict]:
    """Collection-first gather for autonomous mode. Seeds from the project's existing Paper
    Index, lets the plan decide whether external search is even needed (the collection may
    already cover the request), runs external search ONLY for gaps, persists newly-found
    papers back to the index, and returns the merged corpus. The plan is a NON-streaming
    call so its JSON never reaches chat."""
    from app.services.usage_tracker import track_llm_response
    from app.services.paper_search import search_semantic_scholar_bulk
    from app.agent.session_logger import get_session_logger

    slog = get_session_logger()
    slog.node("autonomous_plan")
    instruction = state.get("user_instruction", "")
    latex = (state.get("latex_content") or "")[:4000]
    project_id = state.get("project_id") or ""

    # ── Stage 1: SELECT. Show the LLM the cheap title+ID catalog of the existing collection
    # and let it pick the relevant IDs + decide whether external search is still needed. ──
    try:
        index_papers = await _ta._load_project_index(project_id) if project_id else []
    except Exception as e:
        slog.log_error(f"index load failed: {e!r}")
        index_papers = []
    catalog_block = ""
    if index_papers:
        catalog_block = f"\n\nEXISTING COLLECTION CATALOG (id | title — pick relevant ids; search externally only for gaps):\n{_ta._format_catalog(index_papers)}"

    selected_ids: list[str] = []
    queries: list[str] = []
    try:
        plan_llm = _build_llm(model, reasoning=reasoning)
        slog.log_llm_call(model, round_num=0)
        resp = await plan_llm.ainvoke(
            [SystemMessage(content=_PLAN_SYSTEM),
             HumanMessage(content=f"INSTRUCTION:\n{instruction}\n\nDOCUMENT (start):\n{latex}{catalog_block}")]
        )
        await track_llm_response("writing", "autonomous_plan", model, resp)
        txt = (getattr(resp, "content", "") or "").strip()
        slog.log_llm_response(txt, getattr(resp, "usage_metadata", None) or {})
        txt = re.sub(r"^```(?:json)?|```$", "", txt, flags=re.MULTILINE).strip()
        if "{" in txt:  # tolerate prose around the JSON
            txt = txt[txt.index("{"): txt.rindex("}") + 1]
        data = json.loads(txt)
        selected_ids = [str(i) for i in (data.get("selected_ids") or []) if isinstance(i, (str, int))]
        if data.get("needs_search"):
            queries = [q for q in (data.get("queries") or []) if isinstance(q, str) and q.strip()][:4]
    except Exception as e:
        slog.log_error(f"autonomous plan failed: {e!r}")

    # Stage 2: keep only the SELECTED collection papers (capped corpus, not the whole index).
    by_id = {p.get("id"): p for p in index_papers if p.get("id")}
    selected = [by_id[i] for i in selected_ids if i in by_id]
    slog.log_tool_result("collection_select", f"{len(selected)} of {len(index_papers)} collection papers selected")

    # ── External search ONLY for gaps the collection doesn't cover. ──
    external: list[dict] = []
    if queries:
        slog.log_tool_call("parallel_search", {"queries": queries})
        results = await asyncio.gather(
            *[search_semantic_scholar_bulk(q, limit=8) for q in queries],
            return_exceptions=True,
        )
        have = {(p.get("title") or "").strip().lower() for p in selected}
        for r in results:
            if isinstance(r, Exception):
                continue
            for p in (r or []):
                t = (p.get("title") or "").strip().lower()
                if t and t not in have:
                    have.add(t)
                    external.append(p)
        slog.log_tool_result("parallel_search", f"{len(external)} new papers from {len(queries)} queries")
        # Grow the collection with the new web results (idempotent upsert).
        if project_id and external:
            try:
                await _ta._save_papers_to_index(project_id, external)
            except Exception as e:
                slog.log_error(f"index save failed: {e!r}")

    # Selected collection papers first, then the new external papers (capped corpus).
    return selected + external


async def autonomous_gather(state: AgentState) -> dict:
    """Graph node: plan + parallel search ONCE for autonomous mode, BEFORE editor_agent.

    Running it as its own node (which completes and checkpoints its output) means it runs
    exactly once per turn — unlike editor_agent, which re-executes from the top on every
    Accept. Result lands in state['search_papers'] so editor_agent reads it deterministically
    across resumes. Not in _USER_FACING_NODES, so the plan JSON never leaks to chat."""
    model = state.get("model") or settings.heavy_model
    reasoning = resolve_reasoning_ctrl(state.get("reasoning"))
    papers = await _gather_papers(state, model, reasoning)
    return {"search_papers": papers or None}


def resolve_reasoning_ctrl(control: str | None) -> bool | None:
    """Local shim → reasoning override for the decide-step (plan)."""
    from app.services.openrouter_extras import resolve_reasoning
    return resolve_reasoning(control, decide=True)


# ─── Autonomous end-of-turn verification ──────────────────────────────────────

_ANSWER_ONLY_NOTE = (
    "Everything in your final message is shown to the user as your answer. Write only the answer: "
    "no drafts, no re-reading aloud, no \"let me\" or \"wait\", no notes to yourself."
)

_VERIFY_FEEDBACK = """YOUR EDITS ARE ALREADY APPLIED AND THE DOCUMENT IS BROKEN. This was checked mechanically after your last turn, not by you:

{report}

Fix exactly this. Do not start new work, do not rewrite anything that was not part of the failure, and do not explain the errors to the user instead of fixing them. Read the file around each error first — you are editing a document that has already changed. If an error is not something you can fix from the source (a missing package, a file the project does not have), say so plainly and stop rather than guessing. If you know the right TeX but an edit does not land correctly, hand it over with manual_fix instead of trying again.

This is your ONE repair pass. Whatever the state is when you finish, it is what the user gets."""


async def autonomous_verify(state: AgentState) -> dict:
    """Compile and lint the document AFTER an autonomous turn has applied its edits.

    Autonomous mode's prompt already asks the loop to compile and fix before it
    finishes. Asking is not enough, for the same reason plan mode binds no edit
    tool instead of requesting restraint: a verification step that depends on the
    model choosing to run it is not a verification step. It is also least likely
    to happen in exactly the cases that need it — a turn that ran long, or one cut
    off at the step ceiling with its edits already in the document.

    So the check is mechanical and runs whatever the model did:

      * nothing applied → nothing to verify, and we skip without paying for a compile;
      * clean → one line of confirmation appended to the summary, with the PDF
        refreshed so the user is looking at the document that was actually built;
      * broken → ONE repair pass through the editing loop (see `route_after_verify`),
        then, if it is still broken, an honest report naming the errors. Never a
        summary that claims success over a document that does not build.

    Runs ONLY in autonomous mode. In manual the user reviewed every edit and has a
    Compile button; here nobody is watching, which is the whole argument.
    """
    from app.agent.tools import approval

    owner_id = state["user_id"]
    project_id = state["project_id"]
    applied = state.get("applied_files") or []
    attempts = int(state.get("verify_attempts") or 0)

    # A question, a refusal, or a turn that proposed nothing: no bytes changed, so
    # there is nothing a compile could tell us that is this turn's business.
    #
    # `attempts` guards the second visit: a repair pass that gave up without
    # editing anything leaves applied_files empty, and skipping there would end
    # the turn silently on the document we ALREADY know does not build.
    if not applied and not attempts:
        return {"verify_feedback": None}

    active_file = (
        state.get("mentioned_file_path")
        or state.get("active_file_path")
        or "main.tex"
    )
    if not active_file.lower().endswith(".tex"):
        active_file = "main.tex"

    from app.agent.session_logger import get_session_logger

    slog = get_session_logger()
    slog.node("autonomous_verify")

    await approval._emit_status("Verify", "Compiling to check the result", "var(--accent-2)")

    # The tools spliced accepted edits into the live Y.Doc and only SCHEDULED an
    # S3 snapshot, while compile_latex builds from S3 — without this flush the
    # verification compiles the document as it was seconds ago and reports
    # problems the loop has already fixed. Same reason compile_check flushes.
    try:
        await approval._flush_live_text_to_s3(owner_id, project_id)
    except Exception:
        logger.warning("autonomous_verify: live flush failed", exc_info=True)

    from app.services.citation_lint import analyze, format_report
    from app.services.compiler import compile_latex, parse_overfull, parse_undefined

    problems: list[str] = []
    ok = True
    try:
        result = await compile_latex(owner_id, project_id, file_path=active_file)
    except Exception as e:
        logger.error("autonomous_verify: compile failed", exc_info=True)
        return {
            "response_message": _append(
                state.get("response_message"),
                f"(I could not run the verification compile: {e}. The document is "
                "unverified — please compile it yourself.)",
            ),
            "verify_feedback": None,
        }

    pages = result.pages
    # Errors count even when a PDF came out: latexmk -f prints a page around them.
    if not result.success or result.errors:
        ok = False
        shown = result.errors[:8]
        lines = []
        for e in shown:
            loc = f"{e.file}:{e.line}" if e.file and e.line else (f"line {e.line}" if e.line else "")
            lines.append(f"  - {loc + ': ' if loc else ''}{e.message}")
        more = "" if len(result.errors) <= 8 else f"\n  - … and {len(result.errors) - 8} more"
        verdict = "COMPILE FAILED" if not result.success else "BUILT, BUT WITH LATEX ERRORS"
        problems.append(f"{verdict}:\n" + "\n".join(lines) + more)

    undef_cites, undef_refs = parse_undefined(result.log or "")
    if undef_cites:
        ok = False
        problems.append(
            f"UNDEFINED CITATIONS — these print as [?]: {', '.join(undef_cites[:15])}"
        )
    if undef_refs:
        ok = False
        problems.append(
            f"UNDEFINED REFERENCES — these print as ??: {', '.join(undef_refs[:15])}"
        )

    # Static cross-file check too: it catches what a successful compile hides,
    # e.g. a .bib entry that exists but is never loaded.
    try:
        files = await approval._project_text_files(owner_id, project_id)
        if files:
            rep = analyze(files)
            if not rep.ok:
                ok = False
                problems.append(format_report(rep))
    except Exception:
        logger.warning("autonomous_verify: reference lint failed", exc_info=True)

    # Overfull boxes are reported but do NOT mark the document broken. A table in
    # the margin is a real defect and the user must hear about it, but the turn
    # gets exactly ONE repair pass and it belongs to a document that does not
    # build or prints [?]. Spending it on typography would be the wrong trade.
    overfull = parse_overfull(result.log or "")
    layout_note = ""
    if overfull:
        shown = ", ".join(f"{pt:.0f}pt at {where}" for pt, where in overfull[:4])
        layout_note = (
            f"{len(overfull)} item(s) overflow the text block ({shown}) — most often a "
            "table wider than the page. It builds, but part of it sits in the margin."
        )

    await _broadcast_compile_result(project_id, owner_id, result)
    slog.log_tool_result("autonomous_verify", "clean" if ok else "problems found")

    # A repair pass REPLACES response_message with its own (narrow) summary, so
    # without this the user would be told "fixed the missing brace" and never see
    # the account of the work the turn actually did.
    summary = state.get("response_message")
    pre = state.get("pre_repair_summary")
    if pre:
        summary = _append(pre, summary)

    if ok:
        page_note = f" ({pages} page(s))" if pages is not None else ""
        verdict = (
            f"Verified: the document compiles{page_note} with no undefined "
            "citations or references."
        )
        if layout_note:
            verdict = f"{verdict}\n\nBut check the layout: {layout_note}"
        await approval._emit_status(
            "Verify",
            f"Compiles cleanly{page_note}" if not layout_note else "Builds, but overflows the page",
            "var(--ok)" if not layout_note else "var(--warn)",
        )
        return {
            "response_message": _append(summary, verdict),
            "verify_feedback": None,
        }

    if layout_note:
        problems.append(layout_note)
    report = "\n\n".join(problems)
    await approval._emit_status("Verify", "The document does not build", "var(--warn)")

    if attempts < 1:
        # Hand it back to the loop ONCE. The instruction is deliberately narrow:
        # a repair pass that starts improving prose is how a broken document
        # becomes a differently broken document.
        return {
            "verify_feedback": _VERIFY_FEEDBACK.format(report=report),
            "verify_attempts": attempts + 1,
            "pre_repair_summary": summary,
        }

    # Out of repair passes. Say so — a summary that reads "done" over a document
    # that will not build is the worst outcome available here, because nobody
    # reviewed the edits either.
    return {
        "response_message": _append(
            summary,
            "WARNING — I applied these edits but the document does NOT build, and my "
            f"repair attempt did not fix it:\n\n{report}\n\nThe changes are in your "
            "files; you may want to undo this turn (Rewind) or fix the errors above. You can also "
            "ask \"give me the TeX to paste\" for the part that is broken.",
        ),
        "verify_feedback": None,
    }


def _append(message: str | None, note: str) -> str:
    base = (message or "").rstrip()
    return f"{base}\n\n{note}" if base else note


async def _broadcast_compile_result(project_id: str, owner_id: str, result) -> None:
    """Push the verification compile to the clients so the PDF pane shows the
    document that was actually built.

    Without this the turn ends with edits applied, a compile run, and a preview
    still showing the version from before — which reads as "it didn't do
    anything". `auto` marks the frame as agent-initiated so the client refreshes
    for everyone rather than only the user whose id matches: an autonomous edit
    changed the document under every reader of it.
    """
    from dataclasses import asdict

    try:
        from app.routers.compile import _pdf_url_for
        from app.routers.ws import broadcast_to_project

        await broadcast_to_project(project_id, {
            "type": "compile_status",
            "status": "success" if result.success else "error",
            "auto": True,
            "triggered_by": owner_id,
            "pdf_url": _pdf_url_for(project_id, result.tex_rel_path) if result.success else None,
            "errors": [asdict(e) for e in result.errors],
            "warnings": result.warnings,
        })
    except Exception:
        logger.warning("autonomous_verify: compile broadcast failed", exc_info=True)


def _build_human_message(
    state: AgentState, corpus_block: str, active_file: str, constraints: str = ""
) -> str:
    """Construct the single human turn. MUST be deterministic across resumes (it is
    rebuilt every time the node re-runs), so it reads only from checkpointed state."""
    from app.agent.graph import _build_conv_context

    parts: list[str] = []
    # Full fidelity: no per-message truncation and no 5-message window. A
    # standing instruction ("keep it to six pages", "IEEE style") has to survive
    # more than two and a half turns. Bounded by CONV_CHAR_BUDGET.
    conv = _build_conv_context(state)
    if conv:
        parts.append(conv)
    if corpus_block:
        parts.append(corpus_block.rstrip())
    parts.append(f"Active file (edit this unless the instruction names another): {active_file}")

    # Cheap document outline (titles + line ranges, no section bodies) so the loop
    # can decide whether to read a single section or the whole file. Built by
    # analyze_latex from main.tex.
    skeleton = (state.get("skeleton") or "").strip()
    if skeleton:
        parts.append(
            "Outline of main.tex (call read_section(path, title) to read one "
            f"section, read_file(path) for the whole file):\n{skeleton}"
        )
        if _is_beamer(skeleton):
            parts.append(_BEAMER_NOTE)

    # Cross-reference health. Built by analyze_latex every turn and, until now,
    # handed only to the classifier — so the loop was asked to fix citations and
    # \ref targets while blind to the map of them. Cheap (a handful of lines) and
    # it is the difference between guessing a bibkey and knowing which ones exist.
    ref_health = (state.get("ref_health") or "").strip()
    if ref_health:
        parts.append(ref_health)

    sel = (state.get("selected_text") or "").strip()
    if sel:
        parts.append(f'Selected text:\n"""\n{sel}\n"""')
        sc = (state.get("selection_context") or "").strip()
        if sc and sc != sel:
            parts.append(f'Surrounding context:\n"""\n{sc}\n"""')

    if state.get("comment_line"):
        parts.append(
            f'A comment on line {state["comment_line"]}: "{state.get("comment_text", "")}"'
        )

    # RECENCY: the standing constraints are restated immediately before the
    # instruction, not only at the top of the system prompt. A rule stated once
    # in a long prefix is the rule most likely to be ignored, and this is the one
    # part of the prompt the user explicitly asked to be permanent.
    if constraints:
        parts.append(constraints)

    parts.append(f"Instruction: {state.get('user_instruction', '')}")

    from app.agent import repeats

    if repeated := repeats.note(state):
        parts.append(repeated)

    # A repair pass from `autonomous_verify`. LAST, after the instruction, because
    # it supersedes it: the original request is context now, and what the turn has
    # to do is make the document build again.
    verify_feedback = (state.get("verify_feedback") or "").strip()
    if verify_feedback:
        parts.append(verify_feedback)

    # Inject attachment text + the guidance on what to do with it. Reads only
    # checkpointed state["attachments"], so the message stays deterministic across
    # resumes (this node re-runs from the top on every Accept/Reject interrupt).
    # Image BYTES ride along as multimodal parts in editor_agent(); what lands here
    # is the marker plus the how-to-use note.
    parts.extend(format_attachment_blocks(state.get("attachments")))

    return "\n\n".join(parts)


async def _resolve_citation_context(
    state: AgentState, project_id: str | None, deep: bool
) -> tuple[str, list, str]:
    """Bind this turn's literature tools + corpus context. Returns (corpus_block,
    cite_tools, mode_note).

    Citation-corpus precedence: closed /research collection > project Paper Index >
    web. The collection is shown as a cheap title+ID CATALOG; the model picks IDs
    and calls get_papers to read abstracts (stage-1 select → stage-2 fetch),
    instead of dumping all abstracts.

    Shared by manual and autonomous. It used to be inline in the manual branch
    while autonomous bound nothing and relied entirely on its up-front pre-gather —
    which meant autonomous could not follow up on a gap, could not read inside a
    PDF, and could not use a /research collection the user had explicitly scoped
    the turn to. One resolver means a tier cannot gain a tool in manual and quietly
    miss it in autonomous.

    Replay-safe in both modes, which is what made this extraction possible: the two
    tools that cost something — paper_search (network) and deep_read (per-turn
    passage budget) — are memoized for the turn in `turn_cache`, so the loop
    replaying after an Accept returns identical bytes and charges nothing. The
    remaining three are pure functions of `_active_collection_ctx`.
    """
    _CATALOG_HINT = "COLLECTION CATALOG (title + ID — pick relevant IDs and call get_papers([ids]) to read abstracts):"
    refs = state.get("collection_refs") or []
    corpus_block = ""
    if refs:
        block, pool = _ta._build_references_block(refs)
        corpus_block = block
        if pool:
            corpus_block += f"\n\n{_CATALOG_HINT}\n{_ta._format_catalog(pool)}"
        corpus_block += "\n\n---"
        _ta._active_collection_ctx.set(pool)
        _ta._collection_widen_allowed.set(False)
        # deep_read rides with the collection tools, but only at Max depth:
        # reading inside a PDF costs a first-touch index plus embedding and
        # rerank on every call, so it is chosen (see `deep`), not implied
        # by the presence of a collection. Mirrors research mode's tiers.
        cite_tools = [_ta.get_papers, _ta.collection_bibtex]
        if deep:
            cite_tools.append(_ta.deep_read)
        return corpus_block, cite_tools, _COLLECTION_NOTE

    index_pool = await _ta._load_project_index(project_id) if project_id else []
    if index_pool:
        _ta._active_collection_ctx.set(index_pool)
        _ta._collection_widen_allowed.set(True)
        corpus_block = f"{_CATALOG_HINT}\n{_ta._format_catalog(index_pool)}\n\n---"
        cite_tools = [_ta.get_papers, _ta.collection_bibtex, _ta.paper_search]
        if deep:
            cite_tools.insert(2, _ta.deep_read)
        return corpus_block, cite_tools, _INDEX_FIRST_NOTE

    _ta._active_collection_ctx.set([])
    _ta._collection_widen_allowed.set(False)
    return "", [_ta.paper_search], _WEB_NOTE


async def editor_agent(state: AgentState) -> dict:
    owner_id = state["user_id"]
    project_id = state["project_id"]
    active_file = state.get("mentioned_file_path") or state.get("active_file_path") or "main.tex"

    # Bind editing-tool context. Re-runs on every resume (node re-executes from
    # the top), so the tools always have fresh owner/project/applied-set state.
    # Fold the run model into the Mode 2 paraphrase config so edit_file's second
    # pass uses the same model as the edit itself.
    _pp = state.get("paraphrase") or None
    if _pp and _pp.get("enabled"):
        _pp = {**_pp, "model": state.get("model") or settings.heavy_model}
    approval.set_run_context(
        owner_id, project_id, active_file, paraphrase=_pp,
        # Tools that make their own LLM call (create_diagram) use the run's model.
        model=state.get("model") or settings.heavy_model,
    )

    # Detect image attachments BEFORE picking the model: the cheap editor models
    # (e.g. deepseek-v4-flash-0731) reject image input with a 404 "No endpoints found that
    # support image input", so an image forces the whole loop onto a vision-capable
    # model. Gemini Flash supports both image input and tool-calling for the ReAct loop.
    image_parts = image_content_parts(state.get("attachments"))
    model = settings.vision_model if image_parts else (state.get("model") or settings.heavy_model)
    # 3-state reasoning control. One model for the whole ReAct loop, so decide=True →
    # on/hybrid reason, off disables CoT for speed.
    from app.services.openrouter_extras import resolve_reasoning
    reasoning = resolve_reasoning(state.get("reasoning"), decide=True)

    # PLAN MODE: propose, do not touch. The guarantee is enforced by BINDING no
    # mutating tool rather than by asking the prompt nicely — a read-only mode
    # whose safety depends on the model's cooperation is not a read-only mode.
    plan_mode = bool(state.get("plan_mode")) and state.get("edit_mode") != "autonomous"

    autonomous = state.get("edit_mode") == "autonomous"
    # Reading depth. Max binds deep_read (retrieval INSIDE paper PDFs, fetching and
    # indexing on first touch); Medium works from abstracts; Min binds no literature
    # tool at all and loads no catalog — chat and editing only. Depth is a user
    # choice because every deep read costs seconds and every catalog costs context.
    _effort = (state.get("effort") or "").lower()
    deep = _effort == "max"
    minimal = _effort == "min"
    cite_tools: list = []
    if autonomous:
        # Papers were already gathered ONCE by the `autonomous_gather` node and checkpointed
        # into state['search_papers'] — read them here (deterministic across Accept resumes).
        # The pre-gather is a HEAD START, not the whole corpus: the same literature tools
        # manual mode gets are bound alongside it, so the loop can close a gap the up-front
        # plan missed instead of writing around it or filling it from memory. Delivery is
        # unchanged (edit_file → interrupt → Accept).
        # At min the graph routes past `autonomous_gather` entirely (that node's
        # whole job is searching), so there are no papers and the note says so.
        papers = [] if minimal else (state.get("search_papers") or [])
        if minimal:
            # Min is tool-less by binding, autonomous or not — see _MIN_NOTE.
            corpus_block = ""
            mode_note = f"{_AUTONOMOUS_NOTE_NOSEARCH}\n\n{_MIN_NOTE}"
            _ta._active_collection_ctx.set([])
            _ta._collection_widen_allowed.set(False)
        else:
            corpus_block, cite_tools, cite_note = await _resolve_citation_context(
                state, project_id, deep
            )
            gathered = _format_corpus(papers, closed=False)
            corpus_block = "\n\n".join(b for b in (gathered, corpus_block) if b)
            mode_note = "\n\n".join(
                n for n in (
                    _AUTONOMOUS_BASE_NOTE,
                    _AUTONOMOUS_PREGATHER_NOTE if papers else "",
                    cite_note,
                    # _COLLECTION_NOTE ends with "ask whether to widen to the web".
                    # There is nobody to ask here, and an unanswerable instruction is
                    # how a loop ends up either stalling or filling the gap itself.
                    _AUTONOMOUS_CLOSED_CORPUS_NOTE if cite_note is _COLLECTION_NOTE else "",
                ) if n
            )
        system_base = AUTONOMOUS_SYSTEM
    elif minimal:
        # MIN: chat + editing. No catalog is built (it is the expensive part of the
        # prompt) and no citation tool is bound — the empty `cite_tools` is what
        # actually enforces "no external paper search"; _MIN_NOTE only explains it.
        corpus_block = ""
        cite_tools = []
        mode_note = _MIN_NOTE
        _ta._active_collection_ctx.set([])
        _ta._collection_widen_allowed.set(False)
        system_base = EDITOR_SYSTEM
    else:
        corpus_block, cite_tools, mode_note = await _resolve_citation_context(
            state, project_id, deep
        )
        system_base = EDITOR_SYSTEM
    _ta._index_project_id_ctx.set(project_id)

    from app.services.usage_tracker import CallCollector

    calls = CallCollector()
    llm = _build_llm(model, reasoning=reasoning, callbacks=[calls])
    # generate_figure is bound only for plans that include it, and the prompt rule
    # is appended in the same breath — an unbound tool the prompt still advertises
    # is worse than no tool at all (the loop calls it and gets a hard error).
    can_images = bool(state.get("can_generate_images"))
    if plan_mode:
        # todo_write is deliberately dropped: in plan mode the PLAN is the
        # deliverable, so a parallel checklist competes with it. Everything else
        # read-only stays, including remember_constraint — the user may state a
        # standing rule while planning.
        tools = [
            t for t in approval.READ_ONLY_FILE_TOOLS if t.name != "todo_write"
        ] + cite_tools
    else:
        tools = approval.FILE_TOOLS + (approval.IMAGE_TOOLS if can_images else []) + cite_tools
    from app.agent.tools import toolkit, toolkit_base

    toolkit_base.set_run(toolkit_base.RunSettings(
        autonomous=autonomous, can_images=can_images, cite_tools=tuple(cite_tools),
    ))
    extra_tools = toolkit.select(plan_mode=plan_mode, autonomous=autonomous, minimal=minimal)
    tools = tools + extra_tools
    # Step ceiling for this run. Autonomous gets a much larger one: it never
    # pauses, so reads, every edit, verification and the fixes that follow all
    # have to fit in a SINGLE run, where manual is naturally split into a segment
    # per approval. See config.py for why it is raised rather than removed.
    recursion_limit = (
        settings.editor_recursion_limit_autonomous if autonomous
        else settings.editor_recursion_limit
    )

    # Loop hygiene: identical-call reminders at 3/5/8 and a soft budget notice,
    # appended to tool results. Advisory only — a legitimate repeat (re-reading
    # after an edit) must still work, and recursion_limit is a cliff not a nudge.
    from app.agent.tools import loop_guard

    loop_guard.set_ceiling(project_id, recursion_limit)
    tools = loop_guard.wrap(tools, lambda: project_id)
    if plan_mode:
        system_base = _PLAN_MODE_SYSTEM
    system = f"{system_base}\n\n{mode_note}"
    # Say what depth this turn actually has, so the model reports the limit rather
    # than writing method detail it never read.
    if not deep and cite_tools:
        system = f"{system}\n\n{_MEDIUM_DEPTH_NOTE}"
    if can_images and not plan_mode:
        system = f"{system}\n\n{_FIGURE_NOTE}"
    system = f"{system}\n\n{toolkit.note(extra_tools)}\n\n{_ANSWER_ONLY_NOTE}"
    # Writing-mode skill: user constraint appended AFTER the base prompt (recency
    # reinforces precedence). Already precedence-wrapped server-side, so it wins on
    # style/content but never overrides the diff/approval/anti-hallucination invariants.
    # Durable project constraints (CONSTRAINTS.md) — the user's standing rules.
    # Injected here AND restated before the instruction; see _build_human_message.
    from app.services import constraints as _constraints

    _constraints_text = await _constraints.load(owner_id, project_id)
    _constraints_block = _constraints.format_block(_constraints_text)
    if _constraints_block:
        system = f"{system}\n\n{_constraints_block}"

    _skill = state.get("active_skill_prompt")
    if _skill:
        system = f"{system}\n\n{_skill}"
    # Everything above is static for the whole turn AND byte-identical across
    # interrupt-resume replays, which makes it the right cache breakpoint: the
    # provider then serves tools + system from cache on every call after the first.
    from app.services.prompt_cache import cacheable_system

    # In-turn compaction: prune oversized TOOL RESULTS (never user messages)
    # before each model call, so a long turn degrades gracefully instead of
    # hitting recursion_limit with a 200k-char message list.
    from app.agent.tools import compaction

    # Every tool can run; the model is shown only the groups opened so far.
    instruction = state.get("user_instruction") or ""

    def pick_model(agent_state, _runtime):
        return llm.bind_tools(toolkit.visible(tools, agent_state["messages"], instruction))

    react = create_react_agent(
        pick_model, tools=tools,
        prompt=SystemMessage(content=cacheable_system(system, model)),
        pre_model_hook=compaction.make_pre_model_hook(lambda: project_id),
    )

    human = _build_human_message(state, corpus_block, active_file, _constraints_block)

    # Seed the loop with a multimodal message when images are attached (text PDF
    # content is already folded into `human`). Same content shape ChatOpenAI already
    # accepts in answer_question / modify_latex. With no image attachments this is
    # exactly the prior HumanMessage(content=human), so non-attachment edits are
    # unchanged. Rebuilt deterministically from checkpointed state on every resume.
    if image_parts:
        human_message = HumanMessage(content=[{"type": "text", "text": human}, *image_parts])
    else:
        human_message = HumanMessage(content=human)

    # Unified per-project trace → logs/editor/{project_id}.log. The request-scoped
    # SessionLogger (owned by _drive_run) collects this node, its react input/messages,
    # tool calls, and any failure into ONE file alongside the accept/reject decision.
    from app.agent import turn_metrics
    from app.agent.session_logger import get_session_logger

    # Counts this node EXECUTION, not the turn. >1 means the loop was replayed
    # from scratch to reach the next pending edit — the replay multiplier.
    turn_metrics.node_run(project_id)

    elog = get_session_logger()
    elog.node("editor_agent")
    elog.log_react_input(system, human)
    logger.info(
        "editor_agent start: project=%s active=%s tools=%s",
        project_id, active_file, [t.name for t in tools],
    )

    # A mutating-tool interrupt propagates out of this await as a GraphInterrupt and
    # suspends the PARENT graph for review — so it MUST be re-raised, not caught.
    # Everything below runs ONLY on the final, non-interrupted pass. Genuine failures
    # are caught and returned as ONE clean message (a raw exception here would reach
    # the WS handler and surface as repeated "Something went wrong" errors).
    import asyncio as _asyncio
    from langgraph.errors import GraphInterrupt, GraphRecursionError
    try:
        try:
            result = await react.ainvoke(
                {"messages": [human_message]},
                config={"recursion_limit": recursion_limit},
            )
        finally:
            # Every exit, including Stop and parking on an edit card: a resumed pass
            # continues from the checkpoint rather than re-running earlier calls, so
            # each pass bills exactly the calls it made.
            await calls.bill("writing", "editor_agent", model)
    except GraphInterrupt:
        raise  # control flow: let the parent suspend for Accept/Reject
    except _asyncio.CancelledError:
        approval.clear_resolved(project_id)
        raise
    except GraphRecursionError:
        # The ceiling is a cliff: the run dies holding the summary the model was
        # about to write. In autonomous mode the edits are ALREADY APPLIED, so
        # reporting a generic failure leaves the user with a changed document and
        # no account of it — the worst of both. Say exactly what happened and name
        # what landed, from the tool calls we recorded rather than from the model.
        logger.warning("editor_agent hit the step ceiling (%d)", recursion_limit)
        try:
            elog.log_error(f"recursion ceiling {recursion_limit} reached")
        except Exception:
            pass
        # Read the record BEFORE clearing it — clear_resolved drops it.
        touched = approval.applied_paths(project_id)
        approval.clear_resolved(project_id)
        changed = (
            "These files were changed before it stopped: "
            + ", ".join(sorted(touched)) + "."
            if touched else "No edit had been applied when it stopped."
        )
        msg = (
            "I ran out of steps for this turn before finishing. "
            f"{changed} Nothing else was modified. The work is not complete — send "
            "the request again (or a narrower part of it) and I will carry on from "
            "the document's current state."
        )
        return {
            "response_message": msg,
            "messages": [AIMessage(content=msg)],
            "modified_latex": None, "diff": None, "raw_patches": None,
        }
    except Exception as e:
        logger.error("editor_agent react loop failed: %s", e, exc_info=True)
        try:
            elog.log_error(f"react loop failed: {e!r}")
        except Exception:
            pass
        approval.clear_resolved(project_id)
        msg = (
            "I hit an error partway through editing and had to stop. Any changes you "
            "already accepted were applied; please try again for the rest."
        )
        if reason := error_text(e, ""):
            msg += f"\n\nWhat went wrong: {reason}"
        return {
            "response_message": msg,
            "messages": [AIMessage(content=msg)],
            "modified_latex": None, "diff": None, "raw_patches": None,
        }

    messages = result.get("messages", [])
    elog.log_react_messages(messages)

    # This pass holds the whole turn's history (billing happened per pass, above).
    from app.services.prompt_cache import cache_stats
    for m in messages:
        if isinstance(m, AIMessage):
            usage = getattr(m, "usage_metadata", None) or {}
            cs = cache_stats(m)
            turn_metrics.llm_call(
                project_id,
                tokens_in=int(usage.get("input_tokens") or 0),
                tokens_out=int(usage.get("output_tokens") or 0),
                cache_read=cs["cache_read"],
                cache_write=cs["cache_write"],
            )
        for tc in (getattr(m, "tool_calls", None) or []):
            if tc.get("name"):
                turn_metrics.tool_call(project_id, tc["name"])

    # Final assistant text → user-facing summary.
    final_text = ""
    for m in reversed(messages):
        if isinstance(m, AIMessage) and (m.content or "").strip():
            final_text = str(m.content)
            break
    if not final_text:
        final_text = "Done."
    from app.agent import thinking

    thoughts = thinking.of_messages(messages, answer=final_text)
    aloud, final_text = thinking.split(final_text)
    # Added here rather than by the model, so what the user pastes is exactly what
    # was checked.
    # After a repair pass the first summary is kept, and it may show pictures too.
    earlier = (state.get("response_previews") or []) if state.get("verify_feedback") else []
    fixes, previews = toolkit_base.manual_fixes(project_id, first=len(earlier))
    final_text = "\n\n".join([final_text, *fixes])

    # Carry over papers/queries collected this turn (for prior-turn context + UI).
    all_papers: list[dict] = []
    for m in messages:
        if getattr(m, "type", None) == "tool" and getattr(m, "content", None):
            try:
                parsed = json.loads(m.content)
                if isinstance(parsed, dict) and "papers" in parsed:
                    all_papers.extend(parsed["papers"])
            except (json.JSONDecodeError, TypeError):
                pass
    queries: list[str] = []
    for m in messages:
        if isinstance(m, AIMessage):
            for tc in (getattr(m, "tool_calls", None) or []):
                if tc.get("name") in ("paper_search", "collection_search"):
                    q = (tc.get("args") or {}).get("query", "")
                    if q and q not in queries:
                        queries.append(q)

    logger.info("editor_agent done: %d papers, %d queries", len(all_papers), len(queries))
    # SessionLogger lifecycle (turn_end/close) is owned by _drive_run, not this node.
    # Carry the applied-file record into state BEFORE clearing it: clear_resolved
    # drops the tool-side copy, and `autonomous_verify` runs after this node.
    applied = sorted(approval.applied_paths(project_id))
    # Run completed — drop this project's resolved-edits guard so the next turn starts fresh.
    approval.clear_resolved(project_id)

    return {
        "response_message": final_text,
        "response_reasoning": thinking.join(
            # A repair pass adds to what the first pass thought.
            state.get("response_reasoning") if state.get("verify_feedback") else None,
            thoughts, aloud,
        ),
        "response_previews": [*earlier, *previews] or None,
        "messages": [AIMessage(content=final_text)],
        "applied_files": applied or None,
        "search_papers": all_papers or None,
        "search_queries": queries or None,
        # Edits were applied live by the tools on Accept — no modified_latex/diff here.
        "modified_latex": None,
        "diff": None,
        "raw_patches": None,
    }
